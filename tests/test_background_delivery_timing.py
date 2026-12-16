"""投递边界计时不能把请求时长当作实际按住区间或游戏消费证明。"""
import os
from types import SimpleNamespace
import threading
import unittest
from unittest import mock

from gameqakit.background_gesture import perform_maa_gesture

if os.name == 'nt':
    from gameqakit import background_agent, background_gesture_position as position


@unittest.skipUnless(os.name == 'nt', '需要 Windows 定位实现')
class DeliveryTimingTests(unittest.TestCase):
    def run_gesture(self, *, fail_first_up=False, stop_after_down=False):
        now, sent, aligns = [0.0], [], [0]

        def native_post(message, param, x, y):
            now[0] += .002 if message == 0x201 else .003
            if message == 0x202 and fail_first_up and len(sent) == 1:
                sent.append(('failed_up', now[0]))
                raise RuntimeError('release failed')
            sent.append((message, now[0]))

        gesture = position.WindowPositionGesture(SimpleNamespace(hwnd=0, post=native_post), lambda: None)

        def align():
            aligns[0] += 1
            now[0] += .040 if aligns[0] == 1 else .280

        def check():
            if stop_after_down and sent:
                raise RuntimeError('stop requested')

        action = {'command_id': 'delivery-clock', 'events': [
            {'kind': 'down', 'x': 50, 'y': 60, 'at_ms': 0},
            {'kind': 'up', 'x': 50, 'y': 60, 'at_ms': 63}]}
        with mock.patch.object(gesture, '_align', side_effect=align), \
                mock.patch.object(position.time, 'perf_counter', side_effect=lambda: now[0]):
            result = error = None
            try:
                result = perform_maa_gesture(action, 1600, 900, gesture.post, check=check,
                    clock=lambda: now[0], wait=lambda seconds: now.__setitem__(0, now[0] + seconds))
            except RuntimeError as caught:
                error = caught
        return gesture, result, error, sent

    def test_slow_up_alignment_reports_observed_hold_instead_of_requested_63ms(self):
        gesture, result, error, sent = self.run_gesture()
        self.assertIsNone(error)
        self.assertEqual(result['duration_ms'], 63)
        self.assertEqual([row[0] for row in sent], [0x201, 0x202])
        rows = getattr(gesture, 'delivery_observations', [])
        self.assertEqual(len(rows), 2, '投递回执缺少真实按下/抬起边界，无法识别释放定位拖延')
        self.assertEqual(rows, [
            {'kind': 'down', 'posted': True, 'call_ms': 2.0, 'since_down_ms': None},
            {'kind': 'up', 'posted': True, 'call_ms': 3.0, 'since_down_ms': 346.0}])
        self.assertAlmostEqual((sent[1][1] - sent[0][1]) * 1000, 346)
        self.assertIsNone(result['game_responded'])

    def test_failed_release_retry_keeps_diagnostic_without_repeating_alignment(self):
        gesture, result, error, sent = self.run_gesture(fail_first_up=True)
        self.assertEqual(str(error), 'release failed')
        self.assertIsNone(result)
        rows = getattr(gesture, 'delivery_observations', [])
        self.assertEqual([(row['kind'], row['posted']) for row in rows],
                         [('down', True), ('up', False), ('up', True)])
        self.assertEqual([row['since_down_ms'] for row in rows], [None, 346.0, 349.0])
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))

    def test_stop_retains_release_and_does_not_wait_for_nominal_hold(self):
        gesture, result, error, sent = self.run_gesture(stop_after_down=True)
        self.assertEqual(str(error), 'stop requested')
        self.assertEqual([row[0] for row in sent], [0x201, 0x202])
        rows = getattr(gesture, 'delivery_observations', [])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]['since_down_ms'], 283.0)
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))

    def test_agent_keeps_delivery_evidence_in_cached_reply_without_replay(self):
        rows = [{'kind': 'up', 'posted': True, 'call_ms': 3.0, 'since_down_ms': 346.0}]
        positioner = mock.MagicMock()
        positioner.observations = []
        positioner.posted_down, positioner.posted_up = 1, 1
        positioner.delivery_observations = rows
        agent = object.__new__(background_agent.Agent)
        agent.cache, agent.maa_binding, agent.maa_window_position = {}, {'size': [100, 100]}, True
        agent.hwnd, agent.pid = 1, 2
        agent.stop_event = SimpleNamespace(wait=lambda seconds: None)
        agent._maa_check = lambda: None
        action = {'command_id': 'cached-delivery', 'events': [
            {'kind': 'down', 'x': 5, 'y': 6, 'at_ms': 0},
            {'kind': 'up', 'x': 5, 'y': 6, 'at_ms': 63}]}
        with mock.patch.object(position, 'WindowPositionGesture', return_value=positioner), \
                mock.patch('gameqakit.background_gesture.perform_maa_gesture', return_value={
                    'messages_posted': True, 'game_responded': None}):
            first = agent._maa_dispatch({'action': action})
            second = agent._maa_dispatch({'action': action})
        self.assertEqual(first['position_diagnostics'].get('delivery_observations'), rows)
        self.assertIs(first, second)
        self.assertEqual(positioner.__enter__.call_count, 1)

    def test_real_lock_contention_is_included_in_release_interval(self):
        gesture = position.WindowPositionGesture(
            SimpleNamespace(hwnd=0, post=lambda *args: None), lambda: None)
        locked, release = threading.Event(), threading.Event()
        failures = []

        def holder():
            try:
                with gesture.lock:
                    locked.set()
                    if not release.wait(2):
                        failures.append('lock release timed out')
            except BaseException as error:
                failures.append(str(error))

        with mock.patch.object(gesture, '_align', return_value=None):
            gesture.post(0x201, 1, 5, 6)
            worker = threading.Thread(target=holder)
            worker.start()
            self.assertTrue(locked.wait(2))
            timer = threading.Timer(.100, release.set)
            timer.start()
            try:
                gesture.post(0x202, 0, 5, 6)
            finally:
                release.set()
                worker.join(2)
                timer.cancel()
                timer.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        rows = getattr(gesture, 'delivery_observations', [])
        self.assertEqual(len(rows), 2)
        self.assertGreaterEqual(rows[-1]['since_down_ms'], 80)
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))

    def test_failed_down_does_not_claim_a_confirmed_hold_origin(self):
        gesture = position.WindowPositionGesture(SimpleNamespace(hwnd=0,
            post=lambda *args: (_ for _ in ()).throw(RuntimeError('down failed'))), lambda: None)
        with self.assertRaisesRegex(RuntimeError, 'down failed'):
            gesture._post(0x201, 1, 5, 6)
        self.assertEqual((gesture.posted_down, gesture.posted_up), (0, 0))
        self.assertEqual(gesture.delivery_observations[-1]['since_down_ms'], None)
        self.assertFalse(gesture.delivery_observations[-1]['posted'])

    def test_moves_do_not_fill_history_and_cleanup_history_is_bounded(self):
        gesture = position.WindowPositionGesture(
            SimpleNamespace(hwnd=0, post=lambda *args: None), lambda: None)
        gesture._post(0x201, 1, 5, 6)
        for index in range(20):
            gesture._post(0x200, 1, index, 6)
        self.assertEqual(len(gesture.delivery_observations), 1)
        for _ in range(20):
            gesture._post(0x202, 0, 5, 6)
        self.assertEqual(len(gesture.delivery_observations), 8)
        for row in gesture.delivery_observations:
            self.assertEqual(set(row), {'kind', 'posted', 'call_ms', 'since_down_ms'})
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 20))


if __name__ == '__main__':
    unittest.main()
