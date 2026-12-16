import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm, mkdir, writeFile, readdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { target, install, parseManifest } from '../tools/npm/runtime.mjs';

const version = '1.2.3';
const digest = createHash('sha256').update('fixture').digest('hex');
const spec = target(version, 'win32', 'x64');
const sums = ['windows-x64.zip','linux-x64.tar.gz','linux-arm64.tar.gz','macos-x64.tar.gz','macos-arm64.tar.gz']
    .map(s => `${digest}  game-qa-kit-v${version}-${s}`).join('\n');

test('five exact release names and one version', () => {
    assert.equal(Object.keys(parseManifest(version, sums)).length, 5);
    for (const bad of [sums.split('\n').slice(1).join('\n'), sums+'\n'+sums, sums.replace('1.2.3','1.2.4'), sums.slice(1)])
        assert.throws(() => parseManifest(version, bad));
    assert.throws(() => target(version, 'win32', 'arm64'));
    assert.throws(() => target('../foo', 'linux', 'arm64'));
    assert.equal(target(version, 'darwin', 'arm64').gui, 'GameQA.app/Contents/MacOS/GameQA');
    assert.equal(target(version, 'linux', 'x64').gui, 'GameQA/GameQA');
    assert.equal(spec.mcp, 'GameQA/GameQA-MCP.exe');
});

async function fixture(t) {
    const root = await mkdtemp(join(tmpdir(), 'gameqa npm '));
    t.after(() => rm(root, {recursive:true,force:true}));
    return {root, spec, digest, download: async (url, file) => {
        assert.equal(url, `https://github.com/galact-byte/game-qa-kit/releases/download/v1.2.3/${spec.name}`);
        await writeFile(file, 'fixture');
    }, extract: async (_, dir) => {
        await mkdir(join(dir, 'GameQA'));
        for (const file of [spec.gui,spec.mcp]) await writeFile(join(dir,file), 'exe', {mode:0o755});
    }};
}

test('corrupt transfer, network failure and incomplete extraction never activate', async t => {
    const args = await fixture(t);
    await assert.rejects(install({...args,digest:'0'.repeat(64)}), /SHA-256/);
    await assert.rejects(install({...args,download:async()=>{throw Error('offline')}}), /offline/);
    await assert.rejects(install({...args,extract:async()=>{}}));
    assert.deepEqual(await readdir(args.root), []);
});

test('concurrent install publishes once and cached run needs no network', async t => {
    const args = await fixture(t);
    const [a,b] = await Promise.all([install(args),install(args)]);
    assert.equal(a,b);
    assert.equal(await install({...args,download:assert.fail}),a);
    assert.equal((await readdir(args.root)).length,1);
    await rm(join(a,spec.mcp));
    await assert.rejects(install(args), /缓存/);
});
