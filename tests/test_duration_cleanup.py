"""Exercise pause-acknowledgement races through the real duration cleanup path."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from gameqakit.duration_session import DurationSession
from gameqakit.sessions import read_json, write_json


class DurationCleanupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='duration-cleanup-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        recipe = SimpleNamespace(source_digests=lambda path: {}, artifact_digests=lambda path: {})
        plan = dict(destination=str(self.root), source=str(self.root), artifacts=str(self.root),
                    source_digests={}, artifact_digests={})
        self.session = DurationSession(plan, recipe, 'fixture.exe')
        self.session.directory.mkdir()
        self.session.runtime.mkdir()
        self.host_alive = True
        def join(timeout):
            self.host_alive = False
        self.session.host = SimpleNamespace(alive=lambda: self.host_alive, join=join)

    def bridge(self, *, replacement=True, foreign=False, acknowledged=True, held=False):
        calls = 0
        initial = 'a' * 32
        current = 'b' * 32 if replacement else initial
        def pause():
            write_json(self.session.directory / 'pause.json',
                       dict(session_id=self.session.session, id=initial))
        def status():
            nonlocal calls
            calls += 1
            if calls > 1 and replacement:
                write_json(self.session.directory / 'pause.json',
                           dict(session_id='foreign' if foreign else self.session.session, id=current))
            return dict(connected=True, paused=calls > 1 and acknowledged,
                        pause_id=current if acknowledged else initial, held=['right'] if held else [],
                        error='capture failure', observation_error='capture failure')
        self.session.bridge = SimpleNamespace(status=status, pause=pause, close=lambda: None)

    def test_new_same_session_pause_acknowledgement_confirms_cleanup(self):
        self.bridge()
        result = self.session.stop()
        self.assertEqual(result['state'], 'stopped', result)
        self.assertTrue(result['release_confirmed'] and result['target_exited'])
        self.assertEqual(read_json(self.root / 'cleanup.json'), result)

    def test_original_pause_acknowledgement_still_confirms_cleanup(self):
        self.bridge(replacement=False)
        result = self.session.stop()
        self.assertEqual(result['state'], 'stopped', result)
        self.assertTrue(result['release_confirmed'])

    def test_foreign_session_pause_cannot_confirm_cleanup(self):
        self.bridge(foreign=True)
        result = self.session.stop()
        self.assertEqual(result['state'], 'cleanup_failed', result)
        self.assertFalse(result['release_confirmed'])

    def test_replacement_without_target_pause_acknowledgement_cannot_confirm_cleanup(self):
        self.bridge(acknowledged=False)
        result = self.session.stop()
        self.assertEqual(result['state'], 'cleanup_failed', result)
        self.assertFalse(result['release_confirmed'])

    def test_held_input_cannot_confirm_cleanup(self):
        self.bridge(held=True)
        result = self.session.stop()
        self.assertEqual(result['state'], 'cleanup_failed', result)
        self.assertFalse(result['release_confirmed'])
