"""仅显式启用的 MAA 会话使用窗口位置对齐，不移动系统光标或激活前台。"""
import ctypes as C
from ctypes import wintypes as W
import threading
import time

from .background_agent import k, u, window_coordinates


class WindowPositionGesture:
    def __init__(self, agent, check):
        self.agent, self.check = agent, check
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.anchor = self.error = self.saved = None
        self.posted_down = self.posted_up = 0
        self.observations = []
        self.delivery_observations = []
        self._down_completed = None
        u.GetCursorPos.argtypes, u.GetCursorPos.restype = [C.POINTER(W.POINT)], W.BOOL
        u.GetWindowRect.argtypes, u.GetWindowRect.restype = [W.HWND, C.POINTER(W.RECT)], W.BOOL
        u.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
        u.SetWindowPos.restype = W.BOOL
        k.OpenThread.argtypes, k.OpenThread.restype = [W.DWORD, W.BOOL, W.DWORD], W.HANDLE
        k.GetThreadTimes.argtypes = [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4
        k.GetThreadTimes.restype = W.BOOL
        k.GetProcessIdOfThread.argtypes, k.GetProcessIdOfThread.restype = [W.HANDLE], W.DWORD

    def _rect(self):
        rect = W.RECT()
        if not u.GetWindowRect(self.agent.hwnd, C.byref(rect)):
            raise C.WinError(C.get_last_error())
        return rect

    def _thread_times(self):
        # 仅查询绑定窗口所属线程的CPU时间；不读内存、堆栈或其他线程。
        expected_pid = getattr(self.agent, 'pid', None)
        if expected_pid is None:
            return None
        owner = W.DWORD()
        thread = u.GetWindowThreadProcessId(self.agent.hwnd, C.byref(owner))
        if not thread or owner.value != expected_pid:
            return None
        handle = k.OpenThread(0x0800, False, thread)  # THREAD_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            if k.GetProcessIdOfThread(handle) != expected_pid:
                return None
            created, exited, kernel, user = (W.FILETIME() for _ in range(4))
            if not k.GetThreadTimes(handle, C.byref(created), C.byref(exited),
                                    C.byref(kernel), C.byref(user)):
                return None
            ticks = lambda value: value.dwLowDateTime | (value.dwHighDateTime << 32)
            return (thread, ticks(created)), ticks(kernel) + ticks(user)
        finally:
            k.CloseHandle(handle)

    def _timed_call(self, observation, stage, callback, *args):
        started = time.perf_counter()
        try:
            return callback(*args)
        finally:
            elapsed = (time.perf_counter() - started) * 1000
            row = observation['call_timing_ms'].setdefault(stage, {'calls': 0, 'total': 0.0, 'max': 0.0})
            row['calls'] += 1
            row['total'] += elapsed
            row['max'] = max(row['max'], elapsed)

    def _position(self, left, top, *, check=True, force=False, phase='align'):
        rect = self._rect()
        if not force and (rect.left, rect.top) == (left, top):
            return
        initial = rect
        observation = {'phase': phase, 'outcome': 'interrupted', 'request_accepted': False,
                       'elapsed_ms': 0.0, 'ui_thread_cpu_ms': None,
                       'samples': 0, 'position_changed': False,
                       'size_changed': False, 'final_matches_requested': (rect.left, rect.top) == (left, top),
                       'call_timing_ms': {}, 'unattributed_ms': 0.0}
        self.observations.append(observation)
        del self.observations[:-8]
        started = time.perf_counter()
        thread_before = self._timed_call(observation, 'thread_before', self._thread_times)
        try:
            # 异步跨输入队列定位，避免目标消息线程卡住整个代理；入队不代表已到位。
            if not self._timed_call(observation, 'queue', u.SetWindowPos,
                                    self.agent.hwnd, None, left, top, 0, 0, 0x4015):
                observation['outcome'] = 'request_failed'
                raise C.WinError(C.get_last_error())
            observation['request_accepted'] = True
            # Windows Python 3.12 的 monotonic 只有15.625ms精度；统一用高精度时钟。
            deadline = started + .5
            while True:
                if check:
                    self._timed_call(observation, 'check', self.check)
                rect = self._timed_call(observation, 'rect', self._rect)
                # 仅保留既有轮询的汇总，不增加查询或保存坐标；变化不等于目标已处理请求。
                observation['samples'] += 1
                observation['position_changed'] |= (rect.left, rect.top) != (initial.left, initial.top)
                observation['size_changed'] |= (rect.right - rect.left, rect.bottom - rect.top) != (
                    initial.right - initial.left, initial.bottom - initial.top)
                observation['final_matches_requested'] = (rect.left, rect.top) == (left, top)
                if time.perf_counter() >= deadline:
                    observation['outcome'] = 'timeout'
                    raise RuntimeError(
                        '窗口定位未在 500ms 内确认，拒绝继续输入 '
                        f'(phase={phase}, posted_down={self.posted_down}, posted_up={self.posted_up})')
                if observation['final_matches_requested']:
                    observation['outcome'] = 'confirmed'
                    return
                self._timed_call(observation, 'wait', time.sleep, .005)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            observation['elapsed_ms'] = round(elapsed_ms, 3)
            timings = observation['call_timing_ms']
            # Python记账、时钟调用与两次调用间的调度空隙不能误算为某个原生调用。
            observation['unattributed_ms'] = round(max(0.0, elapsed_ms - sum(
                row['total'] for row in timings.values())), 3)
            for row in timings.values():
                row['total'], row['max'] = round(row['total'], 3), round(row['max'], 3)
            thread_after = self._thread_times()
            if (thread_before is not None and thread_after is not None
                    and thread_before[0] == thread_after[0]
                    and thread_after[1] >= thread_before[1]):
                observation['ui_thread_cpu_ms'] = round((thread_after[1] - thread_before[1]) / 10000, 3)

    def _align(self):
        if self.anchor is None:
            return
        self.check()
        with window_coordinates(self.agent.hwnd):
            point, origin = W.POINT(), W.POINT()
            if not u.GetCursorPos(C.byref(point)) or not u.ClientToScreen(self.agent.hwnd, C.byref(origin)):
                raise C.WinError(C.get_last_error())
            rect = self._rect()
            left = point.x - self.anchor[0] - (origin.x - rect.left)
            top = point.y - self.anchor[1] - (origin.y - rect.top)
            self._position(left, top)

    def _track(self):
        while not self.stop.wait(.01):
            with self.lock:
                # 等锁期间主线程可能已经失败，唤醒前的停止检查不能代替锁内检查。
                if self.stop.is_set() or self.error is not None:
                    return
                try:
                    self._align()
                except Exception as error:
                    # 先公布失败再解锁，防止主线程在间隙再次定位或投递新移动。
                    self.error = error
                    self.stop.set()
                    return

    def _post(self, message, param, x, y):
        started = time.perf_counter()
        posted = False
        try:
            self.agent.post(message, param, x, y)
            posted = True
            # 只记录成功投递，不代表游戏已消费；不记录光标或窗口位置。
            self.posted_down += message == 0x201
            self.posted_up += message == 0x202
        finally:
            if message in (0x201, 0x202):
                completed = time.perf_counter()
                # 使用投递返回边界，不把请求的轨迹时长当作实际按住区间。
                since_down = (completed - self._down_completed) * 1000 if (
                    message == 0x202 and self._down_completed is not None) else None
                self.delivery_observations.append({
                    'kind': 'down' if message == 0x201 else 'up', 'posted': posted,
                    'call_ms': round((completed - started) * 1000, 3),
                    'since_down_ms': round(since_down, 3) if since_down is not None else None})
                del self.delivery_observations[:-8]
                if message == 0x201 and posted:
                    self._down_completed = completed

    def post(self, message, param, x, y):
        with self.lock:
            self.anchor = (x, y)
            try:
                if message == 0x202:
                    # 停止或跟踪失败也必须尽力向原目标抬起。
                    try:
                        if not self.error:
                            self._align()
                    finally:
                        self._post(message, param, x, y)
                else:
                    if self.error:
                        raise self.error
                    self._align()
                    self._post(message, param, x, y)
            except Exception as error:
                # 主线程与追踪线程共用致命错误；异常清理仍可通过 release 配对抬起。
                if self.error is None:
                    self.error = error
                self.stop.set()
                raise

    def release(self, message, param, x, y):
        if (message, param) != (0x202, 0):
            raise ValueError('失败清理仅允许抬起左键')
        # 停止新跟踪后仍等待在途定位退出，再经原绑定目标投递释放。
        self.stop.set()
        with self.lock:
            self.anchor = None
            # up 的定位失败时，post 的 finally 可能已成功抬起；只补未配对的释放。
            if self.posted_down and self.posted_up >= self.posted_down:
                return
            self._post(message, param, x, y)

    def __enter__(self):
        self.check()
        with window_coordinates(self.agent.hwnd):
            self.saved = self._rect()
        if not u.PostMessageW(self.agent.hwnd, 0x0006, 1, 0):
            raise C.WinError(C.get_last_error())
        self.thread = threading.Thread(target=self._track, daemon=True)
        self.thread.start()
        return self.post

    def __exit__(self, *exc):
        # 抬起消息不延后；仅在恢复窗口前留出两帧轮询时间。
        if not exc[0]:
            time.sleep(.034)
        self.stop.set()
        self.thread.join(2)
        if self.thread.is_alive():
            raise RuntimeError('窗口对齐线程未退出')
        with self.lock, window_coordinates(self.agent.hwnd):
            self.anchor = None
            self.agent.validate(require_visible=False)
            # 对齐请求可能仍在目标队列，不能因当前位置恰好是原位而省略恢复请求。
            try:
                self._position(self.saved.left, self.saved.top, check=False, force=True, phase='restore')
            except Exception as error:
                if exc[1] is not None:
                    raise RuntimeError(f'{error}; primary_error={exc[1]}') from error
                raise
        if self.error and not exc[0]:
            raise self.error
