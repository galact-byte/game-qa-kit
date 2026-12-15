"""在独立自写 Electron 窗口记录逻辑就绪、合成帧和实际取图的先后关系。"""
import json


def install_paint_probe(test, *, eager_pump=False):
    main = test.app / 'main.js'
    original = main.read_bytes()
    test.addCleanup(main.write_bytes, original)
    instrumentation = '''
    const paintRoot = process.env.GAMEQA_FIXTURE_ROOT;
    const paintLog = path.join(paintRoot, 'paint-probe.jsonl');
    const stamp = () => Number(process.hrtime.bigint() / BigInt(1000000));
    let draws = 0, readyDraws = 0, paints = 0, captures = 0;
    const record = value => fs.appendFileSync(paintLog,
        JSON.stringify(Object.assign({at: stamp(), draws, readyDraws, paints}, value)) + '\\n');
    const summary = image => {
        const size = image.getSize(), pixels = image.toBitmap();
        let dark = 0, light = 0, count = 0;
        for (let y = 1; y < size.height - 1; y++) {
            for (let x = 1; x < size.width - 1; x++) {
                const i = (y * size.width + x) * 4;
                if (Math.max(pixels[i], pixels[i + 1], pixels[i + 2]) <= 8) dark++;
                if (Math.min(pixels[i], pixels[i + 1], pixels[i + 2]) >= 247) light++;
                count++;
            }
        }
        return {size, empty: image.isEmpty(), dark, light, count};
    };
    ipcMain.on('gameqa-observation', (event, value) => {
        if (event.sender !== win.webContents || !value || value.kind !== 'draw') return;
        draws++;
        if (value.ready) readyDraws++;
        if (draws <= 25) record({kind: 'draw', ready: value.ready});
    });
    record({kind: 'subscription-api', available: typeof win.webContents.beginFrameSubscription});
    if (typeof win.webContents.beginFrameSubscription === 'function') {
        win.webContents.beginFrameSubscription(false, image => {
            paints++;
            if (paints <= 10) record(Object.assign({kind: 'paint'}, summary(image)));
        });
        win.once('closed', () => record({kind: 'closed'}));
    }
    const paintCapture = win.webContents.capturePage.bind(win.webContents);
    win.webContents.capturePage = async (...args) => {
        const number = ++captures;
        record({kind: 'capture-begin', number});
        const image = await paintCapture(...args);
        record(Object.assign({kind: 'capture-end', number}, summary(image)));
        if (number <= 3) fs.writeFileSync(path.join(paintRoot, 'native-capture-' + number + '.png'), image.toPNG());
        return image;
    };
    const paintBridge = bridge.start(win);
    if (EAGER_PUMP) ipcMain.on('gameqa-observation', (event, value) => {
        if (event.sender === win.webContents && value && value.kind === 'draw'
                && value.ready && readyDraws === 2) paintBridge.pump();
    });
'''.replace('EAGER_PUMP', 'true' if eager_pump else 'false')
    source = original.decode('utf-8')
    if source.count('    bridge.start(win);') != 1:
        raise ValueError('Unexpected authored fixture entry')
    main.write_text(source.replace('    bridge.start(win);', instrumentation), encoding='utf-8')


def read_probe(root):
    return [json.loads(line) for line in (root / 'paint-probe.jsonl').read_text('utf-8').splitlines()]
