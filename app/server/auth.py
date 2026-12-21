# -*- coding: utf-8 -*-
"""后台系统账号体系：登录、角色权限、密码失败锁定。

设计要点：
- 密码用 PBKDF2-SHA256（12 万次）加盐哈希，绝不明文/可逆加密存；
- 角色：``admin``（最高，不可被降级/删除）与 ``user``（权限由管理员逐项授予）；首次初始化生成随机管理员密码；
- 失败锁定：连续错 5 次锁 5 分钟，再错锁 10 分钟，之后 20/40/60 分钟（指数升级、**封顶 60 分钟**），
  管理员可手动解锁；登录成功清空失败计数并重置锁定等级；超过 24 小时没有新的失败也会自动衰减清零
  —— 避免攻击者隔几小时试 5 次就把管理员永久锁死；
- 会话落库（``web_session`` 表，只存令牌的 SHA-256）：服务重启不掉线，剩余有效期不足一半时自动续期；
  每次取会话都回库读最新角色/权限/状态，停用或改权限立即生效；记录登录 IP / UA / 最近活跃，可被管理员逐个踢下线；
- 密码策略：至少 8 位且同时包含字母与数字；新建用户、被管理员重置密码、首次生成的初始管理员
  都带 ``must_change=1``，首次登录后必须先改成自己的密码（服务端在改密前拒绝其它后台操作）；
- 审计：由 ``http_server`` 写入 ``run_log`` 的 ``web.audit`` 模块（登录成败、改密、改权限、删用户、改端口等）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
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
    last_login  REAL NOT NULL DEFAULT 0,
    last_fail   REAL NOT NULL DEFAULT 0,
    must_change INTEGER NOT NULL DEFAULT 0
)
"""
SESSION_SCHEMA = """
CREATE TABLE IF NOT EXISTS web_session (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    expires     REAL NOT NULL,
    created_at  REAL NOT NULL DEFAULT 0,
    ip          TEXT NOT NULL DEFAULT '',
    ua          TEXT NOT NULL DEFAULT '',
    last_seen   REAL NOT NULL DEFAULT 0
)
"""

#: 连续失败多少次触发锁定
MAX_FAILS = 5
#: 首次锁定时长（秒），之后每次翻倍：5/10/20/40/60 分钟（封顶）
BASE_LOCK = 5 * 60
#: 单次锁定上限（秒）：到顶就不再增长，避免把管理员长期锁在门外
MAX_LOCK = 60 * 60
#: 距上次失败超过这么久（秒），失败计数与锁定等级自动清零
LOCK_DECAY = 24 * 3600
#: 会话有效期（秒）
SESSION_TTL = 12 * 3600
#: 密码最小长度与字符类别要求（至少同时包含字母和数字）
PW_MIN_LEN = 8
#: 普通用户可被授予的权限项
GRANTABLE = ("view", "rebuild")
#: 管理员默认全部权限
ADMIN_PERMS = {"view": 1, "rebuild": 1, "manage": 1, "settings": 1}

_lock = threading.Lock()
_bootstrap_password: str | None = None


def _token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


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


def validate_password(password: str) -> str | None:
    """密码策略：至少 8 位，且同时包含字母与数字。返回 None 表示合规，否则返回原因。"""
    pw = password or ""
    if len(pw) < PW_MIN_LEN:
        return f"密码至少 {PW_MIN_LEN} 位"
    if not re.search(r"[A-Za-z]", pw) or not re.search(r"\d", pw):
        return "密码需同时包含字母和数字"
    return None


def _gen_initial_password() -> str:
    """生成符合策略的随机初始密码（字母 + 数字）。"""
    while True:
        pw = secrets.token_urlsafe(12) + str(secrets.randbelow(10))
        if validate_password(pw) is None:
            return pw


# ---------------------------------------------------------------- 初始化
def ensure_schema() -> str | None:
    """建表 + 保证至少有一个管理员。

    首次创建管理员时生成随机密码，不再使用固定的 admin/admin123。
    密码**只通过返回值交给调用方一次**，模块内部不保留副本（以前既 return 又存进
    ``_bootstrap_password``，改端口重启服务时会把这个早已失效的旧密码再打印一遍）。
    """
    global _bootstrap_password
    db.execute(SCHEMA)
    db.execute(SESSION_SCHEMA)
    # 旧库增量迁移：列都只增不改
    for table, column, ddl in (
        ("web_user", "last_fail", "ALTER TABLE web_user ADD COLUMN last_fail REAL NOT NULL DEFAULT 0"),
        ("web_user", "must_change", "ALTER TABLE web_user ADD COLUMN must_change INTEGER NOT NULL DEFAULT 0"),
        ("web_session", "ip", "ALTER TABLE web_session ADD COLUMN ip TEXT NOT NULL DEFAULT ''"),
        ("web_session", "ua", "ALTER TABLE web_session ADD COLUMN ua TEXT NOT NULL DEFAULT ''"),
        ("web_session", "last_seen", "ALTER TABLE web_session ADD COLUMN last_seen REAL NOT NULL DEFAULT 0"),
    ):
        try:
            if not db.has_column(db.conn(), table, column):
                db.execute(ddl)
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        row = db.query_one("SELECT id FROM web_user WHERE role='admin' LIMIT 1")
        if row:
            return None
        password = os.environ.get("CX_WEB_ADMIN_PASSWORD", "").strip() or _gen_initial_password()
        _create_locked("admin", password, role="admin", perms=dict(ADMIN_PERMS), must_change=1)
        _bootstrap_password = None      # 不留内部副本：一次性明文只在返回值里
        return password


