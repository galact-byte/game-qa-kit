"""拒收帧始终失败；仅显式诊断请求可取得隔离证据，不触碰真实应用。"""
import base64
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image
from gameqakit.background import Manager


def png(color='black', size=(12, 8)):
    with Image.new('RGB', size, color) as image:
        stream = io.BytesIO()
        image.save(stream, 'PNG')
        return stream.getvalue()


@unittest.skipUnless(os.name == 'nt', '需要 Win32 取图边界')
class CaptureRejectionTests(unittest.TestCase):
    def test_native_rejection_reports_black_and_fallback_without_accepting_image(self):
        from gameqakit import win32
        # 只替换 Win32 边界；像素采样、拒收与 PNG 编码均走真实实现。
        raw = bytes(12 * 8 * 4)
        def pixels(dc, bmp, start, height, buffer, info, flags):
            import ctypes
            ctypes.memmove(buffer, raw, len(raw))
            return height
        with mock.patch.object(win32, 'client_size', return_value=(12, 8)), \
                mock.patch.object(win32.user32, 'IsIconic', return_value=False), \
                mock.patch.object(win32.user32, 'GetDC', return_value=1), \
                mock.patch.object(win32.user32, 'ReleaseDC', return_value=1), \
                mock.patch.object(win32.gdi32, 'CreateCompatibleDC', return_value=2), \
                mock.patch.object(win32.gdi32, 'CreateCompatibleBitmap', return_value=3), \
                mock.patch.object(win32.gdi32, 'SelectObject', return_value=4), \
                mock.patch.object(win32.gdi32, 'DeleteObject', return_value=1), \
                mock.patch.object(win32.gdi32, 'DeleteDC', return_value=1), \
                mock.patch.object(win32.user32, 'PrintWindow', side_effect=[False, True]), \
                mock.patch.object(win32.gdi32, 'GetDIBits', side_effect=pixels):
            with self.assertRaisesRegex(RuntimeError, '100.0%.*拒绝落盘') as caught:
                win32.grab_image(123)
        diagnostic = getattr(caught.exception, 'capture_diagnostics', {})
        self.assertEqual(diagnostic.get('sampled_black_pixels'), 96)
        self.assertEqual(diagnostic.get('sampled_white_pixels'), 0)
        self.assertEqual(diagnostic.get('sampled_pixels'), 96)
        self.assertEqual(diagnostic.get('blank_ratio'), 1.0)
        self.assertEqual(diagnostic.get('blank_threshold'), 0.999)
        attempts = diagnostic.get('attempts', [])
        self.assertEqual([(a['flags'], a['returned']) for a in attempts], [(3, False), (1, True)])
        self.assertTrue(all(a['elapsed_ms'] >= 0 for a in attempts))
        self.assertFalse(hasattr(caught.exception, 'rejected_png'))

    def test_manager_preserves_structured_rejection_without_retry_or_image_file(self):
        from gameqakit import background_agent as native
        reply = {'error': 'blank rejected', 'capture_diagnostics': {'blank_ratio': 1.0}}
        manager = Manager()
        manager.handle, manager.pipe, manager.agent_pid = 1, 'fixture', 123
        requests = []
        def request(pipe, pid, value):
            requests.append(value)
            return reply.copy()
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(native, 'alive', return_value=True), \
                mock.patch.object(native, 'request', side_effect=request):
            out = Path(directory).resolve()/'frame.png'
            with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                manager.capture(out)
            self.assertEqual(getattr(caught.exception, 'capture_diagnostics', None), {'blank_ratio': 1.0})
            self.assertFalse(out.exists())
        self.assertEqual(requests, [{'op': 'capture'}])

    def test_opt_in_writes_separate_rejected_png_but_still_raises(self):
        data = png()
        error = RuntimeError('blank rejected')
        error.capture_diagnostics = {'blank_ratio': 1.0}
        error.rejected_png = base64.b64encode(data).decode('ascii')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            out, rejected = root/'frame.png', root/'rejected'/'frame.png'
            with mock.patch.object(Manager, '_request', side_effect=error):
                with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                    Manager().capture(out, rejected_out=rejected)
            self.assertEqual(rejected.read_bytes(), data)
            self.assertFalse(out.exists())
            artifact = caught.exception.rejected_artifact
            self.assertEqual(artifact['sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual(artifact['size'], [12, 8])
            self.assertEqual(artifact['classification'], 'rejected_not_for_recognition')
            self.assertFalse(hasattr(caught.exception, 'rejected_png'))

    def test_rejection_evidence_never_overwrites_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            rejected = root/'rejected.png'
            rejected.write_bytes(b'keep original')
            with mock.patch.object(Manager, '_request', side_effect=AssertionError('must not capture')):
                with self.assertRaises(ValueError):
                    Manager().capture(root/'frame.png', rejected_out=rejected)
            self.assertEqual(rejected.read_bytes(), b'keep original')

    def test_evidence_write_error_cannot_replace_original_capture_failure(self):
        error = RuntimeError('blank rejected')
        error.rejected_png = base64.b64encode(png()).decode('ascii')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            blocker = root/'not-a-directory'
            blocker.write_bytes(b'keep')
            with mock.patch.object(Manager, '_request', side_effect=error):
                with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                    Manager().capture(root/'frame.png', rejected_out=blocker/'rejected.png')
            self.assertTrue(caught.exception.rejected_save_error)
            self.assertFalse((root/'frame.png').exists())
            self.assertFalse(hasattr(caught.exception, 'rejected_png'))

    def test_malformed_rejected_payload_never_becomes_an_artifact(self):
        error = RuntimeError('blank rejected')
        error.rejected_png = base64.b64encode(b'not a PNG').decode('ascii')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with mock.patch.object(Manager, '_request', side_effect=error):
                with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                    Manager().capture(root/'frame.png', rejected_out=root/'rejected.png')
            self.assertTrue(caught.exception.rejected_save_error)
            self.assertFalse((root/'rejected.png').exists())
            self.assertFalse((root/'frame.png').exists())


@unittest.skipUnless(os.name == 'nt', '需要 Win32 代理')
class AgentCaptureRejectionTests(unittest.TestCase):
    def agent(self):
        from gameqakit.background_agent import Agent
        agent = object.__new__(Agent)
        agent.hwnd, agent.pid = 123, 456
        agent.validate = lambda: (12, 8)
        return agent

    def test_crop_is_applied_to_rejected_pixels_before_transport(self):
        from contextlib import nullcontext
        from gameqakit import background_agent as native, win32
        error = RuntimeError('blank rejected')
        error.capture_diagnostics = {'blank_ratio': 1.0}
        error.rejected_png = png('black')
        agent = self.agent()
        with mock.patch.object(native, 'window_coordinates', return_value=nullcontext()), \
                mock.patch.object(win32, 'grab_image', side_effect=error):
            with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                agent.capture_png([2, 3, 4, 2], retain_rejected=True)
        with Image.open(io.BytesIO(caught.exception.rejected_png)) as image:
            self.assertEqual(image.size, (4, 2))

    def test_dispatch_encodes_rejection_without_an_ok_or_valid_frame(self):
        error = RuntimeError('blank rejected')
        error.capture_diagnostics = {'blank_ratio': 1.0}
        error.rejected_png = png()
        agent = self.agent()
        agent.capture_png = lambda *a, **kw: (_ for _ in ()).throw(error)
        result = agent.dispatch({'op': 'capture', 'retain_rejected': True})
        self.assertEqual(result['error'], 'blank rejected')
        self.assertEqual(result['capture_diagnostics'], {'blank_ratio': 1.0})
        self.assertEqual(base64.b64decode(result['rejected_png']), png())
        self.assertNotIn('ok', result)
        self.assertNotIn('png', result)

    def test_unrequested_pixels_are_not_transported(self):
        error = RuntimeError('blank rejected')
        error.rejected_png = png()
        agent = self.agent()
        agent.capture_png = lambda *a, **kw: (_ for _ in ()).throw(error)
        result = agent.dispatch({'op': 'capture'})
        self.assertEqual(result, {'error': 'blank rejected'})

    def test_binding_change_after_rejection_discards_pixels_without_masking_failure(self):
        from contextlib import nullcontext
        from gameqakit import background_agent as native, win32
        error = RuntimeError('blank rejected')
        error.rejected_png = png()
        agent = self.agent()
        agent.validate = mock.Mock(side_effect=[(12, 8), RuntimeError('binding changed')])
        with mock.patch.object(native, 'window_coordinates', return_value=nullcontext()), \
                mock.patch.object(win32, 'grab_image', side_effect=error):
            with self.assertRaisesRegex(RuntimeError, 'blank rejected') as caught:
                agent.capture_png(retain_rejected=True)
        self.assertIs(caught.exception, error)
        self.assertFalse(hasattr(error, 'rejected_png'))
        self.assertEqual(error.rejected_save_error, 'binding changed')

    def test_diagnostic_flag_must_be_boolean_before_capture(self):
        agent = self.agent()
        agent.capture_png = lambda *a, **kw: self.fail('invalid flag reached capture')
        for value in (1, 'yes', None, [], {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                agent.dispatch({'op': 'capture', 'retain_rejected': value})


if __name__ == '__main__':
    unittest.main()
