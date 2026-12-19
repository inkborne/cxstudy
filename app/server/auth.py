# -*- coding: utf-8 -*-
"""后台系统账号体系：登录、角色权限、密码失败锁定。

设计要点：
- 密码用 PBKDF2-SHA256（12 万次）加盐哈希，绝不明文/可逆加密存；
- 角色：``admin``（最高，不可被降级/删除）与 ``user``（权限由管理员逐项授予）；首次初始化生成随机管理员密码；
- 失败锁定：连续错 5 次锁 5 分钟，再错锁 10 分钟，之后 20/40…（指数升级），
  管理员可手动解锁；登录成功清空失败计数但保留锁定等级（防试探）。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time

from ..core import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS web_user (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username    TEXT NOT NULL UNIQUE,
    password    TEXT NOT NULL,
    role        TEXT NOT NULL DEFAULT 'user',
    perms       TEXT NOT NULL DEFAULT '{}',
    state       TEXT NOT NULL DEFAULT 'active',
    fail_count  INTEGER NOT NULL DEFAULT 0,
    lock_until  REAL NOT NULL DEFAULT 0,
    lock_level  INTEGER NOT NULL DEFAULT 0,
    created_at  REAL NOT NULL DEFAULT 0,
    last_login  REAL NOT NULL DEFAULT 0
)
"""

#: 连续失败多少次触发锁定
MAX_FAILS = 5
#: 首次锁定时长（秒），之后每次翻倍：5/10/20/40 分钟
BASE_LOCK = 5 * 60
#: 会话有效期（秒）
SESSION_TTL = 12 * 3600
#: 普通用户可被授予的权限项
GRANTABLE = ("view", "rebuild")
#: 管理员默认全部权限
ADMIN_PERMS = {"view": 1, "rebuild": 1, "manage": 1, "settings": 1}

_lock = threading.Lock()
_sessions: dict[str, dict] = {}
_bootstrap_password: str | None = None


# ---------------------------------------------------------------- 密码
def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 salt.encode("utf-8"), 120000)
    return f"{salt}${digest.hex()}"


def _verify_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return secrets.compare_digest(_hash_password(password, salt), stored)


# ---------------------------------------------------------------- 初始化
def ensure_schema() -> str | None:
    """建表 + 保证至少有一个管理员。

    首次创建管理员时生成随机密码，不再使用固定的 admin/admin123。
    返回值只在本次创建时出现，调用方应立即展示给本机管理员或通过
    ``take_bootstrap_password()`` 领取一次。
    """
    global _bootstrap_password
    db.execute(SCHEMA)
    with _lock:
        row = db.query_one("SELECT id FROM web_user WHERE role='admin' LIMIT 1")
        if row:
            return None
        password = os.environ.get("CX_WEB_ADMIN_PASSWORD", "").strip() or secrets.token_urlsafe(16)
        _create_locked("admin", password, role="admin", perms=dict(ADMIN_PERMS))
        _bootstrap_password = password
        return password


def take_bootstrap_password() -> str | None:
    """领取一次性初始管理员密码；领取后不再保留明文。"""
    global _bootstrap_password
    with _lock:
        password = _bootstrap_password
        _bootstrap_password = None
        return password


def _row_to_user(row) -> dict | None:
    if not row:
        return None
    u = dict(row)
    try:
        u["perms"] = json.loads(u.get("perms") or "{}")
    except (TypeError, ValueError):
        u["perms"] = {}
    return u


def get_user(user_id: int) -> dict | None:
    return _row_to_user(db.query_one("SELECT * FROM web_user WHERE id=?", (user_id,)))


def get_by_name(username: str) -> dict | None:
    return _row_to_user(
        db.query_one("SELECT * FROM web_user WHERE username=?", (username,)))


def list_users() -> list[dict]:
    rows = db.query(
        "SELECT id,username,role,perms,state,fail_count,lock_until,lock_level,"
        "created_at,last_login FROM web_user ORDER BY role DESC, id ASC")
    out = []
    for r in rows:
        u = dict(r)
        try:
            u["perms"] = json.loads(u.get("perms") or "{}")
        except (TypeError, ValueError):
            u["perms"] = {}
        out.append(u)
    return out


# ---------------------------------------------------------------- 用户管理
def _create_locked(username: str, password: str, role: str = "user",
                   perms: dict | None = None) -> int:
    perms = perms if perms is not None else {"view": 1, "rebuild": 0}
    db.execute(
        "INSERT INTO web_user(username,password,role,perms,state,created_at) "
        "VALUES(?,?,?,?, 'active', ?)",
        (username, _hash_password(password), role,
         json.dumps(perms, ensure_ascii=False), time.time()))
    row = db.query_one("SELECT id FROM web_user WHERE username=?", (username,))
    return int(row["id"])


def create_user(username: str, password: str, role: str = "user",
                perms: dict | None = None) -> dict:
    username = (username or "").strip()
    if len(username) < 2:
        return {"ok": False, "error": "用户名至少 2 个字符"}
    if len(password or "") < 6:
        return {"ok": False, "error": "密码至少 6 位"}
    if role not in ("admin", "user"):
        return {"ok": False, "error": "角色非法"}
    clean = {k: (1 if v else 0) for k, v in (perms or {}).items() if k in GRANTABLE}
    with _lock:
        if get_by_name(username):
            return {"ok": False, "error": "用户名已存在"}
        uid = _create_locked(username, password, role,
                             dict(ADMIN_PERMS) if role == "admin" else clean)
    return {"ok": True, "id": uid}


