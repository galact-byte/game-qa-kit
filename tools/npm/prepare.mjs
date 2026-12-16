import { copyFile, mkdir, readFile, writeFile, chmod } from 'node:fs/promises';
import { join } from 'node:path';
import { parseManifest } from './runtime.mjs';

const [tag, manifest, output] = process.argv.slice(2);
if (!tag?.startsWith('v') || !manifest || !output) throw Error('prepare.mjs vX.Y.Z SHA256SUMS.txt output');
const version = tag.slice(1);
const pkg = {
    name: '@galact-byte/game-qa-kit', version,
    description: 'GameQA 桌面程序与 MCP 服务启动器',
    repository: { type: 'git', url: 'git+https://github.com/galact-byte/game-qa-kit.git' },
    license: 'MIT', engines: { node: '>=22' }, bin: { gameqa: 'cli.mjs' },
    files: ['cli.mjs', 'runtime.mjs'],
    gameqaHashes: parseManifest(version, await readFile(manifest, 'utf8')),
};
await mkdir(output);
for (const file of ['cli.mjs', 'runtime.mjs', 'README.md', '../../LICENSE']) {
    await copyFile(new URL(file, import.meta.url), join(output, file.split('/').at(-1)));
}
await chmod(join(output, 'cli.mjs'), 0o755);
await writeFile(join(output, 'package.json'), JSON.stringify(pkg, null, 2) + '\n');
