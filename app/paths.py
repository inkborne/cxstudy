# -*- coding: utf-8 -*-
"""全局路径与目录约定。

两种运行形态：
- 源码运行：数据落在工程内 ``data/``；
- 打包运行（PyInstaller）：代码在 ``sys._MEIPASS``（onefile 临时解压目录），
  **数据必须落在 exe 同级目录**，否则重启就丢——这是打包版最容易踩的坑。

均可用环境变量 ``CX_DATA_DIR`` 重定向。
"""

from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

from . import __version__

APP_NAME = "CxStudy"
APP_VERSION = __version__

FROZEN = bool(getattr(sys, "frozen", False))

#: 代码/资源根目录（打包后是 _MEIPASS 内的临时目录）
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))

#: 可写根目录（打包后 = exe 所在目录，绿色版）
APP_ROOT = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent

#: 兼容旧引用
PROJECT_ROOT = BUNDLE_ROOT


def _env_path(name: str, default: Path) -> Path:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser() if raw else default


DATA_DIR = _env_path("CX_DATA_DIR", APP_ROOT / "data")
DB_PATH = DATA_DIR / "cxstudy.db"
LOG_DIR = DATA_DIR / "logs"
KEY_FILE = DATA_DIR / "secret.key"
PROFILE_DIR = DATA_DIR / "profiles"
EXPORT_DIR = DATA_DIR / "export"
#: 临时文件统一放这儿（字体解码的 TTF、浏览器 profile 等）。
#: 不能再用 tempfile.gettempdir()：打包后 CX_RT="." 会把 TEMP 指到 exe 同级目录，
#: 于是几百个 cxsecret_*.ttf / cxedge_* / cxquiz_* 全堆在 dist 里。
TEMP_DIR = DATA_DIR / "temp"
CACHE_COURSE_DAYS = 7  # 课程缓存有效期（天）
RUNTIME_MARKER = ".cxstudy-runtime"


def resource(*parts: str) -> Path:
    """定位随程序分发的只读资源（先在 bundle 里找，再回落到工程目录）。"""
    path = BUNDLE_ROOT.joinpath(*parts)
    if path.exists():
        return path
    return Path(__file__).resolve().parent.parent.joinpath(*parts)


def ensure_dirs() -> None:
    for d in (DATA_DIR, LOG_DIR, PROFILE_DIR, EXPORT_DIR, TEMP_DIR):
        d.mkdir(parents=True, exist_ok=True)
    # 启动时清掉上次残留的临时文件（字体解码的 TTF、异常的 profile 目录）
    cleanup_temp()


def cleanup_temp() -> int:
    """清空 TEMP_DIR 里的残留，返回删除的条目数。"""
    import shutil

    removed = 0
    try:
        for p in TEMP_DIR.iterdir():
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    except OSError:
        pass
    return removed


def cleanup_orphan_profiles(active_uids: set[str]) -> int:
    """Remove persisted browser profiles whose account no longer exists."""
    removed = 0
    try:
        candidates = list(PROFILE_DIR.iterdir())
    except OSError:
        return 0
    active = {profile_dirname(str(uid)) for uid in active_uids if uid}
    active |= {str(uid) for uid in active_uids if uid}
    for path in candidates:
        if not path.is_dir() or path.name in active:
            continue
        try:
            shutil.rmtree(path)
            removed += 1
        except OSError:
            pass
    return removed


def cleanup_stale_runtime_extracts(min_age_seconds: int = 7 * 24 * 3600) -> int:
    """Best-effort cleanup of old PyInstaller one-file extraction directories."""
    if not FROZEN:
        return 0
    current = BUNDLE_ROOT.resolve()
    try:
        (current / RUNTIME_MARKER).write_text(APP_NAME, encoding="utf-8")
    except OSError:
        pass
    roots = {APP_ROOT.resolve(), current.parent}
    cutoff = time.time() - max(0, int(min_age_seconds))
    removed = 0
    for root in roots:
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for path in entries:
            try:
                marker = path / RUNTIME_MARKER
                try:
                    owned = marker.read_text(encoding="utf-8").strip() == APP_NAME
                except OSError:
                    owned = False
                if (path.is_symlink() or not path.is_dir()
                        or not path.name.startswith("_MEI")
                        or path.resolve() == current
                        or not owned
                        or path.stat().st_mtime > cutoff):
                    continue
                shutil.rmtree(path)
                removed += 1
            except OSError:
                pass
    return removed


def profile_dirname(account_uid: str) -> str:
    """uid → 目录名（单射）。``a/b`` 与 ``ab``、空串与 ``..`` 不得落到同一目录。"""
    import hashlib

    raw = str(account_uid or "")
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in "-_") or "default"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"{safe}_{digest}"


def profile_dir(account_uid: str) -> Path:
    """单账号浏览器 Profile 目录——会话物理隔离的落盘依据。

    目录名必须对原始 uid 单射：``a/b`` 与 ``ab``、空串与 ``..`` 不能落到同一
    个目录，否则两个账号会共用 Cookie/LocalStorage，删账号时还会误删对方的
    Profile。这里在可读前缀后追加 uid 的稳定短哈希。
    """
    d = PROFILE_DIR / profile_dirname(account_uid)
    d.mkdir(parents=True, exist_ok=True)
    return d
