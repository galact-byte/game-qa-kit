"""Creation budgets and read-only archive checks, before changing task state."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

from .config import get_session_auto_commit, skip_workspace_commit
from .git import run_git
from .io import write_json, write_text_atomic
from .task_utils import archive_destination_for


def _units(value: str) -> int:
    if sys.platform == "win32":
        return len(value.encode("utf-16-le", errors="surrogatepass")) // 2
    return len(os.fsencode(value))


def _limit(root: Path, commit: bool) -> int:
    if sys.platform != "win32":
        limit = os.pathconf(root, "PC_PATH_MAX")
        return limit - 1 if limit > 0 else sys.maxsize
    if commit and get_session_auto_commit(root) and not skip_workspace_commit(root, notify=False):
        rc, _, _ = run_git(["rev-parse", "--is-inside-work-tree"], cwd=root)
        if rc == 0:
            _, enabled, _ = run_git(["config", "--bool", "core.longpaths"], cwd=root)
            if enabled.strip() != "true":
                return 259
    # Check this Python process, not just the registry or the Git setting.
    try:
        (root / ("x" * 150) / ("y" * 150)).stat()
    except OSError as exc:
        if getattr(exc, "winerror", None) == 206:
            return 259
    return 32766


def creation_slug(root: Path, tasks: Path, prefix: str, slug: str, explicit: bool) -> str:
    name_limit = 255 if sys.platform == "win32" else os.pathconf(root, "PC_NAME_MAX")
    budget = name_limit - _units(prefix) if name_limit > 0 else sys.maxsize
    # implement.jsonl is the longest standard leaf. The active atomic writer's
    # temporary task.json also fits inside this archive allowance.
    dest = archive_destination_for(tasks / prefix) / "implement.jsonl"
    base = _units(str(dest))
    if sys.platform != "win32" or base + _units(slug) >= 260:
        budget = min(budget, _limit(root, True) - base)
    if _units(slug) <= budget:
        return slug
    if explicit or budget < 12:
        raise ValueError(f"Archive path budget exceeded ({budget} units available); use a shorter --slug or shorten the project root.")
    # Generated slugs are ASCII. Preserve collision checks on the final name.
    suffix = hashlib.sha256(slug.encode()).hexdigest()[:10]
    return f"{slug[:budget - 11].rstrip('-')}-{suffix}"


def _linked(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def check_archive(root: Path, task: Path, dest: Path, commit: bool) -> None:
    for parent in (dest.parent.parent, dest.parent, dest):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Unsafe archive directory: {parent}")
    limit = None
    pending = [task]
    while pending:
        source = pending.pop()
        info = source.lstat()
        linked = _linked(info)
        if linked and (source == task or not stat.S_ISLNK(info.st_mode)):
            raise ValueError(f"Cannot safely archive a linked directory: {source}")
        directory = not linked and stat.S_ISDIR(info.st_mode)
        if directory:
            pending.extend(source.iterdir())
        target = dest / source.relative_to(task)
        size = _units(str(target))
        if sys.platform == "win32" and size < 260:
            continue
        if limit is None:
            limit = _limit(root, commit)
        if size <= limit:
            continue
        if sys.platform == "win32" and limit == 259 and commit:
            rel = target.relative_to(root).as_posix()
            if run_git(["check-ignore", "-q", "--", rel], cwd=root)[0] == 0 and size <= _limit(root, False):
                continue
        raise ValueError(
            f"Archive path too long ({size} units, maximum {limit}): {target}. "
            f"Shorten the project root or nested file names, or preview: "
            f"task.py rename {task.name} short-name --dry-run"
        )


class ArchiveEdits:
    """Undo only metadata writes still owned by this attempt, before a move."""

    def __init__(self) -> None:
        self._writes: dict[Path, tuple[str, bytes, os.stat_result]] = {}

    def update(self, path: Path, data: dict, **changes: object) -> bool:
        if path in self._writes:
            return True
        try:
            original = path.read_bytes().decode("utf-8")
            if json.loads(original) != data or _linked(path.lstat()):
                return False
        except (OSError, ValueError):
            return False
        updated = {**data, **changes}
        if not write_json(path, updated):
            return False
        expected = json.dumps(updated, indent=2, ensure_ascii=False).replace("\n", os.linesep).encode()
        try:
            self._writes[path] = (original, expected, path.lstat())
        except OSError:
            print(f"Warning: cannot verify written task metadata: {path}", file=sys.stderr)
            return False
        return True

    def restore(self) -> None:
        for path, (original, expected, written) in reversed(self._writes.items()):
            try:
                current = path.lstat()
                if (not _linked(current) and os.path.samestat(written, current)
                        and written.st_mtime_ns == current.st_mtime_ns
                        and path.read_bytes() == expected
                        and write_text_atomic(path, original, newline="")):
                    continue
            except OSError:
                pass
            print(f"Warning: could not safely restore {path}; check task status and parent links before retrying.", file=sys.stderr)
