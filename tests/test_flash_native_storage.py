"""在新建私有浏览器资料中用正常按键验证独立 AVM1 原生存读档。"""
from base64 import b64decode
from contextlib import contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

from PIL import Image

from tests.build_flash_storage_fixture import build
from tests.native_input_mcp import until

EDGE = os.environ.get('GAMEQAKIT_TEST_FLASH_VERSION_ROOT')


@unittest.skipUnless(os.name == 'nt' and EDGE, '需精确登记的 Edge 版本根目录')
class FlashNativeStorageTests(unittest.TestCase):
    def setUp(self):
        from plugins.flash.prepare import ARCHIVE, artifact_digests
        from plugins.flash.page import unpack, local_page
        artifact_digests(EDGE)
        self.addCleanup(artifact_digests, EDGE)
        temporary = tempfile.TemporaryDirectory(prefix='flash-native-storage-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        if evidence := os.environ.get('GAMEQAKIT_TEST_EVIDENCE'):
            self.addCleanup(shutil.copytree, self.root, Path(evidence) / self._testMethodName,
                            dirs_exist_ok=True)
        self.runtime = self.root / 'runtime'
        self.runtime.mkdir()
        build(self.runtime / 'gameqa-flash-fixture.swf')
        shutil.copyfile(ARCHIVE, self.runtime / ARCHIVE.name)
        unpack(self.runtime)
        self.work = self.root / 'browser'
        self.work.mkdir()
        self.url = self.enterContext(local_page(self.runtime))
        self.records = []
        self.addCleanup(lambda: (self.root / 'storage-checks.json').write_text(
            json.dumps(self.records, ensure_ascii=False, indent=2), 'utf-8'))

    @contextmanager
    def player(self):
        from plugins.flash.cdp import Browser
        with Browser(Path(EDGE) / 'msedge.exe', self.work) as browser:
            self.browser = browser
            targets = browser.call('Target.getTargets')['targetInfos']
            target = next(item['targetId'] for item in targets if item['type'] == 'page')
            self.tab = browser.call('Target.attachToTarget', {'targetId': target, 'flatten': True})['sessionId']
            self.call('Emulation.setDeviceMetricsOverride', dict(width=400, height=300,
                      deviceScaleFactor=1, mobile=False))
            self.call('Emulation.setFocusEmulationEnabled', {'enabled': True})
            self.call('Page.enable')
            self.call('Page.navigate', {'url': self.url})
            deadline = time.monotonic() + 8
            until(lambda: self.evaluate("document.readyState === 'complete' && "
                  "!!document.querySelector('ruffle-player')"), seconds=8)
            until(lambda: self.snapshot('startup', starting=True),
                  seconds=max(.001, deadline - time.monotonic()))
            focus = self.evaluate("""(() => {
                const player = document.querySelector('ruffle-player');
                const container = player.shadowRoot.getElementById('container');
                container.focus({preventScroll:true});
                return player.shadowRoot.activeElement === container;
            })()""")
            self.assertIs(focus, True)
            yield browser.host.pid
            before = self.evaluate('JSON.stringify(Object.fromEntries(Object.entries(localStorage)))')
            (self.root / f'storage-before-close-{browser.host.pid}.json').write_text(before, 'utf-8')
            browser.call('Browser.close')
            until(lambda: not browser.host.alive(), seconds=3)
        self.assertFalse(browser.host.alive())

    def call(self, method, params=None):
        return self.browser.call(method, params, session=self.tab)

    def evaluate(self, expression):
        result = self.call('Runtime.evaluate', dict(expression=expression, returnByValue=True))
        self.assertNotIn('exceptionDetails', result, result)
        return result['result'].get('value')

    def snapshot(self, name, starting=False):
        response = self.call('Page.captureScreenshot', dict(format='png',
            clip=dict(x=0, y=0, width=320, height=240, scale=1)))
        data = b64decode(response['data'], validate=True)
        with Image.open(BytesIO(data)) as source:
            image = source.convert('RGB')
            green = [x for x in range(320) if image.getpixel((x, 110)) == (80, 240, 100)]
            purple = [x for x in range(320) if image.getpixel((x, 206)) == (170, 100, 240)]
            if starting and (len(green) != 32 or len(purple) != 12):
                return None
            self.assertEqual((len(green), len(purple)), (32, 12))
        (self.root / f'{len(self.records):02}-{name}.png').write_bytes(data)
        state = dict(name=name, x=min(green), result=min(purple))
        self.records.append(state)
        return state

    def press(self, code, name):
        keys = {37: 'ArrowLeft', 38: 'ArrowUp', 39: 'ArrowRight', 40: 'ArrowDown'}
        key = dict(key=keys[code], code=keys[code], windowsVirtualKeyCode=code, nativeVirtualKeyCode=code)
        try:
            self.call('Input.dispatchKeyEvent', {**key, 'type': 'rawKeyDown'})
            time.sleep(.36)
        finally:
            self.call('Input.dispatchKeyEvent', {**key, 'type': 'keyUp'})
        time.sleep(.20)
        return self.snapshot(name)

    def check(self, state, x, result):
        self.assertEqual((state['x'], state['result']), (x, result), state)

    def test_same_process_native_save_overwrite_load_and_invalid_then_continue(self):
        with self.player():
            self.check(self.press(40, 'missing'), 40, 88)
            self.assertEqual(self.press(39, 'position-first')['x'], 128)
            self.check(self.press(38, 'save-first'), 128, 40)
            backup = self.evaluate('JSON.stringify(Object.fromEntries(Object.entries(localStorage)))')
            (self.root / 'good-storage.json').write_text(backup, 'utf-8')
            self.assertEqual(self.press(39, 'position-second')['x'], 216)
            self.check(self.press(40, 'load-first'), 128, 64)
            self.press(39, 'advance-overwrite')
            self.check(self.press(38, 'save-second'), 216, 40)
            self.press(39, 'wrap')
            self.check(self.press(40, 'load-second'), 216, 64)
            self.check(self.press(37, 'corrupt'), 216, 136)
            self.check(self.press(40, 'invalid'), 216, 88)
            self.assertEqual(self.press(39, 'continue-invalid')['x'], 40)

    def test_storage_quota_failure_preserves_playability_and_recovers(self):
        with self.player():
            baseline = self.evaluate('JSON.stringify(Object.fromEntries(Object.entries(localStorage)))')
            (self.root / 'before-quota.json').write_text(baseline, 'utf-8')
            quota = self.evaluate("""(() => {
                for (let index = 0; index < 8192; index++) {
                    try { localStorage.setItem('gameqa-quota-' + index, 'x'.repeat(1024)); }
                    catch (error) {
                        let remainder = 0;
                        for (const size of [512,256,128,64,32,16,8,4,2,1]) {
                            try {
                                const value = 'x'.repeat(remainder + size);
                                localStorage.setItem('gameqa-quota-remainder', value);
                                remainder += size;
                            } catch (_) {}
                        }
                        let probeRejected = false;
                        try { localStorage.setItem('gameqa-quota-probe', 'x'.repeat(128)); }
                        catch (probe) { probeRejected = probe.name === 'QuotaExceededError'; }
                        return {name:error.name, keys:index, remainder, probeRejected};
                    }
                }
                return null;
            })()""")
            self.assertEqual(quota['name'], 'QuotaExceededError')
            self.assertGreater(quota['keys'], 0)
            self.assertIs(quota['probeRejected'], True)
            self.records.append(dict(quota=quota))
            self.check(self.press(38, 'write-failed'), 40, 112)
            self.assertEqual(self.press(39, 'continue-write-failure')['x'], 128)
            self.evaluate("Object.keys(localStorage).filter(key => key.startsWith('gameqa-quota-'))"
                          ".forEach(key => localStorage.removeItem(key))")
            self.check(self.press(38, 'write-recovered'), 128, 40)
            self.press(39, 'advance-recovered')
            self.check(self.press(40, 'load-recovered'), 128, 64)

    def test_new_browser_process_reads_only_native_saved_progress(self):
        with self.player() as first:
            self.press(39, 'position-first')
            self.check(self.press(38, 'save-first'), 128, 40)
        with self.player() as second:
            self.assertNotEqual(first, second)
            self.check(self.snapshot('fresh-process'), 40, 16)
            self.check(self.press(40, 'load-new-process'), 128, 64)
            self.assertEqual(self.press(39, 'continue-new-process')['x'], 216)
        self.records.append(dict(first_pid=first, second_pid=second, both_exited=True))


if __name__ == '__main__':
    unittest.main()
