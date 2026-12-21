"""无网络、脚本或控制入口的可携带套件结果页。"""
import base64
from html import escape

from . import route_suite

LABELS = dict(passed='通过', failed='失败', unverified='未核验', queued='未开始', not_run='未执行',
              running='执行中', starting='准备中', awaiting_review='等待本轮审图', stopping='回收中',
              finished='已结束', completed='整套执行结束', blocked='已阻断', cancelled='已取消',
              cleanup_failed='回收未确认', interrupted_unverified='创建者中断，未核验')


def text(value):
    return escape(str(value), quote=True)


def label(value):
    return LABELS.get(value, value)


def picture(root, ref, heading):
    if not ref:
        return '<p>证据不可用：未生成本轮截图</p>'
    try:
        image = route_suite.verified_image(root, {key: ref[key] for key in ('image', 'sha256')})
        encoded = base64.b64encode(image.read_bytes()).decode('ascii')
        return ('<figure><figcaption>' + text(heading) + '</figcaption><a href="data:image/png;base64,'
                + encoded + '" target="_blank" rel="noopener"><img alt="' + text(heading)
                + '，点击查看原图" src="data:image/png;base64,' + encoded
                + '"></a><p class="digest">SHA-256 ' + text(ref['sha256']) + '</p></figure>')
    except (OSError, ValueError, KeyError):
        return '<p role="alert">证据不可用：图片缺失或摘要不一致，不计通过</p>'


def _badge_cls(outcome):
    if outcome == 'passed':
        return 'badge-ok'
    if outcome in ('failed', 'blocked', 'cleanup_failed'):
        return 'badge-bad'
    return 'badge-idle'


