#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""game-qa-kit 命令行入口：盯屏工作流（人手玩时跑）。

用法（激活 profile 用 --profile 或环境变量 GAMEQAKIT_PROFILE）：
  python -m gameqakit.cli watch --profile example        # 开始盯屏（Ctrl+C 停）
  python -m gameqakit.cli mark  --profile example -m "这里疑似日文"
  python -m gameqakit.cli report --profile example       # 汇总复核日志
  python -m gameqakit.cli capture --profile example -o shot.png [-r x,y,w,h]
  python -m gameqakit.cli profiles                    # 列出可用 profile
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import profile as _profile
from .platform_support import window_backend as win32, require_windows
from . import watch as _watch


def _resolve(args) -> _profile.GameProfile:
    if getattr(args, "profile", None):
        os.environ["GAMEQAKIT_PROFILE"] = args.profile
    return _profile.active_profile()


def _parse_region(s):
    if not s:
        return None
    return [int(x) for x in s.split(",")]


def _game(args):
    from . import admission
    from .game_session import Manager
    import time
    import uuid

    def output(value):
        print(json.dumps(value, ensure_ascii=False), flush=True)

    options = {'artifacts': getattr(args, 'artifacts', None)}
    if getattr(args, 'checkpoint', None) is not None:
        options['checkpoint'] = args.checkpoint
    if args.operation == 'inspect':
        result = (admission.make_plan(args.path, args.destination, **options)
                  if args.destination else admission.inspect(args.path, **options))
        output(result)
        return 0
    if args.operation == 'status':
        output(Manager().status(args.path))
        return 0
    require_windows('受管游戏启动')
    plan = admission.make_plan(args.path, args.destination, **options)
    if plan['fingerprint'] != args.fingerprint:
        raise ValueError('摘要已变化，请重新运行 game inspect 并确认')
    manager = Manager()
    request = uuid.uuid4().hex
    started, previous = False, None
    try:
        output(manager.prepare(plan, request_id=request + '-prepare', confirm=True))
        while True:
            state = manager.status(args.destination)
            if state['state'] != previous:
                output(state)
                previous = state['state']
            if state['state'] == 'prepared' and not started:
                output(manager.start(args.destination, request_id=request + '-start',
                                     fingerprint=plan['fingerprint'], confirm=True))
                started = True
            if state['state'] in ('failed', 'cleanup_failed', 'interrupted_unverified'):
                return 1
            if state['state'] in ('stopped', 'cancelled'):
                return 0
            time.sleep(.2)
    except KeyboardInterrupt:
        return 0
    finally:
        manager.close()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="gameqakit", description="跨游戏 QA 盯屏/证据工具")
    ap.add_argument("--profile", "-p", help="profile 名字或 json 路径（或设 GAMEQAKIT_PROFILE）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    pw = sub.add_parser("watch", help="自动盯屏：边玩边留证，只在画面变化时截图")
    pw.add_argument("--interval", "-n", type=float, default=2.0)
    pw.add_argument("--threshold", "-d", type=int, default=4)
    pw.add_argument("--region", "-r", help="只盯矩形 x,y,w,h")
    pw.add_argument("--downscale", type=int, default=1)
    pw.add_argument("--analysis", choices=("off", "rules", "ocr"), default="rules",
                    help="off 仅留图；rules 窗口标题筛选；ocr 加本地 OCR（可选依赖）")
    pw.add_argument("--out", "-o", help="输出目录；缺省自动建 watch/<时间戳>")

    pm = sub.add_parser("mark", help="标记当前画面（截图+备注到本次盯屏会话）")
    pm.add_argument("--note", "-m", default="")

    sub.add_parser("report", help="把盯屏会话汇总为 复核日志.txt")

    pc = sub.add_parser("capture", help="截一张图")
    pc.add_argument("--out", "-o", required=True)
    pc.add_argument("--region", "-r", help="裁剪 x,y,w,h")

    sub.add_parser("profiles", help="列出可用 profile")

    pg = sub.add_parser('game', help='后台接入：检查、查询或保持创建者生命周期启动')
    operations = pg.add_subparsers(dest='operation', required=True)
    inspect = operations.add_parser('inspect', help='只读检查；带副本目录时生成待确认操作摘要')
    inspect.add_argument('path')
    inspect.add_argument('--artifacts', help='已有原生宿主和控制桥目录')
    inspect.add_argument('--destination', help='本次全新会话目录')
    inspect.add_argument('--checkpoint', help='已登记 VX Ace/MV/MZ 专用 1～7 号测试档目录；MV/MZ 还需对应 global 索引')
    status = operations.add_parser('status', help='只读查询，不能恢复停止权')
    status.add_argument('path', help='会话目录')
    start = operations.add_parser('start', help='准备并启动；保持运行，Ctrl+C 结束自有会话')
    start.add_argument('path')
    start.add_argument('--destination', required=True)
    start.add_argument('--artifacts', required=True)
    start.add_argument('--checkpoint', help='与检查摘要一致的专用 VX Ace/MV/MZ 测试检查点目录')
    start.add_argument('--fingerprint', required=True, help='此前 game inspect 返回的摘要指纹')
    start.add_argument('--confirm', required=True, action='store_true', help='确认此前检查的操作摘要')

    pb = sub.add_parser('batch', help='分支批次的只读结果汇总')
    batch_operations = pb.add_subparsers(dest='operation', required=True)
    batch_report = batch_operations.add_parser('report', help='读取批次汇总，不恢复创建者或控制权')
    batch_report.add_argument('path', help='批次报告目录')

    args = ap.parse_args(argv)

    if args.cmd == 'batch':
        from .branch_queue import read_report
        print(json.dumps(read_report(args.path), ensure_ascii=False))
        return 0

    if args.cmd == 'game':
        return _game(args)

    if args.cmd == "profiles":
        print(json.dumps(_profile.list_profiles(), ensure_ascii=False))
        return 0

    p = _resolve(args)

    if args.cmd == "watch":
        from pathlib import Path
        from datetime import datetime
        out = Path(args.out) if args.out else p.watch_dir / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        _watch.watch(out, p.proc, p.state_dir, interval=args.interval, threshold=args.threshold,
                     region=_parse_region(args.region), title_substr=p.title_substr,
                     downscale=args.downscale, analysis_mode=args.analysis,
                     exe_path=p.exe_path, target_pid=p.target_pid)
    elif args.cmd == "mark":
        print(json.dumps(_watch.mark(args.note, p.proc, p.state_dir, p.watch_dir,
                                     title_substr=p.title_substr, exe_path=p.exe_path,
                                     target_pid=win32.profile_target(p)["pid"],
                                     **({'target_source': win32.find_profile_window(p)} if sys.platform in ('darwin', 'linux') else {})), ensure_ascii=False))
    elif args.cmd == "report":
        print(json.dumps(_watch.watch_report(p.state_dir, p.watch_dir), ensure_ascii=False))
    elif args.cmd == "capture":
        from pathlib import Path
        hwnd = win32.find_profile_window(p)
        w, h = win32.capture(hwnd, Path(args.out), region=_parse_region(args.region))
        print(json.dumps({"ok": True, "out": args.out, "size": [w, h]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