def take_bootstrap_password() -> str | None:
    """兼容旧调用：``ensure_schema()`` 已改为只通过返回值交付，这里通常返回 None。"""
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
                   perms: dict | None = None, must_change: int = 1) -> int:
    perms = perms if perms is not None else {"view": 1, "rebuild": 0}
    db.execute(
        "INSERT INTO web_user(username,password,role,perms,state,created_at,must_change) "
        "VALUES(?,?,?,?, 'active', ?, ?)",
        (username, _hash_password(password), role,
         json.dumps(perms, ensure_ascii=False), time.time(), 1 if must_change else 0))
    row = db.query_one("SELECT id FROM web_user WHERE username=?", (username,))
    return int(row["id"])


def create_user(username: str, password: str, role: str = "user",
                perms: dict | None = None) -> dict:
    username = (username or "").strip()
    if len(username) < 2:
        return {"ok": False, "error": "用户名至少 2 个字符"}
    pw_err = validate_password(password)
    if pw_err:
        return {"ok": False, "error": pw_err}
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
    # 所有校验必须在任何写入之前完成：以前先 UPDATE role 并提交、再校验密码长度，
    # 密码不合规时接口报错但角色已经改掉了。
    if password is not None:
        pw_err = validate_password(password)
        if pw_err:
            return {"ok": False, "error": pw_err}
    with _lock, db.transaction():
        if role is not None and role != user["role"]:
            db.execute("UPDATE web_user SET role=? WHERE id=?", (role, user_id))
            if role == "admin":
                db.execute(
                    "UPDATE web_user SET perms=? WHERE id=?",
                    (json.dumps(ADMIN_PERMS, ensure_ascii=False), user_id))
        if password is not None:
            # 管理员重置密码：标记首次必须改密，并吊销该用户全部旧会话（改密后旧会话不再有效）
            db.execute("UPDATE web_user SET password=?, must_change=1 WHERE id=?",
                       (_hash_password(password), user_id))
            db.execute("DELETE FROM web_session WHERE user_id=?", (user_id,))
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
    with _lock, db.transaction():
        db.execute("DELETE FROM web_user WHERE id=?", (user_id,))
        db.execute("DELETE FROM web_session WHERE user_id=?", (user_id,))
    return {"ok": True}


def reset_fails(user_id: int) -> dict:
    """管理员手动解锁：清失败数、清锁定时间、清锁定等级。"""
    with _lock:
        db.execute(
            "UPDATE web_user SET fail_count=0, lock_until=0, lock_level=0 WHERE id=?",
            (user_id,))
    return {"ok": True}


# ---------------------------------------------------------------- 登录
def login(username: str, password: str, ip: str = "", ua: str = "") -> dict:
    """登录：成功返回 token + user（含 must_change 标记）；ip/ua 记入会话用于后台会话列表。"""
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
            level = int(user["lock_level"])
            last_fail = float(user.get("last_fail") or 0)
            # 衰减：很久没有新的失败 → 计数与等级清零，避免隔几天试几次就滚成天级锁定
            if last_fail and now - last_fail > LOCK_DECAY:
                fails, level = 1, 0
            if fails >= MAX_FAILS:
                lock_secs = min(BASE_LOCK * (2 ** level), MAX_LOCK)
                db.execute(
                    "UPDATE web_user SET fail_count=0, lock_until=?, "
                    "lock_level=?, last_fail=? WHERE id=?",
                    (now + lock_secs, level + 1, now, user["id"]))
                return {"ok": False, "locked": True, "remain": lock_secs,
                        "error": f"错误 {fails} 次，已锁定 {lock_secs // 60} 分钟"}
            db.execute("UPDATE web_user SET fail_count=?, last_fail=?, lock_level=? WHERE id=?",
                       (fails, now, level, user["id"]))
            left = MAX_FAILS - fails
            return {"ok": False, "error": f"账号或密码错误，还可尝试 {left} 次",
                    "left": left}
        # 登录成功：清失败计数并重置锁定等级（合法登录即证明是主人）
        perms = (dict(ADMIN_PERMS) if user["role"] == "admin"
                 else user.get("perms") or {})
        token = secrets.token_urlsafe(32)
        with db.transaction():
            db.execute(
                "UPDATE web_user SET fail_count=0, lock_until=0, lock_level=0, "
                "last_fail=0, last_login=? WHERE id=?",
                (now, user["id"]))
            db.execute("DELETE FROM web_session WHERE expires<?", (now,))
            db.execute(
                "INSERT OR REPLACE INTO web_session(token_hash,user_id,expires,created_at,ip,ua,last_seen) "
                "VALUES(?,?,?,?,?,?,?)",
                (_token_hash(token), user["id"], now + SESSION_TTL, now,
                 (ip or "")[:64], (ua or "")[:200], now))
    return {"ok": True, "token": token,
            "user": {"id": user["id"], "username": user["username"],
                     "role": user["role"], "perms": perms,
                     "must_change": bool(user.get("must_change"))}}


