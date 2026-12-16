#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""game-qa-kit 的 MCP 封装（零依赖，手写 JSON-RPC 2.0 over stdio）。

按激活 profile（环境变量 GAMEQAKIT_PROFILE=<名字或json路径>）暴露引擎无关的
截图/盯屏/存档/输入能力。stdout 只走协议消息，日志走 stderr。

注册到 ~/.pi/agent/mcp.json：
  "gameqakit": {"command": "python", "args": ["<绝对路径>/mcp_server.py"],
                "env": {"GAMEQAKIT_PROFILE": "<profile 名>"}}
"""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

for _s, _kw in ((sys.stdout, {"newline": "\n"}), (sys.stdin, {}), (sys.stderr, {})):
    try:
        _s.reconfigure(encoding="utf-8", **_kw)
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gameqakit import profile as _profile          # noqa: E402
from gameqakit import dedup, watch as _watch, saves as _saves, sessions  # noqa: E402
from gameqakit.platform_support import window_backend as win32, info as platform_info  # noqa: E402
if sys.platform == 'win32':
    from gameqakit import inputs
    from gameqakit.background import Manager as BackgroundManager
    _BACKGROUND = BackgroundManager()

SERVER_NAME = "gameqakit"
SERVER_VERSION = "0.2.1"
PROTOCOL_VERSION = "2024-11-05"

_PROFILE = None
from gameqakit.game_session import Binding, Manager
_BINDING = Binding()
_MANAGER = Manager()
from gameqakit.branch_queue import BatchQueue
_BATCH = BatchQueue()
_ROUTE = None
from gameqakit.suite_run import SuiteRun
_SUITE = SuiteRun()


def P():
    """惰性加载激活 profile，缺失时给清晰报错。"""
    global _PROFILE
    if _BINDING.engaged:
        _BINDING.client_for({})
        return _BINDING.profile
    if _PROFILE is None:
        _PROFILE = _profile.active_profile()
    return _PROFILE


def _obj(props: dict, required=None) -> dict:
    return {"type": "object", "properties": props, "required": required or []}


def _region(v, what="region"):
    if v is None:
        return None
    if not (isinstance(v, (list, tuple)) and len(v) == 4):
        raise ValueError(f"{what} 需为 [x,y,w,h] 四元数组")
    return tuple(int(x) for x in v)


def _ts():
    import datetime as d
    return d.datetime.now().strftime("%Y%m%d_%H%M%S")


# ---------- handlers ----------
def t_profile(_a):
    if _BINDING.engaged:
        return {**_BINDING.status(), 'available': _profile.list_profiles()}
    p = P()
    return {"active": p.name, "proc": p.proc, "exe_path": p.exe_path,
            "target_pid": win32.profile_target(p)["pid"] if platform_info()['features']['window_capture'] else None,
            "data_dir": str(p.data_path),
            "savedata": str(p.savedata_path) if p.savedata_path else None,
            "save_globs": p.save_globs, "regions": p.regions,
            "available": _profile.list_profiles()}


def t_win(_a):
    p = P()
    return win32.window_info(win32.find_profile_window(p))


def t_capture(a):
    p = P()
    hwnd = win32.find_profile_window(p)
    out = Path(a["out"]) if a.get("out") else p.shots_dir / f"shot_{_ts()}.png"
    region = a.get("region")
    if isinstance(region, str):                       # 支持命名区域
        region = p.regions.get(region)
    region = _region(region)
    if region:
        cw, ch = win32.client_size(hwnd)
        region = win32.clamp_region(region, cw, ch)
    w, h = win32.capture(hwnd, out, region=region)
    res = {"ok": True, "hwnd": hwnd, "size": [w, h], "out": str(out),
           "capture_region": list(region) if region else [0, 0, w, h]}
    if a.get("dedupe"):
        res["dedupe"] = dedup.dedupe_frame(out, p.state_dir)
    return res


def t_background_start(a):
    hwnd, pid = a.get('hwnd'), a.get('pid')
    if hwnd is None and pid is None:
        p = _profile.load_profile(a['profile']) if a.get('profile') else P()
        hwnd = win32.find_profile_window(p)
        pid = win32.window_pid(hwnd)
    elif hwnd is None:
        path = win32._pid_path(pid)
        if not path:
            raise ValueError('无法读取指定 PID 的程序路径')
        hwnd = win32.find_window(Path(path).name, exe_path=path, pid=pid)
    elif pid is None:
        pid = win32.window_pid(hwnd)
    return _BACKGROUND.start(hwnd, pid, elevate=a.get('elevate', True))


def t_background_capture(a):
    import uuid
    out = a.get('out') or str(Path('E:/DevData/gameqa/gameqa-background') / ('shot-' + uuid.uuid4().hex + '.png'))
    return _BACKGROUND.capture(Path(out), region=a.get('region'))


def t_background_input(a):
    return _BACKGROUND.input({key: value for key, value in a.items() if key != 'confirm'})


def t_watch_mark(a):
    p = P()
    return _watch.mark(a.get("note", ""), p.proc, p.state_dir, p.watch_dir,
                       title_substr=p.title_substr, exe_path=p.exe_path,
                       target_pid=win32.profile_target(p)["pid"],
                       **({'target_source': win32.find_profile_window(p)} if sys.platform in ('darwin', 'linux') else {}))


def t_watch_report(a):
    p = P()
    return _watch.watch_report(p.state_dir, p.watch_dir, a.get("dir"))


def t_watch_start(a):
    p = P()
    region = a.get("region")
    if isinstance(region, str):
        if region not in p.regions:
            raise ValueError(f"未定义的截图区域：{region}")
        region = p.regions[region]
    return sessions.start_watch(p, interval=a.get("interval", 2.0),
                                threshold=a.get("threshold", 4), region=region,
                                analysis_mode=a.get("analysis_mode", "rules"))


def t_watch_stop(_a):
    return sessions.stop_watch(P())


def t_watch_status(_a):
    return sessions.watch_status(P())


def t_watch_events(a):
    p = P()
    return _watch.watch_events(p.state_dir, p.watch_dir, a.get("dir"),
                               limit=a.get("limit", 20), offset=a.get("offset", 0))


def t_click(a):
    p = P()
    cap = _region(a.get("capture_region"), "capture_region")
    return inputs.click(int(a["cx"]), int(a["cy"]), p.proc,
                        hold_ms=int(a.get("hold_ms", 90)),
                        verify_region=_region(a.get("verify_region"), "verify_region"),
                        origin=(cap[0], cap[1]) if cap else None,
                        guard_ms=int(a.get("guard_ms", 1200)), force=bool(a.get("force", False)),
                        hwnd=win32.find_profile_window(p))


def t_key(a):
    p = P()
    vk = a["vk"]
    vk = int(vk, 0) if isinstance(vk, str) else int(vk)
    return inputs.press_key(vk, p.proc,
                            verify_region=_region(a.get("verify_region"), "verify_region"),
                            guard_ms=int(a.get("guard_ms", 1200)), force=bool(a.get("force", False)),
                            hwnd=win32.find_profile_window(p))


def _savedata(p):
    if not p.savedata_path:
        raise ValueError(f"profile {p.name} 未配置 savedata_dir，无法操作存档")
    return p.savedata_path


def t_save(a):
    p = P()
    dest = _saves.snapshot_save(a["name"], _savedata(p), p.save_globs, p.saves_dir,
                                note=a.get("note", ""))
    return {"ok": True, "snapshot": str(dest)}


def t_load(a):
    p = P()
    if _saves.is_game_running(p.proc):
        raise RuntimeError('检测到同名游戏进程仍在运行，拒绝恢复存档；请先在游戏内保存并停止目标')
    src = _saves.restore_save(a["name"], _savedata(p), p.save_globs, p.saves_dir)
    return {"ok": True, "restored_from": str(src), "into": str(_savedata(p)), "game_running": False}


def t_list_saves(_a):
    return {"saves": _saves.list_saves(P().saves_dir)}


def t_kill_game(_a):
    p = P()
    if not p.exe_path:
        raise ValueError('结束进程需要精确程序路径，请先重新选择目标')
    return _saves.kill_game(p.proc, pid=win32.window_pid(win32.find_profile_window(p)),
                            exe_path=p.exe_path)


def t_processes(_a):
    return {"processes": win32.list_process_targets()}


def t_engine_inspect(a):
    from gameqakit.engines import inspect_game
    path = a.get("path") or P().exe_path
    if not path:
        raise ValueError("请指定游戏目录或先选择精确程序路径")
    return inspect_game(path)


def t_game_inspect(a):
    from gameqakit.admission import inspect, make_plan
    options = {'artifacts': a.get('artifacts')}
    if a.get('checkpoint') is not None:
        options['checkpoint'] = a['checkpoint']
    result = inspect(a['path'], **options)
    if a.get('destination') and result['launch_readiness'] == 'ready':
        result['plan'] = make_plan(a['path'], a['destination'], **options)
    return result


def t_batch_inspect(a):
    from gameqakit.branch_queue import make_plan
    return make_plan(a['branches'], max_active=a['max_active'], report_directory=a['report_directory'])


def t_batch_status(a):
    from gameqakit.branch_queue import read_report
    directory = a.get('directory')
    if directory and (_BATCH.plan is None or Path(directory).resolve() != Path(_BATCH.plan['report_directory']).resolve()):
        return read_report(directory)
    return _BATCH.status()


def t_batch_finish(a):
    return _BATCH.finish(a['branch_id'], outcome=a['outcome'], evidence=a.get('evidence', []), note=a.get('note', ''))


def t_game_prepare(a):
    return _MANAGER.prepare(a['plan'], request_id=a['request_id'], confirm=a.get('confirm'))


def t_game_start(a):
    return _MANAGER.start(a['directory'], request_id=a['request_id'],
                          fingerprint=a['fingerprint'], confirm=a.get('confirm'))


def t_game_stop(a):
    return _MANAGER.stop(a['directory'], request_id=a['request_id'])


def t_game_bind(a):
    if not a.get('confirm'):
        raise ValueError('绑定需要 confirm=true')
    if not _BINDING.engaged and _PROFILE is not None and sessions.watch_status(_PROFILE)['running']:
        raise RuntimeError('请先停止当前人工盯屏，再绑定后台会话')
    return _BINDING.bind(a['directory'], a['session_id'])


def t_game_unbind(_a):
    return _BINDING.unbind()


def t_game_status(a):
    if a.get('directory'):
        return {**_MANAGER.status(a['directory']), 'binding': _BINDING.status()}
    return _BINDING.status()


def _bridge(a):
    if _BINDING.engaged:
        return _BINDING.client_for(a)
    from gameqakit.control import BridgeClient
    p = P()
    return BridgeClient(a.get("directory") or p.state_dir / "control",
                        pid=p.target_pid, exe_path=p.exe_path)


def t_control_status(a):
    return _bridge(a).status()


def t_control_action(a):
    _require_recorded_step()
    options = {key: a[key] for key in ("frames", "duration_ms", "direction", "button", "x", "y", "loading_mode", "text") if key in a}
    if _BINDING.engaged:
        return _BINDING.execute('action', a, action=a['action'], command_id=a.get('command_id'),
                                timeout=a.get('timeout', 5), **options)
    return _bridge(a).action(a["action"], command_id=a.get("command_id"), timeout=a.get("timeout", 5), **options)


def t_control_result(a):
    options = {'loading_review': a['loading_review']} if 'loading_review' in a else {}
    if options and _BINDING.engaged:
        return _BINDING.execute('result', a, command_id=a['command_id'], **options)
    return _bridge(a).result(a['command_id'], **options)


def t_control_pause(a):
    return _bridge(a).pause()


def t_control_resume(a):
    _require_recorded_step()
    if _BINDING.engaged:
        return _BINDING.execute('resume', a, command_id=a.get('command_id'), timeout=a.get('timeout', 5))
    return _bridge(a).resume(command_id=a.get("command_id"), timeout=a.get("timeout", 5))


def _require_recorded_step():
    if _ROUTE is not None and _ROUTE.data['state'] != 'finished':
        raise RuntimeError('当前路线正在记录或已阻断；请使用 route_step，不能发送未记录的动作')


def t_route_begin(a):
    global _ROUTE
    if _ROUTE is not None and _ROUTE.data['state'] != 'finished':
        if _ROUTE.data['goal'] == a['goal']:
            return _ROUTE.status()
        raise RuntimeError('请先结束当前路线记录，再开始其他目标')
    from gameqakit.route_report import RouteRun
    _ROUTE = RouteRun(_BINDING, a['goal'])
    return _ROUTE.status()


def _route():
    if _ROUTE is None:
        raise RuntimeError('请先绑定测试实例并调用 route_begin 开始路线记录')
    return _ROUTE


def t_route_status(_a):
    return _ROUTE.status() if _ROUTE is not None else {'state': 'idle'}


def t_route_step(a):
    options = {key: a[key] for key in ('frames', 'duration_ms', 'direction', 'button', 'x', 'y', 'loading_mode', 'text') if key in a}
    route = _route()
    row = route.step(a['step_id'], a['label'], a['action'], timeout=a.get('timeout', 5), **options)
    if row.get('image'):
        row['screenshot'] = str(route.directory / row['image'])
    return row


def t_route_finish(a):
    route = _route()
    try:
        cleanup = _MANAGER.status(route.root)
    except (OSError, ValueError, RuntimeError) as exc:
        cleanup = {'state': 'unverified', 'cleanup_verified': False, 'error': str(exc)}
    return route.finish(a.get('outcome', 'unverified'), a.get('note', ''), cleanup=cleanup)


def t_suite_case_save(a):
    from gameqakit.route_suite import save_case
    return save_case(a['report'], a['directory'], name=a['name'], start=a['start'], engine=a['engine'])


def t_suite_save(a):
    from gameqakit.route_suite import save_suite
    return save_suite(a['cases'], a['directory'], name=a['name'])


def t_suite_inspect(a):
    from gameqakit.suite_run import make_plan
    return make_plan(a['suite'], source=a['source'], artifacts=a['artifacts'], directory=a['directory'],
                     checkpoint=a.get('checkpoint'), baseline=a.get('baseline'))


def t_suite_start(a):
    global _SUITE
    if _SUITE.data is not None and a['plan'] != _SUITE.plan and _SUITE.status().get('settled'):
        _SUITE.close()
        _SUITE = SuiteRun()
    return _SUITE.start(a['plan'], confirm=a.get('confirm'))


def t_suite_status(a):
    if a.get('directory'):
        from gameqakit.suite_run import read_report
        return read_report(a['directory'])
    return _SUITE.status()


def t_suite_images(data):
    import base64
    from gameqakit.route_suite import verified_image
    pending = data.get('pending_review')
    content = []
    if pending and data.get('live'):
        for key in ('current', 'reference'):
            ref = pending[key]
            shot = verified_image(Path(data['report_directory']), {k: ref[k] for k in ('image', 'sha256')})
            if shot.stat().st_size <= 1024 * 1024:
                content.append(dict(type='image', mimeType='image/png', data=base64.b64encode(shot.read_bytes()).decode('ascii')))
            else:
                data.setdefault('image_omitted', []).append(key + ' 超过内联上限，请按本轮路径读取并核对摘要')
    return content


PROFILE_NOTE = "按激活 profile 操作（GAMEQAKIT_PROFILE）。"
CONFIRM = {"confirm": {"type": "boolean", "description": "危险操作必须显式传 true 才执行"}}
DANGEROUS_TOOLS = {"click", "key", "load", "kill_game", "control_action", "control_resume",
                   'batch_start', 'batch_finish', 'route_begin', 'route_step', 'route_finish',
                   'game_prepare', 'game_start', 'game_stop', 'background_start', 'background_input',
                   'suite_case_save', 'suite_save', 'suite_start', 'suite_advance', 'suite_review'}
BRIDGE_FIELDS = {"directory": {"type": "string", "description": "插件会话目录；默认 profile 的 state/control，不是游戏目录"}}
COMMAND_FIELDS = {**BRIDGE_FIELDS, "command_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
                  "timeout": {"type": "number", "minimum": 0.05, "maximum": 15},
                  "include_image": {"type": "boolean", "description": "回传已校验的操作后 PNG；过大时仅返回归档路径"}}

TOOLS = {
    'batch_inspect': ('只读检查各分支并生成含检查点、独立目的地、并发上限及报告目录的批次摘要。'
                      '不启动游戏、不发送动作；所有输出目录必须全新且互不重叠。',
                      _obj({'branches': {'type': 'array', 'minItems': 1, 'items': _obj({
                                'id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{1,64}$'},
                                'path': {'type': 'string'}, 'destination': {'type': 'string'},
                                'artifacts': {'type': 'string'}, 'checkpoint': {'type': 'string'}},
                                ['id', 'path', 'destination', 'artifacts'])},
                            'max_active': {'type': 'integer', 'minimum': 1},
                            'report_directory': {'type': 'string'}},
                           ['branches', 'max_active', 'report_directory']), t_batch_inspect),
    'batch_start': ('确认摘要后按并发上限排队启动；每支由独立 MCP 创建者持有。'
                    '须保持本 MCP 存活并轮询 batch_status 推进；就绪不代表测试通过。',
                    _obj({**CONFIRM, 'plan': {'type': 'object'}}, ['plan', 'confirm']),
                    lambda a: _BATCH.start(a['plan'], confirm=a.get('confirm'))),
    'batch_status': ('轮询本 MCP 批次，推进准备、启动和回收确认后排下一支；不发游戏动作。'
                     'directory 指向其他批次时只读磁盘汇总，不恢复创建者或停止权。',
                     _obj({'directory': {'type': 'string'}}), t_batch_status),
    'batch_finish': ('记录指定分支的测试者结论、证据文件及 SHA256，然后请求停止。'
                     '通过须带证据，且回收确认后才计通过；既有结论不能覆盖。',
                     _obj({**CONFIRM, 'branch_id': {'type': 'string'},
                           'outcome': {'type': 'string', 'enum': ['passed', 'failed', 'unverified']},
                           'evidence': {'type': 'array', 'items': {'type': 'string'}},
                           'note': {'type': 'string'}}, ['branch_id', 'outcome', 'confirm']), t_batch_finish),
    'batch_cancel': ('取消本 MCP 的排队，停止自有活动分支；继续轮询确认回收。'
                     '不操作其他批次，不将未知或回收失败计作通过。', _obj({}), lambda a: _BATCH.cancel()),
    'background_start': ('启动仅绑定一个 HWND/PID 的后台窗口代理；默认会请求一次 UAC，须本人同意，不绕过。'
                         '不置前台、不移动系统鼠标、不注入；拒绝隐藏目标，不自动显示或改绑。HWND/PID 或 profile 均可，未配置 profile 时请显式指定目标。需 confirm=true。',
                         _obj({**CONFIRM, 'hwnd': {'type': 'integer', 'minimum': 1},
                               'pid': {'type': 'integer', 'minimum': 1}, 'profile': {'type': 'string'},
                               'elevate': {'type': 'boolean', 'default': True}}), t_background_start),
    'background_status': ('查询当前后台代理、绑定身份和就绪状态；不发送游戏输入。',
                          _obj({}), lambda a: _BACKGROUND.status()),
    'background_capture': ('通过已绑定代理后台截取未隐藏、未最小化窗口的客户区；普通遮挡无需移开。PrintWindow 不支持时明确失败，无前台回退。'
                           '返回 PNG 路径、尺寸及摘要；out 须为尚不存在的绝对 PNG 路径。',
                           _obj({'out': {'type': 'string'}, 'region': {'type': 'array', 'items': {'type': 'integer'},
                                 'minItems': 4, 'maxItems': 4, 'description': '仅回传 [x,y,width,height] 裁切区域，不落盘全窗'}}), t_background_capture),
    'background_input': ('向固定 HWND PostMessage 消息，不动系统键鼠、不置前台；拒绝向隐藏目标发送新动作，不自动改投子窗口。'
                         '支持鼠标、具名导航键及 BMP 中文/ASCII 文本；拒绝非 BMP 字符，不支持修饰组合键、IME 或自动焦点设置。'
                         'verify_region 只比较指定裁切区域前后画面，changed 也不是应用响应确认。动作间至少 600ms。'
                         'command_id 用于去重，超时只用同编号查原结果，不盲目重发。需 confirm=true。',
                         _obj({**CONFIRM, 'kind': {'type': 'string', 'enum': ['click', 'drag', 'wheel', 'key', 'text']},
                               'key': {'type': 'string', 'enum': ['backspace', 'tab', 'enter', 'escape', 'left', 'right',
                                                                                'up', 'down', 'home', 'end', 'delete']},
                               'text': {'type': 'string', 'minLength': 1, 'maxLength': 128,
                                        'description': '仅 BMP 可打印字符，不含换行、控制字符或 emoji 等非 BMP 字符；不自动发送或按回车'},
                               'verify_region': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 4, 'maxItems': 4},
                               'cx': {'type': 'integer'}, 'cy': {'type': 'integer'},
                               'end_cx': {'type': 'integer'}, 'end_cy': {'type': 'integer'},
                               'steps': {'type': 'integer', 'minimum': 2, 'maximum': 12},
                               'hold_ms': {'type': 'integer', 'minimum': 600, 'maximum': 10000, 'default': 600},
                               'interval_ms': {'type': 'integer', 'minimum': 600, 'maximum': 1000, 'default': 600},
                               'delta': {'type': 'integer', 'minimum': -1200, 'maximum': 1200},
                               'command_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{1,64}$'}},
                              ['kind', 'command_id']), t_background_input),
    'background_stop': ('停止本 MCP 的后台代理并尝试向绑定窗口松开；不结束游戏。MCP 退出或目标退出也会回收代理。',
                        _obj({}), lambda a: _BACKGROUND.stop()),
    'game_inspect': ('只读检查指定游戏的后台接入条件和阻碍，不启动或输入；提供 destination 时附操作摘要供审阅。',
                     _obj({'path': {'type': 'string'}, 'artifacts': {'type': 'string'},
                           'destination': {'type': 'string'}, 'checkpoint': {'type': 'string'}}, ['path']), t_game_inspect),
    'game_prepare': ('确认操作摘要后异步准备全新受管副本。同一 request_id 查询原结果，不重新执行。',
                     _obj({**CONFIRM, 'plan': {'type': 'object'}, 'request_id': {'type': 'string'}},
                          ['plan', 'request_id', 'confirm']), t_game_prepare),
    'game_start': ('启动本 MCP 创建的已准备副本，初始暂停，不自动绑定或发菜单动作；创建者须保持运行。',
                   _obj({**CONFIRM, 'directory': {'type': 'string'}, 'request_id': {'type': 'string'},
                         'fingerprint': {'type': 'string'}},
                        ['directory', 'request_id', 'fingerprint', 'confirm']), t_game_start),
    'game_stop': ('只结束本 MCP 创建的会话；异步请求松键、回收自有树及核对原数据，未知进度保留。',
                  _obj({**CONFIRM, 'directory': {'type': 'string'}, 'request_id': {'type': 'string'}},
                       ['directory', 'request_id', 'confirm']), t_game_stop),
    'game_bind': ('显式绑定已有桥的当前会话；不自动恢复，不获取进程停止权。',
                  _obj({**CONFIRM, 'directory': {'type': 'string'}, 'session_id': {'type': 'string'}},
                       ['directory', 'session_id', 'confirm']), t_game_bind),
    'game_unbind': ('请求暂停并确认松键后解绑；解绑后无活动目标，不回退历史 profile。', _obj({}), t_game_unbind),
    'game_status': ('查询受管会话或本 MCP 显式绑定状态；不采用落盘 PID 获取停止权。',
                    _obj({'directory': {'type': 'string'}}), t_game_status),
    "profile": ("显示当前激活 profile、程序路径、会话目标 PID 与可用 profile 列表。", _obj({}), t_profile),
    "processes": ("只读列出有可见窗口的程序名、PID、窗口标题、程序路径和尺寸，供选择游戏目标；不截图、不控制。", _obj({}), t_processes),
    "engine_inspect": ("只读按目录证据识别引擎；识别不代表已支持控制，不修改游戏。", _obj({"path": {"type": "string"}}), t_engine_inspect),
    "control_status": ("查询插件身份、实际能力与暂停语义；v1 返回游戏帧，v2 返回观察序号与毫秒时间依据。不发送输入，无插件不降级。", _obj(BRIDGE_FIELDS), t_control_status),
    "control_action": ("统一后台动作，按插件能力执行并返回消费状态、执行依据与新截图；不使用系统键鼠。"
                       "需 confirm=true。超时先查 command_id，禁止换编号盲目重发。v1 用 frames；v2 必须显式传 duration_ms，二者互斥且不换算。press 是有界按键。",
                       _obj({**CONFIRM, **COMMAND_FIELDS, "action": {"type": "string", "enum": ["move", "confirm", "cancel", "wait", "press", "release", "click", "submit"]},
                             "frames": {"type": "integer", "minimum": 1, "maximum": 120},
                             "duration_ms": {"type": "integer", "minimum": 1, "maximum": 1000,
                                             "description": "仅时间后端；与 frames 互斥，以 control_status 的能力上限为准"},
                             "loading_mode": {"type": "string", "enum": ["bakin_title_new_game_v1"],
                                              "description": "仅登记的 Bakin 标题新游戏确认；暂停无持键后异步观察，需审核地图新图并显式恢复"},
                             "text": {"type": "string", "minLength": 1, "maxLength": 128,
                                      "description": "仅 Emuera submit；非空单行，最多 128 个 UTF-16 单元；不得输入敏感内容"},
                             "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                             "button": {"type": "string"}, "x": {"type": "integer"}, "y": {"type": "integer"}}, ["action"]), t_control_action),
    "control_result": ("按命令编号查询回执，不重发动作；historical=true 的旧会话证据不能指导当前操作。",
                       _obj({**BRIDGE_FIELDS, "command_id": {"type": "string"}, "include_image": {"type": "boolean"},
                             "loading_review": _obj({"accepted": {"type": "boolean"}, "loading_pause_id": {"type": "string"},
                                                     "observation_seq": {"type": "integer", "minimum": 0},
                                                     "screenshot_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
                                                    ["accepted", "loading_pause_id", "observation_seq", "screenshot_sha256"])},
                            ["command_id"]), t_control_result),
    "control_pause": ("优先请求取消 AI 动作并松键，不等待普通动作锁；status 确认 paused 且 held 为空才算输入暂停。pause_scope=input 时游戏继续运行；同进程手玩接管仍不可用。", _obj(BRIDGE_FIELDS), t_control_pause),
    "control_resume": ("明确恢复已确认的插件控制；不会恢复暂停前的旧队列。需 confirm=true。", _obj({**CONFIRM, **COMMAND_FIELDS}), t_control_resume),
    "win": ("游戏窗口信息（hwnd/客户区/是否被遮挡）。" + PROFILE_NOTE, _obj({}), t_win),
    "capture": ("后台截图（不抢前台）。region 传 [x,y,w,h] 或 profile 里的命名区域字符串；dedupe=true 提示是否与上帧重复。",
                _obj({"out": {"type": "string"}, "region": {"type": ["array", "string"]},
                      "dedupe": {"type": "boolean"}}), t_capture),
    "mark": ("盯屏时随手标记当前画面（截图+备注到本次会话），复核优先看。", _obj({"note": {"type": "string"}}), t_watch_mark),
    "watch_report": ("汇总人工标记、自动疑点及完整留图时间线到复核日志.txt；疑点不是已确认缺陷。", _obj({"dir": {"type": "string"}}), t_watch_report),
    "watch_start": ("启动独立后台盯屏，与 GUI 共用会话；重复启动返回现有会话。不发送输入、不抢前台。"
                    "analysis_mode=rules 只筛选窗口标题；ocr 需要可选本地 OCR，缺失时明确降级；off 只留图。",
                    _obj({"interval": {"type": "number", "exclusiveMinimum": 0},
                          "threshold": {"type": "integer", "minimum": 0, "maximum": 64},
                          "region": {"type": ["array", "string"], "items": {"type": "integer"}},
                          "analysis_mode": {"type": "string", "enum": ["off", "rules", "ocr"]}}), t_watch_start),
    "watch_stop": ("请求停止当前 profile 的盯屏，不阻塞等待。watch_status 显示 running=false 才算停止，已有证据保留。", _obj({}), t_watch_stop),
    "watch_status": ("查询共享盯屏状态、采集/留图/分析/疑点/分析丢帧/积压/错误及 OCR 降级；不截图。", _obj({}), t_watch_status),
    "watch_events": ("分页读取自动疑点证据（含原图路径、文字和分类依据）。均待复核，无疑点不代表无缺陷。",
                     _obj({"dir": {"type": "string"},
                           "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                           "offset": {"type": "integer", "minimum": 0}}), t_watch_events),
    "click": ("点击客户区坐标(cx,cy)。已在前台走快路，否则置顶+轮询；返回 foreground_confirmed（=是否真点到）。"
              "默认带抢鼠标护栏（用户在操作则跳过，force=true 强制）；capture_region=[x,y,w,h] 支持裁剪图相对坐标。需 confirm=true。",
              _obj({**CONFIRM, "cx": {"type": "integer"}, "cy": {"type": "integer"},
                    "hold_ms": {"type": "integer"}, "capture_region": {"type": "array"},
                    "guard_ms": {"type": "integer"}, "force": {"type": "boolean"},
                    "verify_region": {"type": "array"}}, ["cx", "cy"]), t_click),
    "key": ("发一个虚拟键码（13=Enter,27=Esc,32=Space）。同 click 的护栏/快路/确认语义。需 confirm=true。",
            _obj({**CONFIRM, "vk": {"type": ["integer", "string"]}, "guard_ms": {"type": "integer"},
                  "force": {"type": "boolean"}, "verify_region": {"type": "array"}}, ["vk"]), t_key),
    "save": ("快照当前存档到 QA 数据目录（含 SHA256）。先游戏内存盘再快照。", _obj({"name": {"type": "string"},
             "note": {"type": "string"}}, ["name"]), t_save),
    "load": ("从快照恢复存档（校 SHA-256，恢复前自动备份）。⚠ 游戏在跑时恢复不生效(返回带warning)。需 confirm=true。",
             _obj({**CONFIRM, "name": {"type": "string"}}, ["name"]), t_load),
    "list_saves": ("列出所有存档快照。", _obj({}), t_list_saves),
    "kill_game": ("可靠终止游戏进程（改档前必先游戏内存盘）。需 confirm=true。", _obj({**CONFIRM}), t_kill_game),
}


TOOLS.update({
    'route_begin': ('开始一次具名后台路线记录，需要已显式绑定且持有控制权；不自动在游戏中读档。'
                    '记录保存在测试副本内，普通控制动作改用 route_step。需 confirm=true。',
                    _obj({**CONFIRM, 'goal': {'type': 'string', 'minLength': 1, 'maxLength': 500}}, ['goal']), t_route_begin),
    'route_step': ('执行一个具名步骤：恢复、单个现有桥动作、留图、确认暂停松键。'
                   '同一 step_id 重复调用只返回原结果；失败或未知结果阻断后续步骤，不重发。'
                   '默认回传截图；每步看图再决定后续动作。需 confirm=true。',
                   _obj({**{key: value for key, value in TOOLS['control_action'][1]['properties'].items()
                             if key not in ('directory', 'command_id')},
                         'step_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{1,64}$'},
                         'label': {'type': 'string', 'minLength': 1, 'maxLength': 200}},
                        ['step_id', 'label', 'action']), t_route_step),
    'route_status': ('查询本轮步骤、停止原因与可读结果页，不发送输入。', _obj({}), t_route_status),
    'route_finish': ('结束记录并写 AI 复核结论，动作成功不等于目标达成；passed/failed 必须有复核说明。'
                     '不会结束游戏：先由创建者 game_stop 并 game_status 确认回收，再调用本工具。需 confirm=true。',
                     _obj({**CONFIRM, 'outcome': {'type': 'string', 'enum': ['passed', 'failed', 'unverified']},
                           'note': {'type': 'string', 'maxLength': 4000}}), t_route_finish),
})
TOOLS.update({
    'suite_case_save': ('把已复核通过的路线保存为可复用用例，复制已校验的步骤图片；不继承历史通过或进程权限，不覆盖旧目录。',
                        _obj({**CONFIRM, **{k: {'type': 'string'} for k in ('report', 'directory', 'name', 'start', 'engine')}},
                             ['report', 'directory', 'name', 'start', 'engine', 'confirm']), t_suite_case_save),
    'suite_save': ('把多个用例按顺序组成可携带套件，不启动游戏，不覆盖旧目录。',
                   _obj({**CONFIRM, 'cases': {'type': 'array', 'minItems': 1, 'maxItems': 100, 'items': {'type': 'string'}},
                         'directory': {'type': 'string'}, 'name': {'type': 'string'}},
                        ['cases', 'directory', 'name', 'confirm']), t_suite_save),
    'suite_inspect': ('只读检查整套范围、游戏原件、组件、检查点和可选历史批次，生成摘要；不启动游戏。',
                      _obj({k: {'type': 'string'} for k in ('suite', 'source', 'artifacts', 'directory', 'checkpoint', 'baseline')},
                           ['suite', 'source', 'artifacts', 'directory']), t_suite_inspect),
    'suite_start': ('确认摘要后创建本轮报告，随后 suite_advance 串行准备独立副本。每步都需本轮审图，不是自动通关。',
                    _obj({**CONFIRM, 'plan': {'type': 'object'}}, ['plan', 'confirm']), t_suite_start),
    'suite_advance': ('推进一次或轮询回收；同 request_id 不重复输入。返回新图和历史对照后必须先 suite_review。未知动作绝不盲重试。',
                      _obj({**CONFIRM, 'request_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{1,64}$'}},
                           ['request_id', 'confirm']), lambda a: _SUITE.advance(request_id=a['request_id'])),
    'suite_status': ('查询本创建者进度；传 directory 只读历史结果，不获取停止权、不恢复执行。',
                     _obj({'directory': {'type': 'string'}}), t_suite_status),
    'suite_review': ('查看本关卡的新图并对照检查目标后记录本轮结论；必须匹配 token 和新图摘要，不能沿用历史通过。',
                     _obj({**CONFIRM, 'token': {'type': 'string'}, 'outcome': {'type': 'string', 'enum': ['passed', 'failed', 'unverified']},
                           'note': {'type': 'string', 'minLength': 1, 'maxLength': 4000}, 'screenshot_sha256': {'type': 'string'}},
                          ['token', 'outcome', 'note', 'screenshot_sha256', 'confirm']),
                     lambda a: _SUITE.review(a['token'], outcome=a['outcome'], note=a['note'], screenshot_sha256=a['screenshot_sha256'])),
    'suite_cancel': ('取消本创建者的后续步骤并请求回收；继续 suite_advance 直到回收已确认。报告不授予停止其他进程的权限。',
                     _obj({}), lambda _a: _SUITE.cancel()),
})
TOOLS['platform_info'] = ('查询当前平台、架构及本版本可用功能。', _obj({}), lambda _a: platform_info())
def _available_tools():
    if sys.platform == 'win32':
        return TOOLS
    common = {'platform_info', 'profile', 'save', 'list_saves', 'watch_report',
              'watch_status', 'watch_events', 'engine_inspect', 'batch_inspect', 'batch_status',
              'suite_case_save', 'suite_save', 'suite_inspect', 'suite_status'}
    features = platform_info()['features']
    if features['window_capture']:
        common |= {'win', 'capture', 'mark', 'watch_start', 'watch_stop', 'processes'}
    if features['godot_managed']:
        common |= {'game_inspect', 'game_prepare', 'game_start', 'game_stop', 'game_bind',
                   'batch_start', 'batch_finish', 'batch_cancel',
                   'game_unbind', 'game_status', 'control_status', 'control_action',
                   'control_result', 'control_pause', 'control_resume',
                   'route_begin', 'route_step', 'route_status', 'route_finish',
                   'suite_start', 'suite_advance', 'suite_review', 'suite_cancel'}
    return {name: tool for name, tool in TOOLS.items() if name in common}


def _tool_list():
    return [{"name": n, "description": d, "inputSchema": s} for n, (d, s, _) in _available_tools().items()]


def handle(method, params):
    if method == "initialize":
        return {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": _tool_list()}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name not in _available_tools():
            raise ValueError(f"未知工具: {name}")
        if _BINDING.engaged and name in {'click', 'key', 'load', 'kill_game', 'save', 'list_saves',
                                        'capture', 'win', 'mark', 'watch_start', 'watch_stop',
                                        'watch_status', 'watch_report', 'watch_events'}:
            raise RuntimeError('当前为后台绑定或无活动目标；请使用 control_*，结束游戏须由创建者执行 game_stop')
        if name in DANGEROUS_TOOLS and args.get("confirm") is not True:
            raise ValueError(f"危险操作 {name} 需显式确认：请加 confirm=true（会改存档或向游戏发送输入）。")
        result = TOOLS[name][2](args)
        content = t_suite_images(result) if name in {'suite_advance', 'suite_status'} and not args.get('directory') else []
        if (name in {"control_action", "control_resume", "control_result", "route_step"}
                and args.get("include_image", name == 'route_step') is True
                and (result.get("status") == "done" or result.get("in_progress") is True
                     or (name == 'route_step' and result.get('state') == 'done'))
                and result.get("screenshot")):
            import base64
            shot = Path(result["screenshot"])
            if shot.stat().st_size <= 1024 * 1024:
                content.append({"type": "image", "mimeType": "image/png",
                                "data": base64.b64encode(shot.read_bytes()).decode("ascii")})
            else:
                result["image_omitted"] = "截图超过内联上限，请按 screenshot 路径读取归档图"
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}, *content]}
    raise ValueError(f"未支持的方法: {method}")


def _serve():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if not isinstance(msg, dict):
            continue
        mid = msg.get("id")
        if mid is None:
            continue
        try:
            resp = {"jsonrpc": "2.0", "id": mid, "result": handle(msg.get("method", ""), msg.get("params") or {})}
        except Exception as e:
            print(traceback.format_exc(), file=sys.stderr, flush=True)
            resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": str(e)}}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def main():
    try:
        _serve()
    finally:
        try:
            try:
                _SUITE.close()
            finally:
                _BATCH.close()
        finally:
            try:
                _MANAGER.close()
            finally:
                try:
                    if _ROUTE is not None and _ROUTE.data['state'] != 'finished':
                        t_route_finish({'outcome': 'unverified', 'note': 'MCP 连接结束，路线未完成复核。'})
                finally:
                    try:
                        _BINDING.close()
                    finally:
                        if sys.platform == 'win32':
                            _BACKGROUND.close()


if __name__ == "__main__":
    main()
