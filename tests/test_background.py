"""后台窗口工具的协议、拒绝路径及真实 Win32 消息集成测试。"""
import importlib
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

BASE = Path(__file__).resolve().parents[1]


def module():
    if not (BASE / 'gameqakit/background.py').is_file():
        raise AssertionError('尚未实现独立后台窗口通路')
    return importlib.import_module('gameqakit.background')


class BackgroundPolicyTests(unittest.TestCase):
    def test_invalid_coordinates_timing_and_unknown_operations_rejected(self):
        b = module()
        for values in ({'kind': 'click', 'cx': -1, 'cy': 1},
                       {'kind': 'click', 'cx': 1280, 'cy': 1},
                       {'kind': 'click', 'cx': True, 'cy': 1},
                       {'kind': 'click', 'cx': 1, 'cy': 1, 'interval_ms': 599},
                       {'kind': 'click', 'cx': 1, 'cy': 1, 'hold_ms': 599},
                       {'kind': 'click', 'cx': 1, 'cy': 1, 'hold_ms': 20000},
                       {'kind': 'drag', 'cx': 1, 'cy': 1, 'end_cx': 5, 'end_cy': -1},
                       {'kind': 'wheel', 'cx': 1, 'cy': 1, 'delta': 0},
                       {'kind': 'shell', 'command': 'ignored'},
                       {'kind': 'click', 'cx': 1, 'cy': 1, 'hwnd': 999}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                b.validate_action(values, 1280, 720)

    def test_click_releases_even_if_intermediate_operation_fails(self):
        b = module()
        calls = []
        def post(message, wparam, x, y):
            calls.append((message, wparam, x, y))
            if len(calls) == 3:
                raise OSError('模拟拖动中的投递失败')
        with self.assertRaises(OSError):
            b.perform_action({'kind': 'drag', 'cx': 3, 'cy': 4, 'end_cx': 40,
                              'end_cy': 50, 'steps': 3}, 100, 100, post, sleep=lambda _: None)
        self.assertEqual(calls[-1][0], 0x202)
        self.assertEqual(calls[-1][1], 0)

    def test_drag_sends_segments_without_global_input_and_wheel_keeps_client_point(self):
        b = module()
        calls, waits = [], []
        result = b.perform_action({'kind': 'drag', 'cx': 1, 'cy': 2, 'end_cx': 31,
                                  'end_cy': 32, 'steps': 3}, 100, 100,
                                  lambda *row: calls.append(row), sleep=waits.append)
        self.assertTrue(result['messages_posted'])
        self.assertIsNone(result['game_responded'])
        self.assertEqual([row[0] for row in calls], [0x200, 0x201, 0x200, 0x200, 0x200, 0x202])
        self.assertEqual(calls[-1][2:], (31, 32))
        self.assertTrue(all(wait >= .6 for wait in waits))

    def test_mcp_background_tools_do_not_require_profile_and_gate_side_effects(self):
        from gameqakit import mcp_server as m
        required = {'background_start', 'background_status', 'background_capture', 'background_input', 'background_stop'}
        self.assertTrue(required.issubset(m.TOOLS), 'MCP 尚未暴露后台窗口工具')
        with mock.patch.object(m, 'P', side_effect=AssertionError('不得加载 profile')):
            with mock.patch.object(m._BACKGROUND, 'start', return_value={'ok': True}) as start:
                m.handle('tools/call', {'name': 'background_start', 'arguments': {'hwnd': 123, 'pid': 456, 'confirm': True}})
                start.assert_called_once()
        for name in ('background_start', 'background_input'):
            with self.assertRaisesRegex(ValueError, 'confirm'):
                m.handle('tools/call', {'name': name, 'arguments': {}})


@unittest.skipUnless(os.name == 'nt', '需要 Windows 进程句柄')
class BackgroundStartupDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.b = module()
        from gameqakit import background_agent
        self.native = background_agent
        self.manager = self.b.Manager()
        self.addCleanup(self.manager.close)

    def failed_start(self):
        # 只绕过客户端窗口预检；真实代理仍执行进程检查并拒绝不存在的目标。
        with mock.patch.object(self.native, 'check_window', return_value=(1, 1)):
            self.manager.start(1, 4294967295, elevate=False)
        end = time.monotonic() + 10
        while time.monotonic() < end:
            state = self.manager.status()
            if not state['running']:
                return state
            time.sleep(.03)
        self.fail('初始化失败的代理未退出')

    def test_failed_initialization_reports_error_and_retains_it_after_stop(self):
        state = self.failed_start()
        self.assertFalse(state['ready'])
        self.assertNotEqual(state.get('exit_code', 0), 0)
        self.assertIn('OSError', state.get('error', ''))
        self.assertEqual(state.get('pid'), 4294967295)
        self.assertEqual(state, self.manager.status())
        self.manager.stop()
        self.assertEqual(state, self.manager.status())

    def test_status_reports_exit_when_agent_dies_during_request(self):
        state = self.failed_start()
        self.manager.last_exit = None
        with mock.patch.object(self.native, 'alive', side_effect=[True, False]), \
                mock.patch.object(self.manager, '_request', side_effect=TimeoutError('pipe closed')):
            raced = self.manager.status()
        self.assertEqual(raced, state)

    def test_exit_code_read_failure_is_reported_and_retained(self):
        self.failed_start()
        self.manager.last_exit = None
        with mock.patch.object(self.native, 'exit_code', side_effect=OSError('exit-code-unavailable')):
            state = self.manager.status()
        self.assertFalse(state['running'])
        self.assertIn('exit-code-unavailable', state.get('error', ''))
        self.assertNotIn('exit_code', state)
        self.manager.stop()
        self.assertEqual(state, self.manager.status())

    def test_exit_without_stderr_still_reports_code_and_reason(self):
        import subprocess
        import sys
        child = subprocess.Popen([sys.executable, '-B', '-c', 'raise SystemExit(7)'])
        self.addCleanup(child.wait)
        handle = self.native.process(child.pid)
        child.wait(timeout=5)
        self.manager.handle = handle
        self.manager.agent_pid = child.pid
        self.manager.target = (1, 123)
        state = self.manager.status()
        self.assertEqual(state.get('exit_code'), 7)
        self.assertTrue(state.get('error'))
        self.assertEqual(state.get('agent_pid'), child.pid)

    def test_sid_rejection_survives_real_agent_process_exit(self):
        import subprocess
        import sys
        popen = subprocess.Popen
        script = ('import sys;from unittest import mock;'
                  'from gameqakit import background_agent as n;'
                  'sys.argv=["background_agent",*sys.argv[1:]];'
                  'p=mock.patch.object(n,"user_sid",side_effect=["S-1-5-21-1","S-1-5-21-2"]);'
                  'p.start();n.main()')
        with mock.patch.object(self.native, 'check_window', return_value=(1, 1)), \
                mock.patch.object(self.native.subprocess, 'Popen', side_effect=lambda argv, **kw:
                                  popen([sys.executable, '-B', '-X', 'utf8', '-c', script,
                                         *argv[argv.index('--pipe'):]], **kw)):
            self.manager.start(1, os.getpid(), elevate=False)
        end = time.monotonic() + 10
        while self.native.alive(self.manager.handle) and time.monotonic() < end:
            time.sleep(.03)
        state = self.manager.status()
        self.assertFalse(state['running'])
        self.assertEqual(state.get('exit_code'), 1)
        self.assertIn('只允许同用户的启动进程和目标游戏', state.get('error', ''))

    def test_large_stderr_is_drained_and_only_tail_is_retained(self):
        import subprocess
        import sys
        popen = subprocess.Popen
        script = 'import sys;sys.stderr.write("x" * 131072 + "\\nRuntimeError: tail-marker\\n");sys.exit(9)'
        with mock.patch.object(self.native.subprocess, 'Popen',
                               side_effect=lambda argv, **kw: popen([sys.executable, '-B', '-c', script], **kw)):
            state = self.failed_start()
        self.assertEqual(state.get('exit_code'), 9)
        self.assertIn('RuntimeError: tail-marker', state.get('error', ''))
        self.assertLessEqual(len(state['error'].encode('utf-8')), 17000)

    def test_stop_reaps_popen_after_native_exit_before_popen_signal(self):
        child = mock.Mock()
        child.poll.return_value = None
        self.manager.child = child
        self.manager.stop()
        child.wait.assert_called_once_with(timeout=2)
        self.assertIsNone(self.manager.child)

    def test_stop_retains_popen_if_reaping_times_out(self):
        import subprocess
        child = mock.Mock()
        child.poll.return_value = None
        child.wait.side_effect = subprocess.TimeoutExpired('owned-agent', 2)
        self.manager.child = child
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                self.manager.stop()
            self.assertIs(self.manager.child, child)
        finally:
            self.manager.child = None

    def test_fresh_manager_is_idle_without_failure(self):
        self.assertEqual(self.manager.status(), {'running': False, 'ready': False})

    def test_sid_mismatch_still_rejects_before_window_access(self):
        with mock.patch.object(self.native, 'user_sid', side_effect=['S-1-5-21-1', 'S-1-5-21-2']), \
                mock.patch.object(self.native, 'check_window', side_effect=AssertionError('不应访问窗口')):
            with self.assertRaisesRegex(RuntimeError, '同用户'):
                self.native.Agent(1, os.getpid(), os.getpid())


@unittest.skipUnless(os.name == 'nt', '需要 Windows 窗口消息')
class BackgroundIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.b = module()
        from gameqakit.desktop import DesktopProcess
        import sys
        self.temp = tempfile.TemporaryDirectory(prefix='gameqa-background-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = DesktopProcess([sys.executable, '-B', str(BASE / 'tests/background_fixture.py'),
                                       str(self.root / 'target.json')], cwd=BASE, isolated_desktop=False)
        self.fixture.__enter__()
        self.addCleanup(self.fixture.close)
        self.fixture.run()
        self.until(lambda: (self.root / 'target.json').exists())
        import json
        self.target = json.loads((self.root / 'target.json').read_text(encoding='utf-8'))
        self.manager = self.b.Manager()
        self.addCleanup(self.manager.close)
        self.manager.start(self.target['hwnd'], self.target['pid'], elevate=False)
        self.until(lambda: self.manager.status().get('ready'))

    def until(self, predicate, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if predicate():
                return
            time.sleep(.03)
        self.fail('后台通路等待超时')

    def test_restart_clears_previous_startup_failure(self):
        from gameqakit import background_agent as native
        self.manager.stop()
        with mock.patch.object(native, 'check_window', return_value=(1, 1)):
            self.manager.start(1, 4294967295, elevate=False)
        self.until(lambda: not self.manager.status()['running'])
        self.assertTrue(self.manager.status().get('error'))
        self.manager.start(self.target['hwnd'], self.target['pid'], elevate=False)
        self.until(lambda: self.manager.status().get('ready'))
        state = self.manager.status()
        self.assertNotIn('error', state)
        self.manager.stop()
        state = self.manager.status()
        self.assertEqual(state.get('exit_code'), 0)
        self.assertNotIn('error', state)

    def test_capture_preserves_full_dpi_aware_client_pixels(self):
        result = self.manager.capture(self.root / 'dpi.png')
        self.assertEqual(result['size'], self.target['size'])
        self.assertEqual(result['coordinate_space'], 'target_client_pixels')
        self.assertEqual(result['image_to_client'], {'scale': [1, 1], 'offset': [0, 0]})
        self.assertEqual(self.manager.status()['size'], self.target['size'])

    def test_long_press_wheel_drag_and_dedup_are_consumed_at_requested_points(self):
        import json
        self.manager.input({'kind': 'click', 'cx': 80, 'cy': 90, 'hold_ms': 800, 'command_id': 'hold'})
        self.manager.input({'kind': 'wheel', 'cx': 120, 'cy': 130, 'delta': -120, 'command_id': 'wheel'})
        self.manager.input({'kind': 'drag', 'cx': 10, 'cy': 20, 'end_cx': 90, 'end_cy': 100,
                            'steps': 2, 'command_id': 'drag'})
        self.manager.input({'kind': 'click', 'cx': 80, 'cy': 90, 'hold_ms': 800, 'command_id': 'hold'})
        with self.assertRaisesRegex(RuntimeError, 'command_id'):
            self.manager.input({'kind': 'click', 'cx': 81, 'cy': 90, 'hold_ms': 800, 'command_id': 'hold'})
        path = self.root / 'target.jsonl'
        self.until(lambda: len(path.read_text(encoding='utf-8').splitlines()) >= 10)
        events = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        presses = [e for e in events if e['message'] == 0x201]
        releases = [e for e in events if e['message'] == 0x202]
        self.assertEqual(len(presses), 2)
        self.assertEqual(len(releases), 2)
        # 测入队间隔；繁忙目标可能延迟消费按下，不能以处理时间代替投递时间。
        def queued_interval(later, earlier):
            return ((later['queued_time_ms'] - earlier['queued_time_ms']) & 0xffffffff) / 1000
        self.assertGreaterEqual(queued_interval(releases[0], presses[0]), .75)
        self.assertEqual(releases[-1]['point'], [90, 100])
        wheel = [e for e in events if e['message'] == 0x20A]
        self.assertEqual(wheel[0]['point'], [120, 130])
        self.assertEqual((wheel[0]['wparam'] >> 16) & 0xffff, 65416)
        drag_moves = [e for e in events if e['message'] == 0x200 and e['wparam'] == 1]
        self.assertEqual([e['point'] for e in drag_moves], [[50, 60], [90, 100]])
        self.assertGreaterEqual(queued_interval(releases[-1], drag_moves[-1]), .55)

    def test_minimized_target_is_rejected_without_restore(self):
        from gameqakit import win32
        win32.user32.ShowWindow(self.target['hwnd'], 7)
        self.until(lambda: bool(win32.user32.IsIconic(self.target['hwnd'])))
        with self.assertRaisesRegex(RuntimeError, '最小化'):
            self.manager.capture(self.root / 'minimized.png')
        self.assertFalse(self.manager.status()['ready'])
        self.assertTrue(win32.user32.IsIconic(self.target['hwnd']))

    def test_hidden_target_is_rejected_before_start_without_showing_it(self):
        from gameqakit import win32
        self.manager.stop()
        win32.user32.ShowWindow(self.target['hwnd'], 0)
        self.until(lambda: not win32.user32.IsWindowVisible(self.target['hwnd']))
        with self.assertRaisesRegex(RuntimeError, '隐藏|不可见'):
            self.manager.start(self.target['hwnd'], self.target['pid'], elevate=False)
        self.assertFalse(win32.user32.IsWindowVisible(self.target['hwnd']))
        self.assertFalse(self.manager.status()['running'])

    def test_target_hidden_after_start_cannot_receive_new_input(self):
        from gameqakit import win32
        win32.user32.ShowWindow(self.target['hwnd'], 0)
        self.until(lambda: not win32.user32.IsWindowVisible(self.target['hwnd']))
        with self.assertRaisesRegex(RuntimeError, '隐藏|不可见'):
            self.manager.input({'kind': 'click', 'cx': 50, 'cy': 60,
                                'command_id': 'hidden-click'})
        self.assertFalse((self.root / 'target.jsonl').exists())
        self.assertFalse(win32.user32.IsWindowVisible(self.target['hwnd']))

    def test_target_hidden_after_start_cannot_supply_observation(self):
        from PIL import Image
        from gameqakit import background_agent as native, win32
        agent = native.Agent(self.target['hwnd'], self.target['pid'], os.getpid())
        self.addCleanup(agent.close)
        win32.user32.ShowWindow(self.target['hwnd'], 0)
        self.until(lambda: not win32.user32.IsWindowVisible(self.target['hwnd']))
        # 截图系统可能返回非空旧表面；目标状态检查不能依赖它恰好产生黑帧。
        with Image.new('RGB', tuple(self.target['size']), '#228844') as stale:
            with mock.patch.object(win32, 'grab_image', return_value=stale):
                with self.assertRaisesRegex(RuntimeError, '隐藏|不可见'):
                    agent.capture_png()
        self.assertFalse(win32.user32.IsWindowVisible(self.target['hwnd']))

    def test_hiding_target_does_not_prevent_paired_mouse_and_key_release(self):
        import json
        from gameqakit import background_agent as native, win32
        agent = native.Agent(self.target['hwnd'], self.target['pid'], os.getpid())
        self.addCleanup(agent.close)
        self.addCleanup(agent.release)
        agent.post(0x201, 1, 50, 60)
        agent.post_key(0x100, 37)
        win32.user32.ShowWindow(self.target['hwnd'], 0)
        self.until(lambda: not win32.user32.IsWindowVisible(self.target['hwnd']))
        with self.assertRaisesRegex(RuntimeError, '隐藏|不可见'):
            agent.post(0x201, 1, 10, 20)
        with self.assertRaisesRegex(RuntimeError, '隐藏|不可见'):
            agent.post_key(0x100, 39)
        self.assertEqual(agent.point, (50, 60))
        self.assertEqual(agent.held_keys, {37})
        agent.release()
        path = self.root / 'target.jsonl'
        def released():
            if not path.exists():
                return False
            events = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
            return any(e['message'] == 0x202 for e in events) and any(
                e['message'] == 0x101 and e['wparam'] == 37 for e in events)
        self.until(released)
        self.assertFalse(agent.held)
        self.assertEqual(agent.held_keys, set())
        self.assertFalse(win32.user32.IsWindowVisible(self.target['hwnd']))

    def test_parent_exit_reaps_agent_without_terminating_target(self):
        import subprocess
        import sys
        import json
        from gameqakit import background_agent as native
        code = '''import sys, json, time
from pathlib import Path
from gameqakit.background import Manager
m = Manager()
started = m.start(int(sys.argv[1]), int(sys.argv[2]), elevate=False)
deadline = time.monotonic() + 5
while time.monotonic() < deadline:
    status = m.status()
    if status.get('ready') or not status.get('running'):
        break
    time.sleep(.03)
if not status.get('ready'):
    raise RuntimeError('测试代理未就绪：' + json.dumps(status))
assert status['agent_pid'] == started['agent_pid']
info = Path(sys.argv[3])
temporary = info.with_suffix('.tmp')
temporary.write_text(json.dumps(status), encoding='utf-8')
temporary.replace(info)
while not Path(sys.argv[4]).is_file():
    if time.monotonic() >= deadline:
        raise TimeoutError('测试父进程未取得代理句柄')
    time.sleep(.01)
'''
        info = self.root / 'child-status.json'
        release = self.root / 'allow-parent-exit'
        child = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.target['hwnd']),
                                  str(self.target['pid']), str(info), str(release)], cwd=BASE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        def cleanup():
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=8)
        self.addCleanup(cleanup)
        self.until(lambda: info.is_file() or child.poll() is not None)
        if not info.is_file():
            self.fail('测试父进程提前退出：' + repr(child.communicate(timeout=8)))
        status = json.loads(info.read_text(encoding='utf-8'))
        self.assertTrue(status['ready'], status)
        self.assertEqual(status['pid'], self.target['pid'])
        # 在父进程退出前固定代理身份，避免成功回收后再打开已失效 PID 的竞争。
        handle = native.process(status['agent_pid'])
        try:
            release.touch()
            _, stderr = child.communicate(timeout=8)
            self.assertEqual(child.returncode, 0, stderr)
            self.until(lambda: not native.alive(handle))
            self.assertTrue(self.fixture.alive())
        finally:
            native.k.CloseHandle(handle)

    def test_rejects_other_process_using_same_pipe_and_survives(self):
        import subprocess
        import sys
        code = ('from gameqakit.background_agent import request; '
                'import sys; '
                'request(sys.argv[1],int(sys.argv[2]),{"op":"status"})')
        child = subprocess.run([sys.executable, '-B', '-c', code, self.manager.pipe,
                                str(self.manager.agent_pid)], cwd=BASE, capture_output=True, timeout=8)
        self.assertNotEqual(child.returncode, 0)
        self.assertTrue(self.manager.status()['ready'])

    def test_target_exit_fails_closed_and_stops_agent(self):
        self.fixture.close()
        self.until(lambda: not self.manager.status().get('running'))
        with self.assertRaises(RuntimeError):
            self.manager.input({'kind': 'click', 'cx': 1, 'cy': 1, 'command_id': 'dead'})
