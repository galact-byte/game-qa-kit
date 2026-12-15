"""两份固定自写样本的停机检查点、真实复制和完整性拒绝边界。"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from gameqakit import admission
from gameqakit.sessions import read_json, write_json
from plugins.easyrpg import prepare as easyrpg
from plugins.easyrpg.session import EasyRpgSession
from plugins.gamemaker import prepare as gamemaker
from plugins.gamemaker.session import GameMakerSession
from plugins.artemis import prepare as artemis
from plugins.artemis.session import ArtemisSession

ROOT = Path(__file__).resolve().parents[1]
SLOTS = {'easyrpg': 'runtime/save/Save01.lsd',
         'gamemaker': 'savedata/gqk_gamemaker_probe_20261119/gameqa-slot-1.json',
         'artemis': 'runtime/savedata/gameqa-progress.sav'}
RECIPES = {'easyrpg': easyrpg, 'gamemaker': gamemaker, 'artemis': artemis}
CLASSES = {'easyrpg': EasyRpgSession, 'gamemaker': GameMakerSession, 'artemis': ArtemisSession}
# Minimal framed LCF chunks; real native save/load is tested by the managed suite.
CONTENTS = {'easyrpg': b'\x0bLcfSaveData\x64\x01\x00\x65\x01\x00\x68\x01\x00',
            'gamemaker': b'{"x": 120.0}', 'artemis': b'GQA_SAVE1 120\n'}


class AuthoredCheckpointTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='authored-checkpoint-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runtime = b'unit-test runtime; never executed'
        digest = hashlib.sha256(self.runtime).hexdigest()
        for module, name, value in ((easyrpg, 'RUNTIME_SHA256', digest),
                                    (gamemaker, 'ARTIFACT_DIGESTS', {gamemaker.RUNTIME: digest}),
                                    (artemis, 'ARTIFACT_DIGESTS', {artemis.RUNTIME: digest})):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def origin(self, engine):
        recipe, cls = RECIPES[engine], CLASSES[engine]
        base = self.root / engine
        source, artifacts, origin = (base / p for p in ('source', 'artifacts', 'origin'))
        sample = {'easyrpg': 'samples/rm2k', 'gamemaker': 'samples', 'artemis': 'samples/authored'}[engine]
        shutil.copytree(ROOT / 'plugins' / engine / sample, source)
        artifacts.mkdir()
        (artifacts / recipe.RUNTIME).write_bytes(self.runtime)
        origin.mkdir()
        slot = origin / SLOTS[engine]
        slot.parent.mkdir(parents=True)
        slot.write_bytes(CONTENTS[engine])
        token = 'a' * 32
        write_json(origin / 'cleanup.json', dict(state='stopped', target_exited=True,
                   release_confirmed=True, source_unchanged=True, runtime_source_unchanged=True))
        write_json(origin / 'session.json', dict(state='stopped', session_id=token, worker_pid=1073741822))
        write_json(origin / 'bridge/termination.json', dict(engine=engine, session_id=token,
                   pid=1073741823, exe_path=str(origin / 'runtime' / recipe.RUNTIME),
                   target_alive=False, reason='stop_requested', error='', capture_worker_pids=[]))
        proof = dict(schema_version=1, engine=engine, directory=str(origin.resolve()), session_id=token,
                     source_digests=recipe.source_digests(source), artifact_digests=recipe.artifact_digests(artifacts),
                     files={SLOTS[engine]: admission.file_digest(slot)},
                     processes=[dict(pid=1073741823, created=1.0, exe=str(origin / 'runtime' / recipe.RUNTIME)),
                                dict(pid=1073741822, created=1.0, exe=os.sys.executable)])
        write_json(origin / 'checkpoint-origin.json', proof)
        return cls, source, artifacts, origin, slot

    def plan(self, source, artifacts, origin, destination=None):
        return admission.make_plan(source, destination or origin.parent / 'new-session',
                                   artifacts=artifacts, checkpoint=origin)

    def test_checkpoint_copies_only_slot_one_before_baseline_and_keeps_inputs(self):
        for engine in SLOTS:
            with self.subTest(engine=engine):
                cls, source, artifacts, origin, slot = self.origin(engine)
                before = {str(p): p.read_bytes() for p in origin.rglob('*') if p.is_file()}
                inspected = admission.inspect(source, artifacts=artifacts, checkpoint=origin)
                self.assertEqual(inspected['launch_readiness'], 'ready', inspected['blockers'])
                plan = self.plan(source, artifacts, origin)
                self.assertEqual(plan['checkpoint']['files'], {SLOTS[engine]: admission.file_digest(slot)})
                session = cls(plan)
                session.prepare()
                self.assertEqual((session.root / SLOTS[engine]).read_bytes(), CONTENTS[engine])
                self.assertEqual(session._runtime_digests(), session.baseline)
                self.assertEqual(read_json(session.root / 'checkpoint-before.json'), plan['checkpoint'])
                for name, body in before.items():
                    self.assertEqual(Path(name).read_bytes(), body)
                self.assertEqual(session.stop()['state'], 'stopped')

    def test_missing_bad_save_and_extra_slot_never_create_destination(self):
        for engine in SLOTS:
            cls, source, artifacts, origin, slot = self.origin(engine)
            for mode in ('missing', 'bad', 'extra'):
                with self.subTest(engine=engine, mode=mode):
                    slot.write_bytes(CONTENTS[engine])
                    proof = read_json(origin / 'checkpoint-origin.json')
                    if mode == 'missing':
                        slot.unlink()
                    elif mode == 'bad':
                        slot.write_bytes(b'not a save')
                        proof['files'][SLOTS[engine]] = admission.file_digest(slot)
                        write_json(origin / 'checkpoint-origin.json', proof)
                    else:
                        (slot.parent / 'slot-9').write_bytes(b'must not import')
                    with self.assertRaises(ValueError):
                        self.plan(source, artifacts, origin)
                    self.assertFalse((origin.parent / 'new-session').exists())
                    extra = slot.parent / 'slot-9'
                    if extra.exists():
                        extra.unlink()

    def test_changed_slot_origin_or_confirmation_cannot_be_imported(self):
        for engine in SLOTS:
            cls, source, artifacts, origin, slot = self.origin(engine)
            for mode in ('slot', 'proof', 'cleanup', 'plan'):
                with self.subTest(engine=engine, mode=mode):
                    slot.write_bytes(CONTENTS[engine])
                    proof_path = origin / 'checkpoint-origin.json'
                    proof = read_json(proof_path)
                    proof['files'][SLOTS[engine]] = admission.file_digest(slot)
                    write_json(proof_path, proof)
                    cleanup = read_json(origin / 'cleanup.json')
                    cleanup['state'] = 'stopped'
                    write_json(origin / 'cleanup.json', cleanup)
                    plan = self.plan(source, artifacts, origin)
                    if mode == 'slot':
                        slot.write_bytes(b'changed after review')
                    elif mode == 'proof':
                        proof['source_digests'] = {}
                        write_json(proof_path, proof)
                    elif mode == 'cleanup':
                        cleanup['state'] = 'cleanup_failed'
                        write_json(origin / 'cleanup.json', cleanup)
                    else:
                        plan = copy.deepcopy(plan)
                        plan['checkpoint']['files'] = {'../outside': '0' * 64}
                    with self.assertRaises(ValueError):
                        cls(plan).prepare()
                    self.assertFalse(Path(plan['destination']).exists())
                    proof['source_digests'] = RECIPES[engine].source_digests(source)
                    write_json(proof_path, proof)

    def test_live_exact_process_is_refused_even_with_stopped_metadata(self):
        import psutil
        for engine in SLOTS:
            cls, source, artifacts, origin, slot = self.origin(engine)
            proof_path = origin / 'checkpoint-origin.json'
            proof = read_json(proof_path)
            process = psutil.Process()
            proof['processes'].append(dict(pid=process.pid, created=process.create_time(), exe=process.exe()))
            write_json(proof_path, proof)
            with self.assertRaisesRegex(ValueError, 'checkpoint_process_alive'):
                self.plan(source, artifacts, origin)
            self.assertFalse((origin.parent / 'new-session').exists())

    def test_reused_capture_pid_does_not_block_stopped_checkpoint(self):
        import psutil
        cls, source, artifacts, origin, slot = self.origin('artemis')
        process = psutil.Process()
        path = origin / 'bridge/termination.json'
        ended = read_json(path)
        ended.update(capture_worker_pids=[process.pid], capture_worker_identities=[
            dict(pid=process.pid, created=process.create_time() - 1.0, exe=process.exe())])
        write_json(path, ended)
        self.assertEqual(self.plan(source, artifacts, origin)['checkpoint']['files'],
                         {SLOTS['artemis']: admission.file_digest(slot)})

    def test_exact_live_capture_identity_is_rejected(self):
        import psutil
        cls, source, artifacts, origin, slot = self.origin('artemis')
        process = psutil.Process()
        path = origin / 'bridge/termination.json'
        ended = read_json(path)
        ended.update(capture_worker_pids=[process.pid], capture_worker_identities=[
            dict(pid=process.pid, created=process.create_time(), exe=process.exe())])
        write_json(path, ended)
        with self.assertRaisesRegex(ValueError, 'checkpoint_process_alive'):
            self.plan(source, artifacts, origin)
        self.assertFalse((origin.parent / 'new-session').exists())

    def test_incomplete_or_inconsistent_capture_identity_is_never_treated_as_exited(self):
        cls, source, artifacts, origin, slot = self.origin('artemis')
        path = origin / 'bridge/termination.json'
        ended = read_json(path)
        for identities in (None, [], [{}], [dict(pid=12345, created=1.0, exe=os.sys.executable)],
                           [dict(pid=1073741821, created=True, exe=os.sys.executable)],
                           [dict(pid=1073741821, created=1.0, exe='')]):
            with self.subTest(identities=identities):
                ended.update(capture_worker_pids=[1073741821], capture_worker_identities=identities)
                write_json(path, ended)
                with self.assertRaises(ValueError):
                    self.plan(source, artifacts, origin)
                self.assertFalse((origin.parent / 'new-session').exists())

    def test_stop_preserves_specific_checkpoint_integrity_failure(self):
        cls, source, artifacts, origin, slot = self.origin('artemis')
        session = cls(self.plan(source, artifacts, origin))
        session.prepare()
        slot.write_bytes(b'GQA_SAVE1 124\n')
        result = session.stop()
        self.assertEqual(result['state'], 'cleanup_failed')
        self.assertIs(result['checkpoint_unchanged'], False)
        self.assertEqual(result.get('checkpoint_error'), 'checkpoint_save_changed')
        self.assertEqual(read_json(session.root / 'cleanup.json'), result)

    def test_checkpoint_must_not_overlap_source_artifacts_or_new_destination(self):
        cls, source, artifacts, origin, slot = self.origin('gamemaker')
        for directory in (source, artifacts):
            with self.assertRaises(ValueError):
                self.plan(source, artifacts, directory)
        for destination in (origin, origin / 'child', origin.parent):
            with self.assertRaises(ValueError):
                self.plan(source, artifacts, origin, destination)

    def test_registered_easyrpg_log_is_not_a_slot_and_is_never_migrated(self):
        cls, source, artifacts, origin, slot = self.origin('easyrpg')
        log = slot.parent / 'easyrpg_log.txt'
        log.write_text('runtime diagnostic output', encoding='utf-8')
        plan = self.plan(source, artifacts, origin)
        self.assertEqual(plan['checkpoint']['files'], {SLOTS['easyrpg']: admission.file_digest(slot)})
        session = cls(plan)
        session.prepare()
        self.assertFalse((session.root / 'runtime/save/easyrpg_log.txt').exists())
        self.assertEqual(log.read_text('utf-8'), 'runtime diagnostic output')

    def test_artemis_backup_is_not_migrated_and_pending_write_is_refused(self):
        cls, source, artifacts, origin, slot = self.origin('artemis')
        backup = slot.with_name(slot.name + '.previous')
        backup.write_bytes(b'GQA_SAVE1 80\n')
        session = cls(self.plan(source, artifacts, origin))
        session.prepare()
        self.assertEqual((session.root / SLOTS['artemis']).read_bytes(), b'GQA_SAVE1 120\n')
        self.assertFalse((session.root / SLOTS['artemis']).with_name(backup.name).exists())
        self.assertEqual(backup.read_bytes(), b'GQA_SAVE1 80\n')
        slot.with_name(slot.name + '.next').write_bytes(b'GQA_SAVE1 200\n')
        with self.assertRaisesRegex(ValueError, 'checkpoint_slots_not_registered'):
            self.plan(source, artifacts, origin, origin.parent / 'pending-session')

    def test_artemis_runtime_metadata_is_not_a_slot_and_is_never_migrated(self):
        cls, source, artifacts, origin, slot = self.origin('artemis')
        for name in ('system.dat', 'saveg.dat'):
            (slot.parent / name).write_bytes(b'local runtime metadata')
        plan = self.plan(source, artifacts, origin)
        self.assertEqual(plan['checkpoint']['files'], {SLOTS['artemis']: admission.file_digest(slot)})
        session = cls(plan)
        session.prepare()
        for name in ('system.dat', 'saveg.dat'):
            self.assertFalse((session.root / SLOTS['artemis']).with_name(name).exists())
            self.assertEqual((slot.parent / name).read_bytes(), b'local runtime metadata')
        (slot.parent / 'unknown.dat').write_bytes(b'not registered')
        with self.assertRaisesRegex(ValueError, 'checkpoint_slots_not_registered'):
            self.plan(source, artifacts, origin, origin.parent / 'unknown-session')

    def test_artemis_accepts_only_canonical_registered_progress_format(self):
        from gameqakit.authored_checkpoint import _save
        cls, source, artifacts, origin, slot = self.origin('artemis')
        for body in (b'GQA_SAVE1 80\n', b'GQA_SAVE1 540\n', b'GQA_SAVE1 120\n'):
            slot.write_bytes(body)
            self.assertEqual(_save(slot, 'artemis'), hashlib.sha256(body).hexdigest())
        for body in (b'GQA_SAVE1 79\n', b'GQA_SAVE1 541\n', b'GQA_SAVE1 0120\n',
                     b'GQA_SAVE1 120.0\n', b'GQA_SAVE1 120\r\n', b'GQA_SAVE1 120\nextra',
                     b'GQA_SAVE2 120\n', b'{"x":120}', b'GQA_SAVE1 ' + b'9' * 200 + b'\n'):
            with self.subTest(body=body):
                slot.write_bytes(body)
                with self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                    _save(slot, 'artemis')

    def test_prepared_save_mutation_is_refused_before_any_host_launch(self):
        for engine in SLOTS:
            cls, source, artifacts, origin, slot = self.origin(engine)
            session = cls(self.plan(source, artifacts, origin))
            session.prepare()
            (session.root / SLOTS[engine]).write_bytes(b'changed before start')
            with mock.patch.object(session, '_run_host') as run:
                with self.assertRaisesRegex(ValueError, 'runtime_changed'):
                    session.start()
                run.assert_not_called()
            self.assertEqual(slot.read_bytes(), CONTENTS[engine])

    def test_changed_copy_during_preparation_never_seals_a_baseline(self):
        for engine in SLOTS:
            cls, source, artifacts, origin, slot = self.origin(engine)
            session = cls(self.plan(source, artifacts, origin))
            copyfile = shutil.copyfile
            def corrupt(source_path, destination_path, *args, **kwargs):
                result = copyfile(source_path, destination_path, *args, **kwargs)
                if Path(source_path) == slot:
                    Path(destination_path).write_bytes(b'changed copy')
                return result
            with mock.patch('shutil.copyfile', side_effect=corrupt):
                with self.assertRaisesRegex(ValueError, 'checkpoint_copy_changed'):
                    session.prepare()
            self.assertIsNone(session.baseline)
            self.assertEqual(slot.read_bytes(), CONTENTS[engine])


if __name__ == '__main__':
    unittest.main()
