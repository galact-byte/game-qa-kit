import test from 'node:test';
import assert from 'node:assert/strict';
import { copyFile, mkdtemp, rm, mkdir, writeFile, readdir, realpath, symlink } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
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
    const root = await realpath(await mkdtemp(join(tmpdir(), 'gameqa npm ')));
    t.after(() => rm(root, {recursive:true,force:true}));
    return {root, spec, digest, download: async (url, file) => {
        assert.equal(url, `https://github.com/galact-byte/game-qa-kit/releases/download/v1.2.3/${spec.name}`);
        await writeFile(file, 'fixture');
    }, extract: async (_, dir) => {
        await mkdir(join(dir, 'GameQA'));
        for (const file of [spec.gui,spec.mcp]) await writeFile(join(dir,file), 'exe', {mode:0o755});
    }};
}

test('missing client env reuses registered cache, never another release or explicit root', async t => {
    const args = await fixture(t);
    const state = join(args.root, 'state');
    const custom = {...args, state, explicit:true};
    const [a,b] = await Promise.all([install(custom), install(custom)]);
    assert.equal(a,b);
    const client = {...args, state, root:join(args.root,'default'), download:assert.fail};
    assert.equal(await install(client), a);
    for (const change of [{explicit:true}, {digest:'a'.repeat(64)}, {spec:target('1.2.4')}])
        await assert.rejects(install({...client,...change,offline:true}), /离线/);
    await writeFile(join(a,spec.mcp),'changed');
    await assert.rejects(install(client), /指纹/);
    await assert.rejects(install(custom), /指纹/);
});

test('legacy cache requires registration; offline misses never download', async t => {
    const args = await fixture(t);
    const dir = await install(args);
    const state = join(args.root,'state');
    const client = {...args,state,root:join(args.root,'default'),offline:true,download:assert.fail};
    await assert.rejects(install(client), /离线/);
    await install({...args,state,explicit:true,register:true,offline:true});
    assert.equal(await install(client),dir);
    await rm(dir,{recursive:true});
    await assert.rejects(install(client), /离线/);
    await assert.rejects(install({...client,offline:false,download:async()=>{throw Error('fetch failed')}}),
        e => e.message.includes('fetch failed') && e.message.includes(client.root) && e.message.includes(spec.name));
});

test('invalid record and redirected program directory fail closed', async t => {
    const args = await fixture(t);
    const state = join(args.root, 'state');
    const dir = await install({...args,state});
    const client = {...args,state,root:join(args.root,'default'),download:assert.fail};
    const other = join(args.root,'other');
    await mkdir(other);
    await args.extract(null,other);
    await rm(join(dir,'GameQA'),{recursive:true});
    await symlink(join(other,'GameQA'),join(dir,'GameQA'),'junction');
    await assert.rejects(install(client), /路径异常/);
    await writeFile(join(state,(await readdir(state))[0]), '{}');
    await assert.rejects(install(client), /记录无效/);
});

test('CLI rejects missing offline cache and invalid overrides without fetch or stdout', async t => {
    const {root} = await fixture(t);
    for (const name of ['cli.mjs','runtime.mjs'])
        await copyFile(new URL(`../tools/npm/${name}`,import.meta.url),join(root,name));
    await writeFile(join(root,'package.json'),JSON.stringify({version,gameqaHashes:{[target(version).name]:digest}}));
    await writeFile(join(root,'guard.cjs'),'global.fetch = () => process.exit(99)');
    for (const path of ['', 'relative', root, join(root,'missing')]) {
        const env = {...process.env, HOME:root, USERPROFILE:root, GAMEQA_CACHE_DIR:root,
            GAMEQA_OFFLINE:'1', GAMEQA_EXECUTABLE:path};
        const result = spawnSync(process.execPath,['--require','./guard.cjs','cli.mjs','--mcp'],
            {cwd:root, env, encoding:'utf8', timeout:5000});
        assert.equal(result.status,1,result.stderr);
        assert.equal(result.stdout,'');
        assert.match(result.stderr,path ? /GAMEQA_EXECUTABLE/ : /离线模式/);
    }
});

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
