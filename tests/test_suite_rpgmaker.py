"""MV/MZ 套件的真实文件计划与检查点隔离；不替代 SDK 玩法验证。"""
from pathlib import Path
import unittest

from gameqakit import admission, route_suite, suite_run
from gameqakit.game_session import Binding
from gameqakit.route_report import RouteRun
from plugins.rpgmaker_js import prepare as recipe
from plugins.rpgmaker_js.session import RpgMakerSession
from tests import test_rpgmaker_admission as admission_fixture
from tests.test_route_report import FileBridge


class SuiteRpgMakerTests(unittest.TestCase):
    engine = 'rpgmaker_mv'
    extension = 'rpgsave'

    def setUp(self):
        admission_fixture.RpgMakerAdmissionTests.setUp(self)
        self.checkpoint = self.root / 'checkpoint'
        self.checkpoint.mkdir()
        for name in ('file1.' + self.extension, 'global.' + self.extension):
            (self.checkpoint / name).write_bytes(name.encode())
        bridge = FileBridge(self.root / 'reference')
        self.addCleanup(bridge.close)
        binding = Binding()
        self.addCleanup(binding.close)
        binding.bind(bridge.root, 'route-session')
        route = RouteRun(binding, '检查固定 SDK 菜单')
        step = route.step('menu', '菜单显示', 'wait', frames=1)
        self.assertEqual(step['state'], 'done')
        route.finish('passed', '仅用于文件计划测试的自写桥夹具')
        cases = []
        for number in range(2):
            target = self.root / ('case-' + str(number))
            route_suite.save_case(route.directory / 'report.json', target, name='路线 ' + str(number),
                                  start='加载专用测试检查点', engine=self.engine)
            cases.append(target)
        route_suite.save_suite(cases, self.root / 'suite', name='固定 SDK 双路线')
        self.peers = []
        self.runner = suite_run.SuiteRun(peer_factory=self.forbid_launch)
        self.addCleanup(self.runner.close)

    def forbid_launch(self, directory):
        self.peers.append(directory)
        raise AssertionError('只读计划测试不应启动实例')

    def make_suite_plan(self, directory='run'):
        return suite_run.make_plan(self.root / 'suite', source=self.source, artifacts=self.artifacts,
                                   directory=self.root / directory, checkpoint=self.checkpoint)

    def test_readonly_plan_binds_every_case_to_the_same_checkpoint_with_unique_outputs(self):
        inputs = (self.source, self.artifacts, self.checkpoint, self.root / 'suite')
        before = [recipe.manifest(path) for path in inputs]
        plan = self.make_suite_plan()
        self.assertEqual([recipe.manifest(path) for path in inputs], before)
        rows = plan['batch']['branches']
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row['plan']['destination'] for row in rows}), 2)
        for row in rows:
            self.assertEqual(row['plan']['engine'], self.engine)
            self.assertEqual(row['plan']['checkpoint']['files'], recipe.manifest(self.checkpoint))
            self.assertEqual(Path(row['plan']['checkpoint']['directory']), self.checkpoint)
        self.assertFalse((self.root / 'run').exists())

    def test_confirmed_start_and_cancel_before_first_advance_never_launches(self):
        state = self.runner.start(self.make_suite_plan(), confirm=True)
        self.assertEqual(state['state'], 'running')
        self.assertEqual(self.peers, [])
        self.assertEqual(self.runner.cancel()['state'], 'cancelled')
        state = self.runner.advance(request_id='after-cancel')
        self.assertTrue(state['settled'])
        self.assertEqual(self.peers, [])
        self.assertFalse((self.root / 'run/sessions').exists())

    def test_checkpoint_slot_or_global_change_after_inspect_blocks_before_output_creation(self):
        for name in ('file1.' + self.extension, 'global.' + self.extension):
            with self.subTest(name=name):
                item = self.checkpoint / name
                before = item.read_bytes()
                plan = self.make_suite_plan()
                item.write_bytes(b'changed after inspect')
                try:
                    with self.assertRaisesRegex(ValueError, '检查点|变化'):
                        self.runner.start(plan, confirm=True)
                    self.assertFalse((self.root / 'run').exists())
                    self.assertEqual(self.peers, [])
                finally:
                    item.write_bytes(before)

    def test_checkpoint_removed_after_inspect_blocks_without_starting(self):
        plan = self.make_suite_plan()
        (self.checkpoint / ('global.' + self.extension)).unlink()
        with self.assertRaises(ValueError):
            self.runner.start(plan, confirm=True)
        self.assertFalse((self.root / 'run').exists())
        self.assertEqual(self.peers, [])

    def test_all_cases_prepare_independent_saves_and_keep_checkpoint_and_source_readonly(self):
        original = recipe.manifest(self.source)
        checkpoint = recipe.manifest(self.checkpoint)
        rows = self.make_suite_plan()['batch']['branches']
        sessions = [RpgMakerSession(row['plan']) for row in rows]
        for session in sessions:
            session.root.parent.mkdir(parents=True, exist_ok=True)
            session.prepare()
        one, two = [session.root / 'runtime/app/save' for session in sessions]
        (one / ('file1.' + self.extension)).write_bytes(b'first case progress')
        (one / ('file2.' + self.extension)).write_bytes(b'first case test save')
        self.assertEqual(recipe.manifest(two), checkpoint)
        self.assertEqual(recipe.manifest(self.checkpoint), checkpoint)
        for session in sessions:
            result = session.stop()
            self.assertEqual(result['state'], 'stopped')
            self.assertTrue(result['checkpoint_unchanged'])
        self.assertEqual(recipe.manifest(self.source), original)
        self.assertEqual(recipe.manifest(self.checkpoint), checkpoint)

    def test_cross_engine_checkpoint_and_protected_slot_are_rejected(self):
        for name in ('file9.' + self.extension,
                     'file1.' + ('rmmzsave' if self.extension == 'rpgsave' else 'rpgsave')):
            with self.subTest(name=name):
                item = self.checkpoint / name
                item.write_bytes(b'not a test checkpoint')
                try:
                    with self.assertRaises(ValueError):
                        self.make_suite_plan()
                    self.assertFalse((self.root / 'run').exists())
                finally:
                    item.unlink()

    def test_checkpoint_changed_after_suite_start_blocks_first_case_without_peer(self):
        self.runner.start(self.make_suite_plan(), confirm=True)
        (self.checkpoint / ('file1.' + self.extension)).write_bytes(b'external mutation')
        state = self.runner.advance(request_id='first-advance')
        self.assertEqual(state['state'], 'blocked')
        self.runner.close()
        self.assertTrue(self.runner.status()['settled'])
        self.assertEqual(self.peers, [])
        self.assertFalse((self.root / 'run/sessions').exists())


class SuiteRpgMakerMzTests(SuiteRpgMakerTests):
    engine = 'rpgmaker_mz'
    extension = 'rmmzsave'


if __name__ == '__main__':
    unittest.main()
