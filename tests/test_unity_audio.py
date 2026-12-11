"""Unity 副本启动音量设置的行为回归，不启动商业游戏。"""
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from plugins.unity import prepare


class UnityAudioTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.data = Path(self.temporary.name) / 'Sample_Data'
        self.data.mkdir()
        self.settings = self.data / 'globalgamemanagers'
        self.settings.write_bytes(b'original settings')
        (self.data / 'app.info').write_text('SampleCompany\nSampleGame\n', encoding='utf-8')
        self.profile = {'company': 'SampleCompany', 'product': 'SampleGame'}
        self.player = {'companyName': 'SampleCompany', 'productName': 'SampleGame'}
        self.audio = {'m_Volume': 0.75, 'm_DisableAudio': False, 'm_SampleRate': 48000,
                      'm_DSPBufferSize': 512, 'm_RealVoiceCount': 32}
        self.raw = b''.join(struct.pack('<I', len(value)) + value for value in (b'SampleCompany', b'SampleGame'))

        class Object:
            def __init__(inner, name, value):
                inner.type = SimpleNamespace(name=name)
                inner.value = value
            def read_typetree(inner):
                return dict(inner.value)
            def save_typetree(inner, value):
                inner.value.clear()
                inner.value.update(value)
            def get_raw_data(inner):
                return self.raw
            def set_raw_data(inner, value):
                self.raw = value

        self.objects = [Object('PlayerSettings', self.player), Object('AudioManager', self.audio)]
        env = SimpleNamespace(objects=self.objects, file=SimpleNamespace(save=lambda: json.dumps(
            {item.type.name: item.value for item in self.objects}).encode()))
        patcher = mock.patch.dict('sys.modules', {'UnityPy': SimpleNamespace(load=lambda _: env)})
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(prepare, 'build_profile', return_value=self.profile)
        patcher.start()
        self.addCleanup(patcher.stop)

    def reset_copy(self):
        self.player.update(companyName='SampleCompany', productName='SampleGame')
        self.raw = b''.join(struct.pack('<I', len(value)) + value for value in (b'SampleCompany', b'SampleGame'))
        self.settings.write_bytes(b'original settings')
        (self.data / 'app.info').write_text('SampleCompany\nSampleGame\n', encoding='utf-8')

    def test_mono_copy_starts_with_zero_volume_without_disabling_audio_clock(self):
        prepare.patch_settings(self.data, 'PrivateCompany')
        audio = json.loads(self.settings.read_bytes())['AudioManager']
        self.assertEqual(audio, {'m_Volume': 0.0, 'm_DisableAudio': False, 'm_SampleRate': 48000,
                                 'm_DSPBufferSize': 512, 'm_RealVoiceCount': 32})
        self.assertEqual(self.player['companyName'], 'PrivateCompany')

    def test_input_system_copy_preserves_raw_identity_patch_and_starts_muted(self):
        prepare.patch_input_settings(self.data, 'PrivateFirmXX', 'PrivateXXX')
        audio = json.loads(self.settings.read_bytes())['AudioManager']
        self.assertEqual(audio['m_Volume'], 0.0)
        self.assertFalse(audio['m_DisableAudio'])
        self.assertIn(b'PrivateFirmXX', self.raw)
        self.assertNotIn(b'SampleCompany', self.raw)

    def test_invalid_audio_settings_fail_before_writing_the_copy(self):
        for patch in ('mono', 'input_system'):
            for invalid in (None, True, '1', float('nan'), float('inf'), -0.1, 1.1):
                with self.subTest(patch=patch, invalid=invalid):
                    self.reset_copy()
                    self.audio['m_Volume'] = invalid
                    with self.assertRaisesRegex(ValueError, 'unsupported_unity_audio_settings'):
                        if patch == 'mono':
                            prepare.patch_settings(self.data, 'PrivateCompany')
                        else:
                            prepare.patch_input_settings(self.data, 'PrivateFirmXX', 'PrivateXXX')
                    self.assertEqual(self.settings.read_bytes(), b'original settings')
                    self.assertEqual((self.data / 'app.info').read_text(encoding='utf-8'), 'SampleCompany\nSampleGame\n')

    def test_missing_or_ambiguous_audio_manager_is_not_silently_accepted(self):
        audio = self.objects[1]
        for count in (0, 2):
            with self.subTest(count=count):
                self.reset_copy()
                self.objects[:] = [self.objects[0]] + [audio] * count
                with self.assertRaisesRegex(ValueError, 'unsupported_unity_audio_settings'):
                    prepare.patch_settings(self.data, 'PrivateCompany')
                self.assertEqual(self.settings.read_bytes(), b'original settings')
                self.objects[:] = [self.objects[0], audio]

    def test_already_disabled_audio_is_not_reenabled(self):
        self.audio.update(m_Volume=0.0, m_DisableAudio=True)
        prepare.patch_settings(self.data, 'PrivateCompany')
        self.assertTrue(json.loads(self.settings.read_bytes())['AudioManager']['m_DisableAudio'])


if __name__ == '__main__':
    unittest.main()
