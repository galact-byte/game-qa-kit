"""在系统文件替换边界注入 Windows 原生错误，验证真实重试与停止行为。"""
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == 'nt', '需要 Windows CLR 与原生错误码')
class UnityFileReplaceTests(unittest.TestCase):
    def test_transient_replacement_errors_recover_with_original_retry_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            source = (ROOT / 'plugins/unity/ControlCore.cs').read_text(encoding='utf-8')
            boundary = 'File.Replace(temporary,path,null)'
            self.assertEqual(source.count(boundary), 1, '文件替换系统边界已变化，需重新核对夹具')
            # 仅替换系统调用边界；重试循环、错误分类与其余生产实现原样编译。
            source = source.replace(boundary, 'GameQaKitFileFaults.Replace(temporary,path,null)')
            controlled = directory / 'ControlCore.cs'
            controlled.write_text(source, encoding='utf-8')
            executable = directory / 'WireReplaceTests.exe'
            tools = runpy.run_path(str(ROOT / 'plugins/unity/build.py'))
            tools['compile_sources'](executable, [controlled, ROOT / 'tests/unity/WireReplaceTests.cs'])
            result = subprocess.run([str(executable), str(directory)], capture_output=True,
                                    encoding='utf-8', errors='replace', timeout=15,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('Wire replacement assertions: passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
