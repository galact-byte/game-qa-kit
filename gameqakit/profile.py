#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""游戏 QA 工具的每游戏配置（profile）。

引擎无关的核心逻辑读 profile 取得：进程名、存档目录/文件模式、QA 数据目录、
常用截图区域。换一个游戏 = 换一份 profile，核心代码不动。
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# profiles/ 目录：<repo>/profiles，与本包同级
_PKG_DIR = Path(__file__).resolve().parent
_PROFILES_DIR = _PKG_DIR.parent / "profiles"
_GENERIC_EXE_STEMS = frozenset({
    "game", "client", "launcher", "start", "main", "nw", "bin", "play",
    "app", "run", "shipping", "win64", "win32", "x64", "x86", "bin64", "bin32",
})
_LAST_PROFILE_FILE = ".last_profile"


@dataclass
class GameProfile:
    """一个游戏的 QA 配置。"""

    name: str
    proc: str                                   # 进程名（不含 .exe）
    title_substr: str | None = None             # 找窗口的标题兜底子串
    client_size: list[int] | None = None        # 期望客户区 [w,h]（仅提示/坐标系说明）
    savedata_dir: str | None = None             # 游戏存档目录（绝对路径）
    save_globs: list[str] = field(default_factory=list)  # 需快照的存档文件通配
    data_dir: str | None = None                 # QA 数据根（快照/截图/盯屏/state）
    regions: dict[str, list[int]] = field(default_factory=dict)  # 命名截图区域 [x,y,w,h]
    notes: str = ""
    exe_path: str | None = None                 # 可选精确程序路径，避免同名 Game.exe 串窗
    target_pid: int | None = field(default=None, repr=False)  # 仅本次选择，不写入配置
    target_source: dict | None = field(default=None, repr=False)  # 当前原生窗口身份，不写入配置

    # ---- 派生目录 ----
    @property
    def data_path(self) -> Path:
        explicit = self.data_dir or os.environ.get('GAMEQAKIT_DATA')
        if explicit:
            return Path(explicit).expanduser()
        if sys.platform == 'darwin':
            return Path.home() / 'Library/Application Support/game-qa-kit/data' / self.name
        if sys.platform.startswith('linux'):
            return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'game-qa-kit' / self.name
        if getattr(sys, 'frozen', False):
            return Path(sys.executable).resolve().parent / 'data' / self.name
        return Path.home() / '.gameqakit' / self.name

    @property
    def saves_dir(self) -> Path:
        return self.data_path / "saves"

    @property
    def shots_dir(self) -> Path:
        return self.data_path / "shots"

    @property
    def watch_dir(self) -> Path:
        return self.data_path / "watch"

    @property
    def state_dir(self) -> Path:
        return self.data_path / "state"

    @property
    def savedata_path(self) -> Path | None:
        return Path(self.savedata_dir) if self.savedata_dir else None

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in (
            "name", "proc", "title_substr", "client_size", "savedata_dir",
            "save_globs", "data_dir", "regions", "notes", "exe_path")}


def from_dict(d: dict) -> GameProfile:
    known = {"name", "proc", "title_substr", "client_size", "savedata_dir",
             "save_globs", "data_dir", "regions", "notes", "exe_path"}
    return GameProfile(**{k: v for k, v in d.items() if k in known})


def load_profile(path_or_name: str) -> GameProfile:
    """按路径或名字加载 profile。名字在 profiles/<name>.json 查找。"""
    p = Path(path_or_name)
    if p.suffix.lower() == ".json" and p.exists():
        return from_dict(json.loads(p.read_text(encoding="utf-8")))
    cand = profiles_dir() / f"{path_or_name}.json"
    if cand.exists():
        return from_dict(json.loads(cand.read_text(encoding="utf-8")))
    raise FileNotFoundError(f"找不到 profile：{path_or_name}（也不在 {profiles_dir()}）")


def active_profile() -> GameProfile:
    """当前激活 profile：环境变量 GAMEQAKIT_PROFILE 指定名字/路径；否则若只有一份则用它。"""
    name = os.environ.get("GAMEQAKIT_PROFILE")
    if name:
        return load_profile(name)
    directory = profiles_dir()
    jsons = sorted(directory.glob("*.json")) if directory.exists() else []
    if len(jsons) == 1:
        return from_dict(json.loads(jsons[0].read_text(encoding="utf-8")))
    raise RuntimeError(
        "未指定激活 profile：设置环境变量 GAMEQAKIT_PROFILE=<名字或json路径>"
        f"（profiles/ 下现有 {[p.stem for p in jsons]}）")


