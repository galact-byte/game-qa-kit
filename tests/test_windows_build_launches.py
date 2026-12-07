"""构建启动参数检查：截断启动边界，不执行编译器或原生测试程序。"""
import importlib
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock


@unittest.skipUnless(os.name == 'nt', '需要 Windows 创建标志')
class WindowsBuildLaunchTests(unittest.TestCase):
    def assert_no_console(self, call, *, implicit_stdout=False):
        flags = call.kwargs.get('creationflags', 0)
        self.assertTrue(flags & (subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS),
                        '构建命令允许分配控制台：' + repr(call.args[0]))
        self.assertFalse(flags & subprocess.CREATE_NEW_CONSOLE)
        self.assertTrue(implicit_stdout or any(call.kwargs.get(name) is not None
                                               for name in ('stdin', 'stdout', 'stderr')),
                        '无窗口构建必须显式传递标准句柄，不能丢失输出和诊断')

    def test_msvc_build_and_test_commands_disable_console_creation(self):
        for name in ('duckstation', 'hsp', 'wolf', 'kirikiri'):
            with self.subTest(plugin=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                vcvars = root / 'vcvars.cmd'
                vcvars.write_text('@exit /b 0\n', encoding='utf-8')
                module = importlib.import_module('plugins.' + name + '.build')
                options = {'mode': 'guard-tests'} if name == 'kirikiri' else {'test': True}
                with mock.patch.object(module.subprocess, 'run') as run:
                    module.build(root / 'core.exe', vcvars=vcvars, **options)
                self.assertEqual(run.call_count, 1 if name == 'kirikiri' else 2)
                for call in run.call_args_list:
                    self.assert_no_console(call)
                    self.assertTrue(call.kwargs['check'])

    def test_unity_compiler_keeps_output_capture_without_console(self):
        from plugins.unity import build
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(build, 'compiler', return_value='local-csc.exe'), \
                mock.patch.object(build.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=0, stdout=b'')) as run:
            build.compile_sources(Path(directory) / 'core.exe', [build.ROOT / 'ControlCore.cs'])
        self.assert_no_console(run.call_args)
        self.assertEqual(run.call_args.kwargs['stdout'], subprocess.PIPE)
        self.assertEqual(run.call_args.kwargs['stderr'], subprocess.STDOUT)

    def test_failed_msvc_compile_does_not_run_native_test_or_leave_build_directory(self):
        from plugins.duckstation import build
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vcvars = root / 'vcvars.cmd'
            vcvars.write_text('@exit /b 0\n', encoding='utf-8')
            failure = subprocess.CalledProcessError(1, ['cmd'])
            with mock.patch.object(build.subprocess, 'run', side_effect=failure) as run:
                with self.assertRaises(subprocess.CalledProcessError) as caught:
                    build.build(root / 'core.exe', test=True, vcvars=vcvars)
            self.assertIs(caught.exception, failure)
            self.assertEqual(run.call_count, 1)
            self.assert_no_console(run.call_args)
            self.assertEqual(list(root.glob('duckstation-build-*')), [])

    def test_unity_il2cpp_discovery_and_both_compilers_disable_console_creation(self):
        from plugins.unity import build
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in ('BepInEx/core/BepInEx.Core.dll', 'BepInEx/core/BepInEx.Unity.IL2CPP.dll',
                         'BepInEx/core/Il2CppInterop.Runtime.dll', 'BepInEx/core/Il2CppInterop.Common.dll',
                         'BepInEx/core/0Harmony.dll', 'dotnet/System.Private.CoreLib.dll',
                         'BepInEx/interop/Unity.InputSystem.dll', 'BepInEx/interop/UnityEngine.CoreModule.dll'):
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
            with mock.patch.object(build.shutil, 'which', return_value='local-dotnet.exe'), \
                    mock.patch.object(build.subprocess, 'check_output', return_value='1.0.0 [' + str(root) + ']') as discovery, \
                    mock.patch.object(build.subprocess, 'run', return_value=SimpleNamespace(
                        returncode=0, stdout=b'')) as run:
                build.compile_il2cpp(root, root / 'output/bridge.dll')
            self.assert_no_console(discovery.call_args, implicit_stdout=True)
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                self.assert_no_console(call)
                self.assertEqual(call.kwargs['stdout'], subprocess.PIPE)
                self.assertEqual(call.kwargs['stderr'], subprocess.STDOUT)

    def test_unity_core_test_commands_disable_console_creation(self):
        from plugins.unity import build
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch('sys.argv', ['build.py', '--test-core', '--output', str(Path(directory) / 'core.exe')]), \
                mock.patch.object(build, 'compile_sources'), \
                mock.patch.object(build.subprocess, 'run') as run:
            build.main()
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            self.assert_no_console(call)
            self.assertTrue(call.kwargs['check'])

    def test_unity_compiler_failure_preserves_diagnostic(self):
        from plugins.unity import build
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(build, 'compiler', return_value='local-csc.exe'), \
                mock.patch.object(build.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=1, stdout=b'compiler-diagnostic')) as run:
            with self.assertRaisesRegex(RuntimeError, 'compiler-diagnostic'):
                build.compile_sources(Path(directory) / 'core.exe', [build.ROOT / 'ControlCore.cs'])
        self.assert_no_console(run.call_args)

    def test_windows_packager_disables_console_before_any_build_process_runs(self):
        from tools import build_windows

        class LaunchCaptured(Exception):
            pass

        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(build_windows.subprocess, 'run', side_effect=LaunchCaptured) as run:
            with self.assertRaises(LaunchCaptured):
                build_windows.build('v0.4.8-silent-check', Path(directory) / 'new-output')
        self.assert_no_console(run.call_args)
        self.assertTrue(run.call_args.kwargs['check'])
        self.assertIn('PYINSTALLER_CONFIG_DIR', run.call_args.kwargs['env'])
