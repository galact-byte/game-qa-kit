"""截图进程在恢复执行前留存精确身份，供停机后验证 PID 复用。"""
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

import psutil

if os.name == 'nt':
    from gameqakit.duration_host import Supervisor


@unittest.skipUnless(os.name == 'nt', 'Windows capture worker identity')
class CaptureIdentityTests(unittest.TestCase):
    def test_capture_records_pid_creation_time_and_executable_before_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            process = psutil.Process()
            target = SimpleNamespace(pid=123, argv=['fixture.exe'], desktop_name='test-desktop')
            supervisor = Supervisor(target, Path(directory), 'session')
            supervisor.observer = {'hwnd': 123}
            worker = mock.Mock(pid=os.getpid())
            worker.__enter__ = mock.Mock(return_value=worker)
            worker.run.side_effect = lambda: self.assertEqual(supervisor.worker_identities, [
                dict(pid=process.pid, created=process.create_time(), exe=process.exe())])
            with mock.patch('gameqakit.duration_host.DesktopProcess', return_value=worker):
                supervisor.start_capture('capture', 'observation')
            self.assertEqual(supervisor.workers, [process.pid])
            worker.run.assert_called_once_with()
            supervisor.cancel_capture()
            worker.close.assert_called_once_with()

    def test_unavailable_capture_identity_does_not_resume_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            target = SimpleNamespace(pid=123, argv=['fixture.exe'], desktop_name='test-desktop')
            supervisor = Supervisor(target, Path(directory), 'session')
            supervisor.observer = {'hwnd': 123}
            worker = mock.Mock(pid=1073741821)
            worker.__enter__ = mock.Mock(return_value=worker)
            with mock.patch('gameqakit.duration_host.DesktopProcess', return_value=worker), \
                    mock.patch('gameqakit.duration_host.psutil.Process', side_effect=psutil.AccessDenied):
                with self.assertRaises(psutil.AccessDenied):
                    supervisor.start_capture('capture', 'observation')
            worker.run.assert_not_called()
            supervisor.cancel_capture()
            worker.close.assert_called_once_with()
