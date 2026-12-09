"""MV/MZ 专用检查点的计划确认、文件隔离及失败保留。"""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

from gameqakit import admission, cli, mcp_server
from plugins.rpgmaker_js import prepare as recipe
from plugins.rpgmaker_js.session import RpgMakerSession
from tests import test_rpgmaker_admission as fixtures


class RpgMakerCheckpointTests(unittest.TestCase):
    engine = 'rpgmaker_mv'
    extension = 'rpgsave'

    def setUp(self):
        fixtures.RpgMakerAdmissionTests.setUp(self)
        self.checkpoint = self.root / 'checkpoint'
        self.checkpoint.mkdir()
        self.slot = 'file1.' + self.extension
        self.index = 'global.' + self.extension
        (self.checkpoint / self.slot).write_bytes(b'branch point')
        (self.checkpoint / self.index).write_bytes(b'test save index')

    def inspect(self, **options):
        return mcp_server.t_game_inspect({'path': str(self.source),
            'artifacts': str(self.artifacts), 'checkpoint': str(self.checkpoint), **options})

    def checkpoint_plan(self, name='seeded-session'):
        return admission.make_plan(self.source, self.root / name, artifacts=self.artifacts,
                                   checkpoint=self.checkpoint)

    def prepared(self, name='seeded-session'):
        session = RpgMakerSession(self.checkpoint_plan(name))
        session.prepare()
        return session

    def test_mcp_plan_carries_read_only_checkpoint_and_data_policy(self):
        before = recipe.manifest(self.root)
        result = self.inspect(destination=str(self.root / 'seeded-session'))
        self.assertEqual(result['launch_readiness'], 'ready', result['blockers'])
        self.assertEqual(result['plan']['checkpoint'], {'directory': str(self.checkpoint), 'files': {
            self.slot: hashlib.sha256(b'branch point').hexdigest(),
            self.index: hashlib.sha256(b'test save index').hexdigest()}})
        self.assertEqual(result['checkpoint'], result['plan']['checkpoint'])
        self.assertIn('checkpoint', result['plan']['data_policy'])
        self.assertEqual(recipe.manifest(self.root), before)

    def test_imports_only_test_saves_before_baseline_and_preserves_all_inputs(self):
        last = 'file7.' + self.extension
        (self.checkpoint / last).write_bytes(b'last test slot')
        original, seed = recipe.manifest(self.source), recipe.manifest(self.checkpoint)
        session = self.prepared()
        app = session.root / 'runtime/app'
        self.assertEqual(recipe.manifest(app / 'save'), seed)
        for name, digest in seed.items():
            self.assertEqual(session.baseline['app/save/' + name], digest)
        self.assertEqual(recipe.manifest(self.source), original)
        self.assertEqual(recipe.manifest(self.checkpoint), seed)
        result = session.stop()
        self.assertEqual(result['state'], 'stopped')
        self.assertTrue(result['checkpoint_unchanged'])
        self.assertFalse(result['runtime_retained'])

    def test_rejects_protected_auto_other_format_and_extra_files(self):
        other = 'rmmzsave' if self.extension == 'rpgsave' else 'rpgsave'
        names = ['file0.' + self.extension, 'file8.' + self.extension,
                 'file9.' + self.extension, 'file10.' + self.extension,
                 'file01.' + self.extension, 'file1.' + other,
                 'global.' + other, self.slot + '.bak', 'config.' + self.extension, 'extra.js']
        for name in names:
            with self.subTest(name=name):
                item = self.checkpoint / name
                item.write_bytes(b'rejected')
                try:
                    result = self.inspect(destination=str(self.root / 'session'))
                    self.assertEqual(result['launch_readiness'], 'blocked')
                    self.assertEqual(result['blockers'][-1]['field'], 'checkpoint')
                    self.assertNotIn('plan', result)
                finally:
                    item.unlink()
        self.assertFalse((self.root / 'session').exists())

    def test_missing_global_index_or_test_slot_and_nested_directories_are_blocked(self):
        for name in (self.index, self.slot):
            with self.subTest(missing=name):
                item = self.checkpoint / name
                data = item.read_bytes()
                item.unlink()
                try:
                    self.assertEqual(self.inspect()['launch_readiness'], 'blocked')
                finally:
                    item.write_bytes(data)
        extra = self.checkpoint / 'folder'
        extra.mkdir()
        self.assertEqual(self.inspect()['launch_readiness'], 'blocked')
        extra.rmdir()
        self.assertEqual(self.inspect(checkpoint=str(self.root / 'missing'))['launch_readiness'], 'blocked')

    def test_checkpoint_paths_cannot_overlap_source_artifacts_or_destination(self):
        for directory in (self.source, self.artifacts, self.root):
            with self.subTest(directory=directory):
                result = self.inspect(checkpoint=str(directory))
                self.assertEqual(result['launch_readiness'], 'blocked')
        for destination in (self.checkpoint, self.checkpoint / 'child', self.root):
            with self.subTest(destination=destination), self.assertRaises(ValueError):
                admission.make_plan(self.source, destination, artifacts=self.artifacts, checkpoint=self.checkpoint)

    def test_changes_after_confirmation_are_rejected_before_creating_session(self):
        for change in ('modify', 'add', 'remove', 'index'):
            with self.subTest(change=change):
                plan = self.checkpoint_plan()
                item = self.checkpoint / (self.index if change == 'index' else self.slot)
                before = item.read_bytes()
                added = self.checkpoint / ('file2.' + self.extension)
                if change == 'add':
                    added.write_bytes(b'new slot')
                elif change == 'remove':
                    item.unlink()
                else:
                    item.write_bytes(b'changed')
                try:
                    with self.assertRaises(ValueError):
                        RpgMakerSession(plan).prepare()
                    self.assertFalse(Path(plan['destination']).exists())
                finally:
                    item.write_bytes(before)
                    if added.exists():
                        added.unlink()

    def test_forged_or_removed_checkpoint_cannot_bypass_plan_confirmation(self):
        plan = self.checkpoint_plan()
        changed = {**plan, 'checkpoint': {**plan['checkpoint'], 'files': {self.slot: '0' * 64}}}
        with self.assertRaises(ValueError):
            RpgMakerSession(changed).prepare()
        changed = dict(plan)
        changed.pop('checkpoint')
        with self.assertRaises(ValueError):
            RpgMakerSession(changed).prepare()
        self.assertFalse(Path(plan['destination']).exists())

    def test_mutation_during_copy_or_baseline_sealing_does_not_create_startable_baseline(self):
        copy = shutil.copy2
        for changed in ('input', 'copy', 'baseline'):
            with self.subTest(changed=changed):
                (self.checkpoint / self.slot).write_bytes(b'branch point')
                plan = self.checkpoint_plan('session-' + changed)
                runtime = Path(plan['destination']) / 'runtime'
                def mutate(source, destination, *args, **kwargs):
                    result = copy(source, destination, *args, **kwargs)
                    if Path(source) == self.checkpoint / self.slot:
                        target = Path(source) if changed == 'input' else Path(destination)
                        target.write_bytes(b'changed during copy')
                    return result
                manifest = recipe.manifest
                def seal(directory):
                    save = runtime / 'app/save' / self.slot
                    if Path(directory) == runtime and save.exists():
                        save.write_bytes(b'changed before sealing')
                    return manifest(directory)
                patch = (mock.patch.object(recipe, 'manifest', side_effect=seal) if changed == 'baseline'
                         else mock.patch.object(recipe.shutil, 'copy2', side_effect=mutate))
                with patch, self.assertRaisesRegex(ValueError, 'checkpoint_changed|checkpoint_copy_changed'):
                    RpgMakerSession(plan).prepare()
                self.assertFalse((Path(plan['destination']) / 'runtime-before.json').exists())

    def test_copy_failure_retains_partial_runtime_and_checkpoint_record(self):
        session = RpgMakerSession(self.checkpoint_plan())
        copy = shutil.copy2
        def fail(source, destination, *args, **kwargs):
            if Path(source).parent == self.checkpoint:
                raise OSError('simulated checkpoint copy failure')
            return copy(source, destination, *args, **kwargs)
        with mock.patch.object(recipe.shutil, 'copy2', side_effect=fail):
            with self.assertRaisesRegex(OSError, 'copy failure'):
                session.prepare()
        self.assertTrue((session.root / 'checkpoint-before.json').exists())
        self.assertFalse((session.root / 'runtime-before.json').exists())
        self.assertTrue(session.stop()['runtime_retained'])
        self.assertEqual((self.checkpoint / self.slot).read_bytes(), b'branch point')

    def test_two_seeded_branches_have_independent_progress_and_cleanup(self):
        one, two = self.prepared('branch-a'), self.prepared('branch-b')
        save = one.root / 'runtime/app/save' / self.slot
        save.write_bytes(b'branch a progress')
        result = one.stop()
        self.assertTrue(result['runtime_retained'])
        self.assertTrue(result['checkpoint_unchanged'])
        self.assertEqual((two.root / 'runtime/app/save' / self.slot).read_bytes(), b'branch point')
        self.assertEqual((self.checkpoint / self.slot).read_bytes(), b'branch point')
        self.assertEqual(two.stop()['state'], 'stopped')
        self.assertEqual(save.read_bytes(), b'branch a progress')

    def test_changed_or_deleted_checkpoint_makes_cleanup_fail_and_retains_runtime(self):
        for change in ('modify', 'remove'):
            with self.subTest(change=change):
                item = self.checkpoint / self.slot
                item.write_bytes(b'branch point')
                session = self.prepared('cleanup-' + change)
                if change == 'remove':
                    item.unlink()
                else:
                    item.write_bytes(b'externally changed')
                result = session.stop()
                self.assertEqual(result['state'], 'cleanup_failed')
                self.assertFalse(result['checkpoint_unchanged'])
                self.assertTrue(result['runtime_retained'])

    def test_cancelled_or_mutated_prepared_save_never_launches_target(self):
        session = self.prepared()
        with mock.patch('plugins.rpgmaker_js.session.DesktopProcess') as target:
            with self.assertRaises(InterruptedError):
                session.start(lambda: True)
            (session.root / 'runtime/app/save' / self.slot).write_bytes(b'changed')
            with self.assertRaisesRegex(RuntimeError, 'runtime_changed'):
                session.start()
            target.assert_not_called()
        self.assertTrue(session.stop()['runtime_retained'])

    @unittest.skipUnless(os.name == 'nt', 'Windows directory junction boundary')
    def test_checkpoint_directory_junction_is_rejected(self):
        link = self.root / 'checkpoint-link'
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(self.checkpoint)],
                       check=True, capture_output=True)
        self.addCleanup(lambda: link.rmdir() if link.is_junction() else None)
        self.assertEqual(self.inspect(checkpoint=str(link))['launch_readiness'], 'blocked')

    def test_cli_and_branch_queue_use_same_checkpoint_plan(self):
        from gameqakit import branch_queue
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(['game', 'inspect', str(self.source), '--artifacts', str(self.artifacts),
                '--checkpoint', str(self.checkpoint), '--destination', str(self.root / 'cli-session')])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['checkpoint']['files'][self.slot],
                         hashlib.sha256(b'branch point').hexdigest())
        specs = [{'id': name, 'path': str(self.source), 'artifacts': str(self.artifacts),
                  'destination': str(self.root / name), 'checkpoint': str(self.checkpoint)}
                 for name in ('route-a', 'route-b')]
        plan = branch_queue.make_plan(specs, max_active=2, report_directory=self.root / 'batch-report')
        self.assertEqual(len(plan['branches']), 2)
        for branch in plan['branches']:
            self.assertEqual(branch['plan']['checkpoint']['directory'], str(self.checkpoint))


class RpgMakerMzCheckpointTests(RpgMakerCheckpointTests):
    engine = 'rpgmaker_mz'
    extension = 'rmmzsave'


if __name__ == '__main__':
    unittest.main()