def list_profiles() -> list[str]:
    directory = profiles_dir()
    if not directory.exists():
        return []
    return [p.stem for p in sorted(directory.glob("*.json"))]


def save_profile(p: GameProfile) -> Path:
    """把 profile 写到 profiles/<name>.json（新建或覆盖），返回路径。"""
    directory = profiles_dir()
    directory.mkdir(parents=True, exist_ok=True)
    fp = directory / f"{p.name}.json"
    fp.write_text(json.dumps(p.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return fp


def _norm_exe(path: str | Path | None) -> str:
    if not path:
        return ""
    raw = os.path.normpath(os.path.abspath(str(path)))
    return os.path.normcase(raw) if sys.platform == "win32" else raw


def derive_profile_name(exe_path: str | Path, *, existing: Iterable[str] | None = None) -> str:
    """根据游戏可执行文件路径生成干净且不冲突的 profile 名称。"""
    executable = Path(exe_path)
    stem = executable.stem or "game"
    label = stem
    if stem.casefold() in _GENERIC_EXE_STEMS:
        for parent in executable.parents:
            pname = parent.name
            if pname and pname.casefold() not in _GENERIC_EXE_STEMS and not pname.endswith(":"):
                label = pname
                break
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", label).strip(" .")[:60]
    base = cleaned or re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")[:60] or "game"
    taken = {item.casefold() for item in (list_profiles() if existing is None else existing)}
    candidate, seq = base, 2
    while candidate.casefold() in taken:
        candidate = f"{base}-{seq}"
        seq += 1
    return candidate


def find_profile_by_exe(exe_path: str | Path) -> GameProfile | None:
    """按精确程序路径查找已存在的 profile。"""
    target = _norm_exe(exe_path)
    if not target:
        return None
    for name in list_profiles():
        try:
            item = load_profile(name)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if (item.name == name and isinstance(item.exe_path, str)
                and _norm_exe(item.exe_path) == target):
            return item
    return None


def create_or_load_from_exe(exe_path: str | Path) -> tuple[GameProfile, bool]:
    """选择游戏 .exe 后自动复用或创建并保存 profile；返回 (profile, created)。"""
    raw = Path(exe_path).expanduser()
    if not raw.is_file():
        raise FileNotFoundError(f"找不到可执行文件：{raw}")
    if sys.platform == "win32" and raw.suffix.lower() != ".exe":
        raise ValueError("请选择游戏的 .exe 可执行文件")
    resolved = raw.resolve()
    existing = find_profile_by_exe(resolved)
    if existing is not None:
        save_last_profile_name(existing.name)
        return existing, False
    name = derive_profile_name(resolved)
    created = GameProfile(name=name, proc=resolved.stem, exe_path=str(resolved))
    save_profile(created)
    save_last_profile_name(created.name)
    return created, True


def delete_profile(name: str) -> bool:
    """删除 profiles/<name>.json；拒绝路径穿越。"""
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"非法 profile 名称：{name}")
    fp = profiles_dir() / f"{name}.json"
    if fp.is_file():
        fp.unlink()
        if load_last_profile_name() == name:
            save_last_profile_name(None)
        return True
    return False


def load_last_profile_name() -> str | None:
    """读取上次使用的 profile 名称（隐藏文件，不干扰 list_profiles）。"""
    fp = profiles_dir() / _LAST_PROFILE_FILE
    if not fp.is_file():
        return None
    try:
        name = fp.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None
    return name or None


def save_last_profile_name(name: str | None) -> None:
    """记录上次使用的 profile 名称。"""
    directory = profiles_dir()
    fp = directory / _LAST_PROFILE_FILE
    try:
        if not name:
            if fp.exists():
                fp.unlink()
            return
        directory.mkdir(parents=True, exist_ok=True)
        fp.write_text(name.strip(), encoding="utf-8")
    except OSError:
        pass


def profiles_dir() -> Path:
    if os.environ.get('GAMEQAKIT_PROFILES'):
        return Path(os.environ['GAMEQAKIT_PROFILES']).expanduser()
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/game-qa-kit/profiles'
    if sys.platform.startswith('linux'):
        return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'game-qa-kit/profiles'
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / 'profiles'
    return _PROFILES_DIR
