"""固定 Ren'Py 原生档的停机来源、隔离迁移及准备后完整性。"""
import hashlib
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
import zipfile

import psutil

from gameqakit import admission
from gameqakit.authored_checkpoint import _save, checkpoint_snapshot
from gameqakit.sessions import read_json, write_json
from plugins.renpy import prepare as recipe
from plugins.renpy.session import RenpySession

BASE = Path(__file__).resolve().parents[1]
SLOT = 'saves/main/1-1-LT1.save'
BODY = (BASE / 'tests/renpy_fixture/slot-1.save').read_bytes()


class RenpyCheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='renpy-checkpoint-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source, self.artifacts, self.origin = (self.root / name for name in ('source', 'artifacts', 'origin'))
        self.source.mkdir()
        for name in recipe.SOURCE_SHA256:
            shutil.copyfile(recipe.BRIDGE.parent / 'samples' / name, self.source / name)
        for name in (recipe.LAUNCHER, recipe.EXECUTABLE, 'renpy/__init__.py'):
            path = self.artifacts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'controlled runtime registration; never launched')
        manifest = recipe.tree_digests(self.artifacts)
        patch = mock.patch.object(recipe, 'RUNTIME_SHA256', admission.fingerprint(manifest))
        patch.start()
        self.addCleanup(patch.stop)
        self.slot = self.origin / SLOT
        self.slot.parent.mkdir(parents=True)
        self.slot.write_bytes(BODY)
        token = 'a' * 32
        write_json(self.origin / 'session.json', dict(state='stopped', session_id=token, worker_pid=1073741822))
        write_json(self.origin / 'cleanup.json', dict(state='stopped', target_exited=True,
                   release_confirmed=True, source_unchanged=True, runtime_source_unchanged=True))
        write_json(self.origin / 'bridge/termination.json', dict(engine='renpy', session_id=token,
                   pid=1073741823, exe_path=str(self.origin / 'runtime' / recipe.EXECUTABLE),
                   target_alive=False, reason='stop_requested', capture_worker_pids=[]))
        write_json(self.origin / 'checkpoint-origin.json', dict(schema_version=1, engine='renpy',
                   directory=str(self.origin.resolve()), session_id=token,
                   source_digests=recipe.source_digests(self.source), artifact_digests=recipe.artifact_digests(self.artifacts),
                   files={SLOT: hashlib.sha256(BODY).hexdigest()},
                   processes=[dict(pid=1073741823, created=1.0, exe=str(self.origin / 'runtime' / recipe.EXECUTABLE)),
                              dict(pid=1073741822, created=1.0, exe=os.sys.executable)]))

    def plan(self):
        return admission.make_plan(self.source, self.root / 'new-session', artifacts=self.artifacts,
                                   checkpoint=self.origin)

    def snapshot(self):
        return checkpoint_snapshot(self.origin, engine='renpy', source=self.source, artifacts=self.artifacts)

    def test_native_save_is_checked_without_unpickling_payload(self):
        self.assertEqual(_save(self.slot, 'renpy'), hashlib.sha256(BODY).hexdigest())

    def test_foreign_version_extra_member_and_corrupt_zip_are_rejected(self):
        for mode in ('version', 'extra', 'corrupt'):
            output = io.BytesIO()
            if mode != 'corrupt':
                with zipfile.ZipFile(io.BytesIO(BODY)) as original, zipfile.ZipFile(output, 'w') as target:
                    for name in original.namelist():
                        target.writestr(name, b'foreign version' if mode == 'version' and name == 'renpy_version'
                                        else original.read(name))
                    if mode == 'extra':
                        target.writestr('../unexpected', b'not permitted')
            self.slot.write_bytes(output.getvalue() if mode != 'corrupt' else b'invalid zip')
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                _save(self.slot, 'renpy')

    def test_prepare_imports_single_slot_without_persistent_tokens_or_old_identity(self):
        (self.slot.parent / 'persistent').write_bytes(b'old persistent data')
        (self.origin / 'saves/tokens').mkdir()
        (self.origin / 'saves/tokens/security_keys.txt').write_bytes(b'old signing keys')
        plan = self.plan()
        self.assertEqual(plan['checkpoint']['files'], {SLOT: hashlib.sha256(BODY).hexdigest()})
        session = RenpySession(plan)
        session.prepare()
        self.assertEqual((session.root / SLOT).read_bytes(), BODY)
        self.assertEqual([p.relative_to(session.root).as_posix() for p in (session.root / 'saves').rglob('*') if p.is_file()], [SLOT])
        self.assertEqual(read_json(session.root / 'checkpoint-before.json'), plan['checkpoint'])
        self.assertEqual(session.stop()['state'], 'stopped')
        self.assertEqual(self.slot.read_bytes(), BODY)

    def test_extra_slot_is_rejected(self):
        (self.slot.parent / '2-1-LT1.save').write_bytes(BODY)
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

    def test_origin_mutation_is_rejected_before_destination_creation(self):
        plan = self.plan()
        self.slot.write_bytes(BODY + b'changed')
        with self.assertRaises(ValueError):
            RenpySession(plan).prepare()
        self.assertFalse(Path(plan['destination']).exists())

    def test_prepared_save_mutation_blocks_host_creation(self):
        session = RenpySession(self.plan())
        session.prepare()
        (session.root / SLOT).write_bytes(BODY + b'changed')
        with self.assertRaisesRegex(ValueError, 'checkpoint_copy_changed'):
            session.start()
        self.assertIsNone(session.host)

    def test_origin_mutation_marks_cleanup_failure(self):
        session = RenpySession(self.plan())
        session.prepare()
        self.slot.write_bytes(BODY + b'changed')
        result = session.stop()
        self.assertEqual(result['state'], 'cleanup_failed')
        self.assertIs(result['checkpoint_unchanged'], False)
