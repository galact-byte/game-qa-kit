"""固定 Tyrano 自产 quicksave 的真实 MCP 停机检查点生命周期。"""
import os
from pathlib import Path
import unittest

from gameqakit import admission
from gameqakit.sessions import read_json, write_json
from plugins.tyrano import prepare as recipe
from tests import test_tyrano_storage as storage
from tests.test_tyrano_bridge import COMPONENTS


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Tyrano components')
class TyranoCheckpointManagedTests(unittest.TestCase):
    setUp = storage.TyranoStorageTests.setUp
    rpc = storage.TyranoStorageTests.rpc
    wait_state = storage.TyranoStorageTests.wait_state
    ready = storage.TyranoStorageTests.ready
    start = storage.TyranoStorageTests.start
    connect = storage.TyranoStorageTests.connect
    begin = storage.TyranoStorageTests.begin
    action = storage.TyranoStorageTests.action
    save = storage.TyranoStorageTests.save
    stop = storage.TyranoStorageTests.stop
    record = storage.TyranoStorageTests.record
    exited = storage.TyranoStorageTests.exited

    def prepare(self, client):
        arguments = dict(path=str(self.source), artifacts=COMPONENTS, destination=str(self.destination))
        if getattr(self, 'origin', None):
            arguments['checkpoint'] = str(self.origin)
        inspected = self.rpc(client, 'game_inspect', **arguments)
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        if getattr(self, 'origin', None):
            self.assertEqual(plan['checkpoint']['directory'], str(self.origin.resolve()))
        self.rpc(client, 'game_prepare', plan=plan, request_id=self.destination.name + '-prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def create_origin(self):
        self.artifacts_before = recipe.artifact_digests(COMPONENTS)
        with self.connect() as client:
            self.old = self.begin(client)
            save, self.digest = self.save(client)
            state = self.stop(client)
            self.assertIs(state.get('checkpoint_available'), True, state)
            self.assertEqual(read_json(self.bridge / 'termination.json')['capture_worker_pids'], [])
        self.exited(self.old, client)
        self.origin = self.destination
        self.origin_save = save
        self.good = save.read_bytes()
        (self.root / 'origin-save-backup.bin').write_bytes(self.good)
        write_json(self.root / 'checkpoint-ledger.json', dict(
            kind='self-authored-native-checkpoint', slot=save.name, before='absent',
            origin=str(self.origin), sha256=self.digest, phase_saved=1, phase_before_stop=2,
            backup='origin-save-backup.bin', artifacts=self.artifacts_before,
            restore='仅本次自写测试目录；从备份恢复原字节，禁止写入用户游戏或原档。'))
        self.destination = self.root / 'new-session'
        self.bridge = self.destination / 'bridge'

    def check_origin(self):
        self.assertEqual(self.origin_save.read_bytes(), self.good)
        self.assertEqual(recipe.artifact_digests(COMPONENTS), self.artifacts_before)
        self.record('managed-checkpoint', sha256=self.digest, loaded_phase=1, continued_phase=2,
                    old_session=self.old['session_id'], original_unchanged=True)

    def inspect_origin(self, client):
        return self.rpc(client, 'game_inspect', path=str(self.source), artifacts=COMPONENTS,
                        checkpoint=str(self.origin), destination=str(self.destination))

    def test_stopped_checkpoint_loads_in_new_controller_with_new_identity(self):
        self.create_origin()
        with self.connect() as client:
            ready = self.begin(client)
            self.assertNotEqual(ready['session_id'], self.old['session_id'])
            copied = self.destination / 'runtime' / self.origin_save.name
            self.assertEqual(copied.read_bytes(), self.good)
            identity = (self.bridge / 'connection.json').read_bytes()
            self.action(client, 'checkpoint-load', 'qload', 1)
            self.action(client, 'checkpoint-continue', 'next', 2)
            self.assertEqual((self.bridge / 'connection.json').read_bytes(), identity)
            self.assertEqual(admission.file_digest(copied), self.digest)
            stopped = self.stop(client)
            self.assertIs(stopped.get('checkpoint_unchanged'), True, stopped)
            self.assertIs(stopped.get('checkpoint_available'), True, stopped)
        self.exited(ready, client)
        self.check_origin()

    def test_changed_origin_after_inspection_blocks_before_preparation(self):
        self.create_origin()
        with self.connect() as client:
            plan = self.inspect_origin(client)['plan']
            try:
                self.origin_save.write_bytes(self.good + b'changed')
                self.rpc(client, 'game_prepare', plan=plan, request_id='changed-origin', confirm=True,
                         expect_error=True)
                self.assertFalse(self.destination.exists())
            finally:
                self.origin_save.write_bytes(self.good)
        self.check_origin()

    def test_changed_prepared_save_blocks_before_host_launch(self):
        self.create_origin()
        with self.connect() as client:
            plan = self.prepare(client)
            copied = self.destination / 'runtime' / self.origin_save.name
            copied.write_bytes(self.good + b'changed')
            self.start(client, plan)
            failed = self.wait_state(client, 'failed')
            self.assertIn('runtime_changed', failed['error'])
            self.assertFalse(any(self.bridge.iterdir()))
            self.assertNotIn('pid', failed)
        self.check_origin()

    def test_missing_corrupt_and_extra_origin_save_reject_then_good_origin_recovers(self):
        self.create_origin()
        with self.connect() as client:
            extra = self.origin_save.with_name('foreign.sav')
            try:
                for mode in ('missing', 'corrupt', 'extra'):
                    with self.subTest(mode=mode):
                        self.origin_save.write_bytes(self.good)
                        if mode == 'missing':
                            self.origin_save.unlink()
                        elif mode == 'corrupt':
                            self.origin_save.write_bytes(b'not a registered native snapshot')
                        else:
                            extra.write_bytes(self.good)
                        inspected = self.inspect_origin(client)
                        self.assertEqual(inspected['launch_readiness'], 'blocked', inspected)
                        self.assertNotIn('plan', inspected)
                        self.assertFalse(self.destination.exists())
            finally:
                if extra.exists():
                    extra.unlink()
                self.origin_save.write_bytes(self.good)
            ready = self.begin(client)
            self.action(client, 'recovered-load', 'qload', 1)
            self.action(client, 'recovered-continue', 'next', 2)
            self.stop(client)
        self.exited(ready, client)
        self.check_origin()
