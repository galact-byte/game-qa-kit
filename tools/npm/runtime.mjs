import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { access, constants, lstat, mkdir, mkdtemp, rename, rm } from 'node:fs/promises';
import { join } from 'node:path';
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

export async function install({ root, spec, digest, download = fetchAsset, extract = unpack }) {
    if (!/^[a-f0-9]{64}$/.test(digest)) throw Error('缺少有效的平台摘要');
    const dest = join(root, `${spec.version}-${process.platform}-${process.arch}-${digest.slice(0, 16)}`);
    if (await ready(dest, spec)) return dest;
    await mkdir(root, { recursive: true, mode: 0o700 });
    const temp = await mkdtemp(join(root, '.install-'));
    try {
        const archive = join(temp, spec.name);
        const stage = join(temp, 'stage');
        await download(`https://github.com/galact-byte/game-qa-kit/releases/download/v${spec.version}/${spec.name}`, archive);
        const hash = createHash('sha256');
        for await (const chunk of createReadStream(archive)) hash.update(chunk);
        if (hash.digest('hex') !== digest) throw Error('SHA-256 校验失败');
        await mkdir(stage);
        await extract(archive, stage);
        await ready(stage, spec);
        try {
            await rename(stage, dest);
        } catch (error) {
            // 同版本的另一个进程可能已先完成安装。
            if (!(await ready(dest, spec))) throw error;
        }
        return dest;
    } finally {
        await rm(temp, { recursive: true, force: true, maxRetries: 3 });
    }
}
