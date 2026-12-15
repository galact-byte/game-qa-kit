"""Run the registered Ren'Py fixture with the existing duration bridge."""
import os
from pathlib import Path
import shutil
import time
import uuid

from gameqakit.admission import no_links, revalidate_plan
from gameqakit.admission_runtime import validate_ready
from gameqakit.authored_checkpoint import SLOTS, _identity, _save, _slot, checkpoint_snapshot
from gameqakit.control import BridgeClient, write_connection
from gameqakit.desktop import DesktopProcess
from gameqakit.sessions import read_json, write_json
from gameqakit.win32 import _pid_path
from . import prepare as recipe


class RenpySession:
    private_dirs = ('bridge', 'appdata', 'localappdata', 'tmp', 'saves', 'multipersistent')

    def __init__(self, plan):
        self.plan = plan
        self.root = Path(plan['destination'])
        self.runtime = self.root / 'runtime'
        self.host = self.bridge = self.baseline = None
        self.checkpoint_processes = []

    def prepare(self):
        revalidate_plan(self.plan)
        self.root.mkdir(exist_ok=False)
        for name in self.private_dirs:
            (self.root / name).mkdir()
        artifacts = Path(self.plan['artifacts'])
        expected = recipe.runtime_files(artifacts)
        files = {name: artifacts / name for name in expected}
        sources = [(Path(self.plan['source']) / name, digest)
                   for name, digest in self.plan['source_digests'].items()]
        sources.append((recipe.BRIDGE, self.plan['artifact_digests'][recipe.BRIDGE.name]))
        for source, digest in sources:
            name = 'game/' + source.name
            files[name] = source
            expected[name] = digest
        for name, source in files.items():
            no_links(source)
            target = self.runtime / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        if recipe.tree_digests(self.runtime) != expected:
            raise ValueError('runtime_changed: RenPy copied files do not match the registration')
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None:
            name = SLOTS['renpy']
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(checkpoint['directory']) / name, target)
            if _save(target, 'renpy') != checkpoint['files'][name]:
                raise ValueError('checkpoint_copy_changed')
            self._check_origin()
            write_json(self.root / 'checkpoint-before.json', checkpoint)
        self.baseline = expected

    def _check_origin(self):
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None and checkpoint_snapshot(checkpoint['directory'], engine='renpy',
                source=self.plan['source'], artifacts=self.plan['artifacts']) != checkpoint:
            raise ValueError('checkpoint_changed')

    def start(self, cancelled=lambda: False):
        if self.baseline is None or self.host is not None:
            raise RuntimeError('启动前须准备，且不能重复启动')
        if (recipe.source_digests(self.plan['source']) != self.plan['source_digests']
                or recipe.artifact_digests(self.plan['artifacts']) != self.plan['artifact_digests']
                or recipe.tree_digests(self.runtime) != self.baseline):
            raise ValueError('runtime_changed: RenPy sample or runtime changed')
        self._check_origin()
        checkpoint = self.plan.get('checkpoint')
        if checkpoint is not None:
            if read_json(self.root / 'checkpoint-before.json') != checkpoint:
                raise ValueError('checkpoint_changed')
            expected_saves = {name.removeprefix('saves/'): digest for name, digest in checkpoint['files'].items()}
            if recipe.tree_digests(self.root / 'saves') != expected_saves:
                raise ValueError('checkpoint_copy_changed')
        for name in self.private_dirs:
            directory = self.root / name
            no_links(directory)
            if name == 'saves' and checkpoint is not None:
                continue
            if any(directory.iterdir()):
                raise ValueError(f'启动前目录须为空：{name}')
        if cancelled():
            raise InterruptedError('接入已取消')
        if {path.name for path in self.root.iterdir()} - {
                *self.private_dirs, 'runtime', 'session.json', 'start.request.json',
                *(['checkpoint-before.json'] if checkpoint is not None else [])}:
            raise ValueError('RenPy 会话根目录包含未登记的文件')
        directory = self.root / 'bridge'
        session = uuid.uuid4().hex
        executable = self.runtime / recipe.EXECUTABLE
        env = {'GAMEQAKIT_BRIDGE_DIR': str(directory), 'GAMEQAKIT_SESSION_ID': session,
               'GAMEQA_FIXTURE_ROOT': str(self.root), 'RENPY_PATH_TO_SAVES': str(self.root / 'saves'),
               'RENPY_MULTIPERSISTENT': str(self.root / 'multipersistent'),
               'APPDATA': str(self.root / 'appdata'), 'LOCALAPPDATA': str(self.root / 'localappdata'),
               'TMP': str(self.root / 'tmp'), 'TEMP': str(self.root / 'tmp')}
        self.host = DesktopProcess([str(executable), '-E', '-s', '-B', str(self.runtime / recipe.LAUNCHER),
            str(self.runtime), '--savedir', str(self.root / 'saves/main')], cwd=self.runtime, env=env)
        for key in tuple(self.host.env):
            if key.upper().startswith(('RENPY_', 'SDL_', 'ANDROID_')) and key not in env:
                self.host.env.pop(key)
        self.host.__enter__()
        self.checkpoint_processes = [_identity(os.getpid()), _identity(self.host.pid)]
        write_connection(directory, {'protocol': 2, 'session_id': session, 'pid': self.host.pid,
                                     'exe_path': str(executable), 'engine': 'renpy'})
        self.bridge = BridgeClient(directory, pid=self.host.pid, exe_path=str(executable))
        self.host.run()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if cancelled():
                raise InterruptedError('接入已取消')
            if not self.host.alive():
                raise RuntimeError('target_exited_before_ready')
            state = self.bridge.status()
            if state.get('connected'):
                if state.get('error'):
                    raise RuntimeError(state['error'])
                if state.get('observation_seq', 0) > 0:
                    return {**state, **validate_ready(self.root, state), 'state': 'ready_paused',
                            'bridge_directory': str(directory), 'host_pid': self.host.pid}
            time.sleep(.02)
        raise TimeoutError('startup_timeout：RenPy 未取得有效首图')

    def stop(self):
        release = release_error = None
        pid = self.host.pid if self.host else None
        try:
            if self.bridge:
                release = False
                state = self.bridge.status()
                if state.get('connected'):
                    self.bridge.pause()
                    pause_id = read_json(self.root / 'bridge/pause.json')['id']
                    deadline = time.monotonic() + 3
                    while time.monotonic() < deadline and self.host.alive():
                        state = self.bridge.status()
                        if (state.get('connected') and state.get('pause_id') == pause_id
                                and state.get('paused') is True and state.get('held') == []):
                            release = True
                            break
                        time.sleep(.02)
                if not release:
                    release_error = state.get('error') or 'pause_not_acknowledged'
        except (OSError, ValueError, RuntimeError) as exc:
            release, release_error = False, str(exc)
        finally:
            if self.host:
                self.host.close()
        exited = not pid or not _pid_path(pid)
        checks = {}
        for key, field, digest_field, verify in (
                ('source_unchanged', 'source', 'source_digests', recipe.source_digests),
                ('runtime_source_unchanged', 'artifacts', 'artifact_digests', recipe.artifact_digests)):
            try:
                checks[key] = verify(self.plan[field]) == self.plan[digest_field]
            except (OSError, ValueError):
                checks[key] = False
        safe = exited and release is not False and all(checks.values())
        result = {'state': 'stopped' if safe else 'cleanup_failed', 'target_exited': exited,
                  'release_confirmed': release, **checks, 'runtime_retained': self.runtime.exists()}
        if release_error:
            result['release_error'] = release_error
        try:
            self._check_origin()
        except (OSError, ValueError) as exc:
            result.update(state='cleanup_failed', checkpoint_unchanged=False, checkpoint_error=str(exc))
        else:
            if self.plan.get('checkpoint') is not None:
                result['checkpoint_unchanged'] = True
        if result['state'] == 'stopped' and release is True and self.checkpoint_processes:
            try:
                slot = _slot(self.root, 'renpy')
                connection = read_json(self.root / 'bridge/connection.json')
                write_json(self.root / 'bridge/termination.json', dict(engine='renpy',
                    session_id=connection['session_id'], pid=pid,
                    exe_path=str(self.runtime / recipe.EXECUTABLE), target_alive=False,
                    reason='stop_requested', capture_worker_pids=[]))
                proof = dict(schema_version=1, engine='renpy', directory=str(self.root.resolve()),
                    session_id=connection['session_id'], source_digests=self.plan['source_digests'],
                    artifact_digests=self.plan['artifact_digests'], processes=self.checkpoint_processes,
                    files={SLOTS['renpy']: _save(slot, 'renpy')})
                write_json(self.root / 'checkpoint-origin.json', proof)
                result['checkpoint_available'] = True
            except (OSError, ValueError, KeyError) as exc:
                result.update(checkpoint_available=False, checkpoint_error=str(exc))
        write_json(self.root / 'cleanup.json', result)
        return result
