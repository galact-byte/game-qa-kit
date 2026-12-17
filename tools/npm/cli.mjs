#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { access, constants, lstat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { homedir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { install, target } from './runtime.mjs';

const { version, gameqaHashes } = createRequire(import.meta.url)('./package.json');

async function executable(command, spec) {
    const path = process.env.GAMEQA_EXECUTABLE;
    if (path) {
        if (!isAbsolute(path) || !(await lstat(path).catch(() => null))?.isFile())
            throw Error(`GAMEQA_EXECUTABLE 必须指向本地可执行文件的绝对路径：${path}`);
        await access(path, constants.X_OK);
        if (command === 'install') throw Error('GAMEQA_EXECUTABLE 已指定程序，登记缓存前请取消此变量');
        return path;
    }
    const base = process.platform === 'win32' ? process.env.LOCALAPPDATA : process.env.XDG_CACHE_HOME;
    const root = process.env.GAMEQA_CACHE_DIR || join(base || join(homedir(), '.cache'), 'gameqa', 'bin');
    if (!isAbsolute(root)) throw Error('GAMEQA_CACHE_DIR 必须是绝对路径');
    const dir = await install({ root, spec, digest: gameqaHashes[spec.name],
        state: join(homedir(), '.gameqa', 'installs'), explicit: Boolean(process.env.GAMEQA_CACHE_DIR),
        register: command === 'install', offline: process.env.GAMEQA_OFFLINE === '1' });
    if (command === 'install') return dir;
    return join(dir, (command === '--mcp' && spec.mcp) || spec.gui);
}

async function main(args) {
    const usage = 'gameqa [install | --mcp | --version | --help]';
    const [command] = args;
    if (args.length > 1 || ![undefined, 'install', '--mcp', '--version', '--help'].includes(command)) throw Error(usage);
    if (command === '--version') return console.log(version);
    if (command === '--help') return console.log(usage);
    const spec = target(version);
    const path = await executable(command, spec);
    if (command === 'install') return console.log(path);
    const dedicated = command === '--mcp' && spec.mcp;
    const child = spawn(path, dedicated ? [] : args, {
        stdio: 'inherit', windowsHide: command === '--mcp',
    });
    for (const signal of ['SIGTERM', 'SIGINT']) process.once(signal, () => child.kill(signal));
    child.once('error', fail);
    child.once('exit', (code, signal) => { process.exitCode = code ?? (signal === 'SIGINT' ? 130 : 1); });
}

function fail(error) {
    console.error(`GameQA: ${error.message}`);
    process.exitCode = 1;
}
main(process.argv.slice(2)).catch(fail);
