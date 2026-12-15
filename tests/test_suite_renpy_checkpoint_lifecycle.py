"""区分来源完整性与仍在使用的 MCP 控制器生命周期。"""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from tests import test_suite_renpy_checkpoint as checkpoint


class SuiteRenpyCheckpointLifecycleTests(unittest.TestCase):
    def test_origin_integrity_check_allows_controller_until_connection_is_closed(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-renpy-lifecycle-') as temporary:
            root = Path(temporary)
            checks = Mock()
            checks.source = root / 'source'
            checks.artifacts = root / 'artifacts'
            checks.source.mkdir()
            checks.artifacts.mkdir()
            checks.original = {}
            checks.component_original = {}
            checks.checkpoint = None
            checks.identities = [dict(pid=8123, created=12.0, exe='controller.exe')]
            checks.assertEqual = self.assertEqual
            checks.assertNotEqual = self.assertNotEqual
            with patch('tests.test_suite_renpy_checkpoint.psutil.Process',
                       return_value=Mock(create_time=lambda: 12.0)):
                checkpoint.SuiteRenpyCheckpointTests.check_originals(checks)

    def test_final_cleanup_rejects_controller_with_same_creation_identity(self):
        checks = Mock(identities=[dict(pid=8123, created=12.0)])
        checks.assertNotEqual = self.assertNotEqual
        with patch('tests.test_suite_renpy_checkpoint.psutil.Process',
                   return_value=Mock(create_time=lambda: 12.0)):
            with self.assertRaises(AssertionError):
                checkpoint.SuiteRenpyCheckpointTests.check_processes(checks)

    def test_final_cleanup_accepts_pid_reused_by_different_creation_identity(self):
        checks = Mock(identities=[dict(pid=8123, created=12.0)])
        checks.assertNotEqual = self.assertNotEqual
        with patch('tests.test_suite_renpy_checkpoint.psutil.Process',
                   return_value=Mock(create_time=lambda: 13.0)):
            checkpoint.SuiteRenpyCheckpointTests.check_processes(checks)

    def test_final_cleanup_accepts_controller_that_has_exited(self):
        checks = Mock(identities=[dict(pid=8123, created=12.0)])
        checks.assertNotEqual = self.assertNotEqual
        with patch('tests.test_suite_renpy_checkpoint.psutil.Process',
                   side_effect=checkpoint.psutil.NoSuchProcess(8123)):
            checkpoint.SuiteRenpyCheckpointTests.check_processes(checks)
