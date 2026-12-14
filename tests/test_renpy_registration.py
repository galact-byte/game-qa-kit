import shutil
from pathlib import Path
import tempfile
import unittest

from gameqakit.admission import file_digest
from plugins.renpy import prepare


class RenpyRegistrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gameqa-renpy-registration-')
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / 'sample'
        shutil.copytree(prepare.BRIDGE.parent / 'samples', self.source)
        self.names = {'gameqa-renpy-fixture.rpy', '00gameqa-fixture-statements.rpy'}

    def test_accepts_complete_registered_scene_and_statement_definitions(self):
        self.assertEqual(prepare.source_digests(self.source),
                         {name: file_digest(self.source / name) for name in self.names})

    def test_rejects_missing_statement_definitions(self):
        (self.source / '00gameqa-fixture-statements.rpy').unlink()
        with self.assertRaises(ValueError):
            prepare.source_digests(self.source)

    def test_rejects_changes_to_either_registered_script(self):
        for name in self.names:
            with self.subTest(script=name):
                path = self.source / name
                original = path.read_bytes()
                try:
                    path.write_bytes(original + b'\n# modified\n')
                    with self.assertRaises(ValueError):
                        prepare.source_digests(self.source)
                finally:
                    path.write_bytes(original)

    def test_rejects_unregistered_extra_script(self):
        (self.source / 'extra.rpy').write_text('label extra:\n    return\n', encoding='utf-8')
        with self.assertRaises(ValueError):
            prepare.source_digests(self.source)
