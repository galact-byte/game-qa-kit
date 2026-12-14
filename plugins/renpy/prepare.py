"""Register only the authored script and the recorded Ren'Py runtime files."""
from pathlib import Path

from gameqakit.admission import file_digest, fingerprint, no_links

SCRIPT = 'gameqa-renpy-fixture.rpy'
LAUNCHER = 'Eternum.py'
EXECUTABLE = 'lib/py3-windows-x86_64/pythonw.exe'
BRIDGE = Path(__file__).with_name('GameQaBridge.rpy')
SCRIPT_SHA256 = 'ee56bd6afe90e37f552545683408c4176fc7e15bb07414c178168154db285ce1'
RUNTIME_SHA256 = 'c603e17b619f48b6ced78bb4e9a61f3beb8883580477fe59e0b630d520cf7942'
SOURCE_SHA256 = {
    SCRIPT: SCRIPT_SHA256,
    '00gameqa-fixture-statements.rpy': '7b85c70f952be0337a235dc063f026d7eb473e511e1a609054a2807ca11594a5',
}


def tree_digests(root):
    no_links(root)
    result = {}
    for path in root.rglob('*'):
        no_links(path)
        if path.is_file():
            result[path.relative_to(root).as_posix()] = file_digest(path)
    return result


def source_digests(source):
    root = Path(source)
    no_links(root)
    if {item.name for item in root.iterdir()} != set(SOURCE_SHA256):
        raise ValueError('仅接受完整且未经修改的 RenPy 自写样本目录')
    for name, digest in SOURCE_SHA256.items():
        path = root / name
        no_links(path)
        if file_digest(path) != digest:
            raise ValueError('仅接受完整且未经修改的 RenPy 自写样本目录')
    return dict(SOURCE_SHA256)


def runtime_files(artifacts):
    root = Path(artifacts)
    no_links(root / LAUNCHER)
    values = {LAUNCHER: file_digest(root / LAUNCHER)}
    for name in ('lib', 'renpy'):
        values.update({f'{name}/{path}': digest for path, digest in tree_digests(root / name).items()})
    if EXECUTABLE not in values or fingerprint(values) != RUNTIME_SHA256:
        raise ValueError('运行时文件不匹配已登记的 RenPy 8.3.2 构建')
    return values


def artifact_digests(artifacts):
    runtime_files(artifacts)
    no_links(BRIDGE)
    return {'runtime': RUNTIME_SHA256, BRIDGE.name: file_digest(BRIDGE)}


def inspect(source, artifacts):
    blockers = []
    for field, verify, path, recovery in (
        ('source', source_digests, source, '选择只含仓库自写脚本的目录。'),
        ('artifacts', artifact_digests, artifacts, '选择已登记的本机 RenPy 8.3.2 运行时目录。'),
    ):
        try:
            if not path:
                raise ValueError('尚未选择固定构建目录')
            verify(path)
        except (OSError, ValueError) as exc:
            blockers.append(dict(code=field + '_not_ready', message=str(exc), field=field, recovery=recovery))
    return blockers
