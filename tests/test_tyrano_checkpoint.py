"""固定 Tyrano 自产 quicksave 的格式、停机来源与跨会话准备边界。"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote, unquote

import psutil

from gameqakit import admission
from gameqakit.authored_checkpoint import _save, checkpoint_snapshot
from gameqakit.sessions import read_json, write_json
from plugins.tyrano import prepare as recipe
from plugins.tyrano.session import TyranoSession

BASE = Path(__file__).resolve().parents[1]
SLOT = 'runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav'
BODY = (BASE / 'tests/tyrano_fixture/quicksave.sav').read_bytes()


class TyranoCheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tyrano-checkpoint-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source, self.artifacts, self.origin = (self.root / name for name in ('source', 'artifacts', 'origin'))
        self.source.mkdir()
        shutil.copyfile(BASE / 'plugins/tyrano/samples' / recipe.SCRIPT, self.source / recipe.SCRIPT)
        for name in (*recipe.ROOT_FILES, recipe.APP + 'index.html', recipe.CONFIG,
                     'locales/en-US.pak', recipe.APP + 'tyrano/engine.js'):
            path = self.artifacts / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'controlled runtime registration; never launched')
        manifest = {p.relative_to(self.artifacts).as_posix(): admission.file_digest(p)
                    for p in self.artifacts.rglob('*') if p.is_file()}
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
        write_json(self.origin / 'bridge/termination.json', dict(engine='tyranoscript', session_id=token,
                   pid=1073741823, exe_path=str(self.origin / 'runtime' / recipe.EXECUTABLE),
                   target_alive=False, reason='stop_requested', capture_worker_pids=[]))
        write_json(self.origin / 'checkpoint-origin.json', dict(schema_version=1, engine='tyranoscript',
                   directory=str(self.origin.resolve()), session_id=token,
                   source_digests=recipe.source_digests(self.source), artifact_digests=recipe.artifact_digests(self.artifacts),
                   files={SLOT: hashlib.sha256(BODY).hexdigest()},
                   processes=[dict(pid=1073741823, created=1.0, exe=str(self.origin / 'runtime' / recipe.EXECUTABLE)),
                              dict(pid=1073741822, created=1.0, exe=os.sys.executable)]))

    def plan(self):
        return admission.make_plan(self.source, self.root / 'new-session', artifacts=self.artifacts,
                                   checkpoint=self.origin)

    def snapshot(self):
        return checkpoint_snapshot(self.origin, engine='tyranoscript', source=self.source, artifacts=self.artifacts)

    def test_native_save_accepts_only_phase_and_timestamp_variation(self):
        value = json.loads(unquote(BODY.decode('utf-8')))
        for phase in (0, 1, 123):
            with self.subTest(phase=phase):
                value['stat']['f']['phase'] = phase
                value['save_date'] = '2026/12/16%u30000%uFF1A00%uFF1A00'
                self.slot.write_text(quote(json.dumps(value, ensure_ascii=False)), encoding='utf-8')
                self.assertEqual(_save(self.slot, 'tyranoscript'), admission.file_digest(self.slot))

    def test_script_html_foreign_scenario_and_invalid_phase_are_rejected(self):
        original = json.loads(unquote(BODY.decode('utf-8')))
        for mode in ('script', 'html', 'scenario', 'phase-bool', 'phase-negative', 'extra'):
            value = copy.deepcopy(original)
            if mode == 'script':
                value['stat']['buff_script'] = 'unexpected code'
            elif mode == 'html':
                value['layer']['layer_free'] = '<script>unexpected</script>'
            elif mode == 'scenario':
                value['stat']['current_scenario'] = 'foreign.ks'
            elif mode == 'extra':
                value['stat']['f']['unknown'] = 1
            else:
                value['stat']['f']['phase'] = True if mode == 'phase-bool' else -1
            self.slot.write_text(quote(json.dumps(value)), encoding='utf-8')
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                _save(self.slot, 'tyranoscript')

    def test_preparation_imports_only_owned_save_before_baseline(self):
        for name in ('gameqa_tyrano_fixture_sf.sav', 'gameqa_tyrano_fixture_tyrano_data.sav'):
            (self.slot.parent / name).write_bytes(b'old system metadata; do not migrate')
        write_json(self.origin / 'data/userdata/old-identity.json', {'token': 'not-imported'})
        plan = self.plan()
        self.assertEqual(plan['checkpoint']['files'], {SLOT: hashlib.sha256(BODY).hexdigest()})
        session = TyranoSession(plan)
        session.prepare()
        self.assertEqual((session.root / SLOT).read_bytes(), BODY)
        self.assertEqual(session._copied_digests(), session.baseline)
        self.assertEqual(read_json(session.root / 'checkpoint-before.json'), plan['checkpoint'])
        self.assertEqual(list(session.runtime.glob('*.sav')), [session.root / SLOT])
        self.assertFalse((session.root / 'data').exists())
        self.assertEqual(session.stop()['state'], 'stopped')
        self.assertEqual(self.slot.read_bytes(), BODY)

    def test_extra_save_is_not_a_registered_slot(self):
        (self.slot.parent / 'foreign.sav').write_bytes(BODY)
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
            TyranoSession(plan).prepare()
        self.assertFalse(Path(plan['destination']).exists())

    def test_prepared_save_mutation_is_rejected_without_host(self):
        session = TyranoSession(self.plan())
        session.prepare()
        (session.root / SLOT).write_bytes(BODY + b'changed')
        with self.assertRaisesRegex(ValueError, 'runtime_changed'):
            session.start()
        self.assertIsNone(session.host)

    def test_imported_origin_mutation_is_recorded_as_cleanup_failure(self):
        session = TyranoSession(self.plan())
        session.prepare()
        self.slot.write_bytes(BODY + b'changed')
        result = session.stop()
        self.assertEqual(result['state'], 'cleanup_failed')
        self.assertIs(result['checkpoint_unchanged'], False)
        self.assertTrue(result['checkpoint_error'])
