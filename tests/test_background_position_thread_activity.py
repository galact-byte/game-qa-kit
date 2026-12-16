"""线程CPU统计只能补充诊断，不能放宽定位结果或把不可用统计记为零。"""
import ctypes as C
from ctypes import wintypes as W
import os
import time
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import mock

if os.name == 'nt':
    from gameqakit import background_gesture_position as position


@contextmanager
def owned_window():
    u = position.u
    u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                                 C.c_int, C.c_int, C.c_int, C.c_int,
                                 W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
    u.CreateWindowExW.restype = W.HWND
    u.DestroyWindow.argtypes, u.DestroyWindow.restype = [W.HWND], W.BOOL
    hwnd = u.CreateWindowExW(0x08000000, 'STATIC', '', 0, 0, 0, 1, 1, None, None, None, None)
    if not hwnd:
        raise C.WinError(C.get_last_error())
    try:
        yield position.WindowPositionGesture(SimpleNamespace(hwnd=hwnd, pid=os.getpid()), lambda: None)
    finally:
        if not u.DestroyWindow(hwnd):
            raise C.WinError(C.get_last_error())


@contextmanager
def checked_thread_handles():
    opened = []
    real_open = position.k.OpenThread
    position.k.GetHandleInformation.argtypes = [W.HANDLE, C.POINTER(W.DWORD)]
    position.k.GetHandleInformation.restype = W.BOOL

    def record(*args):
        handle = real_open(*args)
        if handle:
            opened.append(handle)
        return handle

    with mock.patch.object(position.k, 'OpenThread', side_effect=record):
        yield opened


@unittest.skipUnless(os.name == 'nt', '需要 Windows 线程CPU统计')
class PositionThreadActivityTests(unittest.TestCase):
    def observe(self, samples, *, timeout=False):
        gesture = position.WindowPositionGesture(SimpleNamespace(hwnd=0), lambda: None)
        rect = SimpleNamespace(left=0, top=0, right=100, bottom=100)
        now = .501 if timeout else .010
        clock, rect_calls = [0.0], [0]

        def read_rect():
            rect_calls[0] += 1
            if rect_calls[0] > 1:
                clock[0] = now
            return rect

        with mock.patch.object(gesture, '_thread_times', create=True, side_effect=samples), \
             mock.patch.object(gesture, '_rect', side_effect=read_rect), \
             mock.patch.object(position.u, 'SetWindowPos', return_value=True), \
             mock.patch.object(position.time, 'perf_counter', side_effect=lambda: clock[0]):
            if timeout:
                with self.assertRaisesRegex(RuntimeError, '500ms.*phase=restore'):
                    gesture._position(1, 1, force=True, phase='restore')
            else:
                gesture._position(0, 0, force=True, phase='restore')
        return gesture.observations[-1]

    def test_cpu_delta_is_reported_in_milliseconds_without_thread_identity(self):
        row = self.observe([((7, 100), 20000), ((7, 100), 120000)])
        self.assertEqual(row.get('ui_thread_cpu_ms', 'missing'), 10.0)
        self.assertEqual(row['outcome'], 'confirmed')
        self.assertNotIn('thread_id', row)

    def test_zero_cpu_remains_valid_but_does_not_rescue_position_timeout(self):
        row = self.observe([((7, 100), 20000), ((7, 100), 20000)], timeout=True)
        self.assertEqual(row.get('ui_thread_cpu_ms', 'missing'), 0.0)
        self.assertEqual(row['outcome'], 'timeout')
        self.assertFalse(row['final_matches_requested'])

    def test_unavailable_sample_is_not_claimed_as_zero_cpu(self):
        for samples in ([None, None], [None, ((7, 100), 20000)], [((7, 100), 20000), None]):
            with self.subTest(samples=samples):
                row = self.observe(samples)
                self.assertIsNone(row.get('ui_thread_cpu_ms', 'missing'))
                self.assertEqual(row['outcome'], 'confirmed')

    def test_reused_thread_id_does_not_produce_a_false_cpu_delta(self):
        row = self.observe([((7, 100), 20000), ((7, 101), 120000)])
        self.assertIsNone(row.get('ui_thread_cpu_ms', 'missing'))

    def test_counter_rollback_is_not_a_negative_cpu_measurement(self):
        row = self.observe([((7, 100), 120000), ((7, 100), 20000)])
        self.assertIsNone(row.get('ui_thread_cpu_ms', 'missing'))


@unittest.skipUnless(os.name == 'nt', '需要 Windows 原生线程句柄')
class NativeThreadActivityTests(unittest.TestCase):
    def test_native_samples_identify_same_owned_thread_and_cpu_progress(self):
        with owned_window() as gesture:
            before = gesture._thread_times()
            self.assertIsNotNone(before)
            deadline = time.perf_counter() + .060
            while time.perf_counter() < deadline:
                pass
            after = gesture._thread_times()
            self.assertIsNotNone(after)
            self.assertEqual(before[0], after[0])
            self.assertGreater(after[1], before[1])

    def assert_handle_closed(self, handle):
        flags = W.DWORD()
        self.assertFalse(position.k.GetHandleInformation(handle, C.byref(flags)),
                         '本次打开的线程句柄仍然有效')
        self.assertEqual(C.get_last_error(), 6, '必须确认 ERROR_INVALID_HANDLE')

    def test_query_failure_closes_each_opened_native_handle(self):
        with owned_window() as gesture, checked_thread_handles() as opened:
            with mock.patch.object(position.k, 'GetThreadTimes', return_value=False):
                for index in range(30):
                    self.assertIsNone(gesture._thread_times())
                    self.assertEqual(len(opened), index + 1)
                    self.assert_handle_closed(opened[-1])
            self.assertIsNotNone(gesture._thread_times())
            self.assert_handle_closed(opened[-1])

    def test_pid_mismatch_does_not_query_a_different_target(self):
        with owned_window() as gesture:
            gesture.agent.pid += 1
            with mock.patch.object(position.k, 'OpenThread', side_effect=AssertionError('错误目标')):
                self.assertIsNone(gesture._thread_times())

    def test_thread_reuse_by_another_process_is_rejected_and_handle_closed(self):
        with owned_window() as gesture, checked_thread_handles() as opened:
            with mock.patch.object(position.k, 'GetProcessIdOfThread', return_value=os.getpid()+1):
                self.assertIsNone(gesture._thread_times())
            self.assertEqual(len(opened), 1)
            self.assert_handle_closed(opened[0])


if __name__ == '__main__':
    unittest.main()
