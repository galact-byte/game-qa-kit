"""Normal menu input required by fixed-scene native save/load."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from plugins.easyrpg.host import EasyRpgSupervisor


class EasyRpgStorageInputTests(unittest.TestCase):
    def host(self):
        target = SimpleNamespace(pid=42, argv=['fixture.exe'])
        channel = Mock(token=123)
        channel.exchange.return_value = {'seq': 9}
        return EasyRpgSupervisor(target, Path('.'), 'session', channel, 'a' * 64)

    def test_native_menus_declare_only_normal_directions_confirm_cancel_and_wait(self):
        host = self.host()
        self.assertEqual(set(host.state()['buttons']), {'right', 'left', 'up', 'down', 'ok', 'cancel'})
        self.assertEqual(set(host.actions), {'move', 'confirm', 'cancel', 'wait'})

    def test_each_normal_button_is_sent_to_the_target_for_both_consumption_and_release(self):
        for button, number in [('right', 1), ('left', 2), ('up', 3), ('down', 4), ('ok', 5), ('cancel', 6)]:
            with self.subTest(button=button):
                host = self.host()
                payload = dict(action='move', direction=button, duration_ms=50)
                if button in ('ok', 'cancel'):
                    payload = dict(action='confirm' if button == 'ok' else 'cancel', duration_ms=50)
                host.active = dict(request={'payload': payload}, keyed=True, release=False)
                host.send('down', 'down')
                host.channel.exchange.assert_called_once_with(kind=2, lease_ms=1500, button=number)
                host.channel.exchange.reset_mock()
                host.send('up', 'up')
                host.channel.exchange.assert_called_once_with(kind=3, lease_ms=1500)
                host.target_state = dict(held=number)
                self.assertEqual(host.state()['held'], [button])

    def test_menu_and_title_frames_keep_the_watchdog_alive_after_valid_map_start(self):
        host = self.host()
        host.ui_seq = 20
        host.observer = dict(hwnd=99, ready=True)
        host.channel.exchange.return_value = dict(session=123, pid=42, frame=21, render_frame=21, ready=0, held=0)
        host.observe()
        self.assertEqual(host.ui_seq, 21)

    def test_rendered_transition_heartbeat_is_independent_from_logic_frame(self):
        host = self.host()
        host.ui_seq = 200
        host.observer = dict(hwnd=99, ready=True)
        host.channel.exchange.return_value = dict(session=123, pid=42, frame=20,
                                                   render_frame=201, ready=0, held=0)
        host.observe()
        self.assertEqual(host.ui_seq, 201)
        self.assertEqual(host.state()['target_frame'], 20)
        self.assertFalse(host.observer['ready'])
        host.channel.exchange.return_value['render_frame'] = 202
        host.observe()
        self.assertEqual(host.ui_seq, 202)

    def test_transition_does_not_start_an_action_capture(self):
        host = self.host()
        host.active = dict(request={'payload': {'action': 'cancel'}}, error='')
        host.target_state = dict(ready=0)
        with patch('gameqakit.duration_host.Supervisor.progress') as progress:
            host.progress()
            progress.assert_not_called()
            host.target_state['ready'] = 2
            host.progress()
            progress.assert_called_once_with()

    def test_transition_disables_idle_capture_until_a_stable_scene_is_presented(self):
        host = self.host()
        host.ui_seq = 20
        host.observer = dict(hwnd=99, ready=True)
        snapshot = dict(session=123, pid=42, frame=21, render_frame=21, ready=0, held=0)
        host.channel.exchange.return_value = snapshot
        host.observe()
        self.assertFalse(host.observer['ready'])
        snapshot['ready'] = 2
        host.observe()
        self.assertTrue(host.observer['ready'])

    def test_stable_non_map_scene_cannot_approve_initial_startup(self):
        host = self.host()
        host.target.windows = lambda: [dict(client=(512, 384), hwnd=99)]
        host.channel.exchange.return_value = dict(session=123, pid=42, frame=21, render_frame=21, ready=2, held=0)
        host.observe()
        self.assertFalse(host.observer.get('ready'))
        self.assertEqual(host.ui_seq, 0)

    def test_invalid_target_button_cannot_be_reported_as_a_valid_hold(self):
        host = self.host()
        host.target_state = dict(held=77)
        with self.assertRaises(ValueError):
            host.state()
