"""定位回执应区分代理校验、原生调用与等待迟延，且不得放行迟到匹配。"""
from types import SimpleNamespace
import os
import unittest
from unittest import mock

if os.name == 'nt':
    from gameqakit import background_gesture_position as position


@unittest.skipUnless(os.name == 'nt', '需要 Windows 定位实现')
class PositionCallTimingTests(unittest.TestCase):
    def run_position(self, *, delays=None, matches=True, stop=False):
        delays = delays or {}
        clock, rect_calls = [0.0], [0]

        def advance(stage):
            clock[0] += delays.get(stage, 0)

        def check():
            advance('check')
            if stop:
                raise RuntimeError('停止闸触发')

        gesture = position.WindowPositionGesture(SimpleNamespace(hwnd=0), check)

        def rect():
            rect_calls[0] += 1
            if rect_calls[0] > 1:
                advance('rect')
            moved = matches and rect_calls[0] > 1
            return SimpleNamespace(left=10 if moved else 0, top=20 if moved else 0,
                                   right=110 if moved else 100, bottom=120 if moved else 100)

        def queue(*args):
            advance('queue')
            return True

        def thread_times():
            advance('thread_before')
            return None

        def sleep(seconds):
            clock[0] += delays.get('wait', seconds)

        with mock.patch.object(gesture, '_rect', side_effect=rect), \
             mock.patch.object(gesture, '_thread_times', side_effect=thread_times), \
             mock.patch.object(position.u, 'SetWindowPos', side_effect=queue), \
             mock.patch.object(position.time, 'perf_counter', side_effect=lambda: clock[0]), \
             mock.patch.object(position.time, 'sleep', side_effect=sleep):
            error = None
            try:
                gesture._position(10, 20, force=True)
            except RuntimeError as caught:
                error = caught
        row = gesture.observations[-1]
        self.assertIn('call_timing_ms', row, '定位回执缺少逐调用耗时，无法区分迟延来源')
        return row, error

    def test_budget_reports_separate_queue_check_rect_and_thread_sampling_time(self):
        row, error = self.run_position(delays={
            'queue': .025, 'check': .015, 'rect': .01, 'thread_before': .02})
        self.assertIsNone(error)
        self.assertEqual(row['elapsed_ms'], 70)
        self.assertEqual(row['call_timing_ms'], {
            'queue': {'calls': 1, 'total': 25, 'max': 25},
            'check': {'calls': 1, 'total': 15, 'max': 15},
            'rect': {'calls': 1, 'total': 10, 'max': 10},
            'thread_before': {'calls': 1, 'total': 20, 'max': 20}})
        self.assertEqual(row['unattributed_ms'], 0)

    def test_each_slow_stage_is_identified_and_still_rejects_late_matching_position(self):
        for stage in ('queue', 'check', 'rect', 'thread_before'):
            with self.subTest(stage=stage):
                row, error = self.run_position(delays={stage: .8})
                self.assertIsNotNone(error)
                self.assertEqual(row['outcome'], 'timeout')
                self.assertTrue(row['final_matches_requested'])
                self.assertEqual(row['call_timing_ms'][stage]['max'], 800)
                self.assertEqual(row['elapsed_ms'], 800)

    def test_oversleep_is_distinguished_from_queue_or_check_stall(self):
        row, error = self.run_position(matches=False, delays={'wait': .8})
        self.assertIsNotNone(error)
        self.assertEqual(row['call_timing_ms']['wait'], {'calls': 1, 'total': 800, 'max': 800})
        self.assertEqual(row['call_timing_ms']['queue']['max'], 0)
        self.assertEqual(row['call_timing_ms']['check']['calls'], 2)

    def test_interrupted_validation_keeps_original_error_and_its_duration(self):
        row, error = self.run_position(stop=True, delays={'check': .1})
        self.assertEqual(str(error), '停止闸触发')
        self.assertEqual(row['outcome'], 'interrupted')
        self.assertEqual(row['samples'], 0)
        self.assertEqual(row['call_timing_ms']['check']['total'], 100)


if __name__ == '__main__':
    unittest.main()
