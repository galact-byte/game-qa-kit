"""固定 Flash 场景经真实 MCP 保存、原生导入并在新身份下读档。"""
import json
import os
from pathlib import Path
import shutil
import unittest
from urllib.parse import urlsplit

from PIL import Image

from gameqakit.admission import file_digest
from gameqakit.sessions import read_json
from tests import test_flash_managed as managed
from tests.native_input_mcp import until


@unittest.skipUnless(os.name == 'nt' and managed.EDGE, '需精确登记的 Edge 构建')
class FlashManagedStorageTests(unittest.TestCase):
    setUp = managed.FlashManagedTests.setUp
    connect = managed.FlashManagedTests.connect
    prepare = managed.FlashManagedTests.prepare
    start = managed.FlashManagedTests.start
    wait_state = managed.FlashManagedTests.wait_state
    assert_reaped = managed.FlashManagedTests.assert_reaped

    def rpc(self, client, name, **arguments):
        if name in ('game_prepare', 'game_start', 'game_stop'):
            arguments['request_id'] = self.destination.name + '-' + arguments['request_id']
        return managed.FlashManagedTests.rpc(self, client, name, **arguments)

    def ready(self, client, imported=None):
        plan = self.prepare(client)
        if imported:
            shutil.copyfile(imported, self.save())
        self.start(client, plan)
        state = self.wait_state(client, 'ready_paused')
        self.assertEqual((state['paused'], state['held']), (True, []))
        self.rpc(client, 'game_bind', directory=str(self.bridge), session_id=state['session_id'], confirm=True)
        self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resume', confirm=True)
        return state

    def save(self):
        root = self.destination / 'data'
        root.mkdir(exist_ok=True)
        return root / 'gameqa-progress.sol'

    def action(self, client, ident, direction):
        result = self.rpc(client, 'control_action', directory=str(self.bridge), action='move',
                          direction=direction, duration_ms=400, command_id=ident, confirm=True)
        self.assertTrue(result['press_consumed'] and result['release_consumed'], result)
        self.assertEqual(result['held'], [])
        self.assertEqual(file_digest(result['screenshot']), result['screenshot_sha256'])
        with Image.open(result['screenshot']) as image:
            image = image.convert('RGB')
            progress = [x for x in (40, 128, 216) if image.getpixel((x + 4, 164)) == (64, 160, 255)]
            status = [x for x in (16, 40, 64, 88, 112, 136) if image.getpixel((x + 4, 204)) == (170, 100, 240)]
            self.assertEqual(len(progress), 1)
            self.assertEqual(len(status), 1)
            self.assertEqual(image.getpixel((20, 224)), (250, 220, 64))
        self.assertEqual(result['storage_x'], progress[0])
        self.assertEqual(result['storage_result'], status[0])
        return progress[0], status[0]

    def stop(self, client):
        self.rpc(client, 'game_stop', directory=str(self.destination), request_id='stop', confirm=True)
        state = self.wait_state(client, 'stopped')
        for name in ('target_exited', 'release_confirmed', 'source_unchanged', 'runtime_source_unchanged'):
            self.assertTrue(state[name], state)
        return state

    def test_normal_save_load_overwrite_and_pause_rejects_save(self):
        with self.connect() as client:
            ready = self.ready(client)
            self.assertEqual(self.action(client, 'advance', 'right'), (128, 16))
            self.assertEqual(self.action(client, 'save', 'up'), (128, 40))
            original = self.save().read_bytes()
            self.assertEqual(len(original), 50)
            self.rpc(client, 'control_pause', directory=str(self.bridge))
            until(lambda: self.rpc(client, 'control_status', directory=str(self.bridge))['paused'])
            self.rpc(client, 'control_action', directory=str(self.bridge), action='move', direction='up',
                     duration_ms=400, command_id='paused-save', confirm=True, expect_error=True)
            self.assertEqual(self.save().read_bytes(), original)
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='after-pause', confirm=True)
            self.assertEqual(self.action(client, 'advance-again', 'right'), (216, 40))
            self.assertEqual(self.action(client, 'load', 'down'), (128, 64))
            self.assertEqual(self.action(client, 'continue', 'right'), (216, 64))
            self.assertEqual(self.action(client, 'overwrite', 'up'), (216, 40))
            self.assertNotEqual(self.save().read_bytes(), original)
            self.action(client, 'wrap', 'right')
            self.assertEqual(self.action(client, 'reload', 'down'), (216, 64))
            self.stop(client)
        self.assert_reaped(ready, client)

    def test_new_private_session_imports_only_native_sol_then_loads_and_continues(self):
        with self.connect() as first:
            old = self.ready(first)
            self.action(first, 'first-advance', 'right')
            self.action(first, 'first-save', 'up')
            saved = self.save()
            digest = file_digest(saved)
            self.stop(first)
        self.assert_reaped(old, first)
        old_status = (self.bridge / 'status.json').read_bytes()
        old_bridge = self.bridge
        self.destination = self.root / 'second-session'
        self.bridge = self.destination / 'bridge'
        client_root = self.root / 'second-client'
        client_root.mkdir()
        with self.connect(client_root) as second:
            ready = self.ready(second, saved)
            self.assertNotEqual(ready['session_id'], old['session_id'])
            self.assertNotEqual(ready['pid'], old['pid'])
            self.assertFalse(old['native_save_imported'])
            self.assertTrue(ready['native_save_imported'])
            self.assertNotEqual(urlsplit(ready['storage_origin']).port, urlsplit(old['storage_origin']).port)
            self.assertNotEqual(urlsplit(ready['storage_origin']).path, urlsplit(old['storage_origin']).path)
            self.assertEqual(self.action(second, 'native-load', 'down'), (128, 64))
            self.assertEqual(self.action(second, 'native-continue', 'right'), (216, 64))
            self.assertEqual(file_digest(saved), digest)
            self.assertEqual(file_digest(self.save()), digest)
            self.assertEqual((old_bridge / 'status.json').read_bytes(), old_status)
            self.assertFalse((self.bridge / 'results/first-save.json').exists())
            self.stop(second)
            (self.root / 'transfer-checks.json').write_text(json.dumps(dict(
                old_session=old['session_id'], new_session=ready['session_id'], old_pid=old['pid'],
                new_pid=ready['pid'], old_origin=old['storage_origin'], new_origin=ready['storage_origin'],
                sol_sha256=digest, native_import=True,
                old_bridge_unchanged=True, profile_shared=False)), 'utf-8')
        self.assert_reaped(ready, second)

    def test_invalid_owned_sol_refuses_start_without_connecting(self):
        with self.connect() as client:
            plan = self.prepare(client)
            self.save().write_bytes(b'not-a-native-save')
            self.start(client, plan)
            ended = self.wait_state(client, 'failed')
            self.assertTrue(ended['target_exited'])
            self.assertFalse((self.bridge / 'connection.json').exists())

    def test_export_write_failure_keeps_good_save_and_normal_load_recovers(self):
        with self.connect() as client:
            ready = self.ready(client)
            self.action(client, 'advance-first', 'right')
            self.action(client, 'save-first', 'up')
            good = self.save().read_bytes()
            self.action(client, 'advance-second', 'right')
            obstacle = self.save().with_suffix('.sol.next')
            obstacle.mkdir()
            self.rpc(client, 'control_action', directory=str(self.bridge), action='move', direction='up',
                     duration_ms=400, command_id='blocked-export', confirm=True, expect_error=True)
            self.assertEqual(self.save().read_bytes(), good)
            obstacle.rmdir()
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='recover-export', confirm=True)
            self.assertEqual(self.action(client, 'save-recovered', 'up'), (216, 40))
            self.assertNotEqual(self.save().read_bytes(), good)
            self.action(client, 'advance-after-recovery', 'right')
            self.assertEqual(self.action(client, 'load-recovered', 'down'), (216, 64))
            self.stop(client)
        self.assert_reaped(ready, client)
