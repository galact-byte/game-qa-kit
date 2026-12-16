"""验证定位预算按高精度时钟计算，既不提前拒绝也不接受迟到结果。"""
import math
import unittest
from types import SimpleNamespace
from unittest import mock

from gameqakit import background_gesture_position as position


class PositionDeadlineTests(unittest.TestCase):
    def run_position(self, *, ready_at, queue_seconds=0.0):
        clock = [0.0]
        gesture = position.WindowPositionGesture(SimpleNamespace(hwnd=0), lambda: None)

        def rect():
            moved = clock[0] >= ready_at
            return SimpleNamespace(left=10 if moved else 0, top=20 if moved else 0,
                                   right=110 if moved else 100, bottom=120 if moved else 100)

        def queue(*args):
            clock[0] += queue_seconds
            return True

        def sleep(seconds):
            clock[0] = round(clock[0] + seconds, 9)

        # Python 3.12 的 Windows monotonic 使用 15.625ms 的 GetTickCount64。
        coarse_clock = lambda: 900 + math.floor((clock[0] + .014) * 64) / 64
        with mock.patch.object(gesture, '_rect', side_effect=rect), \
             mock.patch.object(position.u, 'SetWindowPos', side_effect=queue), \
             mock.patch.object(position.time, 'perf_counter', side_effect=lambda: clock[0]), \
             mock.patch.object(position.time, 'monotonic', side_effect=coarse_clock), \
             mock.patch.object(position.time, 'sleep', side_effect=sleep):
            error = None
            try:
                gesture._position(10, 20, force=True, phase='restore')
            except RuntimeError as caught:
                error = caught
        return gesture.observations[-1], error

    def test_coarse_clock_must_not_reject_position_confirmed_at_495ms(self):
        row, error = self.run_position(ready_at=.495)
        self.assertIsNone(error, '不足500ms时不应因粗粒度时钟提前拒绝')
        self.assertEqual(row['outcome'], 'confirmed')
        self.assertEqual(row['elapsed_ms'], 495)

    def test_position_first_observed_after_500ms_remains_rejected(self):
        row, error = self.run_position(ready_at=.505, queue_seconds=.505)
        self.assertIsNotNone(error)
        self.assertEqual(row['outcome'], 'timeout')
        self.assertTrue(row['final_matches_requested'])

    def test_native_queue_time_counts_toward_same_500ms_budget(self):
        row, error = self.run_position(ready_at=.505, queue_seconds=.510)
        self.assertIsNotNone(error, '入队调用迟到后即使原位匹配也不能放行')
        self.assertEqual(row['outcome'], 'timeout')
        self.assertEqual(row['elapsed_ms'], 510)

    def test_confirmation_exactly_at_deadline_is_not_accepted(self):
        row, error = self.run_position(ready_at=.500)
        self.assertIsNotNone(error)
        self.assertEqual(row['outcome'], 'timeout')
        self.assertEqual(row['elapsed_ms'], 500)


if __name__ == '__main__':
    unittest.main()
