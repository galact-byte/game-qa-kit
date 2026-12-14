"""固定自写场景通过原生输入保存／读取，并核对精确登记的场景摘要。"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from PIL import Image

from gameqakit.sessions import read_json
from gameqakit.win32 import _pid_path
from plugins.godot import prepare
from tests import test_godot_bridge as bridge_tests


class GodotStorageRegistrationTests(unittest.TestCase):
    def test_default_registered_pack_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'fixture.pck'
            bridge_tests.fixture_pack(path)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), prepare.PACK_SHA256)

    def test_storage_pack_matches_the_exact_registered_build(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'fixture.pck'
            bridge_tests.fixture_pack(path, native_opengl=True, storage_probe=True)
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), prepare.STORAGE_PACK_SHA256)


@unittest.skipUnless(os.name == 'nt' and bridge_tests.RUNTIME, '需 Windows 与登记 Godot 运行时')
class GodotStorageTests(unittest.TestCase):
    setUp = bridge_tests.GodotBridgeTests.setUp
    until = bridge_tests.GodotBridgeTests.until
    fixture = bridge_tests.GodotBridgeTests.fixture

    def start(self, session='storage-first'):
        bridge_tests.GodotBridgeTests.start(self, storage_probe=True, bridge_session=session)
        state = self.client.status()
        self.assertTrue(state['connected'], state)
        self.assertEqual((state['session_id'], state['paused'], state['held']), (session, True, []))
        self.client.resume(command_id='resume-' + session)
        return state

    def action(self, ident, direction, *, frames=2):
        result = self.client.action('move', direction=direction, frames=frames, command_id=ident)
        self.assertTrue(result['consumed'], result)
        state = self.client.status()
        self.assertEqual(state['held'], [])
        self.assertEqual(state['session_id'], self.current_session)
        for name in ('right_pressed', 'left_pressed', 'up_pressed', 'down_pressed'):
            self.assertFalse(self.fixture().get(name, False), name)
        return result

    def begin(self, session='storage-first'):
        self.current_session = session
        return self.start(session)

    def check_x(self, receipt, expected):
        self.assertEqual(self.fixture()['x'], expected)
        with Image.open(receipt['screenshot']) as image:
            self.assertEqual(image.getpixel((expected + 5, 105))[:3], (255, 128, 32))
            self.assertNotEqual(image.getpixel((expected - 1, 105))[:3], (255, 128, 32))

    def save_path(self):
        path = Path(self.fixture()['user_data_dir']) / 'progress.json'
        self.assertTrue(path.resolve().is_relative_to(self.root.resolve()))
        return path

    def finish(self, checks):
        self.client.pause()
        pause_id = read_json(self.directory / 'pause.json')['id']
        self.until(lambda: (state := self.client.status()).get('paused') is True
                   and state.get('pause_id') == pause_id and state.get('held') == [])
        native = self.until(lambda: value if 'user_data_dir' in (value := self.fixture()) else None)
        save = Path(native['user_data_dir']) / 'progress.json'
        self.assertTrue(save.resolve().is_relative_to(self.root.resolve()))
        pid = self.host.pid
        self.host.close()
        self.assertFalse(_pid_path(pid))
        checks.update(pid=pid, exited=True, session=self.current_session,
                      save_path=str(save), native=native)
        if save.exists():
            shutil.copy2(save, self.root / 'saved-progress.json')
            checks['save_sha256'] = hashlib.sha256(save.read_bytes()).hexdigest()
        (self.root / 'storage-checks.json').write_text(json.dumps(checks, indent=2), encoding='utf-8')

    def check_telemetry_publication_recovery(self, blocked_name):
        blocked = self.root / blocked_name
        blocked.mkdir()
        bridge_tests.GodotBridgeTests.start(self, storage_probe=True)
        before = self.client.status()['frame']
        self.until(lambda: self.client.status()['frame'] > before + 3)
        self.assertTrue(blocked.is_dir())
        blocked.rmdir()
        self.until(lambda: self.fixture().get('x') == 60)
        self.client.resume(command_id='resume-after-publication-failure')
        result = self.client.action('move', direction='right', frames=2, command_id='continue-after-failure')
        self.assertTrue(result['consumed'], result)
        self.check_x(result, 68)
        self.assertEqual(self.client.status()['held'], [])

    def test_telemetry_open_failure_keeps_bridge_alive_and_retries(self):
        self.check_telemetry_publication_recovery('fixture-state.json.part')

    def test_telemetry_rename_failure_keeps_bridge_alive_and_retries(self):
        self.check_telemetry_publication_recovery('fixture-state.json')

    def test_normal_input_restores_position_and_overwrites_save(self):
        self.begin()
        self.action('position-100', 'right', frames=10)
        saved = self.action('save-100', 'up')
        self.assertEqual(self.fixture().get('storage_result'), 'saved')
        self.check_x(saved, 100)
        self.assertEqual(read_json(self.save_path()), {'version': 1, 'x': 100})
        self.action('position-140', 'right', frames=10)
        loaded = self.action('load-100', 'down')
        self.assertEqual(self.fixture()['storage_result'], 'loaded')
        self.check_x(loaded, 100)
        self.action('position-120', 'right', frames=5)
        self.action('save-120', 'up')
        self.assertEqual(read_json(self.save_path()), {'version': 1, 'x': 120})
        self.action('position-80', 'left', frames=10)
        loaded_again = self.action('load-120', 'down')
        self.check_x(loaded_again, 120)
        self.action('continue-128', 'right', frames=2)
        self.assertEqual(self.fixture()['x'], 128)
        self.assertEqual((self.fixture()['saves'], self.fixture()['loads']), (2, 2))
        self.finish({'kind': 'same-process', 'saved_positions': [100, 120], 'continued_x': 128})

    def test_new_bridge_session_loads_only_progress_and_accepts_next_move(self):
        first = self.begin()
        self.action('position-100', 'right', frames=10)
        self.action('save-first', 'up')
        self.assertEqual(self.fixture().get('storage_result'), 'saved')
        save = self.save_path()
        before = save.read_bytes()
        first_pid = self.host.pid
        first_directory = self.directory
        self.host.close()
        self.assertFalse(_pid_path(first_pid))
        first_state = read_json(first_directory / 'status.json')
        self.directory = self.root / 'second-bridge'
        self.directory.mkdir()
        second = self.begin('storage-second')
        self.assertNotEqual(first['session_id'], second['session_id'])
        self.assertNotEqual(first_pid, self.host.pid)
        self.assertEqual(self.fixture()['x'], 60)
        self.assertEqual(list((self.directory / 'results').glob('save-first.json')), [])
        loaded = self.action('load-second', 'down')
        self.assertEqual(self.fixture()['storage_result'], 'loaded')
        self.check_x(loaded, 100)
        self.assertTrue(Path(loaded['screenshot']).is_relative_to(self.directory))
        self.assertEqual(save.read_bytes(), before)
        self.assertEqual(read_json(first_directory / 'status.json'), first_state)
        self.action('continue-second', 'right', frames=2)
        self.assertEqual(self.fixture()['x'], 108)
        self.finish({'kind': 'new-session', 'first_pid': first_pid, 'first_exited': True,
                     'first_session': first['session_id'], 'continued_x': 108})

    def test_missing_and_invalid_save_leave_gameplay_usable(self):
        self.begin()
        missing = self.action('missing-save', 'down')
        self.assertEqual(self.fixture().get('storage_result'), 'missing')
        self.check_x(missing, 60)
        self.assertFalse(self.save_path().exists())
        invalid = ('{', '[]', '{"version":2,"x":100}', '{"version":1,"x":"100"}',
                   '{"version":1}', '{"version":1,"x":null}')
        for index, body in enumerate(invalid):
            self.save_path().write_text(body, encoding='utf-8')
            rejected = self.action('invalid-' + str(index), 'down')
            self.assertEqual(self.fixture()['storage_result'], 'invalid', body)
            self.check_x(rejected, 60)
        self.action('continue-after-invalid', 'right', frames=2)
        self.action('replace-invalid', 'up')
        self.assertEqual(self.fixture()['storage_result'], 'saved')
        self.assertEqual(read_json(self.save_path()), {'version': 1, 'x': 68})
        self.finish({'kind': 'missing-invalid', 'invalid_cases': len(invalid), 'continued_x': 68})
