"""Emuera build and test hosts must not allocate interactive console windows."""
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from plugins.emuera import build as launcher_build
from tests import test_emuera_bridge


@unittest.skipUnless(os.name == 'nt', 'Requires Windows process creation flags')
class EmueraBackgroundTests(unittest.TestCase):
    def test_compiler_is_detached_and_diagnostics_remain_captured(self):
        def compile_fixture(args, **kwargs):
            output = next(arg[5:] for arg in args if arg.startswith('/out:'))
            Path(output).write_bytes(b'MZ compiler fixture')
            return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(launcher_build.subprocess, 'run', side_effect=compile_fixture) as run:
                output = launcher_build.build(Path(directory) / 'GameQaEmuera.exe')
            self.assertEqual(output.read_bytes(), b'MZ compiler fixture')
            self.assertTrue(run.call_args.kwargs.get('creationflags', 0) & subprocess.DETACHED_PROCESS,
                            'Compiler must not allocate a console host')
            self.assertTrue(run.call_args.kwargs['capture_output'])
            self.assertEqual(run.call_args.kwargs['timeout'], 15)

    def test_test_host_is_detached_and_retains_log_redirection(self):
        class LaunchIntercepted(Exception):
            pass
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = test_emuera_bridge.EmueraBridgeTests('test_initial_pause_and_continuing_observations')
            case.root, case.runtime, case.directory = root, root, root
            case.host_script = Path(__file__).resolve().parents[1] / 'plugins/emuera/host.py'
            case.exe, case.process = root / 'GameQaEmuera.exe', None
            try:
                with patch('tests.test_emuera_bridge.subprocess.Popen', side_effect=LaunchIntercepted) as popen:
                    with self.assertRaises(LaunchIntercepted):
                        case.start()
                self.assertTrue(popen.call_args.kwargs.get('creationflags', 0) & subprocess.DETACHED_PROCESS,
                                'Fixture host must not allocate a console host')
                self.assertEqual(popen.call_args.kwargs['stderr'], subprocess.STDOUT)
                self.assertIs(popen.call_args.kwargs['stdout'], case.log)
            finally:
                case.doCleanups()
