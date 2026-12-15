"""固定原生自写存读档探针的停机来源与单档迁移边界。"""
import copy
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

from gameqakit import admission
from gameqakit.sessions import read_json, write_json

SLOTS = {'godot': 'appdata/gameqa-godot-fixture/progress.json',
         'hsp3': 'runtime/progress.bin', 'unity_mono': 'savedata/progress.json', 'emuera': 'runtime/save01.sav'}
CONTENTS = {'godot': b'{"version":1,"x":84.0}', 'hsp3': struct.pack('<i', 52),
            'unity_mono': b'{"format":1,"x":0.6,"y":0.0}',
            'emuera': (Path(__file__).parent / 'emuera_fixture/storage-save01.sav').read_bytes()}
EXECUTABLES = {'godot': 'godot-runtime.exe', 'hsp3': 'hsp3.exe', 'unity_mono': 'GameQaUnityProbe.exe',
               'emuera': 'GameQaEmuera.exe'}


class NativeCheckpointTests(unittest.TestCase):
    def setUp(self):
        from gameqakit import native_checkpoint
        self.module = native_checkpoint
        temp = tempfile.TemporaryDirectory(prefix='native-checkpoint-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.recipe = mock.Mock()
        self.recipe.source_digests.return_value = {'source': '1' * 64}
        self.recipe.artifact_digests.return_value = {'runtime': '2' * 64}
        self.recipe.storage_profile.return_value = True
        self.recipe.SCRIPT = 'gameqa-hsp-fixture.ax'
        self.recipe.RUNTIME = 'hsp3.exe'
        self.recipe.BRIDGE = 'GameQaHsp.dll'
        patch = mock.patch.object(native_checkpoint, '_recipe', return_value=self.recipe)
        patch.start()
        self.addCleanup(patch.stop)

    def origin(self, engine):
        root = self.root / engine
        source, artifacts, origin = (root / name for name in ('source', 'artifacts', 'origin'))
        source.mkdir(parents=True)
        artifacts.mkdir()
        slot = origin / SLOTS[engine]
        slot.parent.mkdir(parents=True)
        slot.write_bytes(CONTENTS[engine])
        executable = str(origin / 'runtime' / EXECUTABLES[engine])
        token = 'a' * 32
        processes = [dict(pid=1073741823, created=1.0, exe=executable),
                     dict(pid=1073741822, created=1.0, exe=os.sys.executable)]
        write_json(origin / 'session.json', dict(state='stopped', session_id=token, worker_pid=1073741822))
        write_json(origin / 'bridge/connection.json', dict(session_id=token, pid=1073741823,
                   exe_path=executable, engine=engine))
        write_json(origin / 'cleanup.json', dict(state='stopped', target_exited=True,
                   release_confirmed=True, source_unchanged=True,
                   runtime_source_unchanged=True, artifact_unchanged=True))
        write_json(origin / 'checkpoint-origin.json', dict(schema_version=1, engine=engine,
                   directory=str(origin.resolve()), session_id=token, processes=processes,
                   source_digests=self.recipe.source_digests(source), artifact_digests=self.recipe.artifact_digests(artifacts),
                   files={SLOTS[engine]: admission.file_digest(slot)}))
        return source, artifacts, origin, slot

    def snapshot(self, engine, source, artifacts, origin):
        return self.module.checkpoint_snapshot(origin, engine=engine, source=source, artifacts=artifacts)

    def test_only_native_single_save_is_selected_without_modifying_origin(self):
        for engine in SLOTS:
            with self.subTest(engine=engine):
                source, artifacts, origin, slot = self.origin(engine)
                before = {str(p): p.read_bytes() for p in origin.rglob('*') if p.is_file()}
                snapshot = self.snapshot(engine, source, artifacts, origin)
                self.assertEqual(snapshot['files'], {SLOTS[engine]: admission.file_digest(slot)})
                self.assertEqual({str(p): p.read_bytes() for p in origin.rglob('*') if p.is_file()}, before)

    def test_godot_shader_cache_is_checked_for_links_but_not_migrated(self):
        source, artifacts, origin, slot = self.origin('godot')
        cache = slot.parent / 'shader_cache/CanvasShaderGLES3/registered'
        cache.mkdir(parents=True)
        (cache / 'compiled.cache').write_bytes(b'engine-generated shader cache')
        with mock.patch.object(self.module, 'no_links', wraps=admission.no_links) as guard:
            snapshot = self.snapshot('godot', source, artifacts, origin)
            guard.assert_any_call(cache / 'compiled.cache')
        self.assertEqual(snapshot['files'], {SLOTS['godot']: admission.file_digest(slot)})
        def reject_cache(path):
            if path == cache:
                raise ValueError('checkpoint_cache_link')
            admission.no_links(path)
        with mock.patch.object(self.module, 'no_links', side_effect=reject_cache), \
                self.assertRaisesRegex(ValueError, 'checkpoint_cache_link'):
            self.snapshot('godot', source, artifacts, origin)
        extra = slot.parent / 'other-data/unregistered.json'
        extra.parent.mkdir()
        extra.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.snapshot('godot', source, artifacts, origin)

    def test_missing_bad_extra_or_oversized_save_is_refused(self):
        for engine in SLOTS:
            source, artifacts, origin, slot = self.origin(engine)
            for mode in ('missing', 'bad', 'extra', 'oversized'):
                with self.subTest(engine=engine, mode=mode):
                    slot.write_bytes(CONTENTS[engine])
                    extra = slot.parent / 'slot-9.json'
                    if mode == 'missing':
                        slot.unlink()
                    elif mode == 'bad':
                        slot.write_bytes(b'bad')
                    elif mode == 'extra':
                        extra.write_bytes(b'no')
                    else:
                        slot.write_bytes(b'x' * 4097)
                    with self.assertRaises(ValueError):
                        self.snapshot(engine, source, artifacts, origin)
                    if extra.exists():
                        extra.unlink()

    def test_malformed_valid_json_never_counts_as_native_save(self):
        for engine, bodies in {
            'godot': [b'[]', b'{"version":true,"x":3}', b'{"version":1,"x":NaN}', b'{"version":1,"x":true}',
                      b'{"version":1,"x":' + b'9' * 1000 + b'}'],
            'hsp3': [struct.pack('<i', -1), struct.pack('<i', 999999), b'12345678'],
            'unity_mono': [b'{"format":1,"x":4,"y":0}', b'{"format":1,"x":0,"y":NaN}', b'{"format":true,"x":0,"y":0}',
                           b'{"format":1,"x":' + b'9' * 1000 + b',"y":0}'],
        }.items():
            source, artifacts, origin, slot = self.origin(engine)
            for body in bodies:
                with self.subTest(engine=engine, body=body):
                    slot.write_bytes(body)
                    with self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                        self.module._save(slot, engine)

    def test_emuera_only_registered_authored_save_is_accepted(self):
        source, artifacts, origin, slot = self.origin('emuera')
        for body in (CONTENTS['emuera'].replace(b'123', b'999', 1), b'731516\n1000\nforeign-save',
                     b'{}', CONTENTS['emuera'] + b'extra'):
            with self.subTest(body=body[:40]):
                slot.write_bytes(body)
                with self.assertRaisesRegex(ValueError, 'invalid_checkpoint_save'):
                    self.module._save(slot, 'emuera')
        slot.write_bytes(CONTENTS['emuera'])
        self.assertEqual(self.module._save(slot, 'emuera'), admission.file_digest(slot))

    def test_live_process_even_with_stopped_metadata_is_refused(self):
        import psutil
        process = psutil.Process()
        for engine in SLOTS:
            source, artifacts, origin, slot = self.origin(engine)
            proof = read_json(origin / 'checkpoint-origin.json')
            proof['processes'].append(dict(pid=process.pid, created=process.create_time(), exe=process.exe()))
            write_json(origin / 'checkpoint-origin.json', proof)
            with self.assertRaisesRegex(ValueError, 'checkpoint_process_alive'):
                self.snapshot(engine, source, artifacts, origin)

    def test_source_artifacts_connection_cleanup_session_and_slot_changes_are_refused(self):
        for engine in SLOTS:
            source, artifacts, origin, slot = self.origin(engine)
            for name, key, value in (('checkpoint-origin.json', 'source_digests', {}),
                                     ('checkpoint-origin.json', 'artifact_digests', {}),
                                     ('bridge/connection.json', 'pid', 1),
                                     ('bridge/connection.json', 'exe_path', str(self.root / 'wrong.exe')),
                                     ('cleanup.json', 'release_confirmed', False),
                                     ('cleanup.json', 'state', 'cleanup_failed'),
                                     ('session.json', 'state', 'failed'),
                                     ('session.json', 'worker_pid', 1),
                                     ('checkpoint-origin.json', 'files', {})):
                with self.subTest(engine=engine, name=name, key=key):
                    record = read_json(origin / name)
                    changed = copy.deepcopy(record)
                    changed[key] = value
                    write_json(origin / name, changed)
                    with self.assertRaises(ValueError):
                        self.snapshot(engine, source, artifacts, origin)
                    write_json(origin / name, record)

    def test_failed_checkpoint_prepare_never_grants_start_capability(self):
        class Base:
            def __init__(inner, plan):
                inner.plan, inner.root = plan, self.root
                inner.started = False

            def prepare(inner):
                return None

            def start(inner, cancelled):
                inner.started = True

        class Session(self.module.NativeCheckpointSession, Base):
            pass

        for engine in SLOTS:
            with self.subTest(engine=engine):
                session = Session(dict(engine=engine, storage_probe=True, checkpoint={'directory': 'unused'}))
                session._checkpoint_snapshot = mock.Mock(side_effect=ValueError('changed_origin'))
                with self.assertRaisesRegex(ValueError, 'changed_origin'):
                    session.prepare()
                with self.assertRaisesRegex(RuntimeError, 'checkpoint_prepare_incomplete'):
                    session.start()
                self.assertFalse(session.started)

    def test_emuera_host_empty_environment_directories_do_not_block_checkpoint(self):
        source, artifacts, origin, slot = self.origin('emuera')
        for name in ('csv', 'erb', 'sav', 'appdata', 'localappdata', 'tmp'):
            (slot.parent / name).mkdir()
        snapshot = self.snapshot('emuera', source, artifacts, origin)
        self.assertEqual(snapshot['files'], {SLOTS['emuera']: admission.file_digest(slot)})
        for name in ('appdata', 'localappdata', 'tmp'):
            extra = slot.parent / name / 'unexpected.sav'
            extra.write_bytes(b'unregistered')
            with self.subTest(directory=name), self.assertRaises(ValueError):
                self.snapshot('emuera', source, artifacts, origin)
            extra.unlink()
        (slot.parent / 'unknown-empty').mkdir()
        with self.assertRaises(ValueError):
            self.snapshot('emuera', source, artifacts, origin)

    def test_unregistered_source_and_overlapping_paths_are_refused(self):
        source, artifacts, origin, slot = self.origin('godot')
        self.recipe.storage_profile.return_value = False
        with self.assertRaises(ValueError):
            self.snapshot('godot', source, artifacts, origin)
        self.recipe.storage_profile.return_value = True
        for path in (source, artifacts, origin.parent):
            with self.assertRaises(ValueError):
                self.snapshot('godot', source, artifacts, path)


COMPONENTS = os.environ.get('GAMEQAKIT_TEST_NATIVE_MANAGED')


@unittest.skipUnless(COMPONENTS, '需已有的三引擎固定存读档源与组件目录')
class NativeStorageAdmissionTests(unittest.TestCase):
    def test_registered_storage_sources_create_only_exact_reviewable_plans(self):
        for name in ('godot', 'hsp', 'unity'):
            with self.subTest(engine=name):
                root = Path(COMPONENTS) / name
                result = admission.inspect(root / 'source', artifacts=root / 'artifacts')
                self.assertEqual(result['launch_readiness'], 'ready', result['blockers'])
                self.assertIn('storage', result['profile_id'])
                plan = admission.make_plan(root / 'source', root / 'unit-plan-never-created', artifacts=root / 'artifacts')
                self.assertTrue(plan['storage_probe'])
                self.assertFalse(Path(plan['destination']).exists())

    def test_bare_save_is_not_an_accepted_checkpoint(self):
        for name in ('godot', 'hsp', 'unity'):
            root = Path(COMPONENTS) / name
            with tempfile.TemporaryDirectory() as temporary:
                file = Path(temporary) / 'progress.json'
                file.write_text('{"version":1,"x":84}', 'utf-8')
                result = admission.inspect(root / 'source', artifacts=root / 'artifacts', checkpoint=file)
                self.assertEqual(result['launch_readiness'], 'blocked')
                self.assertIn('checkpoint_not_ready', [row['code'] for row in result['blockers']])
