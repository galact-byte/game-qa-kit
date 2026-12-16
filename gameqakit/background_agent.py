"""仅服务同一启动进程、限定 HWND/PID 的本机窗口代理。可经 runas 启动。"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import io
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pipe', required=True)
    parser.add_argument('--hwnd', type=int, required=True)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--parent', type=int, required=True)
    return parser.parse_args()


# 公开入口在所有平台均可查看帮助，实际代理仅支持 Windows。
if __name__ == '__main__':
    cli_args = parse_args()
    if sys.platform != 'win32':
        raise SystemExit('后台代理仅支持 Windows')

from gameqakit import win32
from gameqakit.background import BACKEND_VERSION, perform_action, validate_region

k, u = win32.kernel32, win32.user32
a = C.WinDLL('advapi32', use_last_error=True)
s = C.WinDLL('shell32', use_last_error=True)
INVALID = C.c_void_p(-1).value
LIMIT = 8 * 1024 * 1024


class SECURITY_ATTRIBUTES(C.Structure):
    _fields_ = [('length', W.DWORD), ('descriptor', W.LPVOID), ('inherit', W.BOOL)]


class SHELLEXECUTEINFO(C.Structure):
    _fields_ = [('size', W.DWORD), ('mask', W.ULONG), ('hwnd', W.HWND), ('verb', W.LPCWSTR),
                ('file', W.LPCWSTR), ('parameters', W.LPCWSTR), ('directory', W.LPCWSTR),
                ('show', C.c_int), ('instance', W.HINSTANCE), ('idlist', W.LPVOID),
                ('class_name', W.LPCWSTR), ('class_key', W.HKEY), ('hotkey', W.DWORD),
                ('icon', W.HANDLE), ('process', W.HANDLE)]


def _signature(dll, name, args, result=W.BOOL):
    function = getattr(dll, name)
    function.argtypes, function.restype = args, result
    return function


_signature(k, 'CreateNamedPipeW', [W.LPCWSTR, W.DWORD, W.DWORD, W.DWORD, W.DWORD,
                                 W.DWORD, W.DWORD, C.POINTER(SECURITY_ATTRIBUTES)], W.HANDLE)
_signature(k, 'ConnectNamedPipe', [W.HANDLE, W.LPVOID])
_signature(k, 'DisconnectNamedPipe', [W.HANDLE])
_signature(k, 'GetNamedPipeClientProcessId', [W.HANDLE, C.POINTER(W.ULONG)])
_signature(k, 'GetNamedPipeServerProcessId', [W.HANDLE, C.POINTER(W.ULONG)])
_signature(k, 'WaitNamedPipeW', [W.LPCWSTR, W.DWORD])
_signature(k, 'CreateFileW', [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD,
                            W.DWORD, W.HANDLE], W.HANDLE)
_signature(k, 'ReadFile', [W.HANDLE, W.LPVOID, W.DWORD, C.POINTER(W.DWORD), W.LPVOID])
_signature(k, 'WriteFile', [W.HANDLE, W.LPVOID, W.DWORD, C.POINTER(W.DWORD), W.LPVOID])
_signature(k, 'PeekNamedPipe', [W.HANDLE, W.LPVOID, W.DWORD, W.LPVOID, C.POINTER(W.DWORD), W.LPVOID])
_signature(k, 'GetExitCodeProcess', [W.HANDLE, C.POINTER(W.DWORD)])
_signature(k, 'WaitForSingleObject', [W.HANDLE, W.DWORD], W.DWORD)
_signature(k, 'LocalFree', [W.HLOCAL], W.HLOCAL)
_signature(k, 'GetProcessTimes', [W.HANDLE, C.POINTER(W.FILETIME), C.POINTER(W.FILETIME),
                                C.POINTER(W.FILETIME), C.POINTER(W.FILETIME)])
_signature(a, 'OpenProcessToken', [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)])
_signature(a, 'GetTokenInformation', [W.HANDLE, C.c_int, W.LPVOID, W.DWORD, C.POINTER(W.DWORD)])
_signature(a, 'ConvertSidToStringSidW', [W.LPVOID, C.POINTER(W.LPWSTR)])
_signature(a, 'ConvertStringSecurityDescriptorToSecurityDescriptorW',
           [W.LPCWSTR, W.DWORD, C.POINTER(W.LPVOID), W.LPVOID])
_signature(s, 'ShellExecuteExW', [C.POINTER(SHELLEXECUTEINFO)])
_signature(u, 'IsWindow', [W.HWND])
_signature(u, 'PostMessageW', [W.HWND, W.UINT, W.WPARAM, W.LPARAM])
_signature(u, 'MapVirtualKeyW', [W.UINT, W.UINT], W.UINT)
_signature(u, 'IsWindowUnicode', [W.HWND])
_signature(u, 'ClientToScreen', [W.HWND, C.POINTER(W.POINT)])
_signature(u, 'GetWindowDpiAwarenessContext', [W.HWND], W.HANDLE)
_signature(u, 'SetThreadDpiAwarenessContext', [W.HANDLE], W.HANDLE)


@contextmanager
def window_coordinates(hwnd):
    # 与目标的像素空间一致，避免高 DPI 客户区被虚拟化裁切；不改变进程全局设置。
    context = u.GetWindowDpiAwarenessContext(hwnd)
    if not context:
        raise fail()
    previous = u.SetThreadDpiAwarenessContext(context)
    if not previous:
        raise fail()
    try:
        yield
    finally:
        u.SetThreadDpiAwarenessContext(previous)


def fail():
    return C.WinError(C.get_last_error())


def alive(handle):
    value = W.DWORD()
    return bool(k.GetExitCodeProcess(handle, C.byref(value))) and value.value == 259


def exit_code(handle):
    value = W.DWORD()
    if not k.GetExitCodeProcess(handle, C.byref(value)):
        raise fail()
    return value.value


class StderrTail:
    def __init__(self, stream):
        self.stream = stream
        self.tail = b''
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._drain, daemon=True)
        self.thread.start()

    def _drain(self):
        # 持续排空，避免失败输出填满管道；只保留最后 16 KiB，不落盘。
        with self.stream:
            while chunk := self.stream.read1(4096):
                with self.lock:
                    self.tail = (self.tail + chunk)[-16384:]

    def text(self):
        self.thread.join(timeout=.5)
        with self.lock:
            return self.tail.decode('utf-8', errors='replace').strip()


def process(pid):
    handle = k.OpenProcess(0x101000, False, pid)
    if not handle:
        raise fail()
    return handle


def user_sid(handle, information_class=1):
    token = W.HANDLE()
    if not a.OpenProcessToken(handle, 8, C.byref(token)):
        raise fail()
    try:
        needed = W.DWORD()
        a.GetTokenInformation(token, information_class, None, 0, C.byref(needed))
        buffer = C.create_string_buffer(needed.value)
        if not a.GetTokenInformation(token, information_class, buffer, needed, C.byref(needed)):
            raise fail()
        sid = C.cast(buffer, C.POINTER(W.LPVOID))[0]
        text = W.LPWSTR()
        if not a.ConvertSidToStringSidW(sid, C.byref(text)):
            raise fail()
        try:
            return text.value
        finally:
            k.LocalFree(C.cast(text, W.HLOCAL))
    finally:
        k.CloseHandle(token)


def created(handle):
    values = [W.FILETIME() for _ in range(4)]
    if not k.GetProcessTimes(handle, *(C.byref(value) for value in values)):
        raise fail()
    return (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime


def check_window(hwnd, pid, *, require_visible=True):
    if not u.IsWindow(hwnd) or win32.window_pid(hwnd) != pid:
        raise RuntimeError('窗口已关闭或 HWND/PID 身份不匹配')
    if require_visible and not u.IsWindowVisible(hwnd):
        raise RuntimeError('绑定目标窗口已隐藏，不恢复或自动切换到其他窗口')
    if u.IsIconic(hwnd):
        raise RuntimeError('窗口已最小化；后台工具不自动恢复或置前台')
    with window_coordinates(hwnd):
        width, height = win32.client_size(hwnd)
    if not 1 <= width <= 8192 or not 1 <= height <= 8192 or width * height > 16777216:
        raise RuntimeError('窗口客户区尺寸无效或过大')
    return width, height


def launch(pipe, hwnd, pid, elevate):
    executable = Path(sys.executable)
    if getattr(sys, 'frozen', False):
        args = ['-m', 'gameqakit.background_agent']
        directory = executable.resolve().parent
    else:
        windowless = executable.with_name('pythonw.exe')
        if windowless.is_file():
            executable = windowless
        args = ['-B', '-X', 'utf8', str(Path(__file__).resolve())]
        directory = Path(__file__).resolve().parents[1]
    args += ['--pipe', pipe, '--hwnd', str(hwnd), '--pid', str(pid), '--parent', str(os.getpid())]
    if elevate:
        info = SHELLEXECUTEINFO()
        info.size, info.mask = C.sizeof(info), 0x40
        info.verb, info.file = 'runas', str(executable)
        info.parameters = subprocess.list2cmdline(args)
        info.directory, info.show = str(directory), 0
        if not s.ShellExecuteExW(C.byref(info)):
            if C.get_last_error() == 1223:
                raise RuntimeError('老师取消了 UAC 同意，后台代理未启动')
            raise fail()
        _signature(k, 'GetProcessId', [W.HANDLE], W.DWORD)
        return info.process, int(k.GetProcessId(info.process)), None, None
    child = subprocess.Popen([str(executable), *args], cwd=directory,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, creationflags=0x08000000)
    diagnostics = StderrTail(child.stderr)
    try:
        handle = process(child.pid)
    except BaseException:
        child.terminate()
        child.wait()
        diagnostics.text()
        raise
    return handle, child.pid, child, diagnostics


def _read(handle, size, deadline):
    chunks = bytearray()
    while len(chunks) < size:
        if time.monotonic() >= deadline:
            raise TimeoutError('后台代理通信超时；禁止换编号重发输入')
        available = W.DWORD()
        if not k.PeekNamedPipe(handle, None, 0, None, C.byref(available), None):
            raise fail()
        if not available.value:
            time.sleep(.01)
            continue
        amount = min(available.value, size - len(chunks), 65536)
        buffer, count = C.create_string_buffer(amount), W.DWORD()
        if not k.ReadFile(handle, buffer, amount, C.byref(count), None):
            raise fail()
        chunks.extend(buffer.raw[:count.value])
    return bytes(chunks)


def read_packet(handle, timeout=25):
    deadline = time.monotonic() + timeout
    size = struct.unpack('<I', _read(handle, 4, deadline))[0]
    if not 1 <= size <= LIMIT:
        raise ValueError('代理消息大小无效')
    result = json.loads(_read(handle, size, deadline))
    if not isinstance(result, dict):
        raise ValueError('代理消息必须是对象')
    return result


def write_packet(handle, value):
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > LIMIT:
        raise ValueError('代理响应超过大小限制')
    data = struct.pack('<I', len(raw)) + raw
    count = W.DWORD()
    if not k.WriteFile(handle, data, len(data), C.byref(count), None) or count.value != len(data):
        raise fail()


def request(pipe, server_pid, value):
    if not k.WaitNamedPipeW(pipe, 500):
        raise fail()
    handle = k.CreateFileW(pipe, 0xc0000000, 0, None, 3, 0, None)
    if handle == INVALID:
        raise fail()
    try:
        owner = W.ULONG()
        if not k.GetNamedPipeServerProcessId(handle, C.byref(owner)) or owner.value != server_pid:
            raise RuntimeError('命名管道服务进程身份不匹配')
        write_packet(handle, value)
        return read_packet(handle)
    finally:
        k.CloseHandle(handle)


class Agent:
    def __init__(self, hwnd, pid, parent):
        self.hwnd, self.pid, self.parent_pid = hwnd, pid, parent
        self.parent = self.target = self.self_process = None
        try:
            self.parent = process(parent)
            self.target = process(pid)
            self.self_process = process(os.getpid())
            self.sid = user_sid(self.self_process)
            if user_sid(self.parent) != self.sid or user_sid(self.target) != self.sid:
                raise RuntimeError('只允许同用户的启动进程和目标游戏')
            self.integrity = {name: int(user_sid(handle, 25).rsplit('-', 1)[1]) for name, handle in
                              (('agent', self.self_process), ('parent', self.parent), ('target', self.target))}
            self.target_created = created(self.target)
            self.exe = win32._pid_path(pid)
            check_window(hwnd, pid)
        except BaseException:
            self.close()
            raise
        self.held, self.point = False, (0, 0)
        self.held_keys = set()
        self.last_action = 0
        self.cache = {}
        self.maa_binding = None
        self.maa_stop_file = None
        self.stop_event = threading.Event()
        self.deadline = time.monotonic() + 900

    def close(self):
        for handle in (self.parent, self.target, self.self_process):
            if handle:
                k.CloseHandle(handle)
        self.parent = self.target = self.self_process = None

    def validate(self, *, require_visible=True):
        if not alive(self.target) or created(self.target) != self.target_created:
            raise RuntimeError('绑定目标已退出，不跟随重启进程')
        return check_window(self.hwnd, self.pid, require_visible=require_visible)

    def post(self, message, wparam, x, y):
        # 隐藏后仍配对松开已按下的按钮，但不向隐藏目标发送新动作。
        self.validate(require_visible=message != 0x202)
        self.point = (x, y)
        if message == 0x20A:
            point = W.POINT(x, y)
            with window_coordinates(self.hwnd):
                converted = u.ClientToScreen(self.hwnd, C.byref(point))
            if not converted:
                raise fail()
            x, y = point.x, point.y
            if not -32768 <= x <= 32767 or not -32768 <= y <= 32767:
                raise ValueError('滚轮屏幕坐标超出 Windows 消息范围')
        lparam = (x & 0xffff) | ((y & 0xffff) << 16)
        with window_coordinates(self.hwnd):
            posted = u.PostMessageW(self.hwnd, message, wparam, lparam)
        if not posted:
            raise fail()
        if message in (0x201, 0x202):
            self.held = message == 0x201

    def post_key(self, message, value):
        self.validate(require_visible=message != 0x101)
        lparam = 1
        if message != 0x102:
            scan = u.MapVirtualKeyW(value, 0) & 0xff
            lparam |= scan << 16
            if value in (35, 36, 37, 38, 39, 40, 46):
                lparam |= 1 << 24
            if message == 0x101:
                lparam |= (1 << 30) | (1 << 31)
        if not u.PostMessageW(self.hwnd, message, value, lparam):
            raise fail()
        if message == 0x100:
            self.held_keys.add(value)
        elif message == 0x101:
            self.held_keys.discard(value)

    def capture_png(self, region=None, *, retain_rejected=False):
        width, height = self.validate()
        if type(retain_rejected) is not bool:
            raise ValueError('retain_rejected 必须为布尔值')
        if region is not None:
            region = validate_region(region, width, height)
        try:
            with window_coordinates(self.hwnd):
                image = win32.grab_image(self.hwnd, **({'retain_rejected': True} if retain_rejected else {}))
        except RuntimeError as error:
            rejected = getattr(error, 'rejected_png', None)
            if rejected is not None:
                del error.rejected_png
                if retain_rejected:
                    try:
                        if self.validate() != (width, height):
                            raise RuntimeError('拒收帧取证前客户区尺寸变化')
                        from PIL import Image
                        with Image.open(io.BytesIO(rejected)) as original:
                            if original.size != (width, height):
                                raise RuntimeError('拒收帧尺寸与绑定客户区不符')
                            if region is None:
                                error.rejected_png = rejected
                            else:
                                x, y, w, h = region
                                with original.crop((x, y, x + w, y + h)) as cropped:
                                    stream = io.BytesIO()
                                    cropped.save(stream, 'PNG')
                                    error.rejected_png = stream.getvalue()
                    except Exception as evidence_error:
                        error.rejected_save_error = str(evidence_error)
            raise
        try:
            if region is not None:
                x, y, w, h = region
                cropped = image.crop((x, y, x + w, y + h))
                image.close()
                image = cropped
            stream = io.BytesIO()
            image.save(stream, 'PNG')
            return stream.getvalue(), list(image.size)
        finally:
            image.close()

    def release(self):
        for key in tuple(getattr(self, 'held_keys', ())):
            try:
                self.post_key(0x101, key)
            except (OSError, RuntimeError):
                pass
        if self.held and u.IsWindow(self.hwnd) and win32.window_pid(self.hwnd) == self.pid:
            try:
                self.post(0x202, 0, *self.point)
            except (OSError, RuntimeError):
                pass

    def watchdog(self):
        while not self.stop_event.wait(.1):
            if not alive(self.parent) or not alive(self.target) or time.monotonic() > self.deadline:
                self.release()
                os._exit(3)

    def _maa_check(self):
        width, height = self.validate()
        binding = {'hwnd': self.hwnd, 'pid': self.pid, 'process_created': self.target_created,
                   'exe_path': self.exe, 'size': [width, height]}
        if self.maa_binding != binding:
            raise RuntimeError('专用手势尚未启用或精确绑定已变化')
        if self.stop_event.is_set() or not alive(self.parent) or self.maa_stop_file.exists():
            raise RuntimeError('专用手势停止闸触发')
        u.GetForegroundWindow.restype = W.HWND
        if int(u.GetForegroundWindow() or 0) == self.hwnd:
            raise RuntimeError('真实目标位于前台，拒绝后台手势')

    def _maa_dispatch(self, request):
        from gameqakit.background_gesture import validate_maa_gesture, perform_maa_gesture
        self._maa_check()
        action = validate_maa_gesture(request['action'], *self.maa_binding['size'])
        ident = action['command_id']
        if ident in self.cache:
            original, result = self.cache[ident]
            if original != action:
                raise ValueError('同 command_id 不允许替换动作')
            return result
        if len(self.cache) >= 512:
            raise RuntimeError('本代理已用满 512 个命令编号，请停止并创建新代理')
        result = {'error': '手势未完成；同编号不重发', 'command_id': ident}
        self.cache[ident] = (action, result)
        positioner = None
        try:
            from contextlib import nullcontext
            from gameqakit.background_gesture_position import WindowPositionGesture
            position = getattr(self, 'maa_window_position', False)
            positioner = WindowPositionGesture(self, self._maa_check) if position else None
            with positioner if positioner is not None else nullcontext(self.post) as post:
                result = {**perform_maa_gesture(action, *self.maa_binding['size'], post,
                                               check=self._maa_check, wait=self.stop_event.wait,
                                               release=positioner.release if positioner is not None else None),
                          'hwnd': self.hwnd, 'pid': self.pid, 'command_id': ident,
                          'backend': 'PostMessageWithWindowPos' if position else 'PostMessage',
                          'backend_version': BACKEND_VERSION}
        except Exception as error:
            result = {'error': str(error), 'command_id': ident}
        if positioner is not None:
            # 退出定位上下文后才记录计数，包含失败路径的清理抬起；不是目标消费证明。
            result['position_diagnostics'] = {'observations': [dict(row) for row in positioner.observations],
                                              'posted_down': positioner.posted_down,
                                              'posted_up': positioner.posted_up,
                                              'delivery_observations': [dict(row) for row in positioner.delivery_observations]}
        self.cache[ident] = (action, result)
        return result

    def dispatch(self, request):
        self.deadline = time.monotonic() + 25
        try:
            op = request.get('op')
            allowed = ({'op', 'binding', 'stop_file', *({'window_position'} if 'window_position' in request else set())} if op == 'enable_maa_gestures' else
                       {'op', 'action'} if op in ('input', 'maa_gesture') else
                       {'op', *({'region'} if 'region' in request else set()),
                        *({'retain_rejected'} if 'retain_rejected' in request else set())} if op == 'capture' else {'op'})
            if op not in ('status', 'stop', 'capture', 'input', 'enable_maa_gestures', 'maa_gesture') or set(request) != allowed:
                raise ValueError('代理不支持该操作或额外字段')
            if op == 'stop':
                self.release()
                self.stop_event.set()
                return {'running': False, 'ready': False, 'release_posted': not self.held and not self.held_keys}
            width, height = self.validate()
            if op == 'enable_maa_gestures':
                binding = {'hwnd': self.hwnd, 'pid': self.pid, 'process_created': self.target_created,
                           'exe_path': self.exe, 'size': [width, height]}
                stop_file = request['stop_file']
                if request['binding'] != binding or not isinstance(stop_file, str):
                    raise ValueError('专用手势启用必须匹配完整精确绑定')
                path = Path(stop_file)
                if not path.is_absolute() or path.name != 'MAA-STOP' or path.exists():
                    raise ValueError('专用手势需要绝对 MAA-STOP 路径且停止闸未触发')
                if self.maa_binding is not None:
                    raise RuntimeError('专用会话不可重新配置，请停止后重新创建代理')
                position = request.get('window_position', False)
                if not isinstance(position, bool):
                    raise ValueError('window_position 必须为布尔值')
                self.maa_binding, self.maa_stop_file = binding, path
                self.maa_window_position = position
                return {'maa_gesture_enabled': True, 'binding': binding}
            if op == 'maa_gesture':
                return self._maa_dispatch(request)
            if op == 'status':
                return {'running': True, 'ready': True, 'hwnd': self.hwnd, 'pid': self.pid,
                        'exe_path': self.exe, 'process_created': self.target_created, 'size': [width, height],
                        'agent_pid': os.getpid(), 'integrity_rids': self.integrity, 'held': self.held, 'capture_backend': 'PrintWindow',
                        'input_backend': 'PostMessage', 'backend_version': BACKEND_VERSION,
                        'input_kinds': ['click', 'drag', 'wheel', 'key', 'text'],
                        'coordinate_space': 'target_client_pixels',
                        'game_responded': None}
            if op == 'capture':
                retain_rejected = request.get('retain_rejected', False)
                if type(retain_rejected) is not bool:
                    raise ValueError('retain_rejected 必须为布尔值')
                try:
                    data, size = self.capture_png(request.get('region'),
                        **({'retain_rejected': True} if retain_rejected else {}))
                except RuntimeError as error:
                    result = {'error': str(error)}
                    for field in ('capture_diagnostics', 'rejected_save_error'):
                        if hasattr(error, field):
                            result[field] = getattr(error, field)
                    if retain_rejected and hasattr(error, 'rejected_png'):
                        result['rejected_png'] = base64.b64encode(error.rejected_png).decode('ascii')
                    return result
                return {'ok': True, 'hwnd': self.hwnd, 'pid': self.pid, 'size': size,
                        'region': request.get('region'), 'backend': 'PrintWindow',
                        'png': base64.b64encode(data).decode('ascii')}
            action = request['action']
            from gameqakit.background import validate_action
            action = validate_action(action, width, height)
            ident = action.get('command_id')
            import re
            if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', ident):
                raise ValueError('command_id 无效')
            if ident in self.cache:
                original, result = self.cache[ident]
                if original != action:
                    raise ValueError('同 command_id 不允许替换动作')
                return result
            if len(self.cache) >= 512:
                raise RuntimeError('本代理已用满 512 个命令编号，请停止并创建新代理')
            if action['kind'] == 'text' and not u.IsWindowUnicode(self.hwnd):
                raise ValueError('文本消息仅支持 Unicode 窗口，不猜测 ANSI 编码')
            result = {'error': '输入未完成；同编号不重发，请先核对画面'}
            self.cache[ident] = (action, result)
            time.sleep(max(0, self.last_action + action['interval_ms'] / 1000 - time.monotonic()))
            try:
                region = action.get('verify_region')
                before = self.capture_png(region)[0] if region is not None else None
                result = {**perform_action(action, width, height, self.post, post_key=self.post_key),
                          'hwnd': self.hwnd, 'pid': self.pid, 'command_id': ident,
                          'backend_version': BACKEND_VERSION,
                          'verification': {'status': 'not_requested'}}
                if region is not None:
                    try:
                        time.sleep(action['interval_ms'] / 1000)
                        after, size = self.capture_png(region)
                        result['verification'] = {
                            'status': 'changed' if before != after else 'unchanged',
                            'region': region, 'size': size,
                            'before_sha256': hashlib.sha256(before).hexdigest(),
                            'after_sha256': hashlib.sha256(after).hexdigest(),
                            'application_response_confirmed': False}
                    except Exception as error:
                        # 动作已投递，观察失败也必须缓存回执，禁止因此重放输入。
                        result['verification'] = {'status': 'capture_failed', 'error': str(error),
                                                  'application_response_confirmed': False}
            except Exception as error:
                result = {'error': str(error), 'command_id': ident}
            finally:
                self.last_action = time.monotonic()
            self.cache[ident] = (action, result)
            return result
        finally:
            self.deadline = time.monotonic() + 900

    def serve(self, pipe):
        descriptor = W.LPVOID()
        # Medium IL 客户端可写；DACL 仍只接受当前用户，服务端再核对精确启动 PID。
        sddl = 'D:P(A;;GA;;;' + self.sid + ')S:(ML;;NW;;;ME)'
        if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, C.byref(descriptor), None):
            raise fail()
        security = SECURITY_ATTRIBUTES(C.sizeof(SECURITY_ATTRIBUTES), descriptor, False)
        try:
            handle = k.CreateNamedPipeW(pipe, 0x80003, 8, 1, 65536, 65536, 500, C.byref(security))
        finally:
            k.LocalFree(descriptor)
        if handle == INVALID:
            raise fail()
        threading.Thread(target=self.watchdog, daemon=True).start()
        try:
            while not self.stop_event.is_set():
                if not k.ConnectNamedPipe(handle, None) and C.get_last_error() != 535:
                    raise fail()
                try:
                    owner = W.ULONG()
                    if not k.GetNamedPipeClientProcessId(handle, C.byref(owner)) or owner.value != self.parent_pid:
                        continue
                    try:
                        result = self.dispatch(read_packet(handle, timeout=3))
                    except Exception as error:
                        result = {'error': str(error)}
                    write_packet(handle, result)
                    # 等待客户端读取，避免 DisconnectNamedPipe 丢弃还在缓冲区的响应。
                    _signature(k, 'FlushFileBuffers', [W.HANDLE])
                    k.FlushFileBuffers(handle)
                finally:
                    k.DisconnectNamedPipe(handle)
        finally:
            self.stop_event.set()
            self.release()
            k.CloseHandle(handle)
            self.close()


def main(args=None):
    if sys.stderr is not None:
        # The parent decodes diagnostics as UTF-8 even for frozen processes.
        sys.stderr.reconfigure(encoding='utf-8', errors='backslashreplace')
    if args is None:
        args = parse_args()
    import re
    if not re.fullmatch(r'\\\\\.\\pipe\\gameqa-bg-[a-f0-9]{32}', args.pipe):
        raise ValueError('管道名称无效')
    Agent(args.hwnd, args.pid, args.parent).serve(args.pipe)


if __name__ == '__main__':
    main(cli_args)
