"""Ren'Py 停机检查点经真实 MCP 准备、原生确认读档及拒绝路径。"""
import os
from pathlib import Path
import unittest

from gameqakit import admission
from gameqakit.sessions import read_json, write_json
from gameqakit.win32 import _pid_path
from tests import test_renpy_managed as managed
from tests.test_renpy_bridge import RUNTIME


@unittest.skipUnless(os.name == 'nt' and RUNTIME, 'Requires registered RenPy runtime')
class RenpyCheckpointManagedTests(unittest.TestCase):
    setUp = managed.RenpyManagedTests.setUp
    rpc = managed.RenpyManagedTests.rpc
    wait_state = managed.RenpyManagedTests.wait_state
    start = managed.RenpyManagedTests.start
    ready = managed.RenpyManagedTests.ready
    connection = managed.RenpyManagedTests.connection
    storage_action = managed.RenpyManagedTests.storage_action
    dialog_action = managed.RenpyManagedTests.dialog_action
    save_fixture = managed.RenpyManagedTests.save_fixture
    stop_fixture = managed.RenpyManagedTests.stop_fixture

    def prepare(self, client):
        inspected = self.inspect_origin(client)
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id=self.destination.name + '-prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def inspect_origin(self, client):
        arguments = dict(path=str(self.source), artifacts=RUNTIME, destination=str(self.destination))
        if getattr(self, 'origin', None):
            arguments['checkpoint'] = str(self.origin)
        return self.rpc(client, 'game_inspect', **arguments)

    def exited(self, ready, client):
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), 'Recorded process still running: ' + str(pid))

    def create_origin(self):
        with self.connection() as client:
            self.old, self.origin_save, self.digest = self.save_fixture(client)
            stopped = self.stop_fixture(client)
            self.assertIs(stopped.get('checkpoint_available'), True, stopped)
        self.exited(self.old, client)
        self.origin = self.destination
        self.good = self.origin_save.read_bytes()
        (self.root / 'origin-progress.save').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(kind='self-authored-native-checkpoint',
            slot='1-1-LT1', origin=str(self.origin), sha256=self.digest, saved_x=140, before_stop_x=220,
            backup='origin-progress.save', before='absent',
            restore='仅本轮独立自写测试副本；从备份恢复相同字节，不写入用户原游戏或原档。'))
        self.destination = self.root / 'new-session'

    def check_origin(self):
        self.assertEqual(self.origin_save.read_bytes(), self.good)

    def load_owned_checkpoint(self, client):
        ready = self.ready(client)
        self.assertNotEqual(ready['session_id'], self.old['session_id'])
        copied = self.destination / 'saves/main/1-1-LT1.save'
        self.assertEqual(copied.read_bytes(), self.good)
        connection = (self.destination / 'bridge/connection.json').read_bytes()
        tokens = {p.relative_to(self.destination).as_posix(): admission.file_digest(p)
                  for p in (self.destination / 'saves/tokens').rglob('*') if p.is_file()}
        self.assertTrue(tokens)
        (self.destination / 'load').touch()
        self.dialog_action(client, 'request-checkpoint', 'cancel')
        self.dialog_action(client, 'focus-owned-save', 'move', direction='right')
        self.dialog_action(client, 'select-owned-save', 'move', direction='left', expected_focus='yes')
        self.dialog_action(client, 'accept-owned-save', 'confirm')
        self.dialog_action(client, 'focus-no-device-trust', 'move', direction='left')
        self.dialog_action(client, 'select-no-device-trust', 'move', direction='right', expected_focus='no')
        self.dialog_action(client, 'decline-device-trust', 'confirm')
        self.storage_action(client, 'checkpoint-loaded', 'wait', 140)
        self.storage_action(client, 'checkpoint-continued', 'move', 220, direction='right')
        self.assertEqual((self.destination / 'bridge/connection.json').read_bytes(), connection)
        self.assertEqual({p.relative_to(self.destination).as_posix(): admission.file_digest(p)
                          for p in (self.destination / 'saves/tokens').rglob('*') if p.is_file()}, tokens)
        self.assertEqual(copied.read_bytes(), self.good)
        stopped = self.stop_fixture(client)
        self.assertIs(stopped.get('checkpoint_unchanged'), True, stopped)
        self.assertIs(stopped.get('checkpoint_available'), True, stopped)
        return ready

    def test_stopped_checkpoint_loads_in_new_controller_without_old_tokens(self):
        self.create_origin()
        with self.connection() as client:
            ready = self.load_owned_checkpoint(client)
        self.exited(ready, client)
        self.check_origin()

    def test_changed_origin_after_inspection_blocks_before_preparation(self):
        self.create_origin()
        with self.connection() as client:
            plan = self.inspect_origin(client)['plan']
            try:
                self.origin_save.write_bytes(self.good + b'changed')
                self.rpc(client, 'game_prepare', plan=plan, request_id='changed-origin', confirm=True, expect_error=True)
                self.assertFalse(self.destination.exists())
            finally:
                self.origin_save.write_bytes(self.good)
        self.check_origin()

    def test_changed_prepared_save_blocks_before_host_launch(self):
        self.create_origin()
        with self.connection() as client:
            plan = self.prepare(client)
            (self.destination / 'saves/main/1-1-LT1.save').write_bytes(self.good + b'changed')
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('checkpoint_copy_changed', failed['error'])
            self.assertFalse(any((self.destination / 'bridge').iterdir()))
            self.assertNotIn('pid', failed)
        self.check_origin()

    def test_missing_corrupt_and_extra_origin_reject_then_good_origin_recovers(self):
        self.create_origin()
        extra = self.origin_save.with_name('2-1-LT1.save')
        with self.connection() as client:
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
            ready = self.load_owned_checkpoint(client)
        self.exited(ready, client)
        self.check_origin()
