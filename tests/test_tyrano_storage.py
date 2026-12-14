"""Native file saves reached through the fixed fixture's managed MCP input."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from urllib.parse import unquote

from PIL import Image
import psutil

from gameqakit import admission
from gameqakit.sessions import read_json, write_json
from gameqakit.win32 import _pid_path
from tests.native_input_mcp import mcp, until
from tests import test_tyrano_managed as managed
from tests.test_tyrano_bridge import COMPONENTS


@unittest.skipUnless(os.name == 'nt' and COMPONENTS, 'Requires registered Tyrano components')
class TyranoStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='gameqa-tyrano-storage-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'sample'
        self.source.mkdir()
        shutil.copyfile(managed.BASE / 'plugins/tyrano/samples/gameqa-tyrano-fixture.ks',
                        self.source / 'gameqa-tyrano-fixture.ks')
        self.destination = self.root / 'session'
        self.bridge = self.destination / 'bridge'
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            def ignore(directory, names):
                is_session = Path(directory).parent == self.root and Path(directory).name in {'session', 'new-session'}
                return [name for name in ('runtime', 'data') if name in names] if is_session else []
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=ignore)

    rpc = managed.TyranoManagedTests.rpc
    wait_state = managed.TyranoManagedTests.wait_state
    ready = managed.TyranoManagedTests.ready

    def prepare(self, client):
        inspected = self.rpc(client, 'game_inspect', path=str(self.source), artifacts=COMPONENTS,
                             destination=str(self.destination))
        self.assertEqual(inspected['launch_readiness'], 'ready', inspected)
        plan = inspected['plan']
        self.rpc(client, 'game_prepare', plan=plan, request_id=self.destination.name + '-prepare', confirm=True)
        self.wait_state(client, 'prepared')
        return plan

    def start(self, client, plan):
        self.rpc(client, 'game_start', directory=str(self.destination), fingerprint=plan['fingerprint'],
                 request_id=self.destination.name + '-start', confirm=True)

    def connect(self):
        frozen = os.environ.get('GAMEQAKIT_TEST_TYRANO_MANAGED_MCP')
        logs = self.root / ('mcp-' + self.destination.name)
        logs.mkdir()
        client = mcp(logs, Path(COMPONENTS).resolve() / 'engine-runtime.exe',
                     command=[frozen] if frozen else None)
        return client

    def begin(self, client):
        state = self.ready(client)
        target = psutil.Process(state['pid'])
        self.assertEqual(Path(target.exe()).resolve(), (self.destination / 'runtime/engine-runtime.exe').resolve())
        self.assertTrue(target.create_time() > psutil.Process(client.child.pid).create_time())
        if frozen := os.environ.get('GAMEQAKIT_TEST_TYRANO_MANAGED_MCP'):
            self.assertEqual(Path(psutil.Process(client.child.pid).exe()).resolve(), Path(frozen).resolve())
            self.assertEqual(Path(psutil.Process(state['worker_pid']).exe()).resolve(), Path(frozen).resolve())
        self.action(client, 'initial', 'wait', 0)
        return state

    def action(self, client, name, mode, phase, *, error='', paused=False):
        write_json(self.destination / 'mode.json', {'action': mode if mode != 'wait' else 'next'})
        result = self.rpc(client, 'control_action', directory=str(self.bridge),
                          action='wait' if mode == 'wait' else 'confirm', duration_ms=70,
                          command_id=name, confirm=True)
        self.assertEqual(result['press_consumed'], mode != 'wait')
        self.assertEqual(result['release_consumed'], mode != 'wait')
        self.assertEqual(admission.file_digest(result['screenshot']), result['screenshot_sha256'])
        color = (64, 192, 128) if phase % 2 else (255, 128, 32)
        with Image.open(result['screenshot']) as image:
            points = [i % image.width for i, pixel in enumerate(image.convert('RGB').getdata()) if pixel == color]
            self.assertGreaterEqual(len(points), 1500, result['screenshot'])
            self.assertAlmostEqual(min(points) * 480 / image.width, 60 + 100 * (phase % 4), delta=1)
        fixture = read_json(self.destination / 'fixture.json')
        self.assertEqual(fixture['phase'], phase, fixture)
        self.assertFalse(fixture['keyHeld'])
        self.assertEqual(fixture.get('storage_error', ''), error, fixture)
        state = self.rpc(client, 'control_status', directory=str(self.bridge))
        self.assertTrue(state['connected'])
        self.assertEqual((state['paused'], state['held']), (paused, []))
        self.assertEqual(state['session_id'], read_json(self.bridge / 'connection.json')['session_id'])
        self.assertIs(state['audio_muted'], True)
        return result

    def save(self, client):
        self.action(client, 'before-save', 'next', 1)
        self.action(client, 'save', 'qsave', 1)
        save = self.destination / 'runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav'
        self.assertTrue(save.is_file(), str(save))
        payload = json.loads(unquote(save.read_text('utf-8')))
        self.assertEqual(payload['stat']['f']['phase'], 1)
        self.assertEqual(payload['stat']['current_scenario'], 'first.ks')
        self.action(client, 'after-save', 'next', 2)
        return save, admission.file_digest(save)

    def stop(self, client):
        self.rpc(client, 'game_stop', directory=str(self.destination),
                 request_id=self.destination.name + '-stop', confirm=True)
        state = self.wait_state(client, 'stopped')
        for name in ('target_exited', 'release_confirmed', 'source_unchanged', 'runtime_source_unchanged'):
            self.assertTrue(state[name], state)
        return state

    def record(self, kind, **fields):
        for directory in (self.root / 'session', self.root / 'new-session'):
            for save in (directory / 'runtime').glob('*.sav'):
                target = directory / 'preserved-saves' / save.name
                target.parent.mkdir(exist_ok=True)
                shutil.copyfile(save, target)
                self.assertEqual(admission.file_digest(target), admission.file_digest(save))
        write_json(self.root / 'storage-checks.json', dict(kind=kind, **fields))

    def exited(self, ready, client):
        for pid in (ready['pid'], ready['worker_pid'], client.child.pid):
            self.assertFalse(_pid_path(pid), f'PID {pid} still running')

    def test_native_save_load_restores_phase_and_pause_does_not_write(self):
        with self.connect() as client:
            ready = self.begin(client)
            save, digest = self.save(client)
            self.action(client, 'load', 'qload', 1)
            self.action(client, 'continue-after-load', 'next', 2)
            self.rpc(client, 'control_pause', directory=str(self.bridge))
            state = until(lambda: (value if (value := self.rpc(client, 'control_status', directory=str(self.bridge)))['paused'] else None))
            self.assertEqual(state['held'], [])
            self.rpc(client, 'control_action', directory=str(self.bridge), action='confirm', duration_ms=70,
                     command_id='paused-input', confirm=True, expect_error=True)
            self.assertEqual(admission.file_digest(save), digest)
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='resumed', confirm=True)
            self.action(client, 'resumed-wait', 'wait', 2)
            self.stop(client)
            self.record('same-session', save=save.name, sha256=digest, loaded_phase=1,
                        continued_phase=2, paused_held=[], save_unchanged=True)
        self.exited(ready, client)

    def test_new_managed_session_loads_only_owned_save_with_new_identity(self):
        with self.connect() as client:
            old = self.begin(client)
            save, digest = self.save(client)
            self.stop(client)
        self.exited(old, client)
        self.destination = self.root / 'new-session'
        self.bridge = self.destination / 'bridge'
        with self.connect() as client:
            ready = self.begin(client)
            self.assertNotEqual(ready['session_id'], old['session_id'])
            self.rpc(client, 'control_pause', directory=str(self.bridge))
            self.assertTrue(until(lambda: self.rpc(client, 'control_status', directory=str(self.bridge))['paused']))
            identity = (self.bridge / 'connection.json').read_bytes()
            target = self.destination / 'runtime' / save.name
            self.assertFalse(target.exists())
            shutil.copyfile(save, target)
            self.assertEqual(admission.file_digest(target), digest)
            self.rpc(client, 'control_resume', directory=str(self.bridge), command_id='import-resume', confirm=True)
            self.action(client, 'new-before-load', 'wait', 0)
            self.action(client, 'new-load', 'qload', 1)
            self.action(client, 'new-continue', 'next', 2)
            self.assertEqual((self.bridge / 'connection.json').read_bytes(), identity)
            self.assertEqual(admission.file_digest(target), digest)
            self.assertEqual(admission.file_digest(save), digest)
            self.stop(client)
            self.record('new-session', old_session=old['session_id'], new_session=ready['session_id'],
                        save=save.name, sha256=digest, loaded_phase=1, continued_phase=2,
                        bridge_identity_unchanged=True, owned_save_only=True)
        self.exited(ready, client)

    def test_missing_corrupt_and_wrong_shape_save_reject_without_changing_phase(self):
        with self.connect() as client:
            ready = self.begin(client)
            self.action(client, 'missing', 'qload', 0, error='missing_save')
            self.action(client, 'move-after-missing', 'next', 1)
            self.action(client, 'save-valid', 'qsave', 1)
            save = self.destination / 'runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav'
            backup = self.root / 'valid-save.sav'
            shutil.copyfile(save, backup)
            digest = admission.file_digest(backup)
            for number, body in enumerate(('not-json', '{}', '{"stat":{"f":{"phase":1}}}')):
                save.write_text(body, encoding='utf-8')
                self.action(client, 'bad-load-' + str(number), 'qload', 1, error='invalid_save')
            self.action(client, 'continue-after-reject', 'next', 2)
            shutil.copyfile(backup, save)
            self.action(client, 'restored-load', 'qload', 1)
            self.assertEqual(admission.file_digest(save), digest)
            self.stop(client)
            self.record('rejected-save', rejected=['missing', 'malformed-json', 'empty-object', 'incomplete-object'],
                        backup=backup.name, restored_sha256=digest, loaded_phase=1)
        self.exited(ready, client)

    def test_native_write_failure_keeps_scene_usable_and_repeated_save_recovers(self):
        with self.connect() as client:
            ready = self.begin(client)
            save, digest = self.save(client)
            backup = self.root / 'before-write-failure.sav'
            shutil.copyfile(save, backup)
            save.unlink()
            save.mkdir()
            self.action(client, 'blocked-save', 'qsave', 2, error='save_failed')
            self.assertTrue(save.is_dir())
            save.rmdir()
            shutil.copyfile(backup, save)
            self.assertEqual(admission.file_digest(save), digest)
            self.action(client, 'continue-after-write-error', 'next', 3)
            self.action(client, 'save-again', 'qsave', 3)
            self.assertEqual(json.loads(unquote(save.read_text('utf-8')))['stat']['f']['phase'], 3)
            self.action(client, 'after-second-save', 'next', 4)
            self.action(client, 'load-second-save', 'qload', 3)
            self.stop(client)
            self.record('write-failure-recovery', backup=backup.name, original_sha256=digest,
                        blocked_target='directory', saved_phase=3, loaded_phase=3)
        self.exited(ready, client)
