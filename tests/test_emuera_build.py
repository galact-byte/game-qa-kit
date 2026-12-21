"""真实编译长输出路径；编译失败不得改变既有输出或泄漏临时文件。"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from plugins.emuera.build import build, compiler_path


@unittest.skipUnless(os.name == 'nt' and compiler_path().is_file(),
                     'Requires local Windows .NET Framework compiler')
class EmueraBuildTests(unittest.TestCase):
    def test_observer_publication_keeps_previous_snapshot_during_contention(self):
        launcher = Path(__file__).resolve().parents[1] / 'plugins/emuera/Launcher.cs'
        code = launcher.read_text(encoding='utf-8-sig')
        # ReplaceFile 可能在旧文件已改名、新文件尚未就位时阻塞。
        self.assertNotIn('File.Replace(', code.split('internal static void Publish(', 1)[1].split('class Observer', 1)[0])
        probe = '''static int Main()
        {
            try {
                DirectoryPath = Environment.CurrentDirectory;
                Publish("observer", 1);
                using (File.Open("observer.json", FileMode.Open, FileAccess.Read, FileShare.Read)) {
                    try { Publish("observer", 2); return 1; }
                    catch (IOException) { }
                    if (File.ReadAllText("observer.json") != "1") return 2;
                }
                Publish("observer", 3);
                return File.ReadAllText("observer.json") == "3" ? 0 : 3;
            } catch (Exception) { return 4; }
        }
        static int OriginalMain()'''
        with tempfile.TemporaryDirectory(prefix='gameqa-observer-') as directory:
            root = Path(directory)
            source = root / 'Probe.cs'
            source.write_text(code.replace('static int Main()', probe, 1), encoding='utf-8')
            exe = build(root / 'Probe.exe', source=source)
            subprocess.run([str(exe)], cwd=root, timeout=5, check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(list(root.glob('observer.json*')), [root / 'observer.json'])

    def test_long_output_path_compiles_without_compiler_temporary_path_failure(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-emuera-path-') as directory:
            root = Path(directory)
            needed = 259 - len(str(root / 'GameQaEmuera.exe')) - 1
            self.assertGreater(needed, 0)
            output = root / ('x' * needed) / 'GameQaEmuera.exe'
            self.assertEqual(len(str(output)), 259)
            result = build(output)
            self.assertEqual(result, output)
            self.assertEqual(output.read_bytes()[:2], b'MZ')
            self.assertEqual([path.name for path in output.parent.iterdir()], ['GameQaEmuera.exe'])

    def test_deep_worker_temp_directory_and_copied_source_compile_without_leaks(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-emuera-worker-') as directory:
            root = Path(directory)
            deep = root
            needed = 240 - len(str(root)) - 1
            while needed > 50:
                deep /= 'd' * 49
                needed -= 50
            deep /= 'd' * needed
            deep.mkdir(parents=True)
            self.assertEqual(len(str(deep)), 240)
            source = deep / 'Launcher.cs'
            source.write_text('class Probe { static void Main() {} }', encoding='utf-8')
            output = deep / 'GameQaEmuera.exe'
            before = set(root.rglob('*'))
            with mock.patch.object(tempfile, 'tempdir', str(deep)):
                self.assertEqual(build(output, source=source), output)
            self.assertEqual(output.read_bytes()[:2], b'MZ')
            self.assertEqual(set(root.rglob('*')) - before, {output})
            self.assertEqual(source.read_text('utf-8'), 'class Probe { static void Main() {} }')

    def test_failed_compilation_preserves_existing_output_and_reports_unicode_diagnostic(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-emuera-error-') as directory:
            root = Path(directory)
            source = root / 'Invalid.cs'
            source.write_text('class Invalid { 缺少类型 value; }', encoding='utf-8')
            output = root / 'GameQaEmuera.exe'
            output.write_bytes(b'previous build')
            before = set(root.iterdir())
            with self.assertRaisesRegex(RuntimeError, '缺少类型'):
                build(output, source=source)
            self.assertEqual(output.read_bytes(), b'previous build')
            self.assertEqual(set(root.iterdir()), before)

    def test_custom_source_is_resolved_before_compiler_working_directory_changes(self):
        with tempfile.TemporaryDirectory(prefix='gameqa-emuera-source-') as directory:
            root = Path(directory)
            source = root / 'Probe.cs'
            source.write_text('class Probe { static void Main() {} }', encoding='utf-8')
            output = root / 'bin/GameQaEmuera.exe'
            previous = Path.cwd()
            try:
                os.chdir(root)
                self.assertEqual(build(output, source=Path(source.name)), output)
            finally:
                os.chdir(previous)
            self.assertEqual(output.read_bytes()[:2], b'MZ')
