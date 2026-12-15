"""停机后迁移登记自写样本的单一进度档，不接收裸存档。"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
from pathlib import Path
from urllib.parse import unquote
import re
import shutil
import zipfile

import psutil

from .admission import file_digest, no_links, revalidate_plan
from .duration_session import DurationSession
from .sessions import read_json, write_json
from .win32 import _pid_path

SLOTS = {'easyrpg': 'runtime/save/Save01.lsd',
         'gamemaker': 'savedata/gqk_gamemaker_probe_20261119/gameqa-slot-1.json',
         'artemis': 'runtime/savedata/gameqa-progress.sav',
         'tyranoscript': 'runtime/gameqa_tyrano_fixture_tyrano_quick_save.sav',
         'renpy': 'saves/main/1-1-LT1.save',
         'flash': 'data/gameqa-progress.sol'}


def _recipe(engine):
    if engine == 'easyrpg':
        from plugins.easyrpg import prepare
    elif engine == 'gamemaker':
        from plugins.gamemaker import prepare
    elif engine == 'artemis':
        from plugins.artemis import prepare
    elif engine == 'tyranoscript':
        from plugins.tyrano import prepare
    elif engine == 'renpy':
        from plugins.renpy import prepare
    elif engine == 'flash':
        from plugins.flash import prepare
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
    # Only fixed-format progress produced by the registered scenes is admitted.
    if not path.is_file() or not 0 < path.stat().st_size <= 8 * 1024 * 1024:
        raise ValueError('invalid_checkpoint_save')
    data = path.read_bytes()
    if engine == 'flash':
        from plugins.flash.storage import validate_sol
        try:
            validate_sol(data)
        except ValueError as exc:
            raise ValueError('invalid_checkpoint_save') from exc
    elif engine == 'renpy':
        try:
            # Inspect the native envelope only; loading/signature confirmation remains in Ren'Py.
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = archive.infolist()
                names = {'screenshot.png', 'extra_info', 'json', 'renpy_version', 'log', 'signatures'}
                if (len(members) != len(names) or {item.filename for item in members} != names
                        or any(item.flag_bits & 1 or not 0 < item.file_size <= 8 * 1024 * 1024 for item in members)
                        or sum(item.file_size for item in members) > 8 * 1024 * 1024
                        or archive.testzip() is not None
                        or archive.read('renpy_version') != b"Ren'Py 8.3.2.24090902"
                        or not archive.read('screenshot.png').startswith(b'\x89PNG\r\n\x1a\n')):
                    raise ValueError('unregistered_native_snapshot')
                value = json.loads(archive.read('json'))
                if (not isinstance(value, dict) or value.get('_save_name') != 'GameQA fixture'
                        or value.get('_renpy_version') != [8, 3, 2, 24090902]):
                    raise ValueError('unregistered_native_snapshot')
        except (OSError, ValueError, UnicodeError, KeyError, RuntimeError, zipfile.BadZipFile) as exc:
            raise ValueError('invalid_checkpoint_save') from exc
    elif engine == 'tyranoscript':
        try:
            value = json.loads(unquote(data.decode('utf-8')))
            phase = value['stat']['f'].pop('phase')
            date = value.pop('save_date')
            # Fixed native snapshot: all executable state and HTML remain registered.
            # Only the authored counter and native timestamp may differ.
            from .admission import fingerprint
            if (type(phase) is not int or not 0 <= phase <= 9007199254740991
                    or not isinstance(date, str) or not re.fullmatch(
                        r'[0-9]{4}/[0-9]{1,2}/[0-9]{1,2}%u3000[0-9]{1,2}%uFF1A[0-9]{1,2}%uFF1A[0-9]{1,2}', date)
                    or fingerprint(value) != '844a214f8d83b35722cf8e24b5899b1a1709da095646dae663868a929f8493c0'):
                raise ValueError('unregistered_native_snapshot')
        except (ValueError, UnicodeError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            raise ValueError('invalid_checkpoint_save') from exc
    elif engine == 'artemis':
        value = re.fullmatch(rb'GQA_SAVE1 ([1-9][0-9]{1,2})\n', data)
        if value is None or not 80 <= int(value[1]) <= 540:
            raise ValueError('invalid_checkpoint_save')
    elif engine == 'gamemaker':
        try:
            value = json.loads(data)
        except (ValueError, UnicodeError) as exc:
            raise ValueError('invalid_checkpoint_save') from exc
        if (not isinstance(value, dict) or set(value) != {'x'} or type(value['x']) not in (int, float)
                or not 0 <= value['x'] <= 580):
            raise ValueError('invalid_checkpoint_save')
    else:
        if not data.startswith(b'\x0bLcfSaveData'):
            raise ValueError('invalid_checkpoint_save')
        position, chunks = 12, set()

        def integer():
            nonlocal position
            number = 0
            for _ in range(5):
                if position >= len(data):
                    raise ValueError('invalid_checkpoint_save')
                byte = data[position]
                position += 1
                number = (number << 7) | (byte & 127)
                if byte < 128:
                    return number
            raise ValueError('invalid_checkpoint_save')

        while position < len(data):
            tag = integer()
            if not tag and position == len(data):
                break
            size = integer()
            if tag in chunks or tag not in {*range(100, 115), 200} or position + size > len(data):
                raise ValueError('invalid_checkpoint_save')
            chunks.add(tag)
            position += size
        if not {100, 101, 104} <= chunks:
            raise ValueError('invalid_checkpoint_save')
    return hashlib.sha256(data).hexdigest()


def _files(directory):
    no_links(directory)
    if not directory.is_dir():
        raise ValueError('missing_checkpoint_save')
    for path in directory.iterdir():
        no_links(path)
        if path.is_dir():
            yield from _files(path)
        elif path.is_file():
            yield path
        else:
            raise ValueError('invalid_checkpoint_file')


def _slot(root, engine):
    path = root / SLOTS[engine]
    save_root = path.parent if engine in ('easyrpg', 'artemis', 'tyranoscript', 'renpy', 'flash') else root / 'savedata'
    files = set(_files(save_root))
    if engine == 'renpy':
        files = {p for p in files if p.parent == save_root and p.suffix.lower() == '.save'}
    elif engine == 'tyranoscript':
        files = {p for p in files if p.suffix.lower() == '.sav'}
        for name in ('gameqa_tyrano_fixture_sf.sav', 'gameqa_tyrano_fixture_tyrano_data.sav'):
            files.discard(save_root / name)
    elif engine == 'easyrpg':
        files.discard(save_root / 'easyrpg_log.txt')
    elif engine == 'artemis':
        # Recovery and engine-global metadata are never imported into the new runtime.
        for name in (path.name + '.previous', 'system.dat', 'saveg.dat'):
            files.discard(save_root / name)
    if files != {path}:
        raise ValueError('checkpoint_slots_not_registered：只接受自产槽 1')
    return path


def _identity(pid):
    process = psutil.Process(pid)
    return dict(pid=pid, created=process.create_time(), exe=process.exe())


def _require_stopped(processes):
    if not isinstance(processes, list) or not processes:
        raise ValueError('invalid_checkpoint_process_identity')
    for identity in processes:
        if (not isinstance(identity, dict) or type(identity.get('pid')) is not int or not 0 < identity['pid'] <= 0xFFFFFFFF
                or type(identity.get('created')) is not float or not math.isfinite(identity['created'])
                or not isinstance(identity.get('exe'), str) or not identity['exe']):
            raise ValueError('invalid_checkpoint_process_identity')
        try:
            process = psutil.Process(identity['pid'])
            if process.create_time() != identity['created']:
                continue  # PID reuse is not the old process and grants no control capability.
            raise ValueError('checkpoint_process_alive')
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as exc:
            raise ValueError('checkpoint_process_identity_unavailable') from exc


def checkpoint_snapshot(directory, *, engine, source, artifacts):
    recipe = _recipe(engine)
    executable = recipe.EXECUTABLE if engine in ('tyranoscript', 'renpy') else recipe.RUNTIME
    if artifacts is None:
        raise ValueError('checkpoint_requires_registered_artifacts')
    root = Path(directory).absolute()
    for path in (root, Path(source).absolute(), Path(artifacts).absolute()):
        no_links(path)
    root = root.resolve()
    target = (Path(artifacts).resolve() if engine == 'flash' else root / 'runtime') / executable
    for path in (Path(source).resolve(), Path(artifacts).resolve()):
        if root == path or root in path.parents or path in root.parents:
            raise ValueError('overlapping_checkpoint_paths')
    proof = _record(root / 'checkpoint-origin.json')
    session, cleanup, ended = (_record(root / name) for name in
                               ('session.json', 'cleanup.json', 'bridge/termination.json'))
    token = proof.get('session_id')
    if (proof.get('schema_version') != 1 or proof.get('engine') != engine
            or proof.get('directory') != str(root) or not isinstance(token, str) or len(token) != 32
            or session.get('session_id') != token or session.get('state') != 'stopped'
            or cleanup.get('state') != 'stopped' or cleanup.get('target_exited') is not True
            or cleanup.get('release_confirmed') is not True or cleanup.get('source_unchanged') is not True
            or cleanup.get('runtime_source_unchanged') is not True
            or ended.get('session_id') != token or ended.get('engine') != engine
            or ended.get('target_alive') is not False or ended.get('reason') != 'stop_requested'
            or ended.get('error') or ended.get('exe_path') != str(target)
            or proof.get('source_digests') != recipe.source_digests(source)
            or proof.get('artifact_digests') != recipe.artifact_digests(artifacts)):
        raise ValueError('checkpoint_origin_not_verified')
    processes = proof.get('processes')
    _require_stopped(processes)
    if (not any(p['pid'] == ended.get('pid') and Path(p['exe']) == target
                for p in processes)
            or not any(p['pid'] == session.get('worker_pid') and p['pid'] != ended.get('pid') for p in processes)):
        raise ValueError('checkpoint_target_identity_mismatch')
    workers = ended.get('capture_worker_pids')
    if not isinstance(workers, list) or any(type(pid) is not int or pid <= 0 for pid in workers):
        raise ValueError('invalid_checkpoint_capture_workers')
    if 'capture_worker_identities' in ended:
        identities = ended['capture_worker_identities']
        if (not isinstance(identities, list) or len(identities) != len(workers)
                or any(not isinstance(identity, dict) for identity in identities)
                or [identity.get('pid') for identity in identities] != workers):
            raise ValueError('invalid_checkpoint_capture_workers')
        if identities:
            _require_stopped(identities)
    elif any(_pid_path(pid) for pid in workers):
        # Legacy records lack creation times and cannot distinguish PID reuse.
        raise ValueError('checkpoint_capture_worker_alive')
    slot = _slot(root, engine)
    files = {SLOTS[engine]: _save(slot, engine)}
    if proof.get('files') != files:
        raise ValueError('checkpoint_save_changed')
    return dict(schema_version=1, engine=engine, directory=str(root), session_id=token, files=files,
                records={name: file_digest(root / name) for name in
                         ('checkpoint-origin.json', 'session.json', 'cleanup.json', 'bridge/termination.json')})


class AuthoredCheckpointSession(DurationSession):
    def __init__(self, plan, recipe, executable):
        super().__init__(plan, recipe, executable)
        self.checkpoint_processes = []
        self.allowed_root_names = ('checkpoint-before.json',) if plan.get('checkpoint') is not None else ()
        if plan['engine'] in ('gamemaker', 'flash'):
            self.allowed_root_names = (*self.allowed_root_names,
                                       'data' if plan['engine'] == 'flash' else 'savedata')

    def _runtime_digests(self):
        result = super()._runtime_digests()
        savedata = self.root / ('data' if self.plan['engine'] == 'flash' else 'savedata')
        if self.plan['engine'] in ('gamemaker', 'flash') and savedata.exists():
            result.update({p.relative_to(self.root).as_posix(): file_digest(p) for p in _files(savedata)})
        return result

    def prepare(self):
        revalidate_plan(self.plan)
        self.root.mkdir(exist_ok=False)
        self.directory.mkdir()
        self._prepare_runtime()
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None:
            origin = Path(checkpoint['directory'])
            for name, digest in checkpoint['files'].items():
                source, destination = origin / name, self.root / name
                no_links(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
                try:
                    copied = _save(destination, self.plan['engine'])
                except ValueError as exc:
                    raise ValueError('checkpoint_copy_changed') from exc
                if copied != digest:
                    raise ValueError('checkpoint_copy_changed')
            self._check_origin()
            write_json(self.root / 'checkpoint-before.json', checkpoint)
        self.baseline = self._runtime_digests()

    def _check_origin(self):
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None and checkpoint_snapshot(checkpoint['directory'], engine=self.plan['engine'],
                source=self.plan['source'], artifacts=self.plan['artifacts']) != checkpoint:
            raise ValueError('checkpoint_changed')

    def start(self, cancelled=lambda: False):
        self._check_origin()
        if self.plan.get('checkpoint') is not None and _record(self.root / 'checkpoint-before.json') != self.plan['checkpoint']:
            raise ValueError('checkpoint_changed')
        self.checkpoint_processes = [_identity(os.getpid())]
        result = super().start(cancelled)
        self.checkpoint_processes.append(_identity(self.pid))
        return result

    def stop(self):
        result = super().stop()
        try:
            self._check_origin()
        except (OSError, ValueError) as exc:
            result.update(state='cleanup_failed', checkpoint_unchanged=False, checkpoint_error=str(exc))
        else:
            if self.plan.get('checkpoint') is not None:
                result['checkpoint_unchanged'] = True
        if result['state'] == 'stopped' and result['release_confirmed'] is True and self.checkpoint_processes:
            try:
                engine = self.plan['engine']
                slot = _slot(self.root, engine)
                ended = _record(self.directory / 'termination.json')
                if ended.get('reason') != 'stop_requested' or ended.get('error'):
                    raise ValueError('checkpoint_requires_normal_stop')
                proof = dict(schema_version=1, engine=engine, directory=str(self.root.resolve()),
                             session_id=self.session, source_digests=self.plan['source_digests'],
                             artifact_digests=self.plan['artifact_digests'], processes=self.checkpoint_processes,
                             files={SLOTS[engine]: _save(slot, engine)})
                write_json(self.root / 'checkpoint-origin.json', proof)
                result['checkpoint_available'] = True
            except (OSError, ValueError) as exc:
                result.update(checkpoint_available=False, checkpoint_error=str(exc))
        write_json(self.root / 'cleanup.json', result)
        return result
