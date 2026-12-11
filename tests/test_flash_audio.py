"""验证私有 Edge 的启动静音及真实 SWF 音轨，不更改登记样本。"""
from base64 import b64decode
import json
import math
import os
from pathlib import Path
import shutil
from struct import pack
import tempfile
import time
import unittest

from tests.native_input_smoke import until

EDGE = os.environ.get('GAMEQAKIT_TEST_FLASH_EDGE')
PROBE = r'''(() => {
  const probe = window.gameqaAudio = {contexts: [], starts: []};
  const Native = window.AudioContext;
  window.AudioContext = class extends Native {
    constructor(...args) { super(...args); probe.contexts.push(this); }
  };
  window.webkitAudioContext = window.AudioContext;
  const create = BaseAudioContext.prototype.createBufferSource;
  BaseAudioContext.prototype.createBufferSource = function(...args) {
    const node = create.apply(this, args);
    const start = node.start;
    node.start = function(...params) {
      const samples = this.buffer?.getChannelData(0);
      probe.starts.push({length: samples?.length || 0,
        peak: samples ? samples.slice(0,4096).reduce((m,x) => Math.max(m,Math.abs(x)),0) : 0});
      return start.apply(this, params);
    };
    return node;
  };
})();'''
SAMPLE = r'''(() => {
  const p = document.querySelector('ruffle-player')?.ruffle();
  return {contexts: window.gameqaAudio.contexts.map(c => ({state:c.state,time:c.currentTime})),
    starts: window.gameqaAudio.starts, playing: p?.isPlaying, volume: p?.volume};
})()'''


def audio_movie(original):
    """给独立测试副本增加循环 PCM 正弦轨；原样本与产品准入摘要不变。"""
    def tag(code, data):
        return pack('<HI', code << 6 | 63, len(data)) + data
    rate = 44100
    samples = b''.join(pack('<h', round(8192 * math.sin(2 * math.pi * 440 * n / rate)))
                       for n in range(rate * 2))
    sound = tag(14, pack('<HBI', 10, 0x3e, rate * 2) + samples)
    sound += tag(15, pack('<HBH', 10, 0x14, 65535))
    offset = 8 + (5 + 4 * (original[8] >> 3) + 7) // 8 + 4
    result = original[:offset] + sound + original[offset:]
    return result[:4] + pack('<I', len(result)) + result[8:]


