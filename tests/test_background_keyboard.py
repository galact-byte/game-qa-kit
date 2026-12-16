"""后台受限键盘和区域验证的协议与真实消息回归。"""
import unittest
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from gameqakit import background as b


class KeyboardPolicyTests(unittest.TestCase):
    def test_navigation_key_has_paired_messages_and_not_a_consumption_claim(self):
        messages = []
        result = b.perform_action({'kind': 'key', 'key': 'left'}, 100, 100,
                                  lambda *args: self.fail('不得发送鼠标消息'),
                                  post_key=lambda *args: messages.append(args), sleep=lambda _: None)
        self.assertEqual(messages, [(0x100, 0x25), (0x101, 0x25)])
        self.assertTrue(result['messages_posted'])
        self.assertIsNone(result['game_responded'])

    def test_failed_keydown_still_attempts_release(self):
        messages = []
        def post(*args):
            messages.append(args)
            if args[0] == 0x100:
                raise OSError('目标退出')
        with self.assertRaises(OSError):
            b.perform_action({'kind': 'key', 'key': 'enter'}, 100, 100, None,
                             post_key=post, sleep=lambda _: None)
        self.assertEqual(messages, [(0x100, 13), (0x101, 13)])

    def test_bmp_text_posts_utf16_without_enter_or_mouse(self):
        messages = []
        result = b.perform_action({'kind': 'text', 'text': '中A'}, 100, 100, None,
                                  post_key=lambda *args: messages.append(args), sleep=lambda _: None)
        self.assertEqual(messages, [(0x102, 0x4e2d), (0x102, 65)])
        self.assertNotIn('text', result)
        self.assertIsNone(result['game_responded'])

    def test_invalid_keyboard_payloads_rejected_before_any_input(self):
        for action in ({'kind': 'key', 'key': 'ctrl'}, {'kind': 'key', 'key': 'a'},
                       {'kind': 'key', 'key': 'left', 'cx': 1},
                       {'kind': 'text', 'text': ''}, {'kind': 'text', 'text': 'a\nb'},
                       {'kind': 'text', 'text': '\x00'}, {'kind': 'text', 'text': '\ud800'}, {'kind': 'text', 'text': '中😀'},
                       {'kind': 'text', 'text': 'a' * 129}, {'kind': 'text', 'text': 3},
                       {'kind': 'text', 'text': 'a', 'key': 'enter'}):
            with self.subTest(action=repr(action)), self.assertRaises(ValueError):
                b.validate_action(action, 100, 100)

    def test_regions_must_fit_client_and_have_integer_positive_size(self):
        for region in ([0, 0, 0, 10], [-1, 0, 10, 10], [0, 0, 101, 10],
                       [0, 0, 10], [True, 0, 10, 10], 'all'):
            with self.subTest(region=region), self.assertRaises(ValueError):
                b.validate_action({'kind': 'click', 'cx': 1, 'cy': 1,
                                   'verify_region': region}, 100, 100)
        valid = b.validate_action({'kind': 'key', 'key': 'tab',
                                  'verify_region': [10, 20, 30, 40]}, 100, 100)
        self.assertEqual(valid['verify_region'], [10, 20, 30, 40])

    def test_mcp_accepts_key_without_mouse_coordinates_and_region_capture(self):
        from gameqakit import mcp_server as m
        schema = m.TOOLS['background_input'][1]
        self.assertNotIn('cx', schema['required'])
        self.assertIn('key', schema['properties']['kind']['enum'])
        self.assertIn('text', schema['properties']['kind']['enum'])
        self.assertIn('region', m.TOOLS['background_capture'][1]['properties'])


