"""定位诊断保留观察事实，不记录坐标，不改变原定位预算和错误文本。"""
import ctypes as C
from ctypes import wintypes as W
import os
from types import SimpleNamespace
import unittest
from unittest import mock


@unittest.skipUnless(os.name == 'nt', '需要 Windows 定位实现')
class PositionDiagnosticTests(unittest.TestCase):
    def run_position(self, positions, *, accepted=True, interrupted=False):
        from gameqakit.background_gesture_position import WindowPositionGesture, u
        gesture = WindowPositionGesture(SimpleNamespace(hwnd=1), lambda: None)
        clock = [0.0]
        rows = iter(positions)
        last = positions[-1]

        def rect(hwnd, pointer):
            nonlocal last
            last = next(rows, last)
            value = C.cast(pointer, C.POINTER(W.RECT)).contents
            value.left, value.top, value.right, value.bottom = last
            return True

        def sleep(seconds):
            clock[0] += .1

        if interrupted:
            gesture.check = lambda: (_ for _ in ()).throw(RuntimeError('停止闸触发'))
        error = None
        with mock.patch.object(u, 'GetWindowRect', side_effect=rect), \
                mock.patch.object(u, 'SetWindowPos', return_value=accepted), \
                mock.patch('gameqakit.background_gesture_position.time.monotonic', side_effect=lambda: clock[0]), \
                mock.patch('gameqakit.background_gesture_position.time.perf_counter', side_effect=lambda: clock[0]), \
                mock.patch('gameqakit.background_gesture_position.time.sleep', side_effect=sleep):
            try:
                gesture._position(20, 30)
            except (RuntimeError, OSError) as caught:
                error = caught
        self.assertIsInstance(getattr(gesture, 'observations', None), list,
                              '定位观察摘要尚未实现')
        return gesture, error

    def assert_private(self, row):
        self.assertEqual(set(row), {'phase', 'outcome', 'request_accepted', 'elapsed_ms', 'samples',
                                    'position_changed', 'size_changed', 'final_matches_requested',
                                    'ui_thread_cpu_ms', 'call_timing_ms', 'unattributed_ms'})
        self.assertLessEqual(set(row['call_timing_ms']), {'thread_before', 'queue', 'check', 'rect', 'wait'})
        for stage in row['call_timing_ms'].values():
            self.assertEqual(set(stage), {'calls', 'total', 'max'})
            self.assertGreaterEqual(stage['calls'], 1)
            self.assertGreaterEqual(stage['total'], stage['max'])
        self.assertGreaterEqual(row['unattributed_ms'], 0)
        for key in ('request_accepted', 'position_changed', 'size_changed', 'final_matches_requested'):
            self.assertIs(type(row[key]), bool)

    def test_confirmed_after_intermediate_position_reports_observation_not_coordinates(self):
        gesture, error = self.run_position([(0, 0, 100, 80), (0, 0, 100, 80),
                                           (10, 10, 110, 90), (20, 30, 120, 110)])
        self.assertIsNone(error)
        self.assertEqual(len(gesture.observations), 1)
        row = gesture.observations[0]
        self.assert_private(row)
        self.assertEqual((row['outcome'], row['samples'], row['elapsed_ms']), ('confirmed', 3, 200.0))
        self.assertTrue(row['position_changed'])
        self.assertTrue(row['final_matches_requested'])
        self.assertFalse(row['size_changed'])

    def test_unchanged_timeout_keeps_guard_and_original_error(self):
        gesture, error = self.run_position([(0, 0, 100, 80)])
        self.assertEqual(str(error), '窗口定位未在 500ms 内确认，拒绝继续输入 '
                                    '(phase=align, posted_down=0, posted_up=0)')
        row = gesture.observations[0]
        self.assert_private(row)
        self.assertEqual((row['outcome'], row['elapsed_ms']), ('timeout', 500.0))
        self.assertTrue(row['request_accepted'])
        self.assertFalse(row['position_changed'])
        self.assertFalse(row['final_matches_requested'])
        self.assertEqual((gesture.posted_down, gesture.posted_up), (0, 0))

    def test_changed_but_off_target_is_not_misreported_as_unprocessed(self):
        gesture, error = self.run_position([(0, 0, 100, 80), (10, 10, 111, 90)])
        self.assertIsInstance(error, RuntimeError)
        row = gesture.observations[0]
        self.assert_private(row)
        self.assertEqual(row['outcome'], 'timeout')
        self.assertTrue(row['position_changed'])
        self.assertTrue(row['size_changed'])
        self.assertFalse(row['final_matches_requested'])

    def test_stop_during_polling_is_interrupted_not_timeout(self):
        gesture, error = self.run_position([(0, 0, 100, 80)], interrupted=True)
        self.assertEqual(str(error), '停止闸触发')
        self.assertEqual(gesture.observations[0]['outcome'], 'interrupted')
        self.assertEqual(gesture.observations[0]['samples'], 0)

    def test_request_failure_is_not_called_accepted_or_timeout(self):
        gesture, error = self.run_position([(0, 0, 100, 80)], accepted=False)
        self.assertIsInstance(error, OSError)
        self.assertEqual(gesture.observations[0]['outcome'], 'request_failed')
        self.assertFalse(gesture.observations[0]['request_accepted'])
        self.assertEqual(gesture.observations[0]['samples'], 0)

    def test_already_aligned_does_not_grow_history(self):
        gesture, error = self.run_position([(20, 30, 120, 110)])
        self.assertIsNone(error)
        self.assertEqual(gesture.observations, [])

    def test_observation_history_is_bounded(self):
        gesture, error = self.run_position([(0, 0, 100, 80)])
        self.assertIsInstance(error, RuntimeError)
        from gameqakit.background_gesture_position import u
        with mock.patch.object(u, 'SetWindowPos', return_value=False), \
                mock.patch.object(gesture, '_rect', return_value=W.RECT(0, 0, 100, 80)):
            for _ in range(20):
                with self.assertRaises(OSError):
                    gesture._position(20, 30)
        self.assertEqual(len(gesture.observations), 8)

    def test_client_keeps_diagnostic_payload_without_changing_error_text(self):
        from gameqakit.background import Manager
        from gameqakit import background_agent
        diagnostic = {'observations': [], 'posted_down': 0, 'posted_up': 1}
        manager = Manager()
        manager.handle = 1
        with mock.patch.object(background_agent, 'alive', return_value=True), \
                mock.patch.object(background_agent, 'request', return_value={
                    'error': '原错误', 'position_diagnostics': diagnostic}):
            with self.assertRaises(RuntimeError) as raised:
                manager.maa_gesture({'command_id': 'failed'})
        self.assertEqual(str(raised.exception), '原错误')
        self.assertEqual(getattr(raised.exception, 'position_diagnostics', None), diagnostic)


if __name__ == '__main__':
    unittest.main()
