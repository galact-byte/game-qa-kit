"""验证套件清理断言按进程创建身份区分 PID 复用。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gameqakit.sessions import write_json
from tests.test_suite_authored import AuthoredSuiteChecks


class Checks(unittest.TestCase):
    runtime_integrity_field = AuthoredSuiteChecks.runtime_integrity_field
    assert_cleanup = AuthoredSuiteChecks.assert_cleanup


class SuiteCleanupIdentityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-suite-identity-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.checks = Checks()
        self.checks.source = self.root / 'source'
        self.checks.source.mkdir()
        self.checks.original = {}
        bridge = self.root / 'session/bridge'
        bridge.mkdir(parents=True)
        self.session = dict(pid=8123, session_id='original-session', bridge_directory=str(bridge),
                            target_exited=True, release_confirmed=True, source_unchanged=True,
                            runtime_source_unchanged=True)
        self.state = dict(settled=True, cases=[dict(cleanup_verified=True, lifecycle=dict(session=self.session))])
        write_json(bridge.parent / 'checkpoint-origin.json', dict(session_id='original-session',
                   processes=[dict(pid=8123, created=12.0, exe='original.exe')]))

    def test_reused_pid_is_not_reported_as_original_process_alive(self):
        with patch('tests.test_suite_authored._pid_path', return_value='conhost.exe'), \
             patch('gameqakit.authored_checkpoint.psutil.Process', return_value=Mock(create_time=lambda: 13.0)):
            self.checks.assert_cleanup(self.state)

    def test_same_creation_identity_is_rejected_even_if_executable_differs(self):
        with patch('tests.test_suite_authored._pid_path', return_value='different.exe'), \
             patch('gameqakit.authored_checkpoint.psutil.Process', return_value=Mock(create_time=lambda: 12.0)):
            with self.assertRaises((AssertionError, ValueError)):
                self.checks.assert_cleanup(self.state)

    def test_proof_for_another_session_does_not_authorize_cleanup_assertion(self):
        self.session['session_id'] = 'another-session'
        with patch('tests.test_suite_authored._pid_path', return_value='conhost.exe'), \
             patch('gameqakit.authored_checkpoint.psutil.Process', return_value=Mock(create_time=lambda: 13.0)):
            with self.assertRaises((AssertionError, ValueError)):
                self.checks.assert_cleanup(self.state)
