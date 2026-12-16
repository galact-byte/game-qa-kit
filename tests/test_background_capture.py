"""后台截图的裁切坐标映射；不绑定真实应用或发送输入。"""
import base64
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from PIL import Image

from gameqakit.background import Manager


class BackgroundCaptureGeometryTests(unittest.TestCase):
    def capture(self, region):
        stream = io.BytesIO()
        with Image.new('RGB', (31, 17), '#2468ac') as image:
            image.save(stream, 'PNG')
        data = stream.getvalue()
        reply = {'ok': True, 'hwnd': 123, 'pid': 456, 'size': [31, 17],
                 'region': region, 'backend': 'PrintWindow',
                 'png': base64.b64encode(data).decode('ascii')}
        with tempfile.TemporaryDirectory(prefix='capture-geometry-') as directory:
            out = Path(directory).resolve() / 'capture.png'
            with mock.patch.object(Manager, '_request', return_value=reply):
                result = Manager().capture(out, region=region)
            self.assertEqual(out.read_bytes(), data)
            self.assertEqual(result['sha256'], hashlib.sha256(data).hexdigest())
            self.assertEqual(result['size'], [31, 17])
            self.assertEqual(result['region'], region)
            self.assertNotIn('png', result)
            return result

    def test_full_capture_maps_image_pixels_to_client_without_scaling(self):
        result = self.capture(None)
        self.assertIn('coordinate_space', result)
        self.assertEqual(result['coordinate_space'], 'target_client_pixels')
        self.assertEqual(result['image_to_client'], {'scale': [1, 1], 'offset': [0, 0]})

    def test_crop_maps_image_pixels_to_nonzero_client_origin(self):
        result = self.capture([137, 53, 31, 17])
        self.assertIn('image_to_client', result)
        transform = result['image_to_client']
        self.assertEqual(transform, {'scale': [1, 1], 'offset': [137, 53]})
        self.assertEqual(result['coordinate_space'], 'target_client_pixels')
        sx, sy = transform['scale']
        ox, oy = transform['offset']
        self.assertEqual([30 * sx + ox, 16 * sy + oy], [167, 69])