def render(data, root):
    root = route_suite.path(root)
    sections, summary = [], []
    for row in data['cases']:
        intact = True
        for step in row['steps']:
            for key in ('current', 'reference'):
                if key not in step:
                    intact = False
                    continue
                try:
                    route_suite.verified_image(root, {k: step[key][k] for k in ('image', 'sha256')})
                except (OSError, ValueError, KeyError):
                    intact = False
        reviewed = bool(row['steps']) and all(step.get('review', {}).get('outcome') == 'passed' and
                    step.get('review', {}).get('screenshot_sha256') == step.get('current', {}).get('sha256')
                    for step in row['steps'])
        intact = intact and (row['outcome'] != 'passed' or reviewed)
        outcome = row['outcome'] if intact and row.get('cleanup_verified') is True else 'unverified'
        summary.append('<tr><th scope="row"><a href="#case-' + text(row['case_id']) + '">'
                       + text(row['name']) + '</a></th><td>' + text(label(row['state'])) + '</td><td><span class="badge '
                       + _badge_cls(outcome) + '">' + text(label(outcome)) + '</span></td><td>'
                       + ('已确认' if row.get('cleanup_verified') else '未确认') + '</td></tr>')
        steps = []
        for step in row['steps']:
            review = step.get('review', {})
            step_outcome = review.get('outcome', 'unverified')
            steps.append('<article><div class="step-head"><h3>' + text(step['label']) + '</h3><span class="badge '
                         + _badge_cls(step_outcome) + '">' + text(label(step_outcome)) + '</span></div><p>检查目标：'
                         + text(step['check']) + '</p><p class="note">动作：' + text(step['action_state']) + '；本轮复核：'
                         + text(label(step_outcome)) + '。' + text(review.get('note', '尚未记录审图结论'))
                         + '</p><div class="comparison">'
                         + picture(root, step.get('current'), '本轮新图')
                         + picture(root, step.get('reference'), '历史对照（'
                                   + ('上一批' if step.get('reference', {}).get('source') == 'previous_run' else '已确认用例') + '）')
                         + '</div>' + ('<p role="alert" class="alert">' + text(step['error']) + '</p>' if step.get('error') else '') + '</article>')
        sections.append('<section id="case-' + text(row['case_id']) + '"><div class="case-head"><h2>' + text(row['name'])
                        + '</h2><span class="badge ' + _badge_cls(outcome) + '">' + text(label(outcome)) + '</span></div><p>起点：'
                        + text(row['start']) + '</p><p class="note">本例结论：' + text(label(outcome))
                        + '；回收及原件保护：' + ('已确认' if row.get('cleanup_verified') else '未确认')
                        + '</p>' + ''.join(steps) + ('<p class="note">本例没有执行步骤。</p>' if not steps else '') + '</section>')
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>''' + text(data['name']) + ''' · 多路线回归结果</title><style>
:root{--bg:#f1f5f9;--surface:#ffffff;--surface-sub:#f8fafc;--text:#0f172a;--muted:#475569;--line:#dbe3ec;--line-strong:#cbd5e1;--accent:#0f766e;--accent-tint:#f0fdfa;--accent-line:#99f6e4;--danger:#e11d48;--danger-tint:#fff1f2;--danger-line:#fecdd3;--space:24px;color-scheme:light dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 "HarmonyOS Sans SC","Microsoft YaHei UI","Noto Sans CJK SC",sans-serif}
header,main{max-width:1240px;margin:auto;padding:var(--space)}
header{background:var(--surface);border-bottom:1px solid var(--line)}
h1{font-size:24px;margin:0 0 6px}h2{font-size:19px;margin:0}h3{font-size:16px;margin:0}p{margin:6px 0;overflow-wrap:anywhere}
a{color:var(--accent);text-underline-offset:3px}a:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
.badge{display:inline-block;padding:3px 9px;border-radius:5px;font-size:12px;font-weight:700;line-height:1.3;border:1px solid transparent}
.badge-ok{background:var(--accent-tint);color:var(--accent);border-color:var(--accent-line)}
.badge-bad{background:var(--danger-tint);color:var(--danger);border-color:var(--danger-line)}
.badge-idle{background:var(--surface-sub);color:var(--muted);border-color:var(--line)}
.alert{background:var(--danger-tint);color:var(--danger);border:1px solid var(--danger-line);border-radius:7px;padding:8px 12px;font-weight:600}
.case-head,.step-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
section,article{margin-top:20px}section{border:1px solid var(--line);border-radius:9px;padding:20px;background:var(--surface)}
article{border-top:1px solid var(--line);padding-top:16px}.comparison{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-top:14px}
figure{margin:0;min-width:0;border:1px solid var(--line);border-radius:8px;overflow:hidden;background:var(--surface-sub)}
figcaption{font-weight:600;font-size:13px;padding:8px 12px;border-bottom:1px solid var(--line);color:var(--text)}
figure a{display:block;min-height:44px;background:#0f172a}img{display:block;width:100%;height:auto;object-fit:contain}
.digest{margin:0;padding:7px 12px;font:11.5px/1.45 "Cascadia Mono",Consolas,monospace;overflow-wrap:anywhere;color:var(--muted);border-top:1px solid var(--line)}
.table-wrap{background:var(--surface);border:1px solid var(--line);border-radius:9px;overflow:hidden}
table{width:100%;border-collapse:collapse;text-align:left}caption{text-align:left;padding:12px 14px 8px;font-weight:700;color:var(--text)}
thead th{background:var(--surface-sub);font-size:13px;color:var(--muted)}
th,td{padding:10px 14px;border-bottom:1px solid var(--line)}tbody tr:last-child th,tbody tr:last-child td{border-bottom:none}
td{overflow-wrap:anywhere}th a{display:inline-block;min-height:44px;padding:10px 0}
.note{color:var(--muted)}.skip{display:inline-block;min-height:44px;padding:8px 0;font-size:13px}footer{margin-top:28px;color:var(--muted);font-size:13px}
@media(prefers-color-scheme:dark){:root{--bg:#0f172a;--surface:#1e293b;--surface-sub:#162032;--text:#f1f5f9;--muted:#94a3b8;--line:#334155;--line-strong:#475569;--accent:#2dd4bf;--accent-tint:#134e4a;--accent-line:#115e59;--danger:#fb7185;--danger-tint:#4c0519;--danger-line:#881337}}
@media(max-width:960px){:root{--space:16px}.comparison{gap:14px}section{padding:16px}}
@media(max-width:600px){.comparison{grid-template-columns:1fr}h1{font-size:21px}th,td{padding:8px 6px;font-size:13.5px}section{padding:12px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body><header><a class="skip" href="#results">跳到结果汇总</a><h1>''' + text(data['name']) + '''</h1>
<p>多路线回归 · ''' + text(label(data['state'])) + '''</p><p class="note">只读证据快照，不具有输入、停止或恢复控制权。动作完成、玩法复核和回收分别记录；历史通过不会沿用到本轮。</p>
''' + ('<p role="alert" class="alert">停止原因：' + text(data['stop_reason']) + '</p>' if data.get('stop_reason') else '') + '''</header><main id="results"><div class="table-wrap"><table><caption>用例结果汇总</caption><thead><tr><th scope="col">用例</th><th scope="col">执行状态</th><th scope="col">本轮结论</th><th scope="col">回收及原件</th></tr></thead><tbody>''' + ''.join(summary) + '''</tbody></table></div>
''' + ''.join(sections) + '''<footer>图片相同或不同都不直接判定玩法结果。查看完整 JSON 明细请打开同目录 summary.json。</footer></main></body></html>'''
