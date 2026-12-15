"""固定 Flash 原生 SOL 停机来源核验与新会话准备，不迁移浏览器配置。"""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import psutil

from gameqakit import admission
from gameqakit.authored_checkpoint import _save, checkpoint_snapshot
from gameqakit.sessions import read_json, write_json
from plugins.flash import prepare as recipe
from plugins.flash.session import FlashSession
from tests.test_flash_progress import sol

SLOT = 'data/gameqa-progress.sol'
BODY = sol(128)


class FlashCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='flash-checkpoint-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source, self.artifacts, self.origin = (self.root / name for name in ('source', 'artifacts', 'origin'))
        self.source.mkdir()
        (self.source / recipe.SCRIPT).write_bytes((recipe.ARCHIVE.parent / 'samples' / recipe.SCRIPT).read_bytes())
        self.artifacts.mkdir()
        (self.artifacts / recipe.RUNTIME).write_bytes(b'registered test executable; never launched')
        self.artifact_hashes = {recipe.RUNTIME: hashlib.sha256((self.artifacts / recipe.RUNTIME).read_bytes()).hexdigest()}
        # Real admission, copying and integrity checks; only the installed browser registration is substituted.
        registration = patch.object(recipe, 'artifact_digests', return_value=self.artifact_hashes)
        registration.start()
        self.addCleanup(registration.stop)
        self.slot = self.origin / SLOT
        self.slot.parent.mkdir(parents=True)
        self.slot.write_bytes(BODY)
        token = 'a' * 32
        write_json(self.origin / 'session.json', dict(state='stopped', session_id=token, worker_pid=1073741822))
        write_json(self.origin / 'cleanup.json', dict(state='stopped', target_exited=True, release_confirmed=True,
                   source_unchanged=True, runtime_source_unchanged=True))
        write_json(self.origin / 'bridge/termination.json', dict(engine='flash', session_id=token, pid=1073741823,
                   exe_path=str(self.artifacts / recipe.RUNTIME), target_alive=False,
                   reason='stop_requested', capture_worker_pids=[]))
        write_json(self.origin / 'checkpoint-origin.json', dict(schema_version=1, engine='flash',
                   directory=str(self.origin.resolve()), session_id=token,
                   source_digests=recipe.source_digests(self.source), artifact_digests=self.artifact_hashes,
                   files={SLOT: hashlib.sha256(BODY).hexdigest()}, processes=[
                       dict(pid=1073741823, created=1.0, exe=str(self.artifacts / recipe.RUNTIME)),
                       dict(pid=1073741822, created=1.0, exe=os.sys.executable)]))

    def snapshot(self):
        return checkpoint_snapshot(self.origin, engine='flash', source=self.source, artifacts=self.artifacts)

    def plan(self):
        return admission.make_plan(self.source, self.root / 'new-session', artifacts=self.artifacts,
                                   checkpoint=self.origin)

    def test_registered_sol_is_accepted_and_other_shapes_are_rejected(self):
        self.assertEqual(_save(self.slot, 'flash'), hashlib.sha256(BODY).hexdigest())
        for raw in (b'bad', sol(42), sol(float('nan')), BODY + b'extra'):
            self.slot.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                _save(self.slot, 'flash')

    def test_prepare_copies_only_native_save_without_browser_or_old_identity(self):
        (self.origin / 'browser').mkdir()
        (self.origin / 'browser/old-profile').write_bytes(b'old browser identity')
        plan = self.plan()
        self.assertEqual(plan['checkpoint']['files'], {SLOT: hashlib.sha256(BODY).hexdigest()})
        session = FlashSession(plan)
        session.prepare()
        self.assertEqual((session.root / SLOT).read_bytes(), BODY)
        self.assertFalse((session.root / 'browser').exists())
        self.assertFalse((session.directory / 'termination.json').exists())
        self.assertEqual(read_json(session.root / 'checkpoint-before.json'), plan['checkpoint'])
        self.assertEqual(session.stop()['state'], 'stopped')
        self.assertEqual(self.slot.read_bytes(), BODY)

    def test_extra_save_is_rejected(self):
        (self.slot.parent / 'foreign.sol').write_bytes(BODY)
        with self.assertRaisesRegex(ValueError, 'checkpoint_slots_not_registered'):
            self.snapshot()

    def test_live_origin_process_is_rejected(self):
        path = self.origin / 'checkpoint-origin.json'
        proof = read_json(path)
        process = psutil.Process()
        proof['processes'].append(dict(pid=process.pid, created=process.create_time(), exe=process.exe()))
        write_json(path, proof)
        with self.assertRaisesRegex(ValueError, 'checkpoint_process_alive'):
            self.snapshot()

    def test_external_target_path_must_match_registered_browser(self):
        path = self.origin / 'bridge/termination.json'
        ended = read_json(path)
        ended['exe_path'] = str(self.origin / 'runtime' / recipe.RUNTIME)
        write_json(path, ended)
        with self.assertRaisesRegex(ValueError, 'checkpoint_origin_not_verified'):
            self.snapshot()

    def test_origin_mutation_blocks_before_destination_creation(self):
        plan = self.plan()
        self.slot.write_bytes(sol(216))
        with self.assertRaises(ValueError):
            FlashSession(plan).prepare()
        self.assertFalse(Path(plan['destination']).exists())

    def test_prepared_save_mutation_blocks_before_browser_launch(self):
        session = FlashSession(self.plan())
        session.prepare()
        (session.root / SLOT).write_bytes(sol(216))
        with self.assertRaisesRegex(ValueError, 'runtime_changed|checkpoint_copy_changed'):
            session.start()
        self.assertIsNone(session.host)

    def test_origin_mutation_marks_cleanup_failure(self):
        session = FlashSession(self.plan())
        session.prepare()
        self.slot.write_bytes(sol(216))
        result = session.stop()
        self.assertEqual(result['state'], 'cleanup_failed')
        self.assertIs(result['checkpoint_unchanged'], False)
