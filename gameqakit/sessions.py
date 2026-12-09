"""跨进程盯屏会话：文件锁、原子状态与共享控制入口。"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

_CHILDREN = {}
_REPLACE_LOCK = threading.Lock()


def write_json(path, value, *, shared_readers=False):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2), shared_readers=shared_readers)


def replace_file(temporary, path):
    # 同进程替换串行化，避免 ReplaceFileW 的多步重命名互相交错。
    with _REPLACE_LOCK:
        if os.name == 'nt' and Path(path).exists():
            import ctypes
            from ctypes import wintypes as W
            # 保持共享读者的旧版本可读；MoveFileEx 对未关闭的目标句柄可能拒绝替换。
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.ReplaceFileW.argtypes = [W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.DWORD, W.LPVOID, W.LPVOID]
            kernel.ReplaceFileW.restype = W.BOOL
            if not kernel.ReplaceFileW(str(path), str(temporary), None, 0, None, None):
                error = ctypes.WinError(ctypes.get_last_error())
                error.filename = str(path)
                raise error
        else:
            os.replace(temporary, path)


def write_text(path, value, *, shared_readers=False):
    # 报告可允许短暂的路径空缺；租约等控制文件必须保留默认替换机制。
    replacement = replace_file if shared_readers else os.replace
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".part", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(value)
        # Windows 的短期读句柄会阻止替换；限时重试，持续错误仍向上传递。
        deadline = time.monotonic() + 0.25
        while True:
            try:
                replacement(temporary, path)
                break
            except OSError as error:
                # 1175 保留新旧文件原名；1176/1177 不保证这一点，不能重试。
                retryable = (isinstance(error, PermissionError) or
                             shared_readers and getattr(error, 'winerror', None) == 1175)
                if not retryable or os.name != "nt" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    finally:
        Path(temporary).unlink(missing_ok=True)


class SessionLease:
    """锁随进程退出自动释放；不依赖 PID 文件判断存活。"""
    def __init__(self, path):
        self.path = Path(path)
        self.stream = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        self.stream.seek(0, 2)
        if not self.stream.tell():
            self.stream.write(b"0")
            self.stream.flush()
        self.stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.stream.close()
            self.stream = None
            raise RuntimeError("此 profile 已有盯屏会话或控制操作，请查询状态后重试") from exc
        return self

    def __exit__(self, *_args):
        if self.stream is not None:
            if os.name == "nt":
                import msvcrt
                self.stream.seek(0)
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
            self.stream.close()
            self.stream = None


def open_shared(path):
    if os.name != 'nt':
        return Path(path).open('rb')
    import ctypes
    from ctypes import wintypes as W
    import msvcrt
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    kernel.CreateFileW.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    # 读者保留旧版本，同时允许发布者原子替换文件。
    handle = kernel.CreateFileW(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == W.HANDLE(-1).value:
        error = ctypes.WinError(ctypes.get_last_error())
        error.filename = str(path)
        error.strerror = 'open_shared: ' + error.strerror
        raise error
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, 'rb')


def _read_text(path, limit):
    deadline = time.monotonic() + 0.25
    while True:
        try:
            with open_shared(path) as stream:
                body = stream.read() if limit is None else stream.read(limit + 1)
            if limit is not None and len(body) > limit:
                raise ValueError('会话控制文件超过 128 KiB')
            return body.decode('utf-8')
        except (PermissionError, FileNotFoundError):
            # Unity Mono may briefly remove the destination during replacement.
            if os.name != 'nt' or time.monotonic() >= deadline:
                raise
            time.sleep(0.005)


def read_text(path):
    return _read_text(path, 131072)


def read_json(path):
    return json.loads(read_text(path))


def read_json_document(path):
    """读取本地报告或定义；不把可增长的文档当作限长控制消息。"""
    return json.loads(_read_text(path, None))


def _read(path):
    return read_json(path)


def watch_status(profile):
    for pid, child in list(_CHILDREN.items()):
        if child.poll() is not None:
            _CHILDREN.pop(pid, None)
    pointer = profile.state_dir / "watch_current.json"
    if not pointer.exists():
        return {"running": False, "watch": "idle", "out": None}
    try:
        directory = Path(_read(pointer)["dir"])
        status_path = directory / "status.json"
        status = _read(status_path) if status_path.exists() else {
            "running": False, "watch": "idle", "out": str(directory)}
        if status.get("running"):
            try:
                with SessionLease(profile.state_dir / "watch.lock"):
                    status.update(running=False, watch="interrupted",
                                  last_error="采集进程已退出，请重新启动盯屏")
            except RuntimeError:
                pass
        return status
    except (ValueError, KeyError, OSError) as exc:
        return {"running": False, "watch": "error", "out": None, "last_error": f"会话状态读取失败：{exc}"}


def start_watch(profile, *, interval=2.0, threshold=4, region=None, downscale=None, analysis_mode="rules"):
    from .platform_support import require_capture, window_backend
    require_capture('持续窗口采集')
    from .watch import validate_options
    options = dict(interval=interval, threshold=threshold, region=region,
                   downscale=downscale, analysis_mode=analysis_mode)
    validate_options(**options)
    with SessionLease(profile.state_dir / "watch_control.lock"):
        current = watch_status(profile)
        if current["running"]:
            return {**current, "already_running": True}
        directory = profile.watch_dir / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        directory.mkdir(parents=True, exist_ok=False)
        config = directory / "worker.json"
        write_json(config, {"out": str(directory.resolve()), "proc": profile.proc,
                            "state_dir": str(profile.state_dir.resolve()),
                            "title_substr": profile.title_substr, "exe_path": profile.exe_path,
                            "target_pid": profile.target_pid,
                            **({'target_source': window_backend.find_profile_window(profile)} if sys.platform in ('darwin', 'linux') else {}),
                            **options})
        with (directory / "worker.log").open("x", encoding="utf-8") as log:
            child = subprocess.Popen([sys.executable, "-m", "gameqakit.sessions", str(config.resolve())],
                                     cwd=str(Path(__file__).resolve().parent.parent),
                                     stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        _CHILDREN[child.pid] = child
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status_path = directory / "status.json"
            if status_path.exists():
                status = _read(status_path)
                if status.get("watch") == "failed":
                    raise RuntimeError(status.get("last_error", "盯屏启动失败"))
                return {**status, "already_running": False}
            if child.poll() is not None:
                raise RuntimeError(f"盯屏进程启动失败，请查看 {directory / 'worker.log'}")
            time.sleep(0.02)
        # 超时只撤回本次启动，不终止其他会话或游戏。
        (directory / "stop.request").touch()
        raise RuntimeError(f"盯屏启动超时，已请求停止；请查看 {directory / 'worker.log'}")


def stop_watch(profile):
    with SessionLease(profile.state_dir / "watch_control.lock"):
        status = watch_status(profile)
        if status["running"]:
            (Path(status["out"]) / "stop.request").touch()
            status["watch"] = "stopping"
        return status


def main():
    import traceback
    config = _read(sys.argv[1])
    try:
        from .watch import watch
        watch(config.pop("out"), config.pop("proc"), config.pop("state_dir"),
              on_event=lambda _obj: None, **config)
    except Exception as exc:
        directory = Path(sys.argv[1]).parent
        write_json(directory / "status.json", {"running": False, "watch": "failed", "ok": False,
                                               "out": str(directory), "last_error": str(exc)})
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