def update_user(user_id: int, *, password: str | None = None,
                state: str | None = None, perms: dict | None = None,
                role: str | None = None) -> dict:
    user = get_user(user_id)
    if not user:
        return {"ok": False, "error": "用户不存在"}
    if role is not None and role not in ("admin", "user"):
        return {"ok": False, "error": "角色非法"}
    if user["role"] == "admin" and role and role != "admin":
        return {"ok": False, "error": "管理员不可降级"}
    if user["role"] == "admin" and state == "disabled":
        return {"ok": False, "error": "管理员不可停用"}
    with _lock:
        if role is not None and role != user["role"]:
            db.execute("UPDATE web_user SET role=? WHERE id=?", (role, user_id))
            if role == "admin":
                db.execute(
                    "UPDATE web_user SET perms=? WHERE id=?",
                    (json.dumps(ADMIN_PERMS, ensure_ascii=False), user_id))
        if password is not None:
            if len(password) < 6:
                return {"ok": False, "error": "密码至少 6 位"}
            db.execute("UPDATE web_user SET password=? WHERE id=?",
                       (_hash_password(password), user_id))
        if state in ("active", "disabled"):
            db.execute("UPDATE web_user SET state=? WHERE id=?", (state, user_id))
        if perms is not None and user["role"] != "admin":
            clean = {k: (1 if v else 0) for k, v in perms.items() if k in GRANTABLE}
            db.execute("UPDATE web_user SET perms=? WHERE id=?",
                       (json.dumps(clean, ensure_ascii=False), user_id))
    return {"ok": True}


def delete_user(user_id: int) -> dict:
    user = get_user(user_id)
    if not user:
        return {"ok": False, "error": "用户不存在"}
    if user["role"] == "admin":
        return {"ok": False, "error": "管理员不可删除"}
    with _lock:
        db.execute("DELETE FROM web_user WHERE id=?", (user_id,))
        for tok, s in list(_sessions.items()):
            if s.get("user_id") == user_id:
                _sessions.pop(tok, None)
    return {"ok": True}


def reset_fails(user_id: int) -> dict:
    """管理员手动解锁：清失败数、清锁定时间、清锁定等级。"""
    with _lock:
        db.execute(
            "UPDATE web_user SET fail_count=0, lock_until=0, lock_level=0 WHERE id=?",
            (user_id,))
    return {"ok": True}


# ---------------------------------------------------------------- 登录
def login(username: str, password: str) -> dict:
    username = (username or "").strip()
    now = time.time()
    with _lock:
        user = get_by_name(username)
        if not user:
            # 不区分「用户不存在/密码错」，避免枚举账号
            return {"ok": False, "error": "账号或密码错误"}
        if user["state"] != "active":
            return {"ok": False, "error": "该账号已被停用"}
        if user["lock_until"] > now:
            remain = int(user["lock_until"] - now)
            return {"ok": False, "error": f"已锁定，请 {remain} 秒后再试",
                    "locked": True, "remain": remain}
        if not _verify_password(password, user["password"]):
            fails = int(user["fail_count"]) + 1
            if fails >= MAX_FAILS:
                level = int(user["lock_level"])
                lock_secs = BASE_LOCK * (2 ** level)
                db.execute(
                    "UPDATE web_user SET fail_count=0, lock_until=?, "
                    "lock_level=lock_level+1 WHERE id=?",
                    (now + lock_secs, user["id"]))
                return {"ok": False, "locked": True, "remain": lock_secs,
                        "error": f"错误 {fails} 次，已锁定 {lock_secs // 60} 分钟"}
            db.execute("UPDATE web_user SET fail_count=? WHERE id=?",
                       (fails, user["id"]))
            left = MAX_FAILS - fails
            return {"ok": False, "error": f"账号或密码错误，还可尝试 {left} 次",
                    "left": left}
        # 登录成功：清失败计数，保留锁定等级
        db.execute("UPDATE web_user SET fail_count=0, last_login=? WHERE id=?",
                   (now, user["id"]))
        token = secrets.token_urlsafe(32)
        perms = (dict(ADMIN_PERMS) if user["role"] == "admin"
                 else user.get("perms") or {})
        _sessions[token] = {
            "user_id": user["id"], "username": user["username"],
            "role": user["role"], "perms": perms,
            "expires": now + SESSION_TTL,
        }
    return {"ok": True, "token": token,
            "user": {"id": user["id"], "username": user["username"],
                     "role": user["role"], "perms": perms}}


def logout(token: str) -> None:
    with _lock:
        _sessions.pop(token or "", None)


def session(token: str) -> dict | None:
    if not token:
        return None
    with _lock:
        s = _sessions.get(token)
        if not s:
            return None
        if s["expires"] < time.time():
            _sessions.pop(token, None)
            return None
        # 权限以库里最新为准：管理员刚关掉/开通的权限要立刻生效，
        # 停用的账号也要立刻踢下线，不能吃登录时那份快照。
        user = get_user(s["user_id"])
        if not user or user["state"] != "active":
            _sessions.pop(token, None)
            return None
        s["role"] = user["role"]
        s["perms"] = (dict(ADMIN_PERMS) if user["role"] == "admin"
                      else user.get("perms") or {})
        return dict(s)


def check_perm(user: dict | None, perm: str) -> bool:
    if not user:
        return False
    if user.get("role") == "admin":
        return True
    return bool((user.get("perms") or {}).get(perm))
