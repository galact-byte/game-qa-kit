"""专用手势的时间原点必须是按下投递，而非窗口定位开始。"""
import inspect
import time
import unittest

from gameqakit.background_gesture import perform_maa_gesture


class GestureTimingTests(unittest.TestCase):
    def test_default_clock_can_resolve_millisecond_offsets(self):
        clock = inspect.signature(perform_maa_gesture).parameters['clock'].default
        info = time.get_clock_info(clock.__name__)
        self.assertTrue(info.monotonic)
        self.assertFalse(info.adjustable)
        self.assertLessEqual(info.resolution, .001, '轨迹以整数毫秒调度，默认时钟须能分辨毫秒')

    def test_positioning_before_down_does_not_shorten_requested_hold(self):
        for alignment_ms in (0, 20, 120, 400):
            with self.subTest(alignment_ms=alignment_ms):
                now = [0.0]
                sent = []

                def post(message, param, x, y):
                    if message == 0x201:
                        now[0] += alignment_ms / 1000
                    sent.append((message, round(now[0] * 1000)))

                def wait(seconds):
                    now[0] += seconds

                result = perform_maa_gesture(
                    {'command_id': 'timing-click', 'events': [
                        {'kind': 'down', 'x': 50, 'y': 60, 'at_ms': 0},
                        {'kind': 'up', 'x': 50, 'y': 60, 'at_ms': 63}]},
                    1600, 900, post, clock=lambda: now[0], wait=wait)
                self.assertEqual(sent, [(0x201, alignment_ms), (0x202, alignment_ms + 63)])
                self.assertTrue(result['messages_posted'])
                self.assertIsNone(result['game_responded'])

    def test_drag_offsets_start_after_down_is_posted(self):
        now = [0.0]
        sent = []

        def post(message, param, x, y):
            if message == 0x201:
                now[0] += .120
            sent.append((message, x, y, round(now[0] * 1000)))

        def wait(seconds):
            now[0] += seconds

        perform_maa_gesture(
            {'command_id': 'timing-drag', 'events': [
                {'kind': 'down', 'x': 50, 'y': 60, 'at_ms': 0},
                {'kind': 'move', 'x': 80, 'y': 90, 'at_ms': 20},
                {'kind': 'up', 'x': 100, 'y': 120, 'at_ms': 63}]},
            1600, 900, post, clock=lambda: now[0], wait=wait)
        self.assertEqual(sent, [(0x201, 50, 60, 120), (0x200, 80, 90, 140),
                                (0x202, 100, 120, 183)])

    def test_stop_after_slow_down_releases_immediately_without_finishing_hold(self):
        now = [0.0]
        sent = []

        def post(message, param, x, y):
            if message == 0x201:
                now[0] += .120
            sent.append((message, round(now[0] * 1000)))

        def check():
            if now[0] >= .120:
                raise RuntimeError('stop requested')

        with self.assertRaisesRegex(RuntimeError, 'stop requested'):
            perform_maa_gesture(
                {'command_id': 'timing-stop', 'events': [
                    {'kind': 'down', 'x': 50, 'y': 60, 'at_ms': 0},
                    {'kind': 'up', 'x': 50, 'y': 60, 'at_ms': 63}]},
                1600, 900, post, check=check, clock=lambda: now[0],
                wait=lambda seconds: self.fail('停止后不应继续等待'))
        self.assertEqual(sent, [(0x201, 120), (0x202, 120)])


if __name__ == '__main__':
    unittest.main()
