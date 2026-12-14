"""生成独立 AVM1 SharedObject 几何探针；不改变受管登记场景。"""
from pathlib import Path
from struct import pack
import sys

from tests.build_flash_fixture import action, matrix, place, push, rect, shape, tag


def variable(name):
    return push(name) + b'\x1c'


def assign(name, value):
    return push(name) + value + b'\x1d'


def member(value, name):
    return value + push(name) + b'\x4e'


def call(value, method, *arguments):
    return push(*reversed(arguments), len(arguments)) + value + push(method) + b'\x52'


def when(condition, body):
    return condition + b'\x12' + action(0x9d, pack('<h', len(body))) + body


def position(clip, value):
    return push(clip, 0) + value + b'\x23'


def status(value):
    return assign('result', push(value))


def stored():
    return member(member(variable('progress'), 'data'), 'x')


def write_slot(value):
    return member(variable('progress'), 'data') + push('x') + value + b'\x4f'


def key(code):
    return call(variable('Key'), 'isDown', code)


def frame_actions(managed=False):
    initialize = (assign('x', push(40)) + status(16) + assign('initialized', push(1))
                  + assign('progress', call(variable('SharedObject'), 'getLocal', 'gameqa-progress', '/')))
    if managed:
        initialize += when(stored() + b'\x44' + push('undefined') + b'\x49',
                           write_slot(push(40)) + call(variable('progress'), 'flush') + b'\x17')
    body = when(variable('initialized') + b'\x12', initialize)
    move = assign('x', variable('x') + push(88) + b'\x47')
    move += when(variable('x') + push(304) + b'\x49', assign('x', push(40)))
    save = write_slot(variable('x')) + assign('flushed', call(variable('progress'), 'flush'))
    save += status(112) + when(variable('flushed'), status(40))
    valid = b''
    for index, x in enumerate((40, 128, 216)):
        valid += stored() + push(x) + b'\x49' + (b'\x11' if index else b'')
    load = status(88) + when(valid, assign('x', stored()) + status(64))
    corrupt = write_slot(push('bad')) + call(variable('progress'), 'flush') + b'\x17' + status(136)
    for code, event in ((39, move), (38, save), (40, load), (37, corrupt)):
        previous = f'previous{code}'
        edge = key(code) + variable(previous) + b'\x12\x10'
        body += when(edge, event) + assign(previous, key(code))
    body += position('marker', variable('x')) + position('status', variable('result'))
    if managed:
        body += position('progressMarker', variable('x')) + position('marker', push(40))
        body += position('keyMarker', push(16))
        for code, location in ((39, 80), (38, 144), (40, 208)):
            body += when(key(code), position('keyMarker', push(location)))
        body += when(key(39), position('marker', push(128)))
    return tag(12, body + b'\0')


def build(destination, *, managed=False):
    body = rect(320 * 20, 240 * 20) + pack('<HH', 6 * 256, 2)
    body += tag(9, bytes((35, 62, 95)))
    body += shape(1, 32 * 20, 32 * 20, (80, 240, 100))
    body += shape(2, 24 * 20, 18 * 20, (242, 106, 42))
    body += shape(4, 12 * 20, 12 * 20, (170, 100, 240))
    body += tag(39, pack('<HH', 3, 1) + place(1, 0, 0, 1) + tag(1) + tag(0))
    body += tag(39, pack('<HH', 5, 1) + place(1, 0, 0, 4) + tag(1) + tag(0))
    body += place(1, 40, 100, 3, 'marker') + place(2, 32, 24, 2) + place(3, 16, 200, 5, 'status')
    if managed:
        body += shape(6, 12 * 20, 12 * 20, (64, 160, 255))
        body += shape(8, 8 * 20, 8 * 20, (250, 220, 64))
        body += tag(39, pack('<HH', 7, 1) + place(1, 0, 0, 6) + tag(1) + tag(0))
        body += tag(39, pack('<HH', 9, 1) + place(1, 0, 0, 8) + tag(1) + tag(0))
        body += place(4, 40, 160, 7, 'progressMarker') + place(5, 16, 220, 9, 'keyMarker')
    body += frame_actions(managed) + tag(1)
    body += place(2, 95, 24) + frame_actions(managed) + tag(1) + tag(0)
    Path(destination).write_bytes(b'FWS\x07' + pack('<I', 8 + len(body)) + body)


if __name__ == '__main__':
    build(sys.argv[1])
