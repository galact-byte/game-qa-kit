#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { homedir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { install, target } from './runtime.mjs';

const { version, gameqaHashes } = createRequire(import.meta.url)('./package.json');

async function main(args) {
    const usage = 'gameqa [install | --mcp | --version | --help]';
    const [command] = args;
    if (args.length > 1 || ![undefined, 'install', '--mcp', '--version', '--help'].includes(command)) throw Error(usage);
    if (command === '--version') return console.log(version);
    if (command === '--help') return console.log(usage);
    const spec = target(version);
    const base = process.platform === 'win32' ? process.env.LOCALAPPDATA : process.env.XDG_CACHE_HOME;
    const root = process.env.GAMEQA_CACHE_DIR || join(base || join(homedir(), '.cache'), 'gameqa', 'bin');
    if (!isAbsolute(root)) throw Error('GAMEQA_CACHE_DIR 必须是绝对路径');
    const dir = await install({ root, spec, digest: gameqaHashes[spec.name] });
    if (command === 'install') return console.log(dir);
    const dedicated = command === '--mcp' && spec.mcp;
    const child = spawn(join(dir, dedicated || spec.gui), dedicated ? [] : args, {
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
