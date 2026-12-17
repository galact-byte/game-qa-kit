import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { access, constants, lstat, mkdir, mkdtemp, readFile, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { isAbsolute, join, resolve } from 'node:path';
import { pipeline } from 'node:stream/promises';
import { execFileSync } from 'node:child_process';

const platforms = new Map([
    ['win32-x64', ['windows-x64.zip', 'GameQA/GameQA.exe', 'GameQA/GameQA-MCP.exe']],
    ...['x64', 'arm64'].flatMap(arch => [
        [`darwin-${arch}`, [`macos-${arch}.tar.gz`, 'GameQA.app/Contents/MacOS/GameQA']],
        [`linux-${arch}`, [`linux-${arch}.tar.gz`, 'GameQA/GameQA']],
    ]),
]);

export function target(version, os = process.platform, arch = process.arch) {
    if (!/^\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?$/.test(version)) throw Error('无效版本');
    const entry = platforms.get(`${os}-${arch}`);
    if (!entry) throw Error(`不支持 ${os}-${arch}`);
    const [suffix, gui, mcp] = entry;
    return { version, name: `game-qa-kit-v${version}-${suffix}`, gui, mcp };
}

export function parseManifest(version, text) {
    const expected = new Set([...platforms.keys()].map(key => target(version, ...key.split('-')).name));
    const hashes = {};
    for (const line of text.trimEnd().split(/\r?\n/)) {
        const match = /^([a-f0-9]{64})  (.+)$/.exec(line);
        if (!match || !expected.delete(match[2])) throw Error('摘要清单与版本或平台不匹配');
        hashes[match[2]] = match[1];
    }
    if (expected.size) throw Error('缺少平台摘要');
    return hashes;
}

async function fetchAsset(url, file) {
    const response = await fetch(url, { signal: AbortSignal.timeout(300_000) });
    if (!response.ok || !response.body || !response.url.startsWith('https://')) {
        throw Error(`下载失败 HTTP ${response.status}: ${url}`);
    }
    await pipeline(response.body, createWriteStream(file, { flags: 'wx' }));
}

function unpack(file, dir) {
    // Git Bash 的 GNU tar 不支持 ZIP，Windows 固定使用系统自带的 bsdtar。
    const tar = process.platform === 'win32' ? join(process.env.SystemRoot, 'System32', 'tar.exe') : '/usr/bin/tar';
    execFileSync(tar, ['-xf', file, '-C', dir], { windowsHide: true, timeout: 180_000, stdio: 'pipe' });
}

async function ready(dir, spec) {
    const stat = await lstat(dir).catch(error => {
        if (error.code !== 'ENOENT') throw error;
    });
    if (!stat) return false;
    if (!stat.isDirectory()) throw Error(`缓存路径异常：${dir}`);
    for (const file of [spec.gui, spec.mcp].filter(Boolean)) {
        const path = join(dir, file);
        if (!(await lstat(path).catch(() => null))?.isFile()) throw Error(`缓存不完整，请移走后重试：${dir}`);
        await access(path, constants.X_OK);
    }
    return true;
}

async function sha256(file) {
    const hash = createHash('sha256');
    for await (const chunk of createReadStream(file)) hash.update(chunk);
    return hash.digest('hex');
}

async function fingerprints(dir, spec) {
    return Promise.all([spec.gui, spec.mcp].filter(Boolean).map(async file => {
        const path = join(dir, file);
        if (await realpath(path) !== path) throw Error(`缓存入口路径异常：${path}`);
        return sha256(path);
    }));
}

async function readRecord(file, key) {
    const stat = await lstat(file).catch(error => {
        if (error.code !== 'ENOENT') throw error;
    });
    if (!stat) return;
    if (!stat.isFile() || stat.size > 65536) throw Error(`安装记录异常：${file}`);
    let record;
    try {
        record = JSON.parse(await readFile(file, 'utf8'));
    } catch (error) {
        throw Error(`安装记录读取失败：${file}`, {cause:error});
    }
    if (record?.key !== key || typeof record.root !== 'string' || !isAbsolute(record.root) ||
        resolve(record.root) !== record.root || !Array.isArray(record.hashes)) throw Error(`安装记录无效：${file}`);
    return record;
}

async function saveRecord(state, file, key, dest, spec) {
    const dir = await realpath(dest);
    const record = {key, root:resolve(dir, '..'), hashes:await fingerprints(dir, spec)};
    await mkdir(state, {recursive:true, mode:0o700});
    const temp = await mkdtemp(join(state, '.register-'));
    try {
        const path = join(temp, 'record');
        await writeFile(path, JSON.stringify(record), {mode:0o600});
        try {
            await rename(path, file);
        } catch (error) {
            // Windows 并发替换可能返回 EPERM；只接受内容完全相同的已发布记录。
            if (JSON.stringify(await readRecord(file, key)) !== JSON.stringify(record)) throw error;
        }
    } finally {
        await rm(temp, {recursive:true, force:true});
    }
}

export async function install({ root, spec, digest, state, explicit, register, offline, download = fetchAsset, extract = unpack }) {
    if (!/^[a-f0-9]{64}$/.test(digest)) throw Error('缺少有效的平台摘要');
    const release = `${spec.version}-${process.platform}-${process.arch}`;
    const key = `${release}-${digest}`;
    const name = `${release}-${digest.slice(0, 16)}`;
    const dest = join(root, name);
    const file = state && join(state, `${key}.json`);
    const record = file && await readRecord(file, key);
    const saved = record && join(record.root, name);
    const local = await ready(dest, spec);
    const candidate = local ? dest : !explicit && saved;
    if (candidate && (local || await ready(candidate, spec))) {
        const dir = await realpath(candidate);
        if (!local && dir !== saved) throw Error(`登记路径异常：${saved}`);
        if (dir === saved) {
            const hashes = await fingerprints(dir, spec);
            if (JSON.stringify(hashes) !== JSON.stringify(record.hashes)) throw Error(`缓存入口指纹不匹配：${dir}`);
        } else if (file && register) {
            await saveRecord(state, file, key, dir, spec);
        }
        return candidate;
    }
    const searched = !explicit && saved ? `${dest}、${saved}` : dest;
    const hint = `GameQA ${spec.version} 未找到：${searched}。请核对 GAMEQA_CACHE_DIR 或在联网环境运行 gameqa install`;
    if (offline) throw Error(`离线模式：${hint}`);
    await mkdir(root, { recursive: true, mode: 0o700 });
    const temp = await mkdtemp(join(root, '.install-'));
    try {
        const archive = join(temp, spec.name);
        const stage = join(temp, 'stage');
        const url = `https://github.com/galact-byte/game-qa-kit/releases/download/v${spec.version}/${spec.name}`;
        try {
            await download(url, archive);
        } catch (error) {
            throw Error(`${hint}。下载失败 ${url}: ${error.message} ${error.cause?.code ?? ''}`, {cause:error});
        }
        if (await sha256(archive) !== digest) throw Error('SHA-256 校验失败');
        await mkdir(stage);
        await extract(archive, stage);
        if (!(await ready(stage, spec))) throw Error('解压目录缺失');
        if (await ready(dest, spec)) return dest;
        try {
            await rename(stage, dest);
        } catch (error) {
            // 同版本的另一个进程可能已先完成安装。
            if (!(await ready(dest, spec))) throw error;
            return dest;
        }
        if (file) await saveRecord(state, file, key, dest, spec);
        return dest;
    } finally {
        await rm(temp, { recursive: true, force: true, maxRetries: 3 });
    }
}
