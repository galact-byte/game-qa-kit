"""失败清理必须配对释放，不再进入可能阻塞的窗口定位。"""
import os
from types import SimpleNamespace
import unittest
from unittest import mock

from gameqakit.background_gesture import perform_maa_gesture

if os.name == 'nt':
    from gameqakit import background_agent, background_gesture_position as position


@unittest.skipUnless(os.name == 'nt', '需要 Windows 定位实现')
class ReleaseCleanupTests(unittest.TestCase):
    def dispatch(self, *, stop_after_down=False, fail_first_up=False):
        now, sent, aligns = [0.0], [], []
        agent = object.__new__(background_agent.Agent)
        agent.cache, agent.maa_binding = {}, {'size': [1600, 900]}
        agent.maa_window_position, agent.hwnd, agent.pid = True, 0, 2

        def native_post(message, param, x, y):
            now[0] += .002 if message == 0x201 else .003
            if message == 0x202 and fail_first_up and len(sent) == 1:
                sent.append(('failed_up', now[0]))
                raise RuntimeError('release failed')
            sent.append((message, now[0]))

        def check():
            if stop_after_down and sent:
                raise RuntimeError('stop requested')

        agent.post, agent._maa_check = native_post, check
        agent.stop_event = SimpleNamespace(wait=lambda seconds: now.__setitem__(0, now[0]+seconds))
        gesture = position.WindowPositionGesture(agent, check)

        def align():
            aligns.append(now[0])
            if len(aligns) == 1:
                now[0] += .014
            elif len(aligns) == 2:
                now[0] += .501
                if not fail_first_up:
                    raise RuntimeError('窗口定位未在 500ms 内确认')
            else:
                now[0] += .128

        action = {'command_id': 'cleanup-trace', 'events': [
            {'kind': 'down', 'x': 50, 'y': 60, 'at_ms': 0},
            {'kind': 'up', 'x': 50, 'y': 60, 'at_ms': 63}]}
        with mock.patch.object(position, 'WindowPositionGesture', return_value=gesture), \
                mock.patch.object(type(gesture), '__enter__', return_value=gesture.post), \
                mock.patch.object(type(gesture), '__exit__', return_value=False), \
                mock.patch.object(gesture, '_align', side_effect=align), \
                mock.patch('gameqakit.background_gesture.perform_maa_gesture',
                           side_effect=lambda *args, **kwargs: perform_maa_gesture(
                               *args, clock=lambda: now[0], **kwargs)), \
                mock.patch.object(position.time, 'perf_counter', side_effect=lambda: now[0]):
            reply = agent._maa_dispatch({'action': action})
            before_replay = list(sent)
            if stop_after_down:
                with self.assertRaisesRegex(RuntimeError, 'stop requested'):
                    agent._maa_dispatch({'action': action})
            else:
                self.assertEqual(reply, agent._maa_dispatch({'action': action}))
            self.assertEqual(before_replay, sent, '同编号重读不得重发输入或清理')
        return reply, gesture, sent, aligns

    def test_alignment_timeout_cleanup_does_not_start_another_alignment(self):
        reply, gesture, sent, aligns = self.dispatch()
        self.assertIn('窗口定位未在 500ms 内确认', reply['error'])
        self.assertEqual([row[0] for row in sent], [0x201, 0x202],
                         'up定位失败时finally已抬起，清理不得重复投递')
        self.assertEqual(len(aligns), 2)
        self.assertTrue(gesture.stop.is_set())
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))

    def test_stop_after_down_cleanup_does_not_align_or_wait_for_nominal_hold(self):
        reply, gesture, sent, aligns = self.dispatch(stop_after_down=True)
        self.assertEqual(reply['error'], 'stop requested')
        self.assertEqual([row[0] for row in sent], [0x201, 0x202])
        self.assertLessEqual((sent[1][1]-sent[0][1])*1000, 5,
                             '停止后的清理抬起仍被窗口定位阻塞')
        self.assertEqual(len(aligns), 1)
        self.assertTrue(gesture.stop.is_set())

    def test_failed_native_up_cleanup_does_not_reenter_alignment(self):
        reply, gesture, sent, aligns = self.dispatch(fail_first_up=True)
        self.assertEqual(reply['error'], 'release failed')
        self.assertEqual([row[0] for row in sent], [0x201, 'failed_up', 0x202])
        self.assertLessEqual((sent[-1][1]-sent[-2][1])*1000, 5)
        self.assertEqual(len(aligns), 2)
        rows = reply['position_diagnostics']['delivery_observations']
        self.assertEqual([(row['kind'], row['posted']) for row in rows],
                         [('down', True), ('up', False), ('up', True)])

    def test_cleanup_cannot_be_used_to_press(self):
        native_post = mock.Mock()
        agent = SimpleNamespace(post=native_post)
        gesture = position.WindowPositionGesture(agent, lambda: None)
        with self.assertRaisesRegex(ValueError, '仅允许抬起'):
            gesture.release(0x201, 1, 20, 20)
        self.assertFalse(gesture.stop.is_set())
        native_post.assert_not_called()

    def test_cleanup_preserves_native_release_failure(self):
        agent = SimpleNamespace(post=mock.Mock(side_effect=RuntimeError('绑定身份失效')))
        gesture = position.WindowPositionGesture(agent, lambda: None)
        gesture.anchor = (20, 20)
        with mock.patch.object(gesture, '_align') as align:
            with self.assertRaisesRegex(RuntimeError, '绑定身份失效'):
                gesture.release(0x202, 0, 20, 20)
        align.assert_not_called()
        self.assertTrue(gesture.stop.is_set())
        self.assertIsNone(gesture.anchor)
        self.assertEqual(0, gesture.posted_up)
        self.assertFalse(gesture.delivery_observations[-1]['posted'])


if __name__ == '__main__':
    unittest.main()