@unittest.skipUnless(os.name == 'nt' and importlib.util.find_spec('PySide6'), '需要 Windows 和已装 PySide6')
class QtBackgroundIntegrationTests(unittest.TestCase):
    def setUp(self):
        if not os.environ.get('GAMEQAKIT_DESKTOP_NAME'):
            self.skipTest('Qt 实机检查只在独立诊断桌面运行')
        from gameqakit.desktop import DesktopProcess
        self.temp = tempfile.TemporaryDirectory(prefix='owned-qt-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = Path(__file__).resolve().parents[1]
        self.fixture = DesktopProcess([sys.executable, '-B', str(source / 'tests/background_qt_fixture.py'),
                                       str(self.root)], cwd=source, isolated_desktop=False,
                                      env={'QT_QPA_PLATFORM': 'windows'})
        self.fixture.__enter__()
        self.addCleanup(self.fixture.close)
        self.fixture.run()
        self.until(lambda: (self.root / 'target.json').exists())
        target = json.loads((self.root / 'target.json').read_text(encoding='utf-8'))
        self.regions = target['regions']
        self.manager = b.Manager()
        self.addCleanup(self.manager.close)
        self.manager.start(target['hwnd'], target['pid'], elevate=False)
        self.until(lambda: self.manager.status().get('ready'))

    def until(self, check):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            try:
                if check():
                    return
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(.03)
        self.fail('自写 Qt 实际状态等待超时')

    def state(self):
        return json.loads((self.root / 'state.json').read_text(encoding='utf-8'))

    def test_qt_click_is_consumed_and_crop_verification_deduplicates(self):
        from PIL import Image
        action = {'kind': 'click', 'cx': 60, 'cy': 40, 'command_id': 'qt-nav',
                  'verify_region': self.regions['navigation']}
        receipt = self.manager.input(action)
        self.assertEqual(receipt['verification']['status'], 'changed')
        self.assertIsNone(receipt['game_responded'])
        self.assertFalse(receipt['verification']['application_response_confirmed'])
        self.until(lambda: self.state()['clicks'] == 1)
        self.assertEqual(receipt, self.manager.input(action))
        self.assertEqual(self.state()['clicks'], 1)
        shot = self.manager.capture(self.root / 'crop.png', region=self.regions['navigation'])
        self.assertEqual(shot['size'], self.regions['navigation'][2:])
        self.assertEqual(shot['coordinate_space'], 'target_client_pixels')
        self.assertEqual(shot['image_to_client'], {'scale': [1, 1], 'offset': self.regions['navigation'][:2]})
        with Image.open(shot['out']) as image:
            self.assertEqual(image.size, tuple(self.regions['navigation'][2:]))
        self.assertEqual(receipt['backend_version'], self.manager.status()['backend_version'])

    def test_qt_literal_text_and_backspace_are_consumed_without_activation(self):
        # 整组在非输入桌面运行；fixture 自行选择内部编辑控件，不为真实应用设焦点。
        action = {'kind': 'text', 'text': '中A', 'command_id': 'qt-text',
                  'verify_region': self.regions['text']}
        receipt = self.manager.input(action)
        self.until(lambda: self.state()['text'] == '中A')
        self.assertEqual(receipt['verification']['status'], 'changed')
        self.assertEqual(self.manager.input(action), receipt)
        self.assertEqual(self.state()['text'], '中A')
        self.manager.input({'kind': 'key', 'key': 'backspace', 'command_id': 'qt-backspace'})
        self.until(lambda: self.state()['text'] == '中')
        with self.assertRaisesRegex(RuntimeError, 'BMP'):
            self.manager.input({'kind': 'text', 'text': 'A😀', 'command_id': 'qt-non-bmp'})
        self.assertEqual(self.state()['text'], '中')

    def test_failed_after_capture_retains_delivery_and_never_replays(self):
        from unittest import mock
        from gameqakit import background_agent as native
        target = json.loads((self.root / 'target.json').read_text(encoding='utf-8'))
        agent = native.Agent(target['hwnd'], target['pid'], os.getpid())
        self.addCleanup(agent.close)
        self.addCleanup(agent.release)
        action = {'kind': 'click', 'cx': 60, 'cy': 40, 'command_id': 'capture-failure',
                  'verify_region': self.regions['navigation']}
        before = agent.capture_png(action['verify_region'])
        with mock.patch.object(agent, 'capture_png', side_effect=[before, OSError('after-capture-failed')]):
            receipt = agent.dispatch({'op': 'input', 'action': action})
        self.assertTrue(receipt['messages_posted'])
        self.assertEqual(receipt['verification']['status'], 'capture_failed')
        self.assertIsNone(receipt['game_responded'])
        self.assertEqual(agent.dispatch({'op': 'input', 'action': action}), receipt)
        self.until(lambda: self.state()['clicks'] == 1)
        time.sleep(.1)
        self.assertEqual(self.state()['clicks'], 1)

    def test_unchanged_region_does_not_claim_response_and_invalid_crop_cannot_click(self):
        receipt = self.manager.input({'kind': 'click', 'cx': 330, 'cy': 200,
                                     'command_id': 'noop', 'verify_region': self.regions['navigation']})
        self.assertEqual(receipt['verification']['status'], 'unchanged')
        self.assertIsNone(receipt['game_responded'])
        with self.assertRaises(RuntimeError):
            self.manager.input({'kind': 'click', 'cx': 60, 'cy': 40,
                                'command_id': 'invalid-region', 'verify_region': [0, 0, 999, 10]})
        time.sleep(.1)
        self.assertEqual(self.state()['clicks'], 0)
