"""绑定会话内的具名步骤与可携带证据；不替代引擎控制或生命周期所有者。"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from html import escape
from pathlib import Path
import re
import time
import uuid

from .admission import no_links
from .sessions import read_json, write_json, write_text


def _text(value, name, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f'{name}必须为 1..{maximum} 个字符的非空文本')
    return value.strip()


def latest_report(directory):
    """只检索当前测试副本的报告，不遍历游戏资源或其他实例。"""
    if not directory:
        return None
    try:
        root = Path(directory).resolve()
        no_links(root)
        reports = []
        for path in (root / 'route-reports').glob('*/report.html'):
            no_links(path)
            if path.resolve().is_relative_to(root):
                reports.append(path)
        return max(reports, key=lambda path: (path.stat().st_mtime_ns, str(path)), default=None)
    except (OSError, ValueError, RuntimeError):
        return None


class RouteRun:
    def __init__(self, binding, goal):
        goal = _text(goal, '测试目标', 500)
        self.binding = binding
        self.client = binding.client_for({}, write=True)
        state = self.client.status()
        self.target = {key: state.get(key) for key in ('session_id', 'pid', 'exe_path', 'started_at')}
        self.root = self.client.directory.parent.resolve()
        no_links(self.root)
        route_id = uuid.uuid4().hex
        self.directory = self.root / 'route-reports' / route_id
        no_links(self.directory)
        self.directory.mkdir(parents=True, exist_ok=False)
        checkpoint = self.root / 'checkpoint-before.json'
        no_links(checkpoint)
        self.data = dict(schema_version=1, route_id=route_id, goal=goal, state='recording',
                         started_at=time.time(), target=self.target, steps=[], outcome='unverified',
                         checkpoint=read_json(checkpoint) if checkpoint.exists() else None,
                         cleanup={'state': 'unverified', 'cleanup_verified': False},
                         report_directory=str(self.directory), report_html=str(self.directory / 'report.html'))
        self._flush()

    def status(self):
        return deepcopy(self.data)

    def _flush(self):
        try:
            no_links(self.directory)
            write_json(self.directory / 'report.json', self.data)
            write_text(self.directory / 'report.html', render_report(self.data))
        except Exception as exc:
            self.data.update(state='blocked', stop_reason='报告写入失败，停止后续输入：' + str(exc))
            raise

    def _assert_target(self):
        if self.binding.client is not self.client:
            raise RuntimeError('路线目标已解绑或切换，请结束原记录后新建路线')
        state = self.binding.client_for({}, write=True).status()
        if any(state.get(key) != value for key, value in self.target.items()):
            raise RuntimeError('路线目标身份或桥会话发生变化，停止本轮输入')
        return state

    def _pause(self):
        self._assert_target()
        self.client.pause()
        deadline = time.monotonic() + 3
        while True:
            state = self._assert_target()
            if state.get('paused') is True and state.get('held') == []:
                return True
            if time.monotonic() >= deadline:
                raise RuntimeError('尚未确认暂停松键，停止后续步骤')
            time.sleep(.01)

    def step(self, step_id, label, action, *, timeout=5.0, **options):
        label = _text(label, '步骤名称', 200)
        if not isinstance(step_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', step_id):
            raise ValueError('步骤编号仅允许 1..64 个字母、数字、下划线或连字符')
        request = dict(label=label, action=action, options=options, timeout=timeout)
        for previous in self.data['steps']:
            if previous['step_id'] == step_id:
                if previous['request'] != request:
                    raise ValueError('同一步骤编号不能重复用于不同内容')
                return deepcopy(previous)
        if self.data['state'] != 'recording':
            raise RuntimeError('路线已结束或因未知/失败结果停止，后续步骤已阻断')
        try:
            self._assert_target()
        except Exception as exc:
            self.data.update(state='blocked', stop_reason=str(exc))
            self._flush()
            raise
        row = dict(step_id=step_id, label=label, request=request, command_id=uuid.uuid4().hex,
                   state='running', started_at=time.time(), pause_confirmed=False)
        self.data['steps'].append(row)
        # 首次写入失败时不恢复控制，避免出现完全没有记录的动作。
        self._flush()
        try:
            resumed = self.binding.execute('resume', {}, command_id=uuid.uuid4().hex)
            self._check_result(resumed, action='resume')
            result = self.binding.execute('action', {}, action=action, command_id=row['command_id'],
                                          timeout=timeout, **options)
            self._check_result(result, action=action)
            shot = Path(result['screenshot'])
            no_links(shot)
            if shot.parent.resolve() != (self.client.directory / 'screenshots').resolve():
                raise RuntimeError('动作截图不属于当前桥证据目录')
            body = shot.read_bytes()
            digest = hashlib.sha256(body).hexdigest()
            if digest != result.get('screenshot_sha256'):
                raise RuntimeError('动作截图摘要已变化，不能作为完成证据')
            relative = 'images/' + row['command_id'] + '.png'
            destination = self.directory / relative
            no_links(destination)
            destination.parent.mkdir(exist_ok=True)
            with destination.open('xb') as stream:
                stream.write(body)
            row.update(state='done', image=relative, screenshot_sha256=digest,
                       scene=result.get('scene', ''), frame=result.get('frame'),
                       observation_seq=result.get('observation_seq'))
        except Exception as exc:
            row.update(state='unknown' if isinstance(exc, TimeoutError) else 'failed', error=str(exc))
        finally:
            try:
                row['pause_confirmed'] = self._pause()
            except Exception as exc:
                row['pause_error'] = str(exc)
                if row['state'] == 'done':
                    row.update(state='unknown', error=str(exc))
            if row['state'] != 'done':
                self.data.update(state='blocked', stop_reason=row.get('error', '动作未完成'))
            row['finished_at'] = time.time()
            self._flush()
        return deepcopy(row)

    @staticmethod
    def _check_result(result, *, action=None):
        consumed = not (result.get('protocol') == 2 and action in ('resume', 'wait'))
        if (result.get('status') != 'done' or result.get('ok') is not True
                or result.get('consumed') is not consumed or result.get('historical')):
            raise TimeoutError('动作结果未知或不是本轮新证据，停止后续步骤并查询原命令')

    def finish(self, outcome='unverified', note='', *, cleanup=None):
        if outcome not in ('passed', 'failed', 'unverified'):
            raise ValueError('复核结论仅允许 passed / failed / unverified')
        if not isinstance(note, str) or len(note) > 4000:
            raise ValueError('复核说明必须是至多 4000 字符的文本')
        if outcome != 'unverified':
            note = _text(note, '复核说明', 4000)
        if outcome == 'passed' and (not self.data['steps'] or self.data['state'] == 'blocked'
                                   or any(row['state'] != 'done' for row in self.data['steps'])):
            raise ValueError('步骤未完成或结果未知，不能标记目标通过')
        if self.data['state'] == 'finished':
            if self.data['outcome'] != outcome or self.data.get('note', '') != note:
                raise ValueError('已结束记录不能改写原复核结论')
            return self.status()
        self.data.update(state='finished', outcome=outcome, note=note, finished_at=time.time())
        if cleanup is not None:
            self.data['cleanup'] = deepcopy(cleanup)
            self.data['cleanup']['cleanup_verified'] = (
                cleanup.get('state') == 'stopped' and cleanup.get('worker_alive') is False
                and cleanup.get('target_exited') is True and not any(cleanup.get(key) is False
                    for key in ('release_confirmed', 'source_unchanged', 'original_unchanged',
                                'runtime_source_unchanged', 'checkpoint_unchanged', 'cleanup_verified')))
        self._flush()
        return self.status()


def render_report(data):
    def text(value):
        return escape(str(value or ''), quote=True)
    states = {'recording': '记录中', 'blocked': '已停止后续步骤', 'finished': '记录已结束',
              'running': '执行中', 'done': '动作已完成', 'failed': '动作失败', 'unknown': '结果未知'}
    outcomes = {'passed': '目标达成', 'failed': '目标未达成', 'unverified': '尚未复核目标'}
    steps = data['steps']
    completed = sum(row['state'] == 'done' for row in steps)
    last = steps[-1]['label'] if steps else '尚未执行步骤'
    cleanup = data['cleanup']
    reclaimed = (cleanup.get('state') == 'stopped' and cleanup.get('cleanup_verified') is True
                 and cleanup.get('worker_alive') is False)
    checkpoint = data.get('checkpoint')
    checkpoint_text = ('已导入测试档：' + '、'.join(checkpoint.get('files', {}))
                       + '。导入不等于已在游戏中读档，请以读档步骤画面为准。' if checkpoint else '本轮未登记检查点导入；不能据此认定从某个存档开始。')
    outcome_cls = {'passed': 'badge-ok', 'failed': 'badge-bad', 'unverified': 'badge-idle'}[data['outcome']]
    articles = []
    for number, row in enumerate(steps, 1):
        image = row.get('image')
        evidence = (f'<a href="{text(image)}"><img src="{text(image)}" alt="步骤 {number}：{text(row["label"])}的操作后画面" loading="lazy"></a>'
                    if image else '<p class="muted">本步没有已确认的操作后截图。</p>')
        error = '<p class="problem">' + text(row.get('error')) + '</p>' if row.get('error') else ''
        paused = '已确认暂停松键' if row.get('pause_confirmed') else '未确认暂停松键'
        step_cls = 'badge-ok' if row['state'] == 'done' else ('badge-bad' if row['state'] in ('failed', 'unknown') else 'badge-idle')
        articles.append(f'''<article><div class="step-body"><p class="step-meta"><span class="badge {step_cls}">步骤 {number} · {text(states[row['state']])}</span></p>
<h3>{text(row['label'])}</h3><p>{text(row.get('scene'))}</p>{error}<p class="muted">{paused}</p>
<details><summary>动作与证据详情</summary><dl><dt>动作</dt><dd>{text(row['request']['action'])} {text(row['request']['options'])}</dd>
<dt>命令编号</dt><dd class="mono">{text(row['command_id'])}</dd><dt>截图 SHA-256</dt><dd class="mono">{text(row.get('screenshot_sha256'))}</dd></dl></details></div>
<div class="evidence">{evidence}</div></article>''')
    stop = f'<p class="problem">停止原因：{text(data["stop_reason"])}</p>' if data.get('stop_reason') else ''
    target_rows = ''.join(
        f'<dt>{text(k)}</dt><dd class="mono">{text(v)}</dd>'
        for k, v in (data.get('target') or {}).items()
    )
    target_block = f'<dl>{target_rows}</dl>' if target_rows else f'<p class="mono">{text(data.get("target"))}</p>'
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'">
<title>{text(data['goal'])} · GameQA 测试结果</title><style>
:root {{ color-scheme: light dark; --bg: #f1f5f9; --surface: #ffffff; --surface-sub: #f8fafc; --fg: #0f172a; --fg-2: #475569; --muted: #64748b; --line: #dbe3ec; --line-strong: #cbd5e1; --accent: #0f766e; --accent-tint: #f0fdfa; --accent-line: #99f6e4; --problem: #e11d48; --problem-tint: #fff1f2; --problem-line: #fecdd3; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #0f172a; --surface: #1e293b; --surface-sub: #162032; --fg: #f1f5f9; --fg-2: #cbd5e1; --muted: #94a3b8; --line: #334155; --line-strong: #475569; --accent: #2dd4bf; --accent-tint: #134e4a; --accent-line: #115e59; --problem: #fb7185; --problem-tint: #4c0519; --problem-line: #881337; }} }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--bg); color: var(--fg); font: 15px/1.65 "HarmonyOS Sans SC", "Microsoft YaHei UI", "Noto Sans CJK SC", sans-serif; }}
main {{ max-width: 1120px; margin: auto; padding: 28px 24px 56px; }}
header {{ background: var(--surface); border: 1px solid var(--line); border-radius: 10px; padding: 18px 22px; display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 16px; }}
h1 {{ font-size: clamp(20px, 2.8vw, 28px); line-height: 1.3; margin: 0; }}
h2 {{ margin: 26px 0 10px; font-size: 18px; color: var(--fg); }}
h3 {{ font-size: 16px; margin: 6px 0 10px; }}
p {{ margin: 6px 0; }}
.step-meta, .muted {{ color: var(--muted); font-size: 13px; }}
.mono {{ font-family: "Cascadia Mono", Consolas, monospace; font-size: 12.5px; color: var(--fg-2); }}
.problem {{ color: var(--problem); background: var(--problem-tint); border: 1px solid var(--problem-line); border-radius: 7px; padding: 8px 12px; font-weight: 600; }}
.badge {{ display: inline-block; padding: 3px 9px; border-radius: 5px; font-size: 12px; font-weight: 700; line-height: 1.3; border: 1px solid transparent; }}
.badge-ok {{ background: var(--accent-tint); color: var(--accent); border-color: var(--accent-line); }}
.badge-bad {{ background: var(--problem-tint); color: var(--problem); border-color: var(--problem-line); }}
.badge-idle {{ background: var(--surface-sub); color: var(--fg-2); border-color: var(--line); }}
.summary, article, .scope-card {{ background: var(--surface); border: 1px solid var(--line); border-radius: 9px; padding: 18px 20px; }}
.summary dl {{ display: grid; grid-template-columns: 110px minmax(0, 1fr); gap: 8px 16px; margin: 0 0 12px; }}
dt {{ color: var(--muted); font-weight: 600; }}
dd {{ margin: 0; color: var(--fg); }}
article {{ display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 500px); gap: 20px; margin: 12px 0; align-items: start; }}
.evidence {{ background: #0f172a; border: 1px solid var(--line-strong); border-radius: 8px; overflow: hidden; }}
.evidence img {{ display: block; width: 100%; height: auto; max-height: 360px; object-fit: contain; }}
.evidence a {{ display: block; }}
a {{ color: var(--accent); text-underline-offset: 3px; }}
summary {{ cursor: pointer; color: var(--accent); font-weight: 600; min-height: 44px; padding: 10px 0; }}
a:focus-visible, summary:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 3px; }}
dd, h1, h3, p {{ overflow-wrap: anywhere; }}
details {{ font-size: 13.5px; border-top: 1px solid var(--line); margin-top: 10px; }}
details dl {{ margin: 6px 0 0; }}
details dd {{ margin-bottom: 8px; }}
@media (max-width: 760px) {{ main {{ padding: 18px 14px 36px; }} .summary, article {{ padding: 14px; }} article {{ grid-template-columns: minmax(0, 1fr); }} .summary dl {{ grid-template-columns: minmax(0, 1fr); gap: 2px; }} .summary dd {{ margin-bottom: 8px; }} }}
@media (prefers-reduced-motion: reduce) {{ * {{ scroll-behavior: auto; }} }}
</style></head><body><main><header><h1>{text(data['goal'])}</h1><span class="badge {outcome_cls}">{text(outcomes[data['outcome']])}</span></header>
<section class="summary" aria-label="测试摘要"><dl><dt>记录状态</dt><dd>{text(states[data['state']])}</dd>
<dt>动作执行</dt><dd>{completed} / {len(steps)} 步完成；动作完成不等于玩法目标达成</dd>
<dt>最后步骤</dt><dd>{text(last)}</dd><dt>AI 复核</dt><dd>{text(outcomes[data['outcome']])}</dd>
<dt>实例回收</dt><dd>{'已确认回收' if reclaimed else '未确认回收；结束记录不等于关闭游戏'}</dd></dl>{stop}
<p>{text(data.get('note') or '尚无玩法结论，请核对步骤画面后再结束记录。')}</p></section>
<h2>起点与范围</h2><div class="scope-card"><p>{text(checkpoint_text)}</p><p class="muted">本页记录显式绑定会话内的动作与画面，不代表其他游戏或完整流程已验证。</p></div>
<h2>执行过程</h2>{''.join(articles) or '<p class="muted">尚未执行步骤；本页不是通过证明。</p>'}
<details><summary>目标身份与原始记录</summary>{target_block}<a href="report.json">查看原始 JSON 记录</a></details>
</main></body></html>'''