@unittest.skipUnless(os.name == 'nt' and EDGE, 'Requires the registered Edge build')
class FlashAudioTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='gameqa-flash-audio-')))
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True, ignore=shutil.ignore_patterns('browser', 'ruffle'))
        from plugins.flash import prepare
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        shutil.copyfile(prepare.ARCHIVE, self.runtime / prepare.ARCHIVE.name)
        self.script = self.runtime / prepare.SCRIPT
        self.script.write_bytes((Path(prepare.__file__).parent / 'samples' / prepare.SCRIPT).read_bytes())
        self.browser_dir = self.root / 'browser'
        self.browser_dir.mkdir()

    def open(self, **options):
        from plugins.flash.cdp import Browser
        self.browser = self.enterContext(Browser(Path(EDGE), self.browser_dir, **options))
        targets = self.browser.call('Target.getTargets')['targetInfos']
        target = next(t['targetId'] for t in targets if t['type'] == 'page')
        self.tab = self.browser.call('Target.attachToTarget', dict(targetId=target, flatten=True))['sessionId']
        self.browser.call('Emulation.setDeviceMetricsOverride', dict(width=400, height=300,
                          deviceScaleFactor=1, mobile=False), session=self.tab)
        self.browser.call('Emulation.setFocusEmulationEnabled', dict(enabled=True), session=self.tab)
        self.browser.call('Page.enable', session=self.tab)
        self.browser.call('Target.activateTarget', dict(targetId=target))
        return self.browser

    def js(self, expression, **extra):
        result = self.browser.call('Runtime.evaluate', dict(expression=expression, returnByValue=True, **extra),
                                   session=self.tab)
        self.assertNotIn('exceptionDetails', result, result)
        return result['result'].get('value')

    def load(self):
        from plugins.flash.page import local_page, unpack
        unpack(self.runtime)
        url = self.enterContext(local_page(self.runtime))
        self.browser.call('Page.addScriptToEvaluateOnNewDocument', dict(source=PROBE), session=self.tab)
        self.browser.call('Page.navigate', dict(url=url), session=self.tab)

    def sample(self, name):
        until(lambda: self.js('!!window.gameqaAudio && !!document.querySelector("ruffle-player")?.ruffle().isPlaying'),
              seconds=5)
        self.js('Promise.all(window.gameqaAudio.contexts.map(c => c.resume()))', userGesture=True, awaitPromise=True)
        def audible_buffer():
            probe = self.js(SAMPLE)
            (self.root / (name + '.json')).write_text(json.dumps(probe, indent=2), encoding='utf-8')
            return probe if any(s['peak'] > .2 and s['length'] > 1000 for s in probe['starts']) else None
        probe = until(audible_buffer, seconds=5)
        self.assertTrue(probe['playing'], probe)
        self.assertTrue(any(s['peak'] > .2 and s['length'] > 1000 for s in probe['starts']), probe)
        self.assertTrue(any(c['state'] == 'running' for c in probe['contexts']), probe)
        (self.root / (name + '.json')).write_text(json.dumps(probe, indent=2), encoding='utf-8')
        return probe

    def capture(self, name):
        from plugins.flash.host import landmarks
        def rendered():
            data = b64decode(self.browser.call('Page.captureScreenshot', dict(format='png',
                             clip=dict(x=0,y=0,width=320,height=240,scale=1)), session=self.tab)['data'])
            (self.root / (name + '.png')).write_bytes(data)
            try:
                return landmarks(data)
            except ValueError:
                return None
        return until(rendered, seconds=3)

    def test_default_mute_precedes_audio_load_and_survives_reload(self):
        browser = self.open()
        self.assertIn('--mute-audio', browser.host.argv)
        import psutil
        process = psutil.Process(browser.host.pid)
        self.assertIn('--mute-audio', process.cmdline())
        self.script.write_bytes(audio_movie(self.script.read_bytes()))
        self.load()
        first = self.sample('playing-first')
        time.sleep(.25)
        later = self.sample('playing-later')
        self.assertGreater(later['contexts'][0]['time'], first['contexts'][0]['time'] + .1)
        self.assertEqual(self.capture('playing')[0], 40)
        self.js('document.querySelector("ruffle-player").ruffle().volume = 1')
        self.assertEqual(self.js('document.querySelector("ruffle-player").ruffle().volume'), 1)
        origin = self.js('performance.timeOrigin')
        self.browser.call('Page.reload', session=self.tab)
        until(lambda: self.js('performance.timeOrigin') != origin, seconds=3)
        reloaded = self.sample('reloaded')
        self.assertEqual(reloaded['volume'], 1)
        self.assertEqual(self.capture('reloaded')[0], 40)
        self.assertIn('--mute-audio', process.cmdline())
        from plugins.flash.host import FlashSupervisor
        supervisor = FlashSupervisor(browser, self.root, 'test-session', self.tab)
        self.assertIs(supervisor.state().get('audio_muted'), True)
        self.assertEqual(supervisor.state().get('audio_policy'), 'chromium-mute-audio')

    def test_nonmuted_control_is_not_reported_as_muted(self):
        browser = self.open(mute_audio=False)
        self.assertNotIn('--mute-audio', browser.host.argv)
        import psutil
        self.assertNotIn('--mute-audio', psutil.Process(browser.host.pid).cmdline())
        from plugins.flash.host import FlashSupervisor
        supervisor = FlashSupervisor(browser, self.root, 'test-session', self.tab)
        self.assertIs(supervisor.state().get('audio_muted'), False)
        self.assertEqual(supervisor.state().get('audio_policy'), 'unmuted')
        # 对照仅用无声原样本，不向老师的音频设备播放测试音。
        self.load()
        until(lambda: self.js('!!document.querySelector("ruffle-player")?.ruffle().isPlaying'), seconds=5)
        self.assertEqual(self.capture('unmuted-control')[0], 40)


if __name__ == '__main__':
    unittest.main()
