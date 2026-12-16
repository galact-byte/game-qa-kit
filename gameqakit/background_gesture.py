"""显式绑定 MAA 会话的有界左键轨迹；不改变通用后台动作协议。"""
from __future__ import annotations

import re
import time

from .background import _integer


def validate_maa_gesture(action, width, height):
    if not isinstance(action, dict) or set(action) != {'command_id', 'events'}:
        raise ValueError('专用手势仅接受 command_id 和 events')
    ident = action['command_id']
    if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', ident):
        raise ValueError('command_id 无效')
    events = action['events']
    if not isinstance(events, list) or not 2 <= len(events) <= 10000:
        raise ValueError('专用手势必须包含 2..10000 个成对左键事件')
    previous = 0
    for index, event in enumerate(events):
        if not isinstance(event, dict) or set(event) != {'kind', 'x', 'y', 'at_ms'}:
            raise ValueError('轨迹事件字段无效')
        expected = 'down' if index == 0 else ('up' if index == len(events) - 1 else 'move')
        if event['kind'] != expected:
            raise ValueError('轨迹必须以 down 开始、up 结束，中间只允许 move')
        _integer(event['x'], 0, min(width - 1, 32767), 'x')
        _integer(event['y'], 0, min(height - 1, 32767), 'y')
        previous = _integer(event['at_ms'], previous, 8000, 'at_ms')
    if events[0]['at_ms'] != 0:
        raise ValueError('按下事件必须从零开始')
    return {'command_id': ident, 'events': [dict(event) for event in events]}


def perform_maa_gesture(action, width, height, post, *, check=lambda: None,
                        clock=time.perf_counter, wait=time.sleep, release=None):
    action = validate_maa_gesture(action, width, height)
    check()
    started = clock()
    held = False
    x, y = action['events'][0]['x'], action['events'][0]['y']
    try:
        for event in action['events']:
            deadline = started + event['at_ms'] / 1000
            while True:
                check()
                remaining = deadline - clock()
                if remaining <= 0:
                    break
                wait(min(.01, remaining))
            x, y = event['x'], event['y']
            kind = event['kind']
            # 在可能部分成功的 PostMessage 前标记持有，失败也配对释放同一目标。
            if kind == 'down':
                held = True
            post({'down': 0x201, 'move': 0x200, 'up': 0x202}[kind],
                 0 if kind == 'up' else 1, x, y)
            if kind == 'down':
                # 定位可能在 post 内阻塞；后续偏移必须从按下已投递后起算。
                started = clock()
            if kind == 'up':
                held = False
    finally:
        if held:
            # 异常清理不能重走可能失败的定位步骤；普通输入默认仍配对原post。
            (post if release is None else release)(0x202, 0, x, y)
    return {'messages_posted': True, 'game_responded': None, 'kind': 'maa_gesture',
            'event_count': len(action['events']), 'duration_ms': action['events'][-1]['at_ms'],
            'delivery_semantics': 'PostMessage 入队不等于游戏已响应；需回读画面确认'}
