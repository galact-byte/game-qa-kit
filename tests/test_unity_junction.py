"""Unity 私有存档联接的共享冲突重试与路径保护。"""
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from plugins.unity.session import UnitySession


@unittest.skipUnless(os.name == 'nt', '需要 Windows 目录联接')
class UnityJunctionTests(unittest.TestCase):
    def setUp(self):
        import _winapi
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.session = UnitySession({'destination': str(self.root / 'session')})
        self.session.root.mkdir()
        self.session.link = self.root / 'LocalLow/private-product'
        self.target = self.session.root / 'persistent'
        self.target.mkdir()
        (self.target / 'progress.save').write_bytes(b'private progress')
        self.create_junction = _winapi.CreateJunction

    @staticmethod
    def sharing_error():
        error = PermissionError('sharing violation')
        error.winerror = 32
        return error

    def test_transient_sharing_conflict_recovers_to_verified_private_junction(self):
        calls = 0
        def create(source, destination):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise self.sharing_error()
            return self.create_junction(source, destination)
        with mock.patch('_winapi.CreateJunction', side_effect=create):
            self.session.connect_persistent()
        self.assertTrue(self.session.link_created)
        self.assertTrue(self.session.link.is_junction())
        self.assertEqual(self.session.link.resolve(), self.target.resolve())
        self.assertEqual((self.session.link / 'progress.save').read_bytes(), b'private progress')

    def test_persistent_sharing_conflict_stops_after_five_attempts_without_link(self):
        failure = self.sharing_error()
        with mock.patch('_winapi.CreateJunction', side_effect=failure) as create:
            with self.assertRaises(PermissionError) as caught:
                self.session.connect_persistent()
        self.assertIs(caught.exception, failure)
        self.assertEqual(create.call_count, 5)
        self.assertFalse(self.session.link_created)
        self.assertFalse(self.session.link.exists())
        self.assertEqual((self.target / 'progress.save').read_bytes(), b'private progress')

    def test_other_errors_do_not_retry_or_claim_a_created_link(self):
        for code in (5, 183):
            with self.subTest(winerror=code):
                failure = PermissionError('not a sharing conflict')
                failure.winerror = code
                with mock.patch('_winapi.CreateJunction', side_effect=failure) as create:
                    with self.assertRaises(PermissionError) as caught:
                        self.session.connect_persistent()
                self.assertIs(caught.exception, failure)
                self.assertEqual(create.call_count, 1)
                self.assertFalse(self.session.link_created)
                self.assertEqual((self.target / 'progress.save').read_bytes(), b'private progress')

    def test_conflict_leaving_a_destination_preserves_it_without_retry(self):
        failure = self.sharing_error()
        def create(source, destination):
            Path(destination).mkdir()
            (Path(destination) / 'foreign.save').write_bytes(b'preserve destination')
            raise failure
        with mock.patch('_winapi.CreateJunction', side_effect=create) as create_call:
            with self.assertRaises(PermissionError) as caught:
                self.session.connect_persistent()
        self.assertIs(caught.exception, failure)
        self.assertEqual(create_call.call_count, 1)
        self.assertFalse(self.session.link_created)
        self.assertEqual((self.session.link / 'foreign.save').read_bytes(), b'preserve destination')

    def test_empty_remnant_recovers_without_losing_private_progress(self):
        calls = 0
        def create(source, destination):
            nonlocal calls
            calls += 1
            if calls == 1:
                Path(destination).mkdir()
                raise self.sharing_error()
            return self.create_junction(source, destination)
        with mock.patch('_winapi.CreateJunction', side_effect=create):
            self.session.connect_persistent()
        self.assertTrue(self.session.link_created)
        self.assertTrue(self.session.link.is_junction())
        self.assertEqual(self.session.link.resolve(), self.target.resolve())
        self.assertEqual((self.target / 'progress.save').read_bytes(), b'private progress')

    def test_replaced_plain_parent_is_preserved_without_retry(self):
        retired = self.session.link.parent.with_name('retired-parent')
        def create(source, destination):
            self.session.link.parent.rename(retired)
            self.session.link.parent.mkdir()
            Path(destination).mkdir()
            raise self.sharing_error()
        with mock.patch('_winapi.CreateJunction', side_effect=create) as native:
            with self.assertRaisesRegex(RuntimeError, 'private_identity_changed'):
                self.session.connect_persistent()
        self.assertEqual(native.call_count, 1)
        self.assertTrue(self.session.link.is_dir())
        self.assertTrue(retired.is_dir())
        self.assertFalse(self.session.link_created)

    def test_replaced_plain_target_is_preserved_without_retry(self):
        retired = self.target.with_name('retired-progress')
        def create(source, destination):
            self.target.rename(retired)
            self.target.mkdir()
            (self.target / 'foreign.save').write_bytes(b'preserve foreign progress')
            Path(destination).mkdir()
            raise self.sharing_error()
        with mock.patch('_winapi.CreateJunction', side_effect=create) as native:
            with self.assertRaisesRegex(RuntimeError, 'private_identity_changed'):
                self.session.connect_persistent()
        self.assertEqual(native.call_count, 1)
        self.assertTrue(self.session.link.is_dir())
        self.assertEqual((self.target / 'foreign.save').read_bytes(), b'preserve foreign progress')
        self.assertEqual((retired / 'progress.save').read_bytes(), b'private progress')
        self.assertFalse(self.session.link_created)

    def test_parent_replaced_by_junction_is_rejected_before_retry(self):
        outside = self.root / 'outside'
        outside.mkdir()
        def create(source, destination):
            os.rmdir(self.session.link.parent)
            self.create_junction(str(outside), str(self.session.link.parent))
            raise self.sharing_error()
        with mock.patch('_winapi.CreateJunction', side_effect=create) as create_call:
            with self.assertRaisesRegex(ValueError, 'reparse_path_rejected'):
                self.session.connect_persistent()
        self.assertEqual(create_call.call_count, 1)
        self.assertFalse(self.session.link_created)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual((self.target / 'progress.save').read_bytes(), b'private progress')
