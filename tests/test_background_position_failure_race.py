"""追踪失败必须先在锁内公布，异常抬起不得因同一错误重复投递。"""
import os
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

if os.name == 'nt':
    from gameqakit import background_gesture_position as position
    from gameqakit.background_gesture import perform_maa_gesture


class ExitBarrierLock:
    """在追踪线程释放锁后暂停，稳定放大消费者可进入的真实调度窗口。"""
    def __init__(self):
        self.lock = threading.RLock()
        self.released = threading.Event()
        self.resume = threading.Event()

    def __enter__(self):
        self.lock.acquire()
        return self

    def __exit__(self, *exc):
        self.lock.release()
        if threading.current_thread().name == 'failure-race-tracker':
            self.released.set()
            if not self.resume.wait(3):
                raise RuntimeError('test scheduler barrier expired')


class QueuedTrackerLock:
    """让已通过停止检查的追踪线程阻塞在主线程仍持有的锁上。"""
    def __init__(self):
        self.lock = threading.RLock()
        self.waiting = threading.Event()

    def __enter__(self):
        if threading.current_thread().name == 'queued-main-failure-tracker':
            self.waiting.set()
        self.lock.acquire()
        return self

    def __exit__(self, *exc):
        self.lock.release()


@unittest.skipUnless(os.name == 'nt', '需要 Windows 定位实现')
class PositionFailureRaceTests(unittest.TestCase):
    def _assert_main_failure_stops_waiting_tracker(self, message):
        sent = []
        gesture = position.WindowPositionGesture(
            SimpleNamespace(post=lambda *args: sent.append(args)), lambda: None)
        gesture.lock = QueuedTrackerLock()
        failure = RuntimeError('窗口定位未在 500ms 内确认')
        with mock.patch.object(gesture, '_align', side_effect=[
                failure, RuntimeError('unexpected tracking retry')]) as align:
            tracker = threading.Thread(target=gesture._track, name='queued-main-failure-tracker')
            try:
                with gesture.lock:
                    tracker.start()
                    self.assertTrue(gesture.lock.waiting.wait(3), '追踪线程未进入排队窗口')
                    with self.assertRaises(RuntimeError) as caught:
                        gesture.post(message, 0 if message == 0x202 else 1, 20, 30)
                tracker.join(3)
                self.assertFalse(tracker.is_alive(), '主线程定位失败后追踪线程未退出')
                self.assertIs(caught.exception, failure)
                self.assertIs(gesture.error, failure, '必须保留主线程原错误，不能被追踪重试覆盖')
                self.assertTrue(gesture.stop.is_set(), '主线程失败没有停止后续追踪')
                self.assertEqual(align.call_count, 1, '已经排队的追踪线程在主线程失败后再次定位')
                expected = [(0x202, 0, 20, 30)] if message == 0x202 else []
                self.assertEqual(sent, expected, '定位失败后只允许配对抬起，不允许下压或移动')
                with self.assertRaises(RuntimeError) as later:
                    gesture.post(0x200, 1, 40, 50)
                self.assertIs(later.exception, failure)
                self.assertEqual(sent, expected)
            finally:
                gesture.stop.set()
                tracker.join(3)

    def test_main_down_alignment_failure_stops_already_queued_tracker(self):
        self._assert_main_failure_stops_waiting_tracker(0x201)

    def test_main_move_alignment_failure_stops_already_queued_tracker(self):
        self._assert_main_failure_stops_waiting_tracker(0x200)

    def test_main_up_alignment_failure_stops_tracker_but_still_posts_release(self):
        self._assert_main_failure_stops_waiting_tracker(0x202)

    def test_tracker_timeout_is_visible_before_another_move_can_acquire_lock(self):
        sent = []
        agent = SimpleNamespace(post=lambda *args: sent.append(args))
        gesture = position.WindowPositionGesture(agent, lambda: None)
        barrier = ExitBarrierLock()
        gesture.lock = barrier
        failure = RuntimeError('窗口定位未在 500ms 内确认')
        # 第一次定位失败；第二次返回用于暴露错误发布前误发移动的缺陷。
        with mock.patch.object(gesture, '_align', side_effect=[failure, None]) as align:
            tracker = threading.Thread(target=gesture._track, name='failure-race-tracker')
            tracker.start()
            caught = None
            try:
                self.assertTrue(barrier.released.wait(3), '追踪线程未到达真实解锁边界')
                try:
                    gesture.post(0x200, 1, 20, 30)
                except RuntimeError as error:
                    caught = error
            finally:
                gesture.stop.set()
                barrier.resume.set()
                tracker.join(3)
            self.assertFalse(tracker.is_alive())
            self.assertIs(caught, failure, '主线程在追踪失败后仍未收到原错误')
            self.assertEqual(sent, [], '追踪超时后不得再定位或投递新移动')
            self.assertEqual(align.call_count, 1, '同一追踪错误又进入了第二次定位')

    def test_up_already_posted_in_finally_is_not_posted_again_by_cleanup(self):
        sent = []
        agent = SimpleNamespace(post=lambda *args: sent.append(args))
        gesture = position.WindowPositionGesture(agent, lambda: None)
        action = {'command_id': 'up-alignment-failed', 'events': [
            {'kind': 'down', 'x': 20, 'y': 30, 'at_ms': 0},
            {'kind': 'up', 'x': 20, 'y': 30, 'at_ms': 0}]}
        failure = RuntimeError('窗口定位未在 500ms 内确认')
        with mock.patch.object(gesture, '_align', side_effect=[None, failure]):
            with self.assertRaisesRegex(RuntimeError, '500ms'):
                perform_maa_gesture(action, 100, 100, gesture.post, release=gesture.release)
        self.assertEqual([row[0] for row in sent], [0x201, 0x202],
                         '抬起定位虽失败，finally已成功抬起时不能重复发送')
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))
        self.assertTrue(gesture.stop.is_set())

    def test_native_up_failure_still_gets_one_cleanup_attempt(self):
        sent = []
        def native_post(message, *args):
            sent.append(message)
            if sent == [0x201, 0x202]:
                raise RuntimeError('native up failed')
        gesture = position.WindowPositionGesture(SimpleNamespace(post=native_post), lambda: None)
        action = {'command_id': 'up-native-failed', 'events': [
            {'kind': 'down', 'x': 20, 'y': 30, 'at_ms': 0},
            {'kind': 'up', 'x': 20, 'y': 30, 'at_ms': 0}]}
        with mock.patch.object(gesture, '_align'):
            with self.assertRaisesRegex(RuntimeError, 'native up failed'):
                perform_maa_gesture(action, 100, 100, gesture.post, release=gesture.release)
        self.assertEqual(sent, [0x201, 0x202, 0x202])
        self.assertEqual((gesture.posted_down, gesture.posted_up), (1, 1))


if __name__ == '__main__':
    unittest.main()
