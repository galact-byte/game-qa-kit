"""Observe the real Electron audio boundary in an isolated authored fixture."""
import base64
import io
import json
import math
from pathlib import Path
import struct
import wave


def install_audio_probe(test):
    main = test.app / 'main.js'
    original = main.read_bytes()
    test.addCleanup(main.write_bytes, original)
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b''.join(struct.pack('<h', int(1024 * math.sin(2 * math.pi * 220 * i / 8000)))
                                    for i in range(8000)))
    media = 'data:audio/wav;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')
    renderer = '''(async () => {
        const audio = new Audio(MEDIA);
        audio.loop = true;
        audio.volume = 0.35;
        const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
        const sample = () => ({time: audio.currentTime, paused: audio.paused,
            volume: audio.volume, element_muted: audio.muted});
        await audio.play();
        const first = sample();
        await sleep(200);
        const playing = sample();
        audio.volume = 0.85;
        audio.muted = false;
        await sleep(200);
        const adjusted = sample();
        audio.load();
        await audio.play();
        const restarted = sample();
        await sleep(200);
        const reloaded = sample();
        audio.pause();
        return {first, playing, adjusted, restarted, reloaded};
    })()'''.replace('MEDIA', json.dumps(media))
    # Check the native mute flag before allowing a nonzero test signal to play.
    # The RED/unbridged path records the failure without producing audible output.
    instrumentation = '''
    const audioFile = path.join(process.env.GAMEQA_FIXTURE_ROOT, 'audio-probe.json');
    const audioProbe = {before_bridge: win.webContents.isAudioMuted()};
    const saveAudio = () => fs.writeFileSync(audioFile, JSON.stringify(audioProbe));
    bridge.start(win);
    audioProbe.before_load = win.webContents.isAudioMuted();
    saveAudio();
    win.webContents.once('did-finish-load', async () => {
        if (!win.webContents.isAudioMuted()) return;
        try {
            audioProbe.media = await win.webContents.executeJavaScript(RENDERER, true);
            audioProbe.after_media = win.webContents.isAudioMuted();
        } catch (error) { audioProbe.error = String(error.stack || error); }
        saveAudio();
    });
'''.replace('RENDERER', json.dumps(renderer))
    source = original.decode('utf-8')
    if source.count('    bridge.start(win);') != 1:
        raise ValueError('Unexpected authored fixture entry')
    main.write_text(source.replace('    bridge.start(win);', instrumentation), encoding='utf-8')


def install_native_state_probe(test):
    main = test.app / 'main.js'
    original = main.read_bytes()
    test.addCleanup(main.write_bytes, original)
    instrumentation = '''
    bridge.start(win);
    const probeRoot = process.env.GAMEQA_FIXTURE_ROOT;
    let loaded = 0;
    win.webContents.on('did-finish-load', () => {
        fs.writeFileSync(path.join(probeRoot, 'native-loaded.json'), JSON.stringify({
            loaded: ++loaded, muted: win.webContents.isAudioMuted()}));
    });
    setInterval(() => {
        for (const name of ['unmute', 'remute', 'reload']) {
            const trigger = path.join(probeRoot, 'native-' + name);
            if (!fs.existsSync(trigger)) continue;
            fs.unlinkSync(trigger);
            if (name === 'reload') win.webContents.reload();
            else win.webContents.setAudioMuted(name === 'remute');
        }
    }, 20);
'''
    source = original.decode('utf-8')
    if source.count('    bridge.start(win);') != 1:
        raise ValueError('Unexpected authored fixture entry')
    main.write_text(source.replace('    bridge.start(win);', instrumentation), encoding='utf-8')