def logout(token: str) -> None:
    with _lock:
        db.execute("DELETE FROM web_session WHERE token_hash=?", (_token_hash(token),))


def session(token: str) -> dict | None:
    """按令牌取会话（落库）：有效期不足一半时滑动续期；权限/状态以库里最新为准。"""
    if not token:
        return None
    th = _token_hash(token)
    with _lock:
        now = time.time()
        row = db.query_one(
            "SELECT user_id, expires, created_at, ip, ua, last_seen FROM web_session WHERE token_hash=?",
            (th,))
        if not row:
            return None
        expires = float(row["expires"])
        if expires < now:
            db.execute("DELETE FROM web_session WHERE token_hash=?", (th,))
            return None
        # 权限以库里最新为准：管理员刚关掉/开通的权限要立刻生效，
        # 停用的账号也要立刻踢下线，不能吃登录时那份快照。
        user = get_user(int(row["user_id"]))
        if not user or user["state"] != "active":
            db.execute("DELETE FROM web_session WHERE token_hash=?", (th,))
            return None
        if expires - now < SESSION_TTL / 2:      # 滑动续期
            expires = now + SESSION_TTL
            db.execute("UPDATE web_session SET expires=? WHERE token_hash=?", (expires, th))
        last_seen = float(row["last_seen"] or 0)
        if now - last_seen > 30:                 # 最近活跃时间（节流写库）
            last_seen = now
            db.execute("UPDATE web_session SET last_seen=? WHERE token_hash=?", (now, th))
        perms = (dict(ADMIN_PERMS) if user["role"] == "admin"
                 else user.get("perms") or {})
        return {"user_id": user["id"], "username": user["username"],
                "role": user["role"], "perms": perms, "expires": expires,
                "must_change": bool(user.get("must_change")),
                "token_hash": th, "created_at": float(row["created_at"] or 0),
                "ip": row["ip"] or "", "ua": row["ua"] or "", "last_seen": last_seen}


def list_sessions() -> list[dict]:
    """管理员用：当前所有未过期会话（只暴露令牌哈希，不暴露令牌本身）。"""
    now = time.time()
    rows = db.query(
        "SELECT s.token_hash, s.user_id, s.created_at, s.expires, s.last_seen, s.ip, s.ua, "
        "COALESCE(u.username, '(已删除)') AS username, COALESCE(u.role, '') AS role "
        "FROM web_session s LEFT JOIN web_user u ON u.id = s.user_id "
        "WHERE s.expires > ? ORDER BY s.created_at DESC", (now,))
    return [dict(r) for r in rows]


def revoke_session(token_hash: str) -> dict:
    """踢掉指定会话（按令牌哈希）。"""
    th = (token_hash or "").strip()
    if not th:
        return {"ok": False, "error": "缺少会话标识"}
    n = db.execute("DELETE FROM web_session WHERE token_hash=?", (th,))
    return {"ok": bool(n), "removed": int(n or 0)}


def revoke_other_sessions(user_id: int, keep_token_hash: str = "") -> int:
    if keep_token_hash:
        n = db.execute("DELETE FROM web_session WHERE user_id=? AND token_hash<>?",
                       (int(user_id), keep_token_hash))
    else:
        n = db.execute("DELETE FROM web_session WHERE user_id=?", (int(user_id),))
    return int(n or 0)


def change_own_password(user_id: int, old_password: str, new_password: str,
                        keep_token_hash: str = "") -> dict:
    """本人修改密码：校验原密码 + 新密码策略，成功后清 must_change 并踢掉其它会话。"""
    user = get_user(user_id)
    if not user:
        return {"ok": False, "error": "用户不存在"}
    if not _verify_password(old_password or "", user["password"]):
        return {"ok": False, "error": "原密码不正确"}
    err = validate_password(new_password or "")
    if err:
        return {"ok": False, "error": err}
    if new_password == old_password:
        return {"ok": False, "error": "新密码不能与原密码相同"}
    with _lock, db.transaction():
        db.execute("UPDATE web_user SET password=?, must_change=0 WHERE id=?",
                   (_hash_password(new_password), user_id))
        if keep_token_hash:
            db.execute("DELETE FROM web_session WHERE user_id=? AND token_hash<>?",
                       (user_id, keep_token_hash))
        else:
            db.execute("DELETE FROM web_session WHERE user_id=?", (user_id,))
    # 保留当前会话并续满有效期，避免改完密码自己被踢
    if keep_token_hash:
        db.execute("UPDATE web_session SET expires=? WHERE token_hash=?",
                   (time.time() + SESSION_TTL, keep_token_hash))
    return {"ok": True}


def check_perm(user: dict | None, perm: str) -> bool:
    if not user:
        return False
    if user.get("role") == "admin":
        return True
    return bool((user.get("perms") or {}).get(perm))
