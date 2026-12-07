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
                       + text(row['name']) + '</a></th><td>' + text(label(row['state'])) + '</td><td>'
                       + text(label(outcome)) + '</td><td>' + ('已确认' if row.get('cleanup_verified') else '未确认') + '</td></tr>')
        steps = []
        for step in row['steps']:
            review = step.get('review', {})
            steps.append('<article><h3>' + text(step['label']) + '</h3><p>检查目标：' + text(step['check'])
                         + '</p><p>动作：' + text(step['action_state']) + '；本轮复核：'
                         + text(label(review.get('outcome', 'unverified'))) + '。'
                         + text(review.get('note', '尚未记录审图结论')) + '</p><div class="comparison">'
                         + picture(root, step.get('current'), '本轮新图')
                         + picture(root, step.get('reference'), '历史对照（'
                                   + ('上一批' if step.get('reference', {}).get('source') == 'previous_run' else '已确认用例') + '）')
                         + '</div>' + ('<p role="alert">' + text(step['error']) + '</p>' if step.get('error') else '') + '</article>')
        sections.append('<section id="case-' + text(row['case_id']) + '"><h2>' + text(row['name'])
                        + '</h2><p>起点：' + text(row['start']) + '</p><p>本例结论：' + text(label(outcome))
                        + '；回收及原件保护：' + ('已确认' if row.get('cleanup_verified') else '未确认')
                        + '</p>' + ''.join(steps) + ('<p>本例没有执行步骤。</p>' if not steps else '') + '</section>')
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="light dark">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
<title>''' + text(data['name']) + ''' · 多路线回归结果</title><style>
:root{--bg:#f8f9fa;--surface:#fff;--text:#212529;--muted:#525b65;--line:#d6dce1;--accent:#0066cc;--space:24px;color-scheme:light dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.6 "Microsoft YaHei UI","Noto Sans CJK SC",sans-serif}
header,main{max-width:1280px;margin:auto;padding:var(--space)}header{border-bottom:1px solid var(--line)}
h1{font-size:28px;margin:0 0 8px}h2{font-size:22px;margin:0}h3{font-size:18px;margin:0}p{margin:8px 0;overflow-wrap:anywhere}
a{color:var(--accent);text-underline-offset:4px}a:focus-visible{outline:3px solid var(--accent);outline-offset:3px}
section,article{margin-top:24px}section{border:1px solid var(--line);border-radius:8px;padding:24px;background:var(--surface)}
article{border-top:1px solid var(--line);padding-top:16px}.comparison{display:grid;grid-template-columns:1fr 1fr;gap:24px;margin-top:16px}
figure{margin:0;min-width:0}figcaption{font-weight:600;margin-bottom:8px}figure a{display:block;min-height:44px}img{display:block;width:100%;height:auto;border:1px solid var(--line);border-radius:4px}
.digest{font:12px/1.5 Consolas,monospace;overflow-wrap:anywhere;color:var(--muted)}table{width:100%;border-collapse:collapse;text-align:left}th,td{padding:12px 8px;border-bottom:1px solid var(--line)}td{overflow-wrap:anywhere}th a{display:inline-block;min-height:44px;padding:8px 0}
.note{color:var(--muted)}.skip{display:block;min-height:44px}footer{margin-top:32px;color:var(--muted)}
@media(prefers-color-scheme:dark){:root{--bg:#0d1117;--surface:#161b22;--text:#e6edf3;--muted:#adb8c4;--line:#38434f;--accent:#79b8ff}}
@media(max-width:960px){:root{--space:16px}.comparison{gap:16px}section{padding:16px}}
@media(max-width:600px){.comparison{grid-template-columns:1fr}h1{font-size:24px}th,td{padding:8px 4px;font-size:14px}section{padding:12px}}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
</style></head><body><header><a class="skip" href="#results">跳到结果汇总</a><h1>''' + text(data['name']) + '''</h1>
<p>多路线回归 · ''' + text(label(data['state'])) + '''</p><p class="note">只读证据快照，不具有输入、停止或恢复控制权。动作完成、玩法复核和回收分别记录；历史通过不会沿用到本轮。</p>
''' + ('<p role="alert">停止原因：' + text(data['stop_reason']) + '</p>' if data.get('stop_reason') else '') + '''</header><main id="results"><table><caption>用例结果汇总</caption><thead><tr><th scope="col">用例</th><th scope="col">执行状态</th><th scope="col">本轮结论</th><th scope="col">回收及原件</th></tr></thead><tbody>''' + ''.join(summary) + '''</tbody></table>
''' + ''.join(sections) + '''<footer>图片相同或不同都不直接判定玩法结果。查看完整 JSON 明细请打开同目录 summary.json。</footer></main></body></html>'''
