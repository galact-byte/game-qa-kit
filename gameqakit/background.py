"""指定窗口的后台消息与提权代理客户端；不使用系统键鼠或前台 API。"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import time
import uuid
from pathlib import Path


BACKEND_VERSION = 'win32-postmessage-v2'
KEY_CODES = {'backspace': 8, 'tab': 9, 'enter': 13, 'escape': 27,
             'left': 37, 'up': 38, 'right': 39, 'down': 40,
             'home': 36, 'end': 35, 'delete': 46}
FIELDS = {'kind', 'cx', 'cy', 'end_cx', 'end_cy', 'steps', 'hold_ms', 'interval_ms',
          'delta', 'command_id', 'key', 'text', 'verify_region'}


def _integer(value, low, high, name):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} 必须为 {low}..{high} 的整数')
    return value


def validate_region(region, width, height):
    if not isinstance(region, (list, tuple)) or len(region) != 4 or any(type(v) is not int for v in region):
        raise ValueError('region 须为 [x, y, width, height] 整数数组')
    x, y, w, h = region
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
        raise ValueError('region 超出客户区或尺寸无效')
    return [x, y, w, h]


def validate_action(action, width, height):
    if not isinstance(action, dict) or set(action) - FIELDS:
        raise ValueError('输入含未知字段，不允许重定向目标或执行其他操作')
    kind = action.get('kind')
    if kind not in ('click', 'drag', 'wheel', 'key', 'text'):
        raise ValueError('仅支持 click、drag、wheel、key、text')
    result = dict(action)
    result['interval_ms'] = _integer(action.get('interval_ms', 600), 600, 1000, 'interval_ms')
    if 'verify_region' in action:
        result['verify_region'] = validate_region(action['verify_region'], width, height)
    if kind in ('key', 'text'):
        if set(action) - {'kind', kind, 'hold_ms', 'interval_ms', 'command_id', 'verify_region'}:
            raise ValueError('键盘动作不可混用鼠标坐标或其他输入')
        if kind == 'key':
            if not isinstance(action.get('key'), str) or action['key'] not in KEY_CODES:
                raise ValueError('key 仅支持具名导航键，不支持修饰键或快捷键')
            result['hold_ms'] = _integer(action.get('hold_ms', 600), 600, 10000, 'hold_ms')
        else:
            text = action.get('text')
            if not isinstance(text, str) or not 1 <= len(text) <= 128 or any(
                    ord(c) < 32 or 0x7f <= ord(c) <= 0x9f or 0xd800 <= ord(c) <= 0xdfff or ord(c) > 0xffff for c in text):
                raise ValueError('text 须为 1..128 个 BMP 字符；不含控制字符、换行、代理项或 emoji 等非 BMP 字符')
        return result
    if 'key' in action or 'text' in action:
        raise ValueError('鼠标动作不可混用键盘输入')
    for key, maximum in (('cx', width - 1), ('cy', height - 1)):
        result[key] = _integer(action.get(key), 0, min(maximum, 32767), key)
    if kind == 'drag':
        for key, maximum in (('end_cx', width - 1), ('end_cy', height - 1)):
            result[key] = _integer(action.get(key), 0, min(maximum, 32767), key)
        result['steps'] = _integer(action.get('steps', 6), 2, 12, 'steps')
    elif kind == 'click':
        result['hold_ms'] = _integer(action.get('hold_ms', 600), 600, 10000, 'hold_ms')
    else:
        result['delta'] = _integer(action.get('delta', -120), -1200, 1200, 'delta')
        if result['delta'] == 0:
            raise ValueError('滚轮 delta 不可为零')
    return result


def perform_action(action, width, height, post, *, post_key=None, sleep=time.sleep):
    action = validate_action(action, width, height)
    if action['kind'] in ('key', 'text'):
        if post_key is None:
            raise ValueError('后端没有键盘消息通路')
        if action['kind'] == 'key':
            vk = KEY_CODES[action['key']]
            try:
                post_key(0x100, vk)
                sleep(action['hold_ms'] / 1000)
            finally:
                post_key(0x101, vk)
        else:
            data = action['text'].encode('utf-16-le')
            for i in range(0, len(data), 2):
                post_key(0x102, int.from_bytes(data[i:i + 2], 'little'))
        return {'messages_posted': True, 'game_responded': None, 'kind': action['kind']}
    x, y = action['cx'], action['cy']
    interval = action['interval_ms'] / 1000
    post(0x200, 0, x, y)
    sleep(interval)
    if action['kind'] == 'wheel':
        post(0x20A, (action['delta'] & 0xffff) << 16, x, y)
    else:
        # 失败与取消后仍尝试向同一个窗口松开，绝不调用系统鼠标释放。
        try:
            post(0x201, 1, x, y)
            if action['kind'] == 'click':
                sleep(action['hold_ms'] / 1000)
            else:
                for index in range(1, action['steps'] + 1):
                    sleep(interval)
                    x = round(action['cx'] + (action['end_cx'] - action['cx']) * index / action['steps'])
                    y = round(action['cy'] + (action['end_cy'] - action['cy']) * index / action['steps'])
                    post(0x200, 1, x, y)
                sleep(interval)
        finally:
            post(0x202, 0, x, y)
    return {'messages_posted': True, 'game_responded': None,
            'delivery_semantics': 'PostMessage 返回成功仅代表入队，游戏响应需对照截图或人工确认',
            'kind': action['kind']}


class Manager:
    def __init__(self):
        self.handle = None
        self.pipe = None
        self.agent_pid = None
        self.target = None
        self.child = None
        self.diagnostics = None
        self.last_exit = None

    def start(self, hwnd, pid, *, elevate=True):
        from . import background_agent as native
        _integer(hwnd, 1, 2**63 - 1, 'hwnd')
        _integer(pid, 1, 2**32 - 1, 'pid')
        if type(elevate) is not bool:
            raise ValueError('elevate 必须为布尔值')
        if self.handle and native.alive(self.handle):
            if self.target == (hwnd, pid):
                return self.status()
            raise RuntimeError('代理已绑定其他目标，请先 background_stop')
        self.close()
        self.last_exit = None
        self.diagnostics = None
        self.agent_pid = self.target = None
        native.check_window(hwnd, pid)
        self.pipe = r'\\.\pipe\gameqa-bg-' + uuid.uuid4().hex
        self.handle, self.agent_pid, self.child, self.diagnostics = native.launch(self.pipe, hwnd, pid, elevate)
        self.target = (hwnd, pid)
        return {'running': True, 'ready': False, 'hwnd': hwnd, 'pid': pid, 'agent_pid': self.agent_pid,
                'uac': 'requested' if elevate else 'not_requested',
                'next': '调用 background_status 等待 ready=true；拒绝 UAC 时不会启动代理'}

    def _request(self, value):
        from . import background_agent as native
        if not self.handle or not native.alive(self.handle):
            raise RuntimeError('后台代理未运行，请先 background_start')
        result = native.request(self.pipe, self.agent_pid, value)
        if result.get('error'):
            error = RuntimeError(result['error'])
            for field in ('position_diagnostics', 'capture_diagnostics', 'rejected_png', 'rejected_save_error'):
                if field in result:
                    setattr(error, field, result[field])
            raise error
        return result

    def _exited_status(self):
        from . import background_agent as native
        if self.last_exit is None:
            result = {'running': False, 'ready': False, 'agent_pid': self.agent_pid}
            if self.target:
                result.update(hwnd=self.target[0], pid=self.target[1])
            try:
                result['exit_code'] = native.exit_code(self.handle)
            except OSError as error:
                result['error'] = '无法读取后台代理退出码：' + str(error)
            else:
                if result['exit_code'] != 0:
                    detail = self.diagnostics.text() if self.diagnostics else ''
                    result['error'] = detail or f"后台代理已退出（退出码 {result['exit_code']}）；未取得代理错误文本"
                elif self.diagnostics:
                    self.diagnostics.text()
            self.last_exit = result
        return dict(self.last_exit)

    def status(self):
        from . import background_agent as native
        if not self.handle:
            return dict(self.last_exit or {'running': False, 'ready': False})
        if not native.alive(self.handle):
            return self._exited_status()
        try:
            return self._request({'op': 'status'})
        except (OSError, TimeoutError, RuntimeError) as error:
            if not native.alive(self.handle):
                return self._exited_status()
            return {'running': True, 'ready': False, 'error': str(error)}

    def input(self, action):
        ident = action.get('command_id')
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', ident):
            raise ValueError('输入必须带唯一 command_id；同编号重试返回原结果')
        return self._request({'op': 'input', 'action': action})

    def enable_maa_gestures(self, binding, stop_file, *, window_position=False):
        """仅当前精确目标启用专用轨迹；通用 input 校验保持不变。"""
        if not isinstance(window_position, bool):
            raise ValueError('window_position 必须为布尔值')
        return self._request({'op': 'enable_maa_gestures', 'binding': binding, 'stop_file': stop_file,
                              'window_position': window_position})

    def maa_gesture(self, action):
        return self._request({'op': 'maa_gesture', 'action': action})

    def capture(self, out, region=None, *, rejected_out=None):
        from PIL import Image
        out = Path(out)
        if not out.is_absolute() or out.suffix.lower() != '.png' or out.exists():
            raise ValueError('截图必须使用尚不存在的绝对 PNG 路径')
        if rejected_out is not None:
            rejected_out = Path(rejected_out)
            if (not rejected_out.is_absolute() or rejected_out.suffix.lower() != '.png'
                    or rejected_out.exists() or rejected_out.resolve() == out.resolve()):
                raise ValueError('拒收帧必须使用独立、尚不存在的绝对 PNG 路径')
        try:
            result = self._request({'op': 'capture', **({'region': region} if region is not None else {}),
                                    **({'retain_rejected': True} if rejected_out is not None else {})})
        except RuntimeError as error:
            encoded = getattr(error, 'rejected_png', None)
            if hasattr(error, 'rejected_png'):
                del error.rejected_png
            if rejected_out is not None and encoded is not None:
                try:
                    data = base64.b64decode(encoded, validate=True)
                    with Image.open(io.BytesIO(data)) as image:
                        if image.format != 'PNG':
                            raise ValueError('拒收帧不是有效 PNG')
                        size = list(image.size)
                        image.verify()
                    rejected_out.parent.mkdir(parents=True, exist_ok=True)
                    with rejected_out.open('xb') as stream:
                        stream.write(data)
                    error.rejected_artifact = {'out': str(rejected_out), 'size': size,
                        'sha256': hashlib.sha256(data).hexdigest(),
                        'classification': 'rejected_not_for_recognition'}
                except Exception as evidence_error:
                    error.rejected_save_error = str(evidence_error)
            raise
        data = base64.b64decode(result.pop('png'), validate=True)
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        out.parent.mkdir(parents=True, exist_ok=True)
        # 特权端不接收落盘路径；避免代理成为任意特权文件写入接口。
        with out.open('xb') as stream:
            stream.write(data)
        return {**result, 'out': str(out), 'sha256': hashlib.sha256(data).hexdigest(),
                'coordinate_space': 'target_client_pixels',
                'image_to_client': {'scale': [1, 1], 'offset': result['region'][:2] if result['region'] is not None else [0, 0]}}

    def stop(self):
        from . import background_agent as native
        result = {'running': False, 'ready': False}
        try:
            if self.handle and native.alive(self.handle):
                result = self._request({'op': 'stop'})
                native.k.WaitForSingleObject(self.handle, 2000)
                if native.alive(self.handle):
                    raise RuntimeError('代理尚未退出，不报告停止成功')
            return result
        finally:
            if self.handle and not native.alive(self.handle):
                self._exited_status()
                native.k.CloseHandle(self.handle)
                self.handle = None
            if self.child and (not self.handle or self.child.poll() is not None):
                # 原生退出码可能先于 Popen 句柄信号可见；确认退出后仍须有界回收。
                self.child.wait(timeout=2)
                self.child = None

    def close(self):
        self.stop()
