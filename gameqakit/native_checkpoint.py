"""固定原生自写探针的单档停机来源核验与复制。"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import struct

from .admission import file_digest, no_links
from .sessions import read_json, write_json

SLOTS = {'godot': 'appdata/gameqa-godot-fixture/progress.json',
         'hsp3': 'runtime/progress.bin', 'unity_mono': 'savedata/progress.json', 'emuera': 'runtime/save01.sav'}
EXECUTABLES = {'godot': 'godot-runtime.exe', 'hsp3': 'hsp3.exe', 'unity_mono': 'GameQaUnityProbe.exe',
               'emuera': 'GameQaEmuera.exe'}
# Only the fixed fixture's native output is registered; arbitrary Emuera saves remain unsupported.
EMUERA_SAVE_SHA256 = '78af50de7ad68b9f0a33dfa9414365074e27e4b27e45af8e3252832dc44a3e65'
RECORDS = ('checkpoint-origin.json', 'session.json', 'cleanup.json', 'bridge/connection.json')


def _recipe(engine):
    if engine == 'godot':
        from plugins.godot import prepare
    elif engine == 'hsp3':
        from plugins.hsp import prepare_authored as prepare
    elif engine == 'unity_mono':
        from plugins.unity import prepare
    elif engine == 'emuera':
        from plugins.emuera import prepare
    else:
        raise ValueError('unsupported_checkpoint_engine')
    return prepare


def _record(path):
    no_links(path)
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError('invalid_checkpoint_record')
    return value


def _save(path, engine):
    no_links(path)
    if not path.is_file() or not 0 < path.stat().st_size <= 4096:
        raise ValueError('invalid_checkpoint_save')
    data = path.read_bytes()
    valid = False
    if engine == 'hsp3':
        valid = len(data) == 4 and 0 <= struct.unpack('<i', data)[0] <= 615
    elif engine == 'emuera':
        valid = hashlib.sha256(data).hexdigest() == EMUERA_SAVE_SHA256
    else:
        key = 'version' if engine == 'godot' else 'format'
        fields = {'version', 'x'} if engine == 'godot' else {'format', 'x', 'y'}
        try:
            value = json.loads(data)
            valid = (isinstance(value, dict) and set(value) == fields and type(value[key]) is int
                     and value[key] == 1 and all(type(value[k]) in (int, float) and math.isfinite(value[k])
                                               for k in fields - {key}))
        except (ValueError, UnicodeError, OverflowError) as exc:
            raise ValueError('invalid_checkpoint_save') from exc
        if valid and engine == 'unity_mono':
            valid = -3 <= value['x'] <= 3 and -2 <= value['y'] <= 2
    if not valid:
        raise ValueError('invalid_checkpoint_save')
    return hashlib.sha256(data).hexdigest()


def _slot(root, engine):
    slot = root / SLOTS[engine]
    save_root = root / 'appdata' if engine == 'godot' else slot.parent
    no_links(save_root)
    files = set()
    cache = slot.parent / 'shader_cache' if engine == 'godot' else None
    for path in save_root.rglob('*'):
        no_links(path)
        if cache is not None and (path == cache or cache in path.parents):
            if (path == cache and not path.is_dir()) or not (path.is_file() or path.is_dir()):
                raise ValueError('invalid_checkpoint_cache')
            continue
        if path.is_file():
            files.add(path)
        elif not path.is_dir() or (path not in slot.parents and not (
                engine == 'emuera' and path in {save_root / name for name in
                    ('csv', 'erb', 'sav', 'appdata', 'localappdata', 'tmp')})):
            raise ValueError('invalid_checkpoint_file')
    if engine == 'hsp3':
        recipe = _recipe(engine)
        files -= {slot.parent / name for name in (recipe.SCRIPT, recipe.RUNTIME, recipe.BRIDGE,
                                                  'observed.json', 'while_probe.txt')}
    if engine == 'emuera':
        files -= {save_root / name for name in ('Emuera.exe', 'GameQaEmuera.exe', 'Launcher.cs',
                                               'csv/GAMEBASE.csv', 'erb/bridge.erb', 'emuera.config')}
    if files != {slot}:
        raise ValueError('checkpoint_slots_not_registered')
    return slot


def checkpoint_snapshot(directory, *, engine, source, artifacts):
    from .authored_checkpoint import _require_stopped
    recipe = _recipe(engine)
    if artifacts is None or not recipe.storage_profile(source):
        raise ValueError('checkpoint_requires_registered_storage_probe')
    root = Path(directory).absolute()
    for path in (root, Path(source).absolute(), Path(artifacts).absolute()):
        no_links(path)
    root = root.resolve()
    for path in (Path(source).resolve(), Path(artifacts).resolve()):
        if root == path or root in path.parents or path in root.parents:
            raise ValueError('overlapping_checkpoint_paths')
    proof, session, cleanup, connection = (_record(root / name) for name in RECORDS)
    token = proof.get('session_id')
    if (proof.get('schema_version') != 1 or proof.get('engine') != engine or proof.get('directory') != str(root)
            or not isinstance(token, str) or len(token) != 32 or session.get('session_id') != token
            or session.get('state') != 'stopped' or connection.get('session_id') != token
            or connection.get('engine') != engine or cleanup.get('state') != 'stopped'
            or any(cleanup.get(key) is not True for key in
                   ('target_exited', 'release_confirmed', 'source_unchanged', 'runtime_source_unchanged'))
            or (engine == 'unity_mono' and cleanup.get('artifact_unchanged') is not True)
            or proof.get('source_digests') != recipe.source_digests(source)
            or proof.get('artifact_digests') != recipe.artifact_digests(artifacts)):
        raise ValueError('checkpoint_origin_not_verified')
    processes = proof.get('processes')
    _require_stopped(processes)
    executable = root / 'runtime' / EXECUTABLES[engine]
    if (connection.get('exe_path') != str(executable) or len(processes) != 2
            or not any(p['pid'] == connection.get('pid') and Path(p['exe']) == executable for p in processes)
            or not any(p['pid'] == session.get('worker_pid') and p['pid'] != connection.get('pid') for p in processes)):
        raise ValueError('checkpoint_target_identity_mismatch')
    files = {SLOTS[engine]: _save(_slot(root, engine), engine)}
    if proof.get('files') != files:
        raise ValueError('checkpoint_save_changed')
    return dict(schema_version=1, engine=engine, directory=str(root), session_id=token, files=files,
                records={name: file_digest(root / name) for name in RECORDS})


class NativeCheckpointSession:
    """保留引擎原生命周期；只为精确存读档探针增加停机证明和单文件复制。"""
    def __init__(self, plan):
        super().__init__(plan)
        self.native_prepared = False
        self.native_processes = []
        self.native_ready = False

    def prepare(self):
        result = super().prepare()
        if not self.plan.get('storage_probe'):
            return result
        engine = self.plan['engine']
        if engine == 'unity_mono':
            (self.root / 'savedata').mkdir()
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None:
            if self._checkpoint_snapshot() != checkpoint:
                raise ValueError('checkpoint_changed_before_copy')
            for name, digest in checkpoint['files'].items():
                destination = self.root / name
                no_links(destination)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with (Path(checkpoint['directory']) / name).open('rb') as origin, destination.open('xb') as target:
                    shutil.copyfileobj(origin, target)
                if _save(destination, engine) != digest:
                    raise ValueError('checkpoint_changed_during_copy')
            self._check_origin()
            if engine in ('hsp3', 'emuera'):
                self.baseline.update({Path(SLOTS[engine]).name: checkpoint['files'][SLOTS[engine]]})
        self.native_prepared = True
        return result

    def _checkpoint_snapshot(self):
        return checkpoint_snapshot(self.plan['checkpoint']['directory'], engine=self.plan['engine'],
                                   source=self.plan['source'], artifacts=self.plan['artifacts'])

    def _check_origin(self):
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None and self._checkpoint_snapshot() != checkpoint:
            raise ValueError('checkpoint_origin_changed')

    def _checkpoint_allows_data(self, path):
        return bool(self.plan.get('storage_probe') and self.native_prepared and self.plan.get('checkpoint')
                    and path == self.root / 'appdata')

    def start(self, cancelled=lambda: False):
        if not self.plan.get('storage_probe'):
            return super().start(cancelled)
        if not self.native_prepared:
            raise RuntimeError('checkpoint_prepare_incomplete')
        self._check_origin()
        engine = self.plan['engine']
        slot = self.root / SLOTS[engine]
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None:
            if _save(_slot(self.root, engine), engine) != checkpoint['files'][SLOTS[engine]]:
                raise ValueError('checkpoint_copy_changed_before_start')
        elif slot.exists():
            raise ValueError('unexpected_save_before_start')
        from .authored_checkpoint import _identity
        self.native_processes = [_identity(os.getpid())]
        try:
            result = super().start(cancelled)
            self.native_ready = True
            return result
        finally:
            if self.host is not None and self.host.alive():
                pid = self.pid if engine == 'emuera' else self.host.pid
                if pid is not None:
                    self.native_processes.append(_identity(pid))

    def stop(self):
        result = super().stop()
        if not self.plan.get('storage_probe'):
            return result
        engine = self.plan['engine']
        try:
            artifact_ok = _recipe(engine).artifact_digests(self.plan['artifacts']) == self.plan['artifact_digests']
        except (OSError, ValueError):
            artifact_ok = False
        result['artifact_unchanged'] = artifact_ok
        result['runtime_source_unchanged'] = result.get('runtime_source_unchanged', True) and artifact_ok
        if not artifact_ok:
            result['state'] = 'cleanup_failed'
        try:
            self._check_origin()
            if (not self.native_ready or result.get('state') != 'stopped'
                    or result.get('release_confirmed') is not True or len(self.native_processes) != 2):
                return result
            if engine == 'unity_mono' and result.get('artifact_unchanged') is not True:
                return result
            slot = _slot(self.root, engine)
            connection = _record(self.root / 'bridge/connection.json')
            write_json(self.root / 'checkpoint-origin.json', dict(schema_version=1, engine=engine,
                directory=str(self.root.resolve()), session_id=connection['session_id'], processes=self.native_processes,
                source_digests=self.plan['source_digests'], artifact_digests=self.plan['artifact_digests'],
                files={SLOTS[engine]: _save(slot, engine)}))
            result['checkpoint_available'] = True
        except (OSError, ValueError) as exc:
            result['checkpoint_available'] = False
            result['checkpoint_error'] = str(exc)
        write_json(self.root / 'cleanup.json', result)
        return result
