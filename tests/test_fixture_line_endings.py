"""固定摘要场景须在 Windows 文本检出后仍保持登记字节。"""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from plugins.artemis.prepare import SOURCE_DIGESTS
from plugins.easyrpg.prepare import SOURCE_DIGESTS as RM2K_SOURCE_DIGESTS
from plugins.renpy.prepare import SOURCE_SHA256

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('git'), '需 Git 验证 Windows 检出行为')
class FixtureLineEndingTests(unittest.TestCase):
    def test_registered_fixtures_survive_windows_checkout(self):
        expected = {
            **{f'plugins/easyrpg/samples/rm2k/{name}': digest
               for name, digest in RM2K_SOURCE_DIGESTS.items()},
            **{f'plugins/renpy/samples/{name}': digest for name, digest in SOURCE_SHA256.items()},
            **{f'plugins/artemis/samples/authored/{name}': digest for name, digest in SOURCE_DIGESTS.items()},
        }
        with tempfile.TemporaryDirectory(prefix='gameqakit-fixture-checkout-') as temporary:
            base = Path(temporary)
            repository = base / 'repository'
            repository.mkdir()
            shutil.copyfile(ROOT / '.gitattributes', repository / '.gitattributes')
            shutil.copyfile(ROOT / '.gitignore', repository / '.gitignore')
            for name in expected:
                target = repository / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, target)

            def git(*arguments):
                result = subprocess.run(['git', '-c', 'core.autocrlf=true', *arguments], cwd=repository,
                                        check=True, capture_output=True, timeout=30,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                return result.stdout

            git('init', '--quiet')
            git('add', '--all')
            tracked = set(git('ls-files', '-z').decode('utf-8').split('\0'))
            self.assertEqual(set(expected) - tracked, set(), '登记素材不能被 Git 忽略规则排除')
            exported = base / 'exported'
            exported.mkdir()
            git('checkout-index', '--prefix=' + exported.as_posix() + '/', '--', *expected)
            for name, digest in expected.items():
                with self.subTest(fixture=name):
                    self.assertEqual(hashlib.sha256((exported / name).read_bytes()).hexdigest(), digest)
