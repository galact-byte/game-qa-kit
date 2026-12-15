"""Flash 停机 SOL 经真实 MCP 重新准备、原生导入与失败恢复。"""
import os
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from gameqakit.admission import file_digest
from gameqakit.sessions import write_json
from tests import test_flash_managed as managed
from tests import test_flash_managed_storage as storage
from tests.test_flash_progress import sol


@unittest.skipUnless(os.name == 'nt' and managed.EDGE, 'Requires registered Edge build')
class FlashCheckpointManagedTests(unittest.TestCase):
    setUp = managed.FlashManagedTests.setUp
    connect = managed.FlashManagedTests.connect
    start = managed.FlashManagedTests.start
    wait_state = managed.FlashManagedTests.wait_state
    assert_reaped = managed.FlashManagedTests.assert_reaped
    rpc = storage.FlashManagedStorageTests.rpc
    ready = storage.FlashManagedStorageTests.ready
    save = storage.FlashManagedStorageTests.save
    action = storage.FlashManagedStorageTests.action
    stop = storage.FlashManagedStorageTests.stop

    def inspect_origin(self, client):
        arguments = dict(path=str(self.source), artifacts=managed.EDGE, destination=str(self.destination))
        if getattr(self, 'origin', None):
            arguments['checkpoint'] = str(self.origin)
        return self.rpc(client, 'game_inspect', **arguments)

    def prepare(self, client):
        inspected = self.inspect_origin(client)
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id='prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def create_origin(self):
        with self.connect() as client:
            self.old = self.ready(client)
            self.assertEqual(self.action(client, 'origin-advance', 'right'), (128, 16))
            self.assertEqual(self.action(client, 'origin-save', 'up'), (128, 40))
            self.origin_save = self.save()
            self.good = self.origin_save.read_bytes()
            self.digest = file_digest(self.origin_save)
            self.assertEqual(self.action(client, 'origin-unsaved', 'right'), (216, 40))
            stopped = self.stop(client)
            self.assertIs(stopped.get('checkpoint_available'), True, stopped)
        self.assert_reaped(self.old, client)
        self.origin = self.destination
        (self.root / 'origin-progress.sol').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(kind='self-authored-native-checkpoint',
            origin=str(self.origin), slot='data/gameqa-progress.sol', before='absent', sha256=self.digest,
            saved_x=128, before_stop_x=216, backup='origin-progress.sol',
            restore='仅恢复本轮自写独立测试副本；不接触用户游戏、浏览器配置或原档。'))
        self.destination = self.root / 'new-session'
        self.bridge = self.destination / 'bridge'

    def load_checkpoint(self, client):
        ready = self.ready(client)
        self.assertNotEqual(ready['session_id'], self.old['session_id'])
        self.assertTrue(ready['native_save_imported'])
        for field in ('port', 'path'):
            self.assertNotEqual(getattr(urlsplit(ready['storage_origin']), field),
                                getattr(urlsplit(self.old['storage_origin']), field))
        self.assertEqual(self.save().read_bytes(), self.good)
        self.assertFalse((self.bridge / 'results/origin-save.json').exists())
        self.assertEqual(self.action(client, 'checkpoint-load', 'down'), (128, 64))
        self.assertEqual(self.action(client, 'checkpoint-continue', 'right'), (216, 64))
        stopped = self.stop(client)
        self.assertIs(stopped.get('checkpoint_unchanged'), True, stopped)
        self.assertIs(stopped.get('checkpoint_available'), True, stopped)
        self.assertEqual(self.origin_save.read_bytes(), self.good)
        return ready

    def test_stopped_checkpoint_imports_native_sol_in_new_controller(self):
        self.create_origin()
        with self.connect() as client:
            ready = self.load_checkpoint(client)
        self.assert_reaped(ready, client)

    def test_changed_origin_after_inspection_blocks_before_destination_creation(self):
        self.create_origin()
        with self.connect() as client:
            plan = self.inspect_origin(client)['plan']
            try:
                self.origin_save.write_bytes(self.good + b'changed')
                self.rpc(client, 'game_prepare', plan=plan, request_id='changed-origin',
                         confirm=True, expect_error=True)
                self.assertFalse(self.destination.exists())
            finally:
                self.origin_save.write_bytes(self.good)

    def test_changed_prepared_sol_blocks_before_browser_launch(self):
        self.create_origin()
        with self.connect() as client:
            plan = self.prepare(client)
            self.save().write_bytes(sol(216))
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('runtime_changed', failed['error'])
            self.assertFalse((self.bridge / 'connection.json').exists())
            self.assertFalse((self.destination / 'browser').exists())
        self.assertEqual(self.origin_save.read_bytes(), self.good)

    def test_missing_corrupt_extra_origin_reject_then_good_origin_recovers(self):
        self.create_origin()
        extra = self.origin_save.with_name('foreign.sol')
        with self.connect() as client:
            try:
                for mode in ('missing', 'corrupt', 'extra'):
                    with self.subTest(mode=mode):
                        self.origin_save.write_bytes(self.good)
                        if mode == 'missing':
                            self.origin_save.unlink()
                        elif mode == 'corrupt':
                            self.origin_save.write_bytes(b'invalid native save')
                        else:
                            extra.write_bytes(self.good)
                        inspected = self.inspect_origin(client)
                        self.assertEqual(inspected['launch_readiness'], 'blocked', inspected)
                        self.assertNotIn('plan', inspected)
                        self.assertFalse(self.destination.exists())
            finally:
                extra.unlink(missing_ok=True)
                self.origin_save.write_bytes(self.good)
            ready = self.load_checkpoint(client)
        self.assert_reaped(ready, client)
