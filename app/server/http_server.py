# -*- coding: utf-8 -*-
"""内网查课系统：把课程进度做成 Web 看板，内网任意设备打开即查。

- 不吐 cookie / 密码：只回课程进度等展示数据；
- 「刷新进度」逐课拉服务端进度（chaoxing）并落库，进度权威口径是服务端任务点数；
- **默认只监听 127.0.0.1**；监听非回环地址（如 0.0.0.0）而口令为空时**强制生成随机访问口令**，
  不再允许「全网卡 + 无口令」裸奔。口令校验走 ``?token=`` / ``X-Token``（常量时间比较）；
- 学员端鉴权分层：``/api/lookup`` 命中后签发只绑定该账号的短期 ``scope``；``/api/courses``、
  ``/api/chapters``、``/api/running``、``/api/refresh`` 只认「有 view 权限的后台会话」或匹配的 scope；
- ``/api/rebuild`` 必须已登录后台账号且具备 ``rebuild`` 权限（不再只凭共享访问口令）；
- 访问日志与重刷异常写入 ``<数据目录>/logs/web.log``（轮转 1MB × 3，日志中的 token/scope 打码）。

用法::

    python -m app.server --port 8600 --token abc123
    # 或在桌面端打包 exe 同级：python -m app.server --db data/cxstudy.db
"""
from __future__ import annotations

import argparse
import csv
import hmac
import ipaddress
import io
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from .. import __version__ as APP_VERSION
from ..core import db
from ..core.repo import AccountRepo, ConfigRepo, CourseRepo, LogRepo, OrderRepo
from ..engines.account import account_manager
from . import auth, order_service

logger = logging.getLogger("cxstudy.web")
logger.addHandler(logging.NullHandler())
logger.propagate = False

STATIC_DIR = Path(__file__).parent
_token = ""
# 每个账号一把刷新锁：一个人刷新慢不再让所有人的刷新排队（以前是一把全局锁包住网络请求）
_refresh_locks: dict[int, threading.Lock] = {}
_refresh_locks_guard = threading.Lock()
# 重刷：course_ref -> 开始时间戳。web 模式不导入 Qt，所以不用 scheduler 的
# QThreadPool，直接裸线程跑 StudyEngine（API 模式，不需要浏览器）。
_running: dict[int, float] = {}
_running_lock = threading.Lock()
# 当前服务实例与监听参数（网页端改端口时要先停旧的再起新的）。
_httpd: ThreadingHTTPServer | None = None          # 查课端口（或单端口兼容模式）
_admin_httpd: ThreadingHTTPServer | None = None    # 后台端口（双端口模式）
_notice_httpd: ThreadingHTTPServer | None = None   # 黑名单提示页面端口（第三个监听）
_order_httpd: ThreadingHTTPServer | None = None    # 自助下单端口（第四个监听，默认 8888）
_host = "127.0.0.1"
_port = 8600
_admin_port = 8601
_notice_port = 8602
_order_port = 8888
# 自助下单端口按 IP 的简单滑动窗口限速（防爆破密码/刷单）：(ip, bucket) -> [timestamps]
_order_rate_lock = threading.Lock()
_ipadmin_hits: dict[str, list[float]] = {}
_IPADMIN_WINDOW = 300.0
_IPADMIN_LIMIT = 30
_rate_lock = threading.Lock()
_order_rate_hits: dict[tuple[str, str], list[float]] = {}


def _order_rate_allow(ip: str, bucket: str, limit: int, window: float) -> tuple[bool, int]:
    now = time.time()
    key = (str(ip or ""), str(bucket or ""))
    with _order_rate_lock:
        hits = [t for t in _order_rate_hits.get(key, []) if now - t < window]
        if len(hits) >= int(limit):
            retry = max(1, int(window - (now - hits[0])) + 1)
            _order_rate_hits[key] = hits
            return False, retry
        hits.append(now)
        _order_rate_hits[key] = hits
        if len(_order_rate_hits) > 5000:
            cutoff = now - 600
            for k in [k for k, v in _order_rate_hits.items() if not v or v[-1] < cutoff]:
                _order_rate_hits.pop(k, None)
        return True, 0


def _order_rate_reset() -> None:
    with _order_rate_lock:
        _order_rate_hits.clear()
_bootstrap_password = ""
# 学员端 scope：一次 lookup 签发一个，只映射到该账号，2 小时过期
_SCOPE_TTL = 2 * 3600
_MAX_SCOPES = 2000
_SCOPE_HEADER = "X-Scope"
_scopes: dict[str, dict] = {}
_scopes_lock = threading.Lock()
_started_at = 0.0
#: 学员端手动刷新进度的按账号冷却：60 秒内同一账号只真正回源一次（防狂点打爆学习通）
REFRESH_COOLDOWN = 60
_refresh_last: dict[int, float] = {}
_refresh_cd_lock = threading.Lock()
#: 访问口令通过 ?token= 首次验证后写入的 HttpOnly Cookie 名（之后地址栏/Referer 不再带口令）
_GATE_COOKIE = "cx_gate"
#: 失败告警规则：某账号 30 分钟内 failed 任务达到/超过该数量 → 后台顶部横幅
FAIL_ALERT_WINDOW_MIN = 30
FAIL_ALERT_THRESHOLD = 5
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_REDACT_RE = re.compile(r"(?i)([?&](?:token|scope)=)[^&\s\"']+")


def _is_loopback(host: str) -> bool:
    h = (host or "").strip().lower()
    return h in _LOOPBACK_HOSTS or h.startswith("127.")


def _public_host() -> str:
    """对外可访问的主机名/IP：监听通配地址 0.0.0.0/:: 时取本机内网 IP，避免跳转到 0.0.0.0。"""
    h = (_host or "").strip()
    if h and h.lower() not in ("0.0.0.0", "::", "[::]", "localhost"):
        return h
    try:
        import socket  # noqa: PLC0415

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
        finally:
            sock.close()
        if ip and ip not in ("0.0.0.0", "127.0.0.1"):
            return ip
    except Exception:  # noqa: BLE001
        pass
    return "127.0.0.1"


def _redact(text: str) -> str:
    """日志里给访问口令 / scope 打码（请求行带 query，绝不能原样落盘）。"""
    return _REDACT_RE.sub(r"\1***", text or "")


def _setup_logging() -> None:
    """访问日志 + 重刷异常落到 <db 所在目录>/logs/web.log（1MB × 3 份轮转）。"""
    try:
        log_dir = Path(db.get_db_path()).parent / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        target = os.path.normcase(str((log_dir / "web.log").resolve()))
        for h in list(logger.handlers):
            if isinstance(h, RotatingFileHandler):
                if os.path.normcase(getattr(h, "baseFilename", "")) == target:
                    return
                logger.removeHandler(h)
                try:
                    h.close()
                except Exception:  # noqa: BLE001
                    pass
        h = RotatingFileHandler(target, maxBytes=1_048_576, backupCount=3, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(h)
        logger.setLevel(logging.INFO)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 查课端口访问留痕（IP）
_VISIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_visit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ip          TEXT NOT NULL,
    method      TEXT NOT NULL DEFAULT '',
    path        TEXT NOT NULL DEFAULT '',
    query_key   TEXT NOT NULL DEFAULT '',
    status      INTEGER NOT NULL DEFAULT 0,
    ua          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now','localtime'))
)
"""
# ---------------------------------------------------------------- 查课端口按 IP 限速与临时封禁
#: 每个 IP 的突发额度（请求数）；页面打开 + 查询 + 10 秒轮询的正常用量远低于此值
RATE_BUCKET_CAPACITY = 20.0
#: 额度恢复速度（每秒请求数）——持续高于约 1 请求/秒才可能被判定为高强度访问
RATE_REFILL_PER_SEC = 1.0
#: 「高强度访问」累计窗口（秒）与阈值：窗口内额度耗尽仍继续请求达 5 次 → 直接封禁
RATE_STRIKE_WINDOW = 120.0
RATE_STRIKE_LIMIT = 5
#: 封禁时长：10 分钟
IP_BAN_SECONDS = 600.0
_rate_lock = threading.Lock()
_rate_state: dict[str, dict] = {}
#: 管理员手动封禁的 IP → banned_until（0.0 表示直到手动解禁）；与 portal_ban 表同步，服务重启后仍生效
_manual_bans: dict[str, float] = {}
_PORTAL_BAN_SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_ban (
    ip           TEXT PRIMARY KEY,
    banned_until REAL NOT NULL DEFAULT 0,
    reason       TEXT NOT NULL DEFAULT '',
    actor        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now','localtime'))
)
"""


def _rate_limit_reset() -> None:
    """清空按 IP 的自动限速/封禁状态（仅内存态，不写库；不影响管理员手动封禁）。"""
    with _rate_lock:
        _rate_state.clear()


def _load_manual_bans() -> None:
    """从 portal_ban 表载入手动封禁（服务启动时调用；清理已过期的定时手动封禁）。"""
    now = time.time()
    try:
        rows = [dict(r) for r in db.query("SELECT ip, banned_until FROM portal_ban")]
    except Exception:  # noqa: BLE001
        logger.exception("load manual bans failed; keep in-memory bans")
        return
    fresh: dict[str, float] = {}
    for r in rows:
        until = float(r.get("banned_until") or 0.0)
        if until > now:
            fresh[str(r.get("ip") or "")] = until
        else:
            try:
                db.execute("DELETE FROM portal_ban WHERE ip=?", (r.get("ip"),))
            except Exception:  # noqa: BLE001
                pass
    with _rate_lock:
        _manual_bans.clear()
        _manual_bans.update(fresh)


def _push_security_notify(title: str, desp: str) -> None:
    """安全事件（IP 封禁等）→ Server酱 推送；未启用推送时自动跳过，任何异常不影响主流程。"""
    try:
        from ..core.notify import notify_event  # noqa: PLC0415

        notify_event("security", title, desp)
    except Exception:  # noqa: BLE001
        pass


def _valid_ip(ip: str) -> bool:
    try:
        ipaddress.ip_address(str(ip or "").strip())
        return True
    except ValueError:
        return False


def _ip_in_table(table: str, ip: str) -> bool:
    if table not in ("ip_blacklist", "ip_whitelist"):
        return False
    try:
        return db.query_one(f"SELECT 1 AS x FROM {table} WHERE ip=? LIMIT 1", (str(ip or "").strip(),)) is not None
    except Exception:  # noqa: BLE001
        return False


def _ip_list_rows(table: str) -> list[dict]:
    if table not in ("ip_blacklist", "ip_whitelist"):
        return []
    try:
        return [dict(r) for r in db.query(f"SELECT ip, note, actor, created_at FROM {table} ORDER BY created_at DESC, ip")]
    except Exception:  # noqa: BLE001
        return []


def _clear_ip_runtime(ip: str, now: float | None = None) -> None:
    now = time.time() if now is None else float(now)
    with _rate_lock:
        _manual_bans.pop(ip, None)
        st = _rate_state.get(ip)
        if st is not None:
            st["banned_until"] = 0.0
            st["strikes"] = []
            st["tokens"] = RATE_BUCKET_CAPACITY
            st["ts"] = now


def _ip_list_change(action: str, ip: str, actor: str = "desktop", note: str = "") -> dict:
    target = str(ip or "").strip()
    if not _valid_ip(target):
        return {"ok": False, "error": "bad_ip", "message": "IP 地址格式不正确"}
    actor = str(actor or "desktop")[:64]
    note = str(note or "")[:120]
    try:
        if action in ("blacklist_add", "whitelist_add"):
            add_t, del_t = ("ip_blacklist", "ip_whitelist") if action == "blacklist_add" else ("ip_whitelist", "ip_blacklist")
            db.execute(f"INSERT INTO {add_t}(ip,note,actor,created_at) VALUES(?,?,?,datetime('now','localtime')) "
                       "ON CONFLICT(ip) DO UPDATE SET note=excluded.note, actor=excluded.actor, created_at=excluded.created_at",
                       (target, note, actor))
            db.execute(f"DELETE FROM {del_t} WHERE ip=?", (target,))
            if action == "blacklist_add":
                _clear_ip_runtime(target)  # 黑名单由独立名单接管，清除旧定时/自动状态
                # 兼容旧表读取：portal_ban 同步写 banned_until=0 的镜像行（重启时迁移会忽略/清理）
                try:
                    db.execute("INSERT INTO portal_ban(ip,banned_until,reason,actor,created_at,updated_at) "
                               "VALUES(?,0,?,?,datetime('now','localtime'),datetime('now','localtime')) "
                               "ON CONFLICT(ip) DO UPDATE SET banned_until=0, reason=excluded.reason, actor=excluded.actor",
                               (target, note or "blacklist", actor))
                except Exception:  # noqa: BLE001
                    pass
            else:
                _clear_ip_runtime(target)
                db.execute("DELETE FROM portal_ban WHERE ip=?", (target,))
        elif action == "blacklist_remove":
            db.execute("DELETE FROM ip_blacklist WHERE ip=?", (target,))
            db.execute("DELETE FROM portal_ban WHERE ip=?", (target,))
        elif action == "whitelist_remove":
            db.execute("DELETE FROM ip_whitelist WHERE ip=?", (target,))
        else:
            return {"ok": False, "error": "bad_action"}
    except Exception:  # noqa: BLE001
        logger.exception("ip list change failed")
        return {"ok": False, "error": "db_error", "message": "名单写入数据库失败"}
    label = {"blacklist_add": "加入黑名单", "blacklist_remove": "移出黑名单", "whitelist_add": "加入白名单", "whitelist_remove": "移出白名单"}[action]
    try:
        _vpath = {"blacklist_add": "manual_ban", "blacklist_remove": "manual_unban"}.get(action, action)
        db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
                   (target, "ADMIN", _vpath, "", 200, actor[:180]))
        _logmsg = f"管理员 {actor} 将 IP {target} {label}"
        if action == "blacklist_add":
            _logmsg = f"管理员 {actor} 手动封禁 IP {target}（加入黑名单）"
        elif action == "blacklist_remove":
            _logmsg = f"管理员 {actor} 手动解禁 IP {target}（移出黑名单）"
        _log_event("WARN" if action.endswith("_add") else "INFO", _logmsg)
        if action == "blacklist_add":
            _push_security_notify("CxStudy 安全告警：IP 被加入黑名单",
                                  f"**查课端口 IP 黑名单**\n\n- IP：{target}\n- 操作者：{actor}\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    except Exception:  # noqa: BLE001
        logger.exception("record ip list change failed")
    return {"ok": True, "ip": target, "action": action, "blacklisted": action == "blacklist_add",
            "whitelisted": action == "whitelist_add",
            "manual": action == "blacklist_add", "indefinite": action == "blacklist_add",
            "permanent": action == "blacklist_add", "banned_until": 0.0,
            "scope": "黑名单" if action == "blacklist_add" else "白名单" if action == "whitelist_add" else ""}


def blacklist_add(ip: str, actor: str = "desktop", note: str = "") -> dict:
    return _ip_list_change("blacklist_add", ip, actor, note)


def blacklist_remove(ip: str, actor: str = "desktop") -> dict:
    return _ip_list_change("blacklist_remove", ip, actor)


def whitelist_add(ip: str, actor: str = "desktop", note: str = "") -> dict:
    return _ip_list_change("whitelist_add", ip, actor, note)


def whitelist_remove(ip: str, actor: str = "desktop") -> dict:
    return _ip_list_change("whitelist_remove", ip, actor)


def _portal_ip_check(ip: str, now: float | None = None) -> tuple[bool, int, int, bool]:
    """查课端口按来源 IP 的限速判定。

    令牌桶：容量 RATE_BUCKET_CAPACITY（突发 20 次），每秒恢复 RATE_REFILL_PER_SEC（1 次）。
    额度耗尽后仍继续的请求记为一次「高强度访问」（返回 allowed=False, just_banned=False）；
    RATE_STRIKE_WINDOW（120 秒）内累计达到 RATE_STRIKE_LIMIT（5 次）→ 封禁该 IP 10 分钟
    （返回 allowed=False, just_banned=True, retry=600）。封禁期间该 IP 的所有查课端口请求都被拒绝，
    到期后额度与计数自动重置。返回 (allowed, retry_after_seconds, strikes, just_banned)。
    """
    now = time.time() if now is None else float(now)
    ip = str(ip or "").strip()
    if _ip_in_table("ip_whitelist", ip):
        return True, 0, 0, False
    if _ip_in_table("ip_blacklist", ip):
        return False, 3600, 0, False
    with _rate_lock:
        manual = _manual_bans.get(ip)
        if manual is not None:
            if manual == 0.0:                      # 手动封禁：直到管理员解禁
                return False, 3600, 0, False
            if manual > now:                       # 手动定时封禁
                return False, int(manual - now) + 1, 0, False
            _manual_bans.pop(ip, None)             # 已到期的定时手动封禁自动失效
        st = _rate_state.get(ip)
        if st is None:
            st = {"tokens": RATE_BUCKET_CAPACITY, "ts": now, "strikes": [], "banned_until": 0.0}
            _rate_state[ip] = st
            if len(_rate_state) > 5000:      # 防止被大量伪造来源撑爆内存：清掉闲置超 1 小时且未封禁的
                for k in list(_rate_state):
                    s2 = _rate_state[k]
                    if s2["banned_until"] <= now and now - s2["ts"] > 3600:
                        _rate_state.pop(k, None)
        if st["banned_until"] > now:
            return False, int(st["banned_until"] - now) + 1, 0, False
        if st["banned_until"]:
            # 封禁已到期：重新开始
            st["banned_until"] = 0.0
            st["tokens"] = RATE_BUCKET_CAPACITY
            st["strikes"] = []
        elapsed = max(0.0, now - st["ts"])
        st["tokens"] = min(RATE_BUCKET_CAPACITY, st["tokens"] + elapsed * RATE_REFILL_PER_SEC)
        st["ts"] = now
        if st["tokens"] >= 1.0:
            st["tokens"] -= 1.0
            return True, 0, len(st["strikes"]), False
        # 额度耗尽仍继续请求 → 一次高强度访问
        st["strikes"] = [t for t in st["strikes"] if now - t <= RATE_STRIKE_WINDOW]
        st["strikes"].append(now)
        if len(st["strikes"]) >= RATE_STRIKE_LIMIT:
            st["banned_until"] = now + IP_BAN_SECONDS
            st["strikes"] = []
            return False, int(IP_BAN_SECONDS), RATE_STRIKE_LIMIT, True
        return False, 0, len(st["strikes"]), False


def _ip_ban_info(ip: str, now: float | None = None) -> dict:
    """该 IP 当前的封禁情况：{banned, manual, indefinite, remaining}。

    - manual=True：管理员手动封禁（持久化在 portal_ban，重启仍生效）；indefinite=True 表示直到手动解禁；
    - manual=False：自动限速封禁（10 分钟，内存态）。
    """
    now = time.time() if now is None else float(now)
    ip = str(ip or "").strip()
    wl = _ip_in_table("ip_whitelist", ip)
    bl = _ip_in_table("ip_blacklist", ip)
    if wl:
        return {"banned": False, "manual": False, "indefinite": False, "permanent": False,
                "remaining": 0, "whitelisted": True}
    if bl:
        # 兼容旧字段名：permanent=True 现在表示「黑名单」
        return {"banned": True, "manual": True, "indefinite": True, "permanent": True, "remaining": 0}
    with _rate_lock:
        manual = _manual_bans.get(ip)
        if manual is not None and manual > now:
            return {"banned": True, "manual": True, "indefinite": False, "permanent": False,
                    "remaining": int(manual - now) + 1}
        st = _rate_state.get(ip)
        if st and st.get("banned_until", 0.0) > now:
            return {"banned": True, "manual": False, "indefinite": False, "permanent": False,
                    "remaining": int(st["banned_until"] - now) + 1}
    return {"banned": False, "manual": False, "indefinite": False, "permanent": False, "remaining": 0}

def _banned_ip_count(now: float | None = None) -> int:
    """当前处于封禁状态的 IP 数（自动封禁 + 管理员手动封禁，去重）。"""
    now = time.time() if now is None else float(now)
    with _rate_lock:
        auto = {ip for ip, st in _rate_state.items() if st.get("banned_until", 0.0) > now}
        manual = {ip for ip, until in _manual_bans.items() if until == 0.0 or until > now}
    try:
        bl = {str(r["ip"]) for r in db.query("SELECT ip FROM ip_blacklist")}
        wl = {str(r["ip"]) for r in db.query("SELECT ip FROM ip_whitelist")}
    except Exception:  # noqa: BLE001
        bl, wl = set(), set()
    return len(((auto | manual) - wl) | bl)


def _ip_banned_remaining(ip: str, now: float | None = None) -> int:
    """该 IP 当前封禁的剩余秒数（0 表示未封禁；手动永久封禁返回 0，用 _ip_ban_info 区分）。"""
    info = _ip_ban_info(ip, now)
    return int(info["remaining"]) if info["banned"] else 0


def manual_ban_ip(ip: str, minutes: int | None = None, actor: str = "desktop", reason: str = "manual") -> dict:
    """管理员手动封禁 IP（持久化写入 portal_ban，写入访问记录与运行日志）。

    minutes 为 None/0 → 一直封禁直到手动解禁（banned_until=0）；否则封禁指定分钟数。
    只影响查课端口；后台端口不受影响。
    """
    target = str(ip or "").strip()
    if not _valid_ip(target):
        return {"ok": False, "error": "bad_ip", "message": "IP 地址格式不正确"}
    now = time.time()
    try:
        mins = int(minutes) if minutes not in (None, "") else 0
    except (TypeError, ValueError):
        mins = 0
    if mins <= 0:
        # 永久封禁功能已改为黑名单：兼容旧调用，直接加入黑名单
        return blacklist_add(target, actor=actor, note=str(reason or "manual"))
    until = now + mins * 60.0
    try:
        db.execute(
            "INSERT INTO portal_ban(ip,banned_until,reason,actor,created_at,updated_at) "
            "VALUES(?,?,?,?,datetime('now','localtime'),datetime('now','localtime')) "
            "ON CONFLICT(ip) DO UPDATE SET banned_until=excluded.banned_until, reason=excluded.reason, "
            "actor=excluded.actor, updated_at=datetime('now','localtime')",
            (target, until, str(reason or "")[:80], str(actor or "")[:64]))
    except Exception:  # noqa: BLE001
        logger.exception("manual ban persist failed")
        return {"ok": False, "error": "db_error", "message": "封禁写入数据库失败"}
    with _rate_lock:
        _manual_bans[target] = until
        # 同时清掉自动计数，避免解禁后残留 strike
        st = _rate_state.get(target)
        if st is not None:
            st["strikes"] = []
    scope = f"{mins} 分钟"
    try:
        db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
                   (target, "ADMIN", "manual_ban", scope, 200, str(actor or "")[:180]))
        _log_event("WARN", f"管理员 {actor} 手动封禁 IP {target}：{scope}")
        _push_security_notify(
            "CxStudy 安全告警：IP 被封禁",
            f"**查课端口 IP 封禁**\n\n- IP：{target}\n- 范围：{scope}\n- 操作者：{actor}\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
    except Exception:  # noqa: BLE001
        logger.exception("record manual ban failed")
    logger.warning("manual ip ban: ip=%s by=%s scope=%s", target, actor, scope)
    return {"ok": True, "ip": target, "manual": True, "indefinite": until == 0.0,
            "permanent": until == 0.0, "banned_until": until, "scope": scope}


def permanent_ban_ip(ip: str, actor: str = "desktop") -> dict:
    """兼容旧接口：永久封禁已由 IP 黑名单替代（等同 blacklist_add）。"""
    return blacklist_add(ip, actor=actor, note="legacy-permanent-ban")

def manual_unban_ip(ip: str, actor: str = "desktop") -> dict:
    """管理员手动解禁 IP：清除手动封禁（portal_ban）并同时解除该 IP 的自动限速封禁。"""
    target = str(ip or "").strip()
    if not _valid_ip(target):
        return {"ok": False, "error": "bad_ip", "message": "IP 地址格式不正确"}
    now = time.time()
    was_banned = False
    was_black = _ip_in_table("ip_blacklist", target)
    try:
        db.execute("DELETE FROM portal_ban WHERE ip=?", (target,))
        db.execute("DELETE FROM ip_blacklist WHERE ip=?", (target,))
    except Exception:  # noqa: BLE001
        logger.exception("manual unban delete failed")
        return {"ok": False, "error": "db_error", "message": "解禁写入数据库失败"}
    with _rate_lock:
        st = _rate_state.get(target)
        auto_banned = bool(st and st.get("banned_until", 0.0) > now)
        manual_banned = target in _manual_bans
        _manual_bans.pop(target, None)
        if st is not None:
            # 立即恢复：清封禁、清计数、恢复满额令牌
            st["banned_until"] = 0.0
            st["strikes"] = []
            st["tokens"] = RATE_BUCKET_CAPACITY
            st["ts"] = now
    was_banned = bool(manual_banned or auto_banned or was_black)
    try:
        db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
                   (target, "ADMIN", "manual_unban", "", 200, str(actor or "")[:180]))
        _log_event("INFO", f"管理员 {actor} 手动解禁 IP {target}" + ("" if was_banned else "（该 IP 当时未被封禁）"))
    except Exception:  # noqa: BLE001
        logger.exception("record manual unban failed")
    logger.info("manual ip unban: ip=%s by=%s was_banned=%s", target, actor, was_banned)
    return {"ok": True, "ip": target, "was_banned": was_banned}


_visit_lock = threading.Lock()
_visit_seen: dict[tuple, float] = {}
_VISIT_KEEP = 5000
_VISIT_THROTTLE = 60.0


def _ensure_visit_table() -> None:
    try:
        db.execute(_VISIT_SCHEMA)
        db.execute("CREATE INDEX IF NOT EXISTS idx_portal_visit_time ON portal_visit(created_at)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_portal_visit_ip ON portal_visit(ip, id DESC)")
        db.execute(_PORTAL_BAN_SCHEMA)
    except Exception:  # noqa: BLE001
        logger.exception("ensure portal_visit table failed")


def _record_portal_visit(ip: str, method: str, raw_path: str, status: int, ua: str = "") -> None:
    """查课端口访问留痕：只记页面打开 / 学号查询 / 手动回源刷新；同 IP 同类请求 60 秒内去重。

    不保存任何口令或 Cookie；只留 IP、行为类型、查询的学号（截断 64 字符）、状态码与 UA。
    """
    try:
        u = urlparse(raw_path)
        path = u.path
        q = parse_qs(u.query)
        if path in ("/", "/index.html"):
            kind, qkey = "page", ""
        elif path == "/api/lookup":
            kind, qkey = "lookup", (q.get("account") or [""])[0].strip()[:64]
        elif path == "/api/refresh":
            kind, qkey = "refresh", ""
        else:
            return
        now = time.time()
        key = (ip, kind, qkey)
        with _visit_lock:
            last = _visit_seen.get(key, 0)
            if now - last < _VISIT_THROTTLE:
                return
            _visit_seen[key] = now
            if len(_visit_seen) > 4000:
                for k in [k for k, v in list(_visit_seen.items()) if now - v > _VISIT_THROTTLE]:
                    _visit_seen.pop(k, None)
        db.execute(
            "INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
            (ip or "", method or "", kind, qkey, int(status or 0), (ua or "")[:200]))
        try:
            db.execute("DELETE FROM portal_visit WHERE id <= (SELECT MAX(id) FROM portal_visit) - ?",
                       (_VISIT_KEEP,))
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        logger.exception("record portal visit failed")


def _log_event(level: str, message: str, account_id: int | None = None) -> None:
    """同时写进桌面端「历史日志」（run_log 表）；无 Qt 环境也能用。"""
    try:
        from ..core.bus import emit_log  # noqa: PLC0415

        emit_log(level, "web", message, account_id)
    except Exception:  # noqa: BLE001
        logger.exception("emit_log failed")


def _prune_scopes(now: float) -> None:
    for key in [k for k, v in _scopes.items() if v["expires"] < now]:
        _scopes.pop(key, None)


def _issue_scope(account_id: int) -> str:
    """给一次成功的学号查询签发只读 scope（只映射到一个账号，2 小时有效）。"""
    now = time.time()
    scope = secrets.token_urlsafe(24)
    with _scopes_lock:
        _prune_scopes(now)
        while len(_scopes) >= _MAX_SCOPES:
            oldest = min(_scopes, key=lambda k: _scopes[k]["expires"])
            _scopes.pop(oldest, None)
        _scopes[scope] = {"account_id": int(account_id), "expires": now + _SCOPE_TTL}
    return scope


def scope_account(scope: str) -> int | None:
    if not scope:
        return None
    now = time.time()
    with _scopes_lock:
        info = _scopes.get(scope)
        if not info:
            return None
        if info["expires"] < now:
            _scopes.pop(scope, None)
            return None
        return int(info["account_id"])


def _mask_name(name: str) -> str:
    """匿名查课只显示脱敏姓名（首字 + 星号），完整姓名仅对有 view 权限的后台会话返回。"""
    name = (name or "").strip()
    if not name:
        return ""
    if len(name) == 1:
        return "*"
    return name[0] + "*" * (len(name) - 1)


def _refresh_lock_for(account_id: int) -> threading.Lock:
    with _refresh_locks_guard:
        lock = _refresh_locks.get(account_id)
        if lock is None:
            lock = threading.Lock()
            _refresh_locks[account_id] = lock
        return lock


def _admin_enabled() -> bool:
    """网页后台（/admin）总开关：默认开，桌面端可一键关闭。"""
    try:
        return ConfigRepo.get("web.admin_enabled", "1") != "0"
    except Exception:  # noqa: BLE001
        return True


def _admin_local_only() -> bool:
    """后台仅允许本机访问（web.admin_local_only，默认关）。"""
    try:
        return ConfigRepo.get("web.admin_local_only", "0") == "1"
    except Exception:  # noqa: BLE001
        return False


def _admin_require_token() -> bool:
    """开启访问口令时，/admin 与 /api/admin/* 同样要求口令（默认开，纵深防御）。"""
    try:
        return ConfigRepo.get("web.admin_require_token", "1") != "0"
    except Exception:  # noqa: BLE001
        return True


def _audit(actor: str, action: str, detail: str = "", *, ok: bool = True, ip: str = "") -> None:
    """写操作审计：复用 run_log（module=web.audit），后台「操作记录」直接检索这张表。"""
    msg = f"{actor or '匿名'} {action}" + (f"：{detail}" if detail else "") + (f"（{ip}）" if ip else "")
    try:
        from ..core.bus import emit_log  # noqa: PLC0415

        emit_log("INFO" if ok else "WARN", "web.audit", msg[:500], None,
                 {"actor": actor, "action": action, "detail": detail[:300], "ok": bool(ok), "ip": ip})
    except Exception:  # noqa: BLE001
        logger.exception("audit log failed")


def _account_public(a: dict) -> dict:
    """后台展示用的账号信息（绝不含 cookie / 密码密文）。"""
    extra = a.get("extra") or {}
    return {
        "id": a["id"],
        "name": extra.get("name") or a.get("remark") or str(a.get("uid")),
        "uname": extra.get("uname") or "",
        "uid": a.get("uid"),
        "state": a.get("state"),
        "login": extra.get("login"),
    }


def _courses_payload(account_id: int) -> list[dict]:
    """查课接口课程列表：只返回已启用（已提交订单并通过审核）的课程，未下单/未选中的课程不展示。"""
    out = []
    for c in CourseRepo.list_for_account(account_id, enabled_only=True):
        out.append({
            "id": c["id"],
            "name": c.get("name"),
            "progress": c.get("progress"),
            "done": c.get("done_points") or 0,
            "total": c.get("total_points") or 0,
            "status": c.get("status"),
            "course_id": c.get("course_id"),
            "clazz_id": c.get("clazz_id"),
        })
    return out


def _desktop_units() -> list[dict]:
    """桌面端调度器里正在运行的单元快照（同进程内嵌桌面端时有；纯 web 模式返回空）。"""
    try:
        from ..scheduler.scheduler import live_scheduler_units  # noqa: PLC0415

        return live_scheduler_units() or []
    except Exception:  # noqa: BLE001
        return []


def _desktop_running_map() -> dict[int, dict]:
    out: dict[int, dict] = {}
    for u in _desktop_units():
        try:
            out[int(u.get("course_ref") or 0)] = u
        except (TypeError, ValueError):
            continue
    return out


def _filtered_courses(account_id: int) -> list[dict]:
    """返回该账号已启用（已提交订单并通过审核）的课程，带派生状态与数据新鲜度；未下单/未选中课程不展示。

    - 状态：brushing（网页端重刷或桌面端调度器正在跑）/ finished / running / not_started / unsynced；
    - ``unsynced``：服务端汇总 0/0 且本地没有任何任务 → 「未同步」，不再冒充 0% 的「未开始」；
    - ``synced_at``：课程数据最后写入时间（刷新进度 / 同步都会更新），学生页用来显示「数据更新于 x 分钟前」。
    """
    with _running_lock:
        brushing = set(_running.keys())
    desktop = _desktop_running_map()
    courses = CourseRepo.list_for_account(account_id, enabled_only=True)
    # 只对 total==0 的课程做按索引 COUNT（idx_task_course），不再每次查课都全表 GROUP BY task，
    # 避免大库查询占用 SQLite/GIL 拖慢桌面端 UI。
    local_tasks: dict[int, int] = {}
    for c in courses:
        if int(c.get("total_points") or 0) <= 0:
            ref0 = int(c["id"])
            try:
                rr = db.query_one("SELECT COUNT(*) AS n FROM task WHERE course_ref=?", (ref0,))
                local_tasks[ref0] = int(rr["n"] or 0) if rr else 0
            except Exception:  # noqa: BLE001
                local_tasks[ref0] = 0
    out = []
    for c in courses:
        done = int(c.get("done_points") or 0)
        total = int(c.get("total_points") or 0)
        ref = int(c["id"])
        is_web = ref in brushing
        is_desk = ref in desktop
        unit = desktop.get(ref) or {}
        if is_web or is_desk:
            status = "brushing"
        elif (c.get("status") == "finished") or (total > 0 and done >= total):
            status = "finished"
        elif done > 0:
            status = "running"
        elif total == 0 and local_tasks.get(ref, 0) == 0:
            status = "unsynced"
        else:
            status = "not_started"
        out.append({
            "id": ref,
            "name": c.get("name"),
            "progress": c.get("progress"),
            "done": done,
            "total": total,
            "status": status,
            "synced_at": c.get("synced_at") or "",
            "running_source": "web" if is_web else ("desktop" if is_desk else ""),
            "desktop_elapsed": round(float(unit.get("elapsed") or 0), 1) if is_desk else 0,
        })
    return out


def _lookup(account: str, *, reveal: bool = False) -> dict:
    """按 学号 / 手机号 / uid 查单个账号，只回该账号过滤后的课程。

    - 命中即签发 ``scope``：之后拉章节 / 查运行态只能带这个 scope，且只能访问该账号的数据；
    - ``reveal=False``（学员端匿名查询）时姓名脱敏、不回 uid；只有带 view 权限的后台会话才看完整信息。
    """
    key = (account or "").strip()
    if not key:
        return {"found": False, "error": "empty"}
    a = AccountRepo.find_by_ident(key)      # 只读展示字段，不解密 Cookie/Storage
    if a:
        extra = a.get("extra") or {}
        name = extra.get("name") or a.get("remark") or str(a.get("uid"))
        out = {
            "found": True,
            "account_id": int(a["id"]),          # 配合 scope 用于 /api/refresh（单独无意义，越权仍 403）
            "name": name if reveal else _mask_name(name),
            "uname": (extra.get("uname") or "") if reveal else "",
            "uid": a.get("uid") if reveal else "",
            "courses": _filtered_courses(a["id"]),
            "scope": _issue_scope(a["id"]),
        }
        if not reveal:
            out["masked"] = True
        return out
    return {"found": False, "error": "not_found"}


def _chapters_payload(course_ref: int) -> list[dict]:
    """章节级进度：直接 SQL 聚合（不加载 task.extra 大字段/不反序列化 JSON），
    避免网页查课时占用大量 CPU/GIL 导致桌面端 UI 卡顿。"""
    try:
        rows = db.query(
            "SELECT c.id AS chapter_ref, c.name AS chapter_name, c.idx AS chapter_idx, "
            "COUNT(t.id) AS total, COALESCE(SUM(CASE WHEN t.status='done' THEN 1 ELSE 0 END),0) AS done "
            "FROM chapter c LEFT JOIN task t ON t.chapter_ref=c.id "
            "WHERE c.course_ref=? GROUP BY c.id ORDER BY c.idx, c.id",
            (int(course_ref),))
    except Exception:  # noqa: BLE001
        rows = []
    out = []
    for r in rows:
        total = int(r["total"] or 0)
        done = min(int(r["done"] or 0), total)
        out.append({
            "chapter_ref": r["chapter_ref"],
            "name": r["chapter_name"],
            "done": done,
            "total": total,
            "percent": round(done / total * 100, 1) if total else 0.0,
        })
    return out


def _account_name(account_id: int) -> str:
    try:
        r = db.query_one("SELECT uid, remark, extra FROM account WHERE id=?", (int(account_id),))
        if not r:
            return f"账号#{account_id}"
        extra = {}
        try:
            extra = json.loads(r["extra"] or "{}")
        except (TypeError, ValueError):
            extra = {}
        return str(extra.get("name") or r["remark"] or r["uid"] or f"账号#{account_id}")
    except Exception:  # noqa: BLE001
        return f"账号#{account_id}"


def _admin_accounts_payload() -> list[dict]:
    """后台账号总览：姓名/学号/状态/登录方式/最后登录/有效期（绝不含 Cookie/密文）。"""
    out = []
    for a in AccountRepo.list_public():
        extra = a.get("extra") or {}
        out.append({
            "id": a["id"],
            "name": extra.get("name") or a.get("remark") or str(a.get("uid") or ""),
            "uname": extra.get("uname") or "",
            "uid": a.get("uid") or "",
            "state": a.get("state") or "",
            "login": extra.get("login") or extra.get("login_type") or "",
            "valid_until": a.get("valid_until") or "",
            "last_login_at": a.get("last_login_at") or "",
            "created_at": a.get("created_at") or "",
        })
    return out


def _all_running_payload(refs: set[int] | None = None) -> list[dict]:
    """正在刷课的合并只读视图：网页端触发的重刷 + 桌面端调度器正在跑的单元。"""
    with _running_lock:
        now = time.time()
        web = [(k, now - v) for k, v in _running.items()]
    out: list[dict] = []
    for ref, elapsed in web:
        if refs is not None and ref not in refs:
            continue
        c = CourseRepo.get(ref) or {}
        aid = int(c.get("account_id") or 0)
        out.append({"course_ref": ref, "course_name": c.get("name") or f"课程#{ref}",
                    "account_id": aid, "account_name": _account_name(aid) if aid else "",
                    "elapsed": round(elapsed, 1), "source": "web", "state": "running",
                    "done": 0, "total": 0, "current_task": ""})
    for u in _desktop_units():
        try:
            ref = int(u.get("course_ref") or 0)
        except (TypeError, ValueError):
            continue
        if refs is not None and ref not in refs:
            continue
        c = CourseRepo.get(ref) or {}
        aid = int(u.get("account_id") or c.get("account_id") or 0)
        out.append({"course_ref": ref, "course_name": c.get("name") or f"课程#{ref}",
                    "account_id": aid, "account_name": _account_name(aid) if aid else "",
                    "elapsed": round(float(u.get("elapsed") or 0), 1), "source": "desktop",
                    "state": u.get("state") or "running",
                    "done": int(u.get("done") or 0), "total": int(u.get("total") or 0),
                    "current_task": str(u.get("current_task") or "")})
    return out


def _admin_running_payload() -> list[dict]:
    """后台运行状态页：网页重刷 + 桌面端调度器里的运行单元（含来源、进度事件计数）。"""
    return _all_running_payload()


def _alerts_payload() -> dict:
    """失败告警：统计近 30 分钟 failed 任务数达到阈值的账号。"""
    items: list[dict] = []
    try:
        rows = db.query(
            "SELECT c.account_id AS account_id, COUNT(*) AS n FROM task t "
            "JOIN course c ON c.id = t.course_ref "
            "WHERE t.status='failed' AND t.failed_at IS NOT NULL "
            "AND t.failed_at >= datetime('now','localtime', ?) "
            "GROUP BY c.account_id ORDER BY n DESC",
            (f"-{int(FAIL_ALERT_WINDOW_MIN)} minutes",))
        for r in rows:
            n = int(r["n"] or 0)
            if n < FAIL_ALERT_THRESHOLD:
                continue
            aid = int(r["account_id"] or 0)
            items.append({"account_id": aid, "account_name": _account_name(aid), "failed_count": n})
    except Exception:  # noqa: BLE001
        logger.exception("alerts query failed")
    return {"window_minutes": int(FAIL_ALERT_WINDOW_MIN), "threshold": int(FAIL_ALERT_THRESHOLD),
            "accounts": items}


def _bank_stats() -> dict:
    """题库/错题统计：存量、错题数、今日本地命中率（本地命中 ÷ 今日全部来源命中，取自 answer 日志）。"""
    def _count(sql: str, params: tuple = ()) -> int:
        try:
            row = db.query_one(sql, params)
            return int(row["n"] or 0) if row else 0
        except Exception:  # noqa: BLE001
            return 0

    bank_count = _count("SELECT COUNT(*) AS n FROM bank")
    wrong_count = _count("SELECT COUNT(*) AS n FROM wrongbook")
    hits_today = _count(
        "SELECT COUNT(*) AS n FROM run_log WHERE module='answer' AND message LIKE '命中答案[%' "
        "AND created_at >= date('now','localtime')")
    local_today = _count(
        "SELECT COUNT(*) AS n FROM run_log WHERE module='answer' AND message LIKE '命中答案[local]%' "
        "AND created_at >= date('now','localtime')")
    rate = round(local_today * 100.0 / hits_today, 1) if hits_today else None
    return {"bank_count": bank_count, "wrongbook_count": wrong_count, "hits_today": hits_today,
            "local_hits_today": local_today, "local_hit_rate_today": rate}


def _backup_dir() -> Path:
    return Path(db.get_db_path()).parent / "backup"


def _list_backups() -> list[dict]:
    bdir = _backup_dir()
    out = []
    try:
        if bdir.is_dir():
            for f in sorted(bdir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
                st = f.stat()
                out.append({"name": f.name, "size": st.st_size,
                            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime))})
    except OSError:
        pass
    return out


def _create_backup() -> dict:
    """用 SQLite 在线备份 API 生成一致性快照到 <data>/backup/（WAL 下直接拷文件可能缺事务）。"""
    bdir = _backup_dir()
    bdir.mkdir(parents=True, exist_ok=True)
    base = "cxstudy-" + time.strftime("%Y%m%d-%H%M%S")
    name = base + ".db"
    i = 1
    while (bdir / name).exists():
        name = f"{base}-{i}.db"
        i += 1
    dest = bdir / name
    src = db.conn()
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
    finally:
        dst.close()
    return {"ok": True, "name": name, "size": dest.stat().st_size}


def _overview_payload() -> dict:
    def _count(sql: str) -> int:
        try:
            row = db.query_one(sql)
            return int(row["n"] or 0) if row else 0
        except Exception:  # noqa: BLE001
            return 0

    now = time.time()
    try:
        from ..engines.progress import global_progress  # noqa: PLC0415

        gp = global_progress()
    except Exception:  # noqa: BLE001
        gp = {"courses": 0, "total": 0, "done": 0, "percent": 0.0}
    return {
        "version": APP_VERSION,
        # 总学习进度：与桌面端顶部「总学习进度」、运行监控「全局」、/api/summary 同一函数同一口径
        "study_percent": gp.get("percent", 0.0),
        "study_done": gp.get("done", 0),
        "study_total": gp.get("total", 0),
        "study_courses": gp.get("courses", 0),
        "host": _host, "port": _port,
        "admin_port": _admin_port,
        "notice_port": int(_notice_port) if _notice_httpd is not None else 0,
        "notice_enabled": _notice_httpd is not None,
        "split_ports": _admin_httpd is not None,
        "loopback_only": _is_loopback(_host),
        "token_enabled": bool(_token),
        "admin_enabled": _admin_enabled(),
        "admin_local_only": _admin_local_only(),
        "admin_require_token": _admin_require_token(),
        "started_at": _started_at,
        "uptime_seconds": round(now - _started_at, 1) if _started_at else 0,
        "accounts": _count("SELECT COUNT(*) AS n FROM account"),
        "courses": _count("SELECT COUNT(*) AS n FROM course"),
        "users": _count("SELECT COUNT(*) AS n FROM web_user"),
        "running": len(_admin_running_payload()),
        "sessions": len(auth.list_sessions()),
        "visitor_ips": _count("SELECT COUNT(DISTINCT ip) AS n FROM portal_visit"),
        "banned_ips": _banned_ip_count(),
        "visits_today": _count("SELECT COUNT(*) AS n FROM portal_visit WHERE created_at >= date('now','localtime')"),
        "backups": _list_backups()[:5],
        "server_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _running_payload(refs: set[int] | None = None) -> list[dict]:
    """refs=None 表示全部（仅后台会话）；传集合时只回这些课程的运行态。"""
    with _running_lock:
        now = time.time()
        return [{"course_ref": k, "elapsed": round(now - v, 1)}
                for k, v in _running.items() if refs is None or k in refs]


def _rebuild(course_ref: int) -> dict:
    """网页端「重刷」：起线程跑 StudyEngine.run_course（API 模式）。

    - 同一课程已在刷则拒绝（防狂点）；
    - 只回「已启动」，不等它跑完（刷课动辄几分钟，HTTP 不能挂住）；
    - 进度由 StudyEngine 自己落库，前端轮询 /api/courses 看结果。
    """
    course = CourseRepo.get(course_ref)
    if not course:
        return {"ok": False, "error": "course_not_found"}
    account_id = int(course.get("account_id") or 0)
    with _running_lock:
        if course_ref in _running:
            return {"ok": False, "error": "already_running"}
        _running[course_ref] = time.time()

    def _work() -> None:
        session = None
        try:
            session = account_manager.worker_session(account_id)
            if session is None:
                logger.warning("rebuild not started: no worker session (course_ref=%s account_id=%s)",
                               course_ref, account_id)
                _log_event("WARN", f"网页重刷未启动：账号会话不可用（course_ref={course_ref}）", account_id or None)
                return
            from ..engines.study import StudyEngine  # noqa: PLC0415

            engine = StudyEngine(session)
            try:
                result = engine.run_course(course_ref)
                if isinstance(result, dict) and result.get("ok") is False:
                    err = str(result.get("error") or "未知错误")[:200]
                    logger.warning("rebuild finished with error: course_ref=%s error=%s", course_ref, err)
                    _log_event("WARN", f"网页重刷未成功（course_ref={course_ref}）：{err}", account_id or None)
                else:
                    logger.info("rebuild finished: course_ref=%s", course_ref)
            finally:
                engine.close()
        except Exception as exc:  # noqa: BLE001
            logger.exception("rebuild failed: course_ref=%s account_id=%s", course_ref, account_id)
            _log_event("ERROR", f"网页重刷异常（course_ref={course_ref}）：{type(exc).__name__}: {exc}"[:300],
                       account_id or None)
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:  # noqa: BLE001
                    logger.exception("rebuild session close failed: course_ref=%s", course_ref)
            with _running_lock:
                _running.pop(course_ref, None)

    threading.Thread(target=_work, daemon=True,
                     name=f"rebuild-{course_ref}").start()
    return {"ok": True, "started": True, "course_ref": course_ref}


def _summary() -> dict:
    from ..engines.progress import global_progress  # noqa: PLC0415

    g = global_progress()
    return {
        "courses": g.get("courses", 0),
        "done": g.get("done", 0),
        "total": g.get("total", 0),
        "percent": g.get("percent", 0),
    }


def _refresh(account_id: int) -> dict:
    """逐课拉服务端进度并落库；进度权威口径是服务端任务点数。"""
    session = account_manager.worker_session(account_id)
    if not session:
        return {"ok": False, "error": "no_session"}
    courses = CourseRepo.list_for_account(account_id)
    updated = errors = 0
    try:
        with _refresh_lock_for(account_id):
            for c in courses:
                try:
                    sp = session.api.get_server_progress(c["course_id"], c["clazz_id"])
                    if sp.get("ok") and sp.get("task_counts_known") is not False:
                        CourseRepo.set_counts(
                            c["id"], int(sp["total"]), int(sp["done"]))
                        updated += 1
                    else:
                        errors += 1
                except Exception:  # noqa: BLE001
                    errors += 1
                    logger.exception("refresh progress failed: account=%s course_ref=%s", account_id, c.get("id"))
    finally:
        session.close()
    return {"ok": True, "updated": updated, "errors": errors,
            "courses": _courses_payload(account_id)}


# ---------------------------------------------------------------- 学习通账号管理（后台网页）
#: 后台「添加账号 / 同步课程」后台任务：job_id → {id, action, state(running/done/error), message, account_id, ...}
_account_jobs: dict[str, dict] = {}
_account_jobs_lock = threading.Lock()
_account_jobs_seq = 0
_account_sync_running: set[int] = set()
#: 单门课程「同步学习通进度」正在执行的 course_ref；以及「同步全部进度」正在执行的 account_id
_course_sync_running: set[int] = set()
_account_course_sync_running: set[int] = set()


def _new_account_job(action: str, **extra) -> str:
    global _account_jobs_seq
    now = time.time()
    with _account_jobs_lock:
        _account_jobs_seq += 1
        jid = f"{action}-{int(now * 1000)}-{_account_jobs_seq}"
        for k in [k for k, v in list(_account_jobs.items())
                  if v.get("state") != "running" and now - float(v.get("started_at") or 0) > 3600]:
            _account_jobs.pop(k, None)
        job = {"id": jid, "action": action, "state": "running", "message": "",
               "started_at": now, "finished_at": 0.0}
        job.update(extra)
        _account_jobs[jid] = job
        return jid


def _finish_account_job(job_id: str, state: str, message: str, **extra) -> None:
    with _account_jobs_lock:
        job = _account_jobs.get(job_id)
        if job is None:
            return
        job.update(extra)
        job["state"] = state
        job["message"] = message
        job["finished_at"] = time.time()


def _get_account_job(job_id: str) -> dict | None:
    with _account_jobs_lock:
        job = _account_jobs.get(str(job_id or ""))
        return dict(job) if job else None


def _update_account_job(job_id: str, **fields) -> None:
    """合并更新任务进度字段（如同步全部时的 current/total/current_name）。"""
    with _account_jobs_lock:
        job = _account_jobs.get(job_id)
        if job is not None:
            job.update(fields)
            job["updated_at"] = time.time()


def _add_account_worker(job_id: str, phone: str, password: str, remark: str, actor: str, ip: str) -> None:
    """后台添加学习通账号：账号密码登录 → 入库 → 自动同步课程列表（全程后台线程，不阻塞 HTTP）。"""
    try:
        res = account_manager.login_with_password(phone, password, remark) or {}
        if not res.get("ok"):
            need = bool(res.get("need_captcha"))
            raw = str(res.get("message") or "登录失败")
            if need:
                msg = ("该账号登录需要图形验证码或滑块验证，请到桌面端「账号管理 → 添加账号 → 内置浏览器」完成登录。"
                       + (f"（{raw}）" if raw else ""))
            else:
                msg = f"学习通登录失败：{raw}"
            _finish_account_job(job_id, "error", msg, code=("need_captcha" if need else "login_failed"))
            _log_event("WARN", f"后台添加学习通账号失败（{phone}）：{msg}"[:300])
            _audit(actor, "添加账号失败", f"{phone}：{msg}"[:160], ok=False, ip=ip)
            return
        session = res.get("session")
        aid = int(getattr(session, "account_id", 0) or 0)
        rec = AccountRepo.get(aid) if aid else None
        extra = (rec or {}).get("extra") or {}
        name = extra.get("name") or (rec or {}).get("remark") or phone
        sync_ok = True
        sync_note = ""
        n_courses = 0
        try:
            from ..engines.course import CourseSync  # noqa: PLC0415

            courses = CourseSync(session).sync_courses() or []
            n_courses = len(courses)
            sync_note = f"已同步 {n_courses} 门课程"
        except Exception as exc:  # noqa: BLE001
            sync_ok = False
            sync_note = f"账号已添加，但同步课程失败：{type(exc).__name__}: {exc}"[:200]
            logger.exception("auto sync after add account failed: account=%s", aid)
        message = f"账号「{name}」已添加，{sync_note}"
        _finish_account_job(job_id, "done", message, account_id=aid, name=name, courses=n_courses,
                            sync_ok=sync_ok, severity=("ok" if sync_ok else "warn"))
        _log_event("INFO", f"后台添加学习通账号成功：{name}（id={aid}），{sync_note}"[:300], aid or None)
        _audit(actor, "添加账号", f"{phone} → 账号#{aid} {name}：{sync_note}"[:160], ip=ip)
    except Exception as exc:  # noqa: BLE001
        logger.exception("add account worker failed: phone=%s", phone)
        msg = f"添加账号异常：{type(exc).__name__}: {exc}"[:200]
        _finish_account_job(job_id, "error", msg, code="exception")
        _log_event("ERROR", f"后台添加学习通账号异常（{phone}）：{msg}"[:300])
        _audit(actor, "添加账号失败", f"{phone}：{msg}"[:160], ok=False, ip=ip)


def _sync_account_worker(job_id: str, account_id: int, actor: str, ip: str) -> None:
    """后台同步账号课程列表（与桌面端账号页「同步」一致：只拉课程清单，快）。"""
    session = None
    try:
        rec = AccountRepo.get(account_id)
        if not rec:
            _finish_account_job(job_id, "error", "账号不存在", code="not_found")
            return
        extra = rec.get("extra") or {}
        name = extra.get("name") or rec.get("remark") or str(rec.get("uid") or account_id)
        session = account_manager.worker_session(account_id)
        if session is None:
            _finish_account_job(job_id, "error", "账号会话不可用", code="no_session")
            _audit(actor, "同步账号课程失败", f"账号#{account_id} {name}：会话不可用", ok=False, ip=ip)
            return
        from ..engines.course import CourseSync  # noqa: PLC0415

        courses = CourseSync(session).sync_courses() or []
        n = len(courses)
        msg = f"账号「{name}」课程列表已同步：共 {n} 门课程"
        _finish_account_job(job_id, "done", msg, account_id=account_id, courses=n)
        _log_event("INFO", f"后台同步账号课程完成：账号#{account_id} {name}，共 {n} 门", account_id)
        _audit(actor, "同步账号课程", f"账号#{account_id} {name}：同步 {n} 门课程", ip=ip)
    except Exception as exc:  # noqa: BLE001
        logger.exception("sync account worker failed: account=%s", account_id)
        msg = f"同步失败：{type(exc).__name__}: {exc}"[:200]
        _finish_account_job(job_id, "error", msg, code="exception")
        _log_event("ERROR", f"后台同步账号课程失败（账号#{account_id}）：{msg}"[:300], account_id)
        _audit(actor, "同步账号课程失败", f"账号#{account_id}：{msg}"[:160], ok=False, ip=ip)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        with _account_jobs_lock:
            _account_sync_running.discard(int(account_id))


def _sync_course_worker(job_id: str, course_ref: int, actor: str, ip: str) -> None:
    """后台同步单门课程的学习通进度：拉章节/任务点 + 以服务端任务点口径覆盖进度并落库。

    与桌面端课程页「同步选中课程」完全一致（CourseSync.sync_course_detail）。
    """
    session = None
    course = CourseRepo.get(course_ref) or {}
    aid = int(course.get("account_id") or 0)
    name = course.get("name") or f"课程#{course_ref}"
    try:
        if not course:
            _finish_account_job(job_id, "error", "课程不存在", code="course_not_found")
            return
        session = account_manager.worker_session(aid)
        if session is None:
            _finish_account_job(job_id, "error", "账号会话不可用", code="no_session", account_id=aid, course_ref=course_ref)
            _audit(actor, "同步课程进度失败", f"课程#{course_ref} {name}：账号会话不可用", ok=False, ip=ip)
            return
        from ..engines.course import CourseSync  # noqa: PLC0415

        result = CourseSync(session).sync_course_detail(int(course_ref)) or {}
        fresh = CourseRepo.get(course_ref) or {}
        done = int(fresh.get("done_points") or 0)
        total = int(fresh.get("total_points") or 0)
        if not result.get("ok"):
            err = str(result.get("error") or "同步失败")[:180]
            msg = f"课程「{name}」同步失败：{err}"
            _finish_account_job(job_id, "error", msg, code="sync_failed", account_id=aid, course_ref=course_ref,
                                done=done, total=total)
            _log_event("WARN", f"后台同步课程进度失败：课程#{course_ref}「{name}」：{err}"[:300], aid or None)
            _audit(actor, "同步课程进度失败", f"课程#{course_ref} {name}：{err}"[:160], ok=False, ip=ip)
            return
        empty = bool(result.get("empty"))
        no_points = bool(result.get("no_points"))
        chapters = int(result.get("chapters") or 0)
        tasks = int(result.get("tasks") or 0)
        if no_points:
            msg = f"课程「{name}」同步完成：学习通上没有可刷任务点（{done}/{total}，{chapters} 章）"
            severity = "warn"
        elif empty:
            msg = f"课程「{name}」同步完成：暂无章节内容（{done}/{total}）"
            severity = "warn"
        else:
            msg = f"课程「{name}」已同步学习通进度：{done}/{total} 任务点（{chapters} 章 / {tasks} 条任务）"
            severity = "ok"
        _finish_account_job(job_id, "done", msg, account_id=aid, course_ref=course_ref, done=done, total=total,
                            chapters=chapters, tasks=tasks, empty=empty, no_points=no_points, severity=severity)
        _log_event("INFO", f"后台同步课程进度完成：课程#{course_ref}「{name}」{done}/{total}（{chapters} 章）"[:300], aid or None)
        _audit(actor, "同步课程进度", f"课程#{course_ref} {name}：{done}/{total} 任务点（{chapters} 章）"[:160], ip=ip)
    except Exception as exc:  # noqa: BLE001
        logger.exception("sync course worker failed: course_ref=%s", course_ref)
        msg = f"课程「{name}」同步异常：{type(exc).__name__}: {exc}"[:200]
        _finish_account_job(job_id, "error", msg, code="exception", account_id=aid, course_ref=course_ref)
        _log_event("ERROR", f"后台同步课程进度异常：课程#{course_ref}「{name}」：{msg}"[:300], aid or None)
        _audit(actor, "同步课程进度失败", f"课程#{course_ref} {name}：{msg}"[:160], ok=False, ip=ip)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        with _account_jobs_lock:
            _course_sync_running.discard(int(course_ref))


def _sync_all_courses_worker(job_id: str, account_id: int, actor: str, ip: str) -> None:
    """后台「同步全部进度」：对账号下每门课依次执行 sync_course_detail（拉章节/任务点 + 服务端进度）。"""
    session = None
    rec = AccountRepo.get(account_id) or {}
    extra = rec.get("extra") or {}
    name = extra.get("name") or rec.get("remark") or str(rec.get("uid") or account_id)
    try:
        courses = CourseRepo.list_for_account(account_id)
        total_n = len(courses)
        _update_account_job(job_id, current=0, total=total_n, current_name="", done_courses=0, failed_courses=0)
        if total_n == 0:
            _finish_account_job(job_id, "done", f"账号「{name}」还没有课程，请先点账号行的「同步列表」拉取课程清单", severity="warn", courses=0, done_courses=0, failed_courses=0)
            return
        session = account_manager.worker_session(account_id)
        if session is None:
            _finish_account_job(job_id, "error", "账号会话不可用", code="no_session")
            _audit(actor, "同步全部课程进度失败", f"账号#{account_id} {name}：账号会话不可用", ok=False, ip=ip)
            return
        from ..engines.course import CourseSync  # noqa: PLC0415

        sync = CourseSync(session)
        done_n = failed = empty_n = 0
        tasks_total = 0
        failed_names: list[str] = []
        for i, c in enumerate(courses, 1):
            ref = int(c["id"])
            cname = c.get("name") or f"课程#{ref}"
            _update_account_job(job_id, current=i, total=total_n, current_name=cname,
                                done_courses=done_n, failed_courses=failed)
            try:
                result = sync.sync_course_detail(ref) or {}
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            if result.get("ok"):
                done_n += 1
                tasks_total += int(result.get("tasks") or 0)
                if result.get("empty") or result.get("no_points"):
                    empty_n += 1
            else:
                failed += 1
                failed_names.append(f"{cname}: {result.get('error') or '同步失败'}"[:80])
        msg = f"账号「{name}」同步完成：{done_n}/{total_n} 门课程，任务点合计 {tasks_total}"
        if empty_n:
            msg += f"（{empty_n} 门无任务点/无章节）"
        if failed:
            msg += f"，失败 {failed} 门（{failed_names[0]}）"
        _finish_account_job(job_id, "done", msg[:260], account_id=account_id, courses=total_n,
                            done_courses=done_n, failed_courses=failed, empty_courses=empty_n,
                            tasks=tasks_total, severity=("warn" if (failed or empty_n) else "ok"))
        _log_event("INFO", f"后台同步全部课程进度完成：账号#{account_id} {name}，{done_n}/{total_n} 门，任务点 {tasks_total}，失败 {failed}"[:300], account_id)
        _audit(actor, "同步全部课程进度", f"账号#{account_id} {name}：{done_n}/{total_n} 门，失败 {failed}"[:160], ok=(failed == 0), ip=ip)
    except Exception as exc:  # noqa: BLE001
        logger.exception("sync all courses worker failed: account=%s", account_id)
        msg = f"同步异常：{type(exc).__name__}: {exc}"[:200]
        _finish_account_job(job_id, "error", msg, code="exception")
        _log_event("ERROR", f"后台同步全部课程进度异常（账号#{account_id}）：{msg}"[:300], account_id)
        _audit(actor, "同步全部课程进度失败", f"账号#{account_id} {name}：{msg}"[:160], ok=False, ip=ip)
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
        with _account_jobs_lock:
            _account_course_sync_running.discard(int(account_id))


class Handler(BaseHTTPRequestHandler):
    server_version = "CxStudy-Web"

    def log_message(self, fmt, *args):
        # 访问日志：写入 <data>/logs/web.log（token/scope 已打码），不再静默丢弃
        try:
            logger.info("%s %s", self.address_string(), _redact(fmt % args))
        except Exception:  # noqa: BLE001
            pass

    def log_request(self, code="-", size="-"):
        try:
            super().log_request(code, size)
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._role() == "student":
                ip = self.client_address[0] if self.client_address else ""
                st = int(code) if str(code).isdigit() else 0
                _record_portal_visit(ip, getattr(self, "command", "") or "", self.path, st,
                                     self.headers.get("User-Agent", "") if getattr(self, "headers", None) else "")
        except Exception:  # noqa: BLE001
            logger.exception("portal visit hook failed")

    def _json(self, obj, code=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def _html(self, body: bytes, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _role(self) -> str:
        """端口角色：student（查课端口，不需要口令，只记录 IP）/ admin（后台端口）/ both（单端口兼容模式）。"""
        return getattr(self.server, "portal_role", "both")

    def _auth(self) -> bool:
        """访问口令校验：?token= / X-Token 头 / 首次验证后种下的 HttpOnly Cookie（cx_gate）。

        查课端口（student）不做任何口令校验；只有后台端口 / 单端口兼容模式才校验。
        """
        if self._role() == "student":
            return True
        if not _token:
            return True
        q = parse_qs(urlparse(self.path).query)
        got = (q.get("token") or [self.headers.get("X-Token", "")])[0]
        if got and hmac.compare_digest(got.encode("utf-8"), _token.encode("utf-8")):
            return True
        ck = self._cookie(_GATE_COOKIE)
        return bool(ck) and hmac.compare_digest(ck.encode("utf-8"), _token.encode("utf-8"))

    def _serve_qr(self, u):
        """生成分享二维码 PNG：默认编码「本页地址」（口令开启时带一次性 token，扫码后由 Cookie 记住）。"""
        try:
            import qrcode  # noqa: PLC0415

            q = parse_qs(u.query)
            target = (q.get("url") or [""])[0].strip()
            # 不信任客户端 Host 头：二维码默认编码服务器可路由地址（监听 0.0.0.0 时取本机内网 IP），不带口令。
            host = f"{_public_host()}:{_port}"
            if not target:
                target = f"http://{host}/"
            elif not (target.startswith("http://") or target.startswith("https://")):
                return self._json({"error": "bad_url"}, 400)
            img = qrcode.make(target)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data = buf.getvalue()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception:  # noqa: BLE001
            logger.exception("qr generation failed")
            try:
                self._json({"error": "qr_failed"}, 500)
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------- 自助下单端口（role=order）
    def _order_guard(self, bucket: str, limit: int, window: float) -> bool:
        ip = self.client_address[0] if self.client_address else ""
        allowed, retry = _order_rate_allow(ip, bucket, limit, window)
        if allowed:
            return True
        self._json({"ok": False, "error": "rate_limited",
                    "message": f"操作过于频繁，请 {retry} 秒后再试", "retry_after": retry},
                   429, {"Retry-After": str(retry)})
        return False

    def _order_html(self, body: bytes, code: int = 200) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        # 页面内联 CSS/JS；只允许同源请求
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def _order_get(self, u):
        """自助下单端口：只提供下单页与查询本人订单状态；不暴露后台/查课/管理 API。"""
        if u.path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path in ("/", "/index.html", "/order.html"):
            try:
                return self._order_html((STATIC_DIR / "order.html").read_bytes())
            except Exception:  # noqa: BLE001
                logger.exception("load order.html failed")
                return self._json({"error": "order_page_missing"}, 500)
        if u.path == "/api/order/status":
            q = parse_qs(u.query)
            return self._json(order_service.ticket_orders((q.get("ticket") or [""])[0]))
        return self._json({"error": "not_found", "message": "自助下单端口只提供 / 下单页与 /api/order/*"}, 404)

    def _order_post(self, u):
        """自助下单端口 POST：仅登录查询课程、提交订单（不提供进度/管理接口）。"""
        ip = self.client_address[0] if self.client_address else ""
        if u.path == "/api/order/login":
            if not self._order_guard("login", 20, 600):
                return
            body = self._body_json()
            res = order_service.login_and_list(str(body.get("phone") or ""), str(body.get("password") or ""), ip)
            return self._json(res, 200 if res.get("ok") else 400)
        if u.path == "/api/order/submit":
            if not self._order_guard("submit", 30, 600):
                return
            body = self._body_json()
            res = order_service.submit_order(str(body.get("ticket") or ""), body.get("course_refs"),
                                             str(body.get("note") or ""), ip)
            if res.get("ok"):
                code = 200
            elif res.get("error") == "ticket_expired":
                code = 401
            elif res.get("error") in ("pending_exists", "forbidden_course"):
                code = 409
            else:
                code = 400
            return self._json(res, code)
        return self._json({"error": "not_found", "message": "自助下单端口不提供该接口"}, 404)

    # ---------------------------------------------------------- 后台会话
    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie", "") or ""
        for part in raw.split(";"):
            key, _, val = part.strip().partition("=")
            if key == name:
                return val
        return ""

    def _user(self) -> dict | None:
        return auth.session(self._cookie("cx_sid"))

    def _body_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 1_000_000:
                raise ValueError("request body too large")
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return {}

    def _json_cookie(self, obj, token: str = "", code: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if token:
            self.send_header(
                "Set-Cookie",
                f"cx_sid={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200")
        self.end_headers()
        self.wfile.write(body)

    def _scope(self) -> str:
        q = parse_qs(urlparse(self.path).query)
        return (q.get("scope") or [self.headers.get(_SCOPE_HEADER, "")])[0]

    def _viewer(self) -> tuple[str, object]:
        """学员端接口的调用者身份：('user', 用户) 有 view 权限的后台会话；
        ('scope', account_id) 一次学号查询签发的只读 scope；('', None) 未授权。"""
        cur = self._user()
        if cur and not cur.get("must_change") and auth.check_perm(cur, "view"):
            return "user", cur
        aid = scope_account(self._scope())
        if aid is not None:
            return "scope", aid
        return "", None

    def _require_user(self, *, admin: bool = False, perm: str | None = None):
        cur = self._user()
        if not cur:
            self._json({"error": "login_required"}, 401)
            return None
        if cur.get("must_change") and urlparse(self.path).path != "/api/admin/password":
            # 初始/被重置的密码：改密之前拒绝其它后台操作（只放行改密本身与 /api/admin/me、登出）
            self._json({"error": "must_change_password", "message": "首次登录需先修改初始密码"}, 403)
            return None
        if admin and cur.get("role") != "admin":
            self._json({"error": "forbidden"}, 403)
            return None
        if perm and not auth.check_perm(cur, perm):
            self._json({"error": "forbidden"}, 403)
            return None
        return cur

    def _admin_gate(self) -> bool:
        """后台入口的三道门：总开关 → 可选的仅本机 → 口令（web.admin_require_token，默认开）。"""
        if not _admin_enabled():
            self._json({"error": "admin_disabled", "message": "网页后台已在桌面端关闭"}, 404)
            return False
        ip = self.client_address[0] if self.client_address else ""
        if _admin_local_only() and not _is_loopback(ip):
            self._json({"error": "admin_local_only", "message": "后台已设置为仅允许本机访问"}, 403)
            return False
        if _admin_require_token() and not self._auth():
            self._json({"error": "unauthorized", "message": "访问后台需要有效的访问口令，请使用 /admin?token=… 打开"}, 401)
            return False
        return True

    def _batch_users(self, cur, body, ip: str) -> dict:
        """批量操作：启用/停用、授予/取消查看或重刷权限、重置密码、删除。"""
        action = str(body.get("action") or "")
        ids: list[int] = []
        for x in (body.get("ids") or []):
            try:
                i = int(x)
            except (TypeError, ValueError):
                continue
            if i not in ids:
                ids.append(i)
        if not ids:
            return {"ok": False, "error": "未选择用户"}
        if len(ids) > 500:
            return {"ok": False, "error": "一次最多操作 500 个用户"}
        actor = cur.get("username") or ""
        results: list[dict] = []

        def _each(fn):
            for uid in ids:
                try:
                    r = fn(uid)
                except Exception as exc:  # noqa: BLE001
                    r = {"ok": False, "error": str(exc)[:80]}
                results.append({"id": uid, "ok": bool(r.get("ok")), "error": r.get("error") or ""})

        if action in ("enable", "disable"):
            state = "active" if action == "enable" else "disabled"
            _each(lambda uid: auth.update_user(uid, state=state))
            label = "批量启用" if action == "enable" else "批量停用"
        elif action in ("grant_view", "revoke_view", "grant_rebuild", "revoke_rebuild"):
            field = "view" if action.endswith("_view") else "rebuild"
            val = 1 if action.startswith("grant") else 0

            def _setp(uid):
                u = auth.get_user(uid)
                if not u:
                    return {"ok": False, "error": "用户不存在"}
                perms = dict(u.get("perms") or {})
                perms[field] = val
                return auth.update_user(uid, perms=perms)

            _each(_setp)
            label = {"grant_view": "批量授予查看", "revoke_view": "批量取消查看",
                     "grant_rebuild": "批量授予重刷", "revoke_rebuild": "批量取消重刷"}[action]
        elif action == "reset_password":
            pw = str(body.get("password") or "")
            err = auth.validate_password(pw)
            if err:
                return {"ok": False, "error": err}
            _each(lambda uid: auth.update_user(uid, password=pw))
            label = "批量重置密码"
        elif action == "delete":
            _each(lambda uid: auth.delete_user(uid))
            label = "批量删除"
        else:
            return {"ok": False, "error": "未知的批量操作"}
        okn = sum(1 for r in results if r["ok"])
        bad = [r for r in results if not r["ok"]]
        detail = f"共 {len(ids)} 个，成功 {okn}，失败 {len(bad)}" + (f"；失败示例：{bad[0]['error']}" if bad else "")
        _audit(actor, label, detail, ok=bool(okn), ip=ip)
        return {"ok": okn > 0, "action": action, "results": results, "succeeded": okn, "failed": len(bad)}

    def _update_settings(self, body, actor: str, ip: str) -> dict:
        key = str(body.get("key") or "")
        mapping = {"admin_local_only": "web.admin_local_only", "admin_require_token": "web.admin_require_token"}
        if key not in mapping:
            return {"ok": False, "error": "不支持的设置项"}
        raw = body.get("value")
        val = "1" if raw in (True, 1, "1", "true", "True") else "0"
        ConfigRepo.set(mapping[key], val)
        _audit(actor, "修改服务设置", f"{key}={val}", ip=ip)
        return {"ok": True, "key": key, "value": val}

    def _admin_get(self, u):
        path = u.path
        if path == "/api/admin/me":
            cur = self._user()
            return self._json({"user": cur})
        cur = self._require_user()
        if cur is None:
            return
        if path == "/api/admin/users":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            return self._json({"users": auth.list_users()})
        if path == "/api/admin/overview":
            return self._json(_overview_payload())
        if path == "/api/admin/accounts":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            return self._json(_admin_accounts_payload())
        if path == "/api/admin/accounts/job":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)
            jid = (q.get("id") or [""])[0]
            job = _get_account_job(jid)
            if job is None:
                return self._json({"error": "job_not_found", "message": "任务不存在或已过期"}, 404)
            return self._json(job)
        if path == "/api/admin/courses":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)
            try:
                aid = int((q.get("account_id") or ["0"])[0])
            except (TypeError, ValueError):
                aid = 0
            return self._json(_filtered_courses(aid))
        if path == "/api/admin/running":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            return self._json(_admin_running_payload())
        if path == "/api/admin/alerts":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            return self._json(_alerts_payload())
        if path == "/api/admin/bank-stats":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            return self._json(_bank_stats())
        if path == "/api/admin/logs":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)

            def _p(name, default=""):
                return (q.get(name) or [default])[0]

            try:
                limit = max(1, min(int(_p("limit", "200")), 2000))
            except ValueError:
                limit = 200
            try:
                offset = max(0, int(_p("offset", "0")))
            except ValueError:
                offset = 0
            raw_aid = _p("account_id", "").strip()
            try:
                account_id = int(raw_aid) if raw_aid else None
            except ValueError:
                account_id = None
            logs = LogRepo.search(limit=limit, account_id=account_id,
                                  level=_p("level", "").strip() or None,
                                  module=_p("module", "").strip() or None,
                                  query=_p("q", "").strip(), offset=offset)
            accts = _admin_accounts_payload()
            names = {int(a["id"]): a["name"] for a in accts}
            for row in logs:
                aid = row.get("account_id")
                try:
                    row["account_name"] = names.get(int(aid), f"账号#{aid}") if aid else ""
                except (TypeError, ValueError):
                    row["account_name"] = ""
            return self._json({"logs": logs, "modules": LogRepo.modules(),
                               "accounts": [{"id": a["id"], "name": a["name"]} for a in accts],
                               "limit": limit, "offset": offset})
        if path == "/api/admin/sessions":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            return self._json({"sessions": auth.list_sessions(), "current": cur.get("token_hash") or ""})
        if path == "/api/admin/visits":
            if not auth.check_perm(cur, "view"):
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)

            def _p(name, default=""):
                return (q.get(name) or [default])[0]

            try:
                limit = max(1, min(int(_p("limit", "200")), 1000))
            except ValueError:
                limit = 200
            ipf = _p("ip", "").strip()
            try:
                if ipf:
                    rows = db.query(
                        "SELECT id, ip, method, path AS kind, query_key, status, ua, created_at "
                        "FROM portal_visit WHERE ip=? ORDER BY id DESC LIMIT ?", (ipf, limit))
                else:
                    rows = db.query(
                        "SELECT id, ip, method, path AS kind, query_key, status, ua, created_at "
                        "FROM portal_visit ORDER BY id DESC LIMIT ?", (limit,))
                distinct = int(db.query_one("SELECT COUNT(DISTINCT ip) AS n FROM portal_visit")["n"] or 0)
            except Exception:  # noqa: BLE001
                rows, distinct = [], 0
            return self._json({"visits": [dict(r) for r in rows], "distinct_ips": distinct, "limit": limit})
        if path == "/api/admin/backup/download":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            q = parse_qs(u.query)
            name = (q.get("name") or [""])[0]
            if not re.match(r"^[A-Za-z0-9_.-]+\.db$", name or "") or ".." in name:
                return self._json({"error": "bad_name"}, 400)
            bdir = _backup_dir().resolve()
            target = (bdir / name).resolve()
            try:
                target.relative_to(bdir)
            except ValueError:
                return self._json({"error": "bad_name"}, 400)
            if not target.is_file():
                return self._json({"error": "not_found"}, 404)
            _audit(cur.get("username") or "", "下载数据库备份", name, ip=self.client_address[0] if self.client_address else "")
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._json({"error": "not found"}, 404)

    def _admin_post(self, u):
        path = u.path
        ip = self.client_address[0] if self.client_address else ""
        if path == "/api/admin/login":
            body = self._body_json()
            uname = str(body.get("username") or "").strip()
            res = auth.login(uname, str(body.get("password") or ""),
                             ip=ip, ua=self.headers.get("User-Agent", ""))
            if res.get("ok"):
                _audit(res["user"]["username"], "登录成功", f"角色 {res['user']['role']}", ip=ip)
                public = {k: v for k, v in res.items() if k != "token"}
                return self._json_cookie(public, token=res["token"])
            _audit(uname or "未知用户", "登录失败", str(res.get("error") or "")[:80], ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/logout":
            cur0 = self._user()
            auth.logout(self._cookie("cx_sid"))
            if cur0:
                _audit(cur0.get("username") or "", "退出登录", ip=ip)
            return self._json_cookie({"ok": True})
        cur = self._require_user()
        if cur is None:
            return
        actor = cur.get("username") or ""
        if path.startswith("/api/admin/users") and cur.get("role") != "admin":
            return self._json({"error": "forbidden"}, 403)
        body = self._body_json()
        if path == "/api/admin/password":
            res = auth.change_own_password(cur["user_id"], str(body.get("old_password") or ""),
                                           str(body.get("new_password") or ""),
                                           keep_token_hash=cur.get("token_hash") or "")
            if res.get("ok"):
                _audit(actor, "修改自己的密码", "已吊销该账号其它会话", ip=ip)
            else:
                _audit(actor, "修改自己的密码失败", str(res.get("error") or "")[:60], ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/users":
            res = auth.create_user(
                str(body.get("username") or ""), str(body.get("password") or ""),
                role=str(body.get("role") or "user"), perms=body.get("perms"))
            if res.get("ok"):
                _audit(actor, "新建用户",
                       f"{str(body.get('username') or '').strip()}（{body.get('role') or 'user'}）", ip=ip)
            else:
                _audit(actor, "新建用户失败", str(res.get("error") or "")[:60], ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/users/update":
            try:
                uid = int(body.get("id") or 0)
            except (TypeError, ValueError):
                uid = 0
            before = auth.get_user(uid) if uid else None
            res = auth.update_user(
                uid,
                password=body.get("password") or None,
                state=body.get("state") or None,
                perms=body.get("perms"),
                role=body.get("role") or None)
            target = (before or {}).get("username") or f"#{uid}"
            if res.get("ok"):
                parts = []
                if body.get("password"):
                    parts.append("重置密码")
                if body.get("state"):
                    parts.append("状态=" + str(body.get("state")))
                if body.get("perms") is not None:
                    parts.append("权限=" + json.dumps(body.get("perms"), ensure_ascii=False))
                if body.get("role"):
                    parts.append("角色=" + str(body.get("role")))
                _audit(actor, "修改用户", f"{target}（{'，'.join(parts) or '无变化'}）", ip=ip)
            else:
                _audit(actor, "修改用户失败", f"{target}：{res.get('error')}", ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/users/delete":
            try:
                uid = int(body.get("id") or 0)
            except (TypeError, ValueError):
                uid = 0
            before = auth.get_user(uid) if uid else None
            res = auth.delete_user(uid)
            target = (before or {}).get("username") or f"#{uid}"
            if res.get("ok"):
                _audit(actor, "删除用户", target, ip=ip)
            else:
                _audit(actor, "删除用户失败", f"{target}：{res.get('error')}", ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/users/reset":
            try:
                uid = int(body.get("id") or 0)
            except (TypeError, ValueError):
                uid = 0
            before = auth.get_user(uid) if uid else None
            res = auth.reset_fails(uid)
            target = (before or {}).get("username") or f"#{uid}"
            _audit(actor, "解锁用户", target, ip=ip)
            return self._json(res)
        if path == "/api/admin/users/batch":
            return self._json(self._batch_users(cur, body, ip))
        if path == "/api/admin/accounts/add":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden", "message": "仅管理员可以添加学习通账号"}, 403)
            phone = str(body.get("phone") or "").strip()
            password = str(body.get("password") or "")
            remark = str(body.get("remark") or "").strip()[:80]
            if not phone or len(phone) > 64 or any(ch.isspace() for ch in phone):
                return self._json({"ok": False, "error": "bad_phone", "message": "请输入正确的学习通手机号或账号"}, 400)
            if not password or len(password) > 256:
                return self._json({"ok": False, "error": "bad_password", "message": "请输入学习通登录密码"}, 400)
            jid = _new_account_job("add", phone=phone)
            threading.Thread(target=_add_account_worker, args=(jid, phone, password, remark, actor, ip),
                             daemon=True, name="web-add-account").start()
            return self._json({"ok": True, "job": jid, "state": "running"})
        if path == "/api/admin/accounts/sync":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden", "message": "仅管理员可以同步学习通账号"}, 403)
            try:
                account_id = int(body.get("account_id") or 0)
            except (TypeError, ValueError):
                account_id = 0
            rec = AccountRepo.get(account_id) if account_id > 0 else None
            if not rec:
                return self._json({"ok": False, "error": "account_not_found", "message": "学习通账号不存在"}, 404)
            with _account_jobs_lock:
                if account_id in _account_sync_running or account_id in _account_course_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步中，请稍候再试"}, 409)
                _account_sync_running.add(account_id)
            jid = _new_account_job("sync", account_id=account_id)
            threading.Thread(target=_sync_account_worker, args=(jid, account_id, actor, ip),
                             daemon=True, name=f"web-sync-account-{account_id}").start()
            return self._json({"ok": True, "job": jid, "account_id": account_id, "state": "running"})
        if path == "/api/admin/accounts/delete":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden", "message": "仅管理员可以删除学习通账号"}, 403)
            try:
                account_id = int(body.get("account_id") or 0)
            except (TypeError, ValueError):
                account_id = 0
            rec = AccountRepo.get(account_id) if account_id > 0 else None
            if not rec:
                return self._json({"ok": False, "error": "account_not_found", "message": "学习通账号不存在"}, 404)
            extra = rec.get("extra") or {}
            name = extra.get("name") or rec.get("remark") or str(rec.get("uid") or account_id)
            with _account_jobs_lock:
                if account_id in _account_sync_running or account_id in _account_course_sync_running:
                    return self._json({"ok": False, "error": "account_busy", "message": "该账号正在同步课程，请稍后再删除"}, 409)
            with _running_lock:
                busy = any(int((CourseRepo.get(ref) or {}).get("account_id") or 0) == account_id for ref in _running)
            if busy:
                return self._json({"ok": False, "error": "account_running", "message": "该账号有课程正在重刷，请先停止后再删除"}, 409)
            try:
                account_manager.remove(account_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("delete account failed: account=%s", account_id)
                _audit(actor, "删除学习通账号失败", f"账号#{account_id} {name}：{exc}"[:140], ok=False, ip=ip)
                return self._json({"ok": False, "error": "delete_failed", "message": f"删除失败：{exc}"}, 500)
            _log_event("WARN", f"管理员 {actor} 删除学习通账号：#{account_id} {name}", account_id)
            _audit(actor, "删除学习通账号", f"账号#{account_id} {name}"[:140], ip=ip)
            return self._json({"ok": True, "account_id": account_id})
        if path == "/api/admin/courses/sync":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden", "message": "仅管理员可以同步课程进度"}, 403)
            try:
                course_ref = int(body.get("course_ref") or 0)
            except (TypeError, ValueError):
                course_ref = 0
            course = CourseRepo.get(course_ref) if course_ref > 0 else None
            if not course:
                return self._json({"ok": False, "error": "course_not_found", "message": "课程不存在"}, 404)
            aid = int(course.get("account_id") or 0)
            with _account_jobs_lock:
                if course_ref in _course_sync_running:
                    return self._json({"ok": False, "error": "already_syncing", "message": "这门课程正在同步中，请稍候"}, 409)
                if aid in _account_course_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步全部课程进度，请稍候"}, 409)
                if aid in _account_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步课程列表，请稍候再同步进度"}, 409)
                _course_sync_running.add(course_ref)
            jid = _new_account_job("sync_course", course_ref=course_ref, account_id=aid)
            threading.Thread(target=_sync_course_worker, args=(jid, course_ref, actor, ip),
                             daemon=True, name=f"web-sync-course-{course_ref}").start()
            return self._json({"ok": True, "job": jid, "course_ref": course_ref, "account_id": aid, "state": "running"})
        if path == "/api/admin/courses/sync-all":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden", "message": "仅管理员可以同步课程进度"}, 403)
            try:
                account_id = int(body.get("account_id") or 0)
            except (TypeError, ValueError):
                account_id = 0
            if account_id <= 0 or not AccountRepo.get(account_id):
                return self._json({"ok": False, "error": "account_not_found", "message": "学习通账号不存在"}, 404)
            with _account_jobs_lock:
                if account_id in _account_course_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步全部课程进度，请稍候"}, 409)
                if account_id in _account_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步课程列表，请稍候再同步进度"}, 409)
                running_refs = list(_course_sync_running)
            if any(int((CourseRepo.get(r) or {}).get("account_id") or 0) == account_id for r in running_refs):
                return self._json({"ok": False, "error": "sync_running", "message": "该账号有课程正在同步中，请稍候"}, 409)
            with _account_jobs_lock:
                if account_id in _account_course_sync_running:
                    return self._json({"ok": False, "error": "sync_running", "message": "该账号正在同步全部课程进度，请稍候"}, 409)
                _account_course_sync_running.add(account_id)
            jid = _new_account_job("sync_all", account_id=account_id)
            threading.Thread(target=_sync_all_courses_worker, args=(jid, account_id, actor, ip),
                             daemon=True, name=f"web-sync-all-courses-{account_id}").start()
            return self._json({"ok": True, "job": jid, "account_id": account_id, "state": "running"})
        if path == "/api/admin/ips/ban":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            target = str(body.get("ip") or "").strip()
            minutes = body.get("minutes")
            res = manual_ban_ip(target, minutes=minutes, actor=actor)
            if res.get("ok"):
                _audit(actor, "封禁 IP", f"{target}（{res.get('scope')}）", ip=ip)
            else:
                _audit(actor, "封禁 IP 失败", f"{target}：{res.get('error')}", ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/ips/unban":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            target = str(body.get("ip") or "").strip()
            res = manual_unban_ip(target, actor=actor)
            if res.get("ok"):
                _audit(actor, "解禁 IP", f"{target}（当时{'封禁中' if res.get('was_banned') else '未封禁'}）", ip=ip)
            else:
                _audit(actor, "解禁 IP 失败", f"{target}：{res.get('error')}", ok=False, ip=ip)
            return self._json(res)
        if path == "/api/admin/sessions/revoke":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            sid = str(body.get("id") or "")
            res = auth.revoke_session(sid)
            if res.get("ok"):
                _audit(actor, "踢下线会话", sid[:12] + "…", ip=ip)
                if sid == (cur.get("token_hash") or ""):
                    return self._json_cookie(res)
            return self._json(res)
        if path == "/api/admin/backup":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            try:
                res = _create_backup()
            except Exception as exc:  # noqa: BLE001
                logger.exception("backup failed")
                return self._json({"ok": False, "error": f"备份失败：{type(exc).__name__}"})
            res["download"] = "/api/admin/backup/download?name=" + res["name"]
            _audit(actor, "备份数据库", f"{res['name']}（{res['size']} 字节）", ip=ip)
            return self._json(res)
        if path == "/api/admin/settings":
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            return self._json(self._update_settings(body, actor, ip))
        if path == "/api/admin/port":
            # 端口是管理员操作：学员页面不提供，且必须管理员会话才能改。
            if cur.get("role") != "admin":
                return self._json({"error": "forbidden"}, 403)
            try:
                new_port = int(body.get("port") or 0)
            except (TypeError, ValueError):
                new_port = 0
            new_admin_port = None
            if "admin_port" in body and body.get("admin_port") not in (None, ""):
                try:
                    new_admin_port = int(body.get("admin_port"))
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "bad_admin_port"})
            new_notice_port = None
            if "notice_port" in body and body.get("notice_port") not in (None, ""):
                try:
                    new_notice_port = int(body.get("notice_port"))
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "bad_notice_port"})
            new_order_port = None
            if "order_port" in body and body.get("order_port") not in (None, ""):
                try:
                    new_order_port = int(body.get("order_port"))
                except (TypeError, ValueError):
                    return self._json({"ok": False, "error": "bad_order_port"})
            res = _change_port(new_port, new_admin_port, new_notice_port, new_order_port)
            detail = (f"查课 {new_port}" + (f" / 后台 {new_admin_port}" if new_admin_port is not None else "")
                      + (f" / 封禁提示 {new_notice_port}" if new_notice_port is not None else "")
                      + (f" / 自助下单 {new_order_port}" if new_order_port is not None else ""))
            if res.get("ok"):
                _audit(actor, "修改端口", detail, ip=ip)
            else:
                _audit(actor, "修改端口失败", f"请求 {detail}：{res.get('error')}", ok=False, ip=ip)
            return self._json(res)
        return self._json({"error": "not found"}, 404)

    def _portal_rate_guard(self, u) -> bool:
        """查课端口的 IP 限速守卫：返回 True 放行；返回 False 表示已写出 429 响应。

        只有 student 端口生效（后台端口 / 单端口兼容模式不受影响）；只认 TCP 来源地址，不信任 X-Forwarded-For。
        """
        if self._role() not in ("student", "both"):
            return True
        ip = self.client_address[0] if self.client_address else ""
        ua = self.headers.get("User-Agent", "") if getattr(self, "headers", None) else ""
        allowed, retry, strikes, just_banned = _portal_ip_check(ip)
        if allowed:
            return True
        if just_banned:
            try:
                logger.warning("portal ip banned: ip=%s seconds=%s", ip, int(IP_BAN_SECONDS))
                db.execute("INSERT INTO portal_visit(ip,method,path,query_key,status,ua) VALUES(?,?,?,?,?,?)",
                           (ip, getattr(self, "command", "GET") or "GET", "ban", "", 429, (ua or "")[:200]))
                _log_event("WARN", f"查课端口封禁 IP {ip} 10 分钟：连续高强度访问（限速额度耗尽后第 {RATE_STRIKE_LIMIT} 次）")
            except Exception:  # noqa: BLE001
                logger.exception("record portal ban failed")
            _push_security_notify(
                "CxStudy 安全告警：IP 被自动封禁 10 分钟",
                f"**查课端口自动封禁**\n\n- IP：{ip}\n- 原因：连续高强度访问（限速额度耗尽后第 {RATE_STRIKE_LIMIT} 次）\n- 时长：10 分钟\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
            msg = f"访问过于频繁，该 IP 已被封禁 10 分钟，请 {retry} 秒后再试"
            self._json({"error": "ip_banned", "message": msg, "retry_after": retry}, 429,
                       {"Retry-After": str(retry)})
            return False
        info = _ip_ban_info(ip)
        if info["banned"] and info.get("permanent") and _notice_httpd is not None:
            # 永久封禁：直接 302 到独立的封禁提示端口页面（页面显示「您的IP已被列入黑名单，如有问题请联系管理员」）
            hostname = _public_host()
            loc = f"http://{hostname}:{_notice_port}/"
            self.send_response(302)
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
            self.send_header("Location", loc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False
        if info["banned"]:
            # 封禁期内：任何路径都直接 429 ip_banned（带上剩余秒数）
            if info["manual"]:
                if info["indefinite"]:
                    remain = 3600
                    msg = "该 IP 已被管理员封禁，请联系管理员解禁"
                else:
                    remain = int(info["remaining"])
                    msg = f"该 IP 已被管理员封禁，请 {remain} 秒后再试"
            else:
                remain = int(info["remaining"])
                msg = f"访问过于频繁，该 IP 已被封禁 10 分钟，请 {remain} 秒后再试"
            self._json({"error": "ip_banned", "message": msg, "retry_after": remain,
                        "manual": bool(info["manual"])}, 429, {"Retry-After": str(remain)})
            return False
        msg = "访问过于频繁，请稍后再试"
        self._json({"error": "too_many_requests", "message": msg, "strikes": strikes,
                    "strike_limit": RATE_STRIKE_LIMIT}, 429, {"Retry-After": "1"})
        return False

    def _exchange_gate_cookie(self, u) -> bool:
        """首次带正确 ?token= 访问页面：种 HttpOnly Cookie 后 302 到去掉 token 的干净地址。"""
        if not _token or u.path not in ("/", "/index.html", "/admin"):
            return False
        q0 = parse_qs(u.query)
        got0 = (q0.get("token") or [""])[0]
        if not (got0 and hmac.compare_digest(got0.encode("utf-8"), _token.encode("utf-8"))):
            return False
        clean = [(k, v) for k, vs in q0.items() if k != "token" for v in vs]
        loc = u.path + ("?" + urlencode(clean) if clean else "")
        self.send_response(302)
        self.send_header("Set-Cookie",
                         f"{_GATE_COOKIE}={_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()
        return True

    # ---------------------------------------------------------- GET 路由（按端口角色）
    def do_GET(self):
        u = urlparse(self.path)
        role = self._role()
        if role == "student":
            if not self._portal_rate_guard(u):
                return
            if u.path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            # 查课端口：只有学员端接口；后台路由不在这里暴露
            if u.path == "/admin" or u.path.startswith("/api/admin/"):
                return self._json({"error": "not_found",
                                   "message": "后台管理在独立端口，请访问后台端口"}, 404)
            return self._student_get(u)
        if role == "admin":
            return self._admin_port_get(u)
        if role == "notice":
            return self._notice_get(u)
        if role == "order":
            return self._order_get(u)
        # ---- 单端口兼容模式（旧 start() 调用 / 测试）：同端口提供两类路由 ----
        if not self._portal_rate_guard(u):
            return
        if self._exchange_gate_cookie(u):
            return
        if u.path == "/admin" or u.path.startswith("/api/admin/"):
            if not self._admin_gate():
                return
        if u.path == "/admin":
            return self._html((STATIC_DIR / "admin.html").read_bytes())
        if u.path.startswith("/api/admin/"):
            return self._admin_get(u)
        return self._student_get(u)

    def _ip_admin_user(self) -> dict | None:
        return auth.session(self._cookie("cx_ip_sid"))

    def _ipadmin_rate_guard(self, ip: str) -> bool:
        """IP 管理端口登录/操作按 IP 限速，防止匿名爆破与账号锁定 DoS。"""
        now = time.time()
        with _rate_lock:
            st = _ipadmin_hits.setdefault(ip, [])
            st[:] = [t for t in st if now - t < _IPADMIN_WINDOW]
            if len(st) >= _IPADMIN_LIMIT:
                return False
            st.append(now)
            if len(_ipadmin_hits) > 5000:
                for k in [k for k, v in _ipadmin_hits.items() if not v or now - v[-1] > _IPADMIN_WINDOW]:
                    _ipadmin_hits.pop(k, None)
        return True

    def _notice_get(self, u):
        """独立 IP 访问管理系统（默认 8602）：封禁提示页 + 独立管理后台 /admin + /api/ipadmin/*。"""
        if u.path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path in ("/admin", "/admin/"):
            try:
                body = (STATIC_DIR / "ip_admin.html").read_bytes()
            except Exception:  # noqa: BLE001
                return self._json({"error": "ip_admin_missing"}, 500)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/ipadmin/me":
            return self._json({"ok": True, "user": self._ip_admin_user()})
        if u.path == "/api/ipadmin/overview":
            return self._ipadmin_overview(u)
        client_ip = self.client_address[0] if self.client_address else ""
        info = _ip_ban_info(client_ip)
        if info.get("banned") and info.get("permanent"):
            try:
                from html import escape as _esc  # noqa: PLC0415

                page = (STATIC_DIR / "blocked.html").read_text(encoding="utf-8")
                page = page.replace("{{ip}}", _esc(client_ip))
            except Exception:  # noqa: BLE001
                logger.exception("load blocked.html failed")
                page = ("<!doctype html><html lang=\"zh-CN\"><meta charset=\"utf-8\"><title>访问受限</title>"
                        "<body style=\"font-family:sans-serif;text-align:center;padding:60px\">"
                        "<h1>您的IP已被列入黑名单，如有问题请联系管理员</h1></body></html>")
            return self._html(page.encode("utf-8"))
        # 未封禁访问者：返回查课页（避免浏览器缓存旧的 302 后刷新直接跳到 /admin）
        loc = "/admin"
        try:
            if int(_port) > 0:
                loc = f"http://{_public_host()}:{int(_port)}/"
        except Exception:  # noqa: BLE001
            loc = "/admin"
        self.send_response(302)
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        self.send_header("Location", loc)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _ipadmin_overview(self, u):
        cur = self._ip_admin_user()
        if not cur:
            return self._json({"ok": False, "error": "login_required", "message": "请先登录 IP 访问管理后台"}, 401)
        if cur.get("must_change"):
            return self._json({"ok": False, "error": "must_change_password", "message": "首次登录需先修改初始密码"}, 403)
        try:
            q = parse_qs(u.query)
            ipf = (q.get("ip") or [""])[0].strip()
            if ipf:
                visits = db.query(
                    "SELECT id, ip, method, path AS kind, query_key, status, ua, created_at "
                    "FROM portal_visit WHERE ip=? ORDER BY id DESC LIMIT 300", (ipf,))
            else:
                visits = db.query(
                    "SELECT id, ip, method, path AS kind, query_key, status, ua, created_at "
                    "FROM portal_visit ORDER BY id DESC LIMIT 300")
            distinct = int(db.query_one("SELECT COUNT(DISTINCT ip) AS n FROM portal_visit")["n"] or 0)
            today = int(db.query_one(
                "SELECT COUNT(*) AS n FROM portal_visit WHERE created_at >= date('now','localtime')")["n"] or 0)
            ips_rows = db.query(
                "SELECT ip, COUNT(*) AS hits, SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END) AS lookups, "
                "MIN(created_at) AS first_seen, MAX(created_at) AS last_seen "
                "FROM portal_visit GROUP BY ip ORDER BY last_seen DESC LIMIT 300")
            daily = db.query(
                "SELECT substr(created_at,1,10) AS day, COUNT(*) AS hits, COUNT(DISTINCT ip) AS ips, "
                "SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END) AS lookups "
                "FROM portal_visit GROUP BY day ORDER BY day DESC LIMIT 14")
        except Exception:  # noqa: BLE001
            visits, ips_rows, daily, distinct, today = [], [], [], 0, 0
        ips = []
        for r in ips_rows:
            d = dict(r)
            try:
                d["ban"] = _ip_ban_info(str(d.get("ip") or ""))
            except Exception:  # noqa: BLE001
                d["ban"] = {"banned": False}
            ips.append(d)
        return self._json({"ok": True, "visits": [dict(r) for r in visits], "ips": ips,
                           "daily": [dict(r) for r in daily], "distinct_ips": distinct,
                           "visits_today": today, "banned_ips": _banned_ip_count(),
                           "blacklist": _ip_list_rows("ip_blacklist"), "whitelist": _ip_list_rows("ip_whitelist"),
                           "server_time": time.strftime("%Y-%m-%d %H:%M:%S")})

    def _ipadmin_post(self, u):
        path = u.path
        ip = self.client_address[0] if self.client_address else ""
        if not self._ipadmin_rate_guard(ip):
            return
        if not self._admin_gate():
            return
        body = self._body_json()
        if path == "/api/ipadmin/login":
            uname = str(body.get("username") or "").strip()
            res = auth.login(uname, str(body.get("password") or ""), ip=ip, ua=self.headers.get("User-Agent", ""))
            if not res.get("ok"):
                return self._json({"ok": False, "error": res.get("error") or "login_failed",
                                   "message": str(res.get("message") or "账号或密码错误")}, 401)
            token = res.get("token") or ""
            return self._json({"ok": True, "user": res.get("user") or {}}, 200, {
                "Set-Cookie": f"cx_ip_sid={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=43200"})
        if path == "/api/ipadmin/logout":
            auth.logout(self._cookie("cx_ip_sid"))
            return self._json({"ok": True}, 200, {
                "Set-Cookie": "cx_ip_sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
        cur = self._ip_admin_user()
        if not cur:
            return self._json({"ok": False, "error": "login_required", "message": "请先登录 IP 访问管理后台"}, 401)
        if cur.get("role") != "admin":
            return self._json({"ok": False, "error": "forbidden", "message": "仅管理员可以封禁/解禁 IP"}, 403)
        if cur.get("must_change"):
            return self._json({"ok": False, "error": "must_change_password", "message": "首次登录需先修改初始密码"}, 403)
        actor = str(cur.get("username") or "admin")
        target = str(body.get("ip") or "").strip()
        note = str(body.get("note") or "").strip()[:120]
        if path == "/api/ipadmin/visit/delete":
            try:
                vid = int(body.get("id") or 0)
                db.execute("DELETE FROM portal_visit WHERE id=?", (vid,))
                _audit(actor, "删除访问记录", f"记录#{vid}", ip=ip)
                return self._json({"ok": True, "id": vid})
            except Exception as exc:  # noqa: BLE001
                return self._json({"ok": False, "error": "db_error", "message": str(exc)}, 400)
        if path == "/api/ipadmin/visit/delete_ip":
            if not _valid_ip(target):
                return self._json({"ok": False, "error": "bad_ip", "message": "IP 地址格式不正确"})
            try:
                db.execute("DELETE FROM portal_visit WHERE ip=?", (target,))
                _audit(actor, "删除该 IP 的访问记录", target, ip=ip)
                return self._json({"ok": True, "ip": target})
            except Exception as exc:  # noqa: BLE001
                return self._json({"ok": False, "error": "db_error", "message": str(exc)}, 400)
        if path in ("/api/ipadmin/blacklist/add", "/api/ipadmin/ban"):
            res = blacklist_add(target, actor=actor, note=note)
            if res.get("ok"):
                _audit(actor, "IP 加入黑名单", target, ip=ip)
            return self._json(res)
        if path == "/api/ipadmin/blacklist/remove":
            res = blacklist_remove(target, actor=actor)
            if res.get("ok"):
                _audit(actor, "IP 移出黑名单", target, ip=ip)
            return self._json(res)
        if path in ("/api/ipadmin/whitelist/add",):
            res = whitelist_add(target, actor=actor, note=note)
            if res.get("ok"):
                _audit(actor, "IP 加入白名单", target, ip=ip)
            return self._json(res)
        if path == "/api/ipadmin/whitelist/remove":
            res = whitelist_remove(target, actor=actor)
            if res.get("ok"):
                _audit(actor, "IP 移出白名单", target, ip=ip)
            return self._json(res)
        if path == "/api/ipadmin/unban":
            res = manual_unban_ip(target, actor=actor)
            if res.get("ok"):
                _audit(actor, "IP 管理系统解禁", target, ip=ip)
            return self._json(res)
        return self._json({"error": "not_found"}, 404)

    def _admin_port_get(self, u):
        """后台端口：/ 重定向到 /admin；只提供 /admin 与 /api/admin/*。"""
        if self._exchange_gate_cookie(u):
            return
        if u.path in ("/", "/index.html"):
            self.send_response(302)
            self.send_header("Location", "/admin")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path == "/admin" or u.path.startswith("/api/admin/"):
            if not self._admin_gate():
                return
            if u.path == "/admin":
                return self._html((STATIC_DIR / "admin.html").read_bytes())
            return self._admin_get(u)
        return self._json({"error": "not_found", "message": "后台端口只提供 /admin 管理后台"}, 404)

    def _student_get(self, u):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        if u.path in ("/", "/index.html"):
            return self._html((STATIC_DIR / "index.html").read_bytes())
        if u.path == "/api/qr.png":
            return self._serve_qr(u)
        if u.path == "/api/lookup":
            # 必须输入学号/账号才能查——不提供「列出所有账号」的接口。
            # 带 view 权限的后台会话看完整信息；匿名学员端姓名脱敏、不回 uid，并签发 scope。
            q = parse_qs(u.query)
            cur = self._user()
            reveal = bool(cur and not cur.get("must_change") and auth.check_perm(cur, "view"))
            return self._json(_lookup((q.get("account") or [""])[0], reveal=reveal))
        if u.path == "/api/courses":
            kind, who = self._viewer()
            q = parse_qs(u.query)
            try:
                aid = int((q.get("account_id") or ["0"])[0])
            except (TypeError, ValueError):
                aid = 0
            if kind == "user" or (kind == "scope" and int(who) == aid):
                return self._json(_courses_payload(aid))
            return self._json({"error": "forbidden", "message": "需要后台查看权限或有效的查询凭证"}, 403)
        if u.path == "/api/chapters":
            kind, who = self._viewer()
            q = parse_qs(u.query)
            try:
                cref = int((q.get("course_ref") or ["0"])[0])
            except (TypeError, ValueError):
                cref = 0
            if kind == "user":
                return self._json(_chapters_payload(cref))
            if kind == "scope":
                course = CourseRepo.get(cref)
                if not course or int(course.get("account_id") or 0) != int(who):
                    return self._json({"error": "forbidden", "message": "该课程不属于本次查询的账号"}, 403)
                return self._json(_chapters_payload(cref))
            return self._json({"error": "forbidden", "message": "需要后台查看权限或有效的查询凭证"}, 403)
        if u.path == "/api/running":
            kind, who = self._viewer()
            if kind == "user":
                return self._json(_all_running_payload())
            if kind == "scope":
                refs = {c["id"] for c in CourseRepo.list_for_account(int(who))}
                return self._json(_all_running_payload(refs))
            return self._json([])
        if u.path == "/api/summary":
            return self._json(_summary())
        return self._json({"error": "not found"}, 404)

    # ---------------------------------------------------------- POST 路由
    def _post_rebuild(self, u):
        # 重刷是写操作：必须登录后台账号且具备 rebuild 权限；共享访问口令不算授权。
        cur = self._user()
        if not cur:
            return self._json({"error": "login_required", "message": "重刷需要先登录具备重刷权限的后台账号"}, 401)
        if cur.get("must_change") or not auth.check_perm(cur, "rebuild"):
            return self._json({"error": "forbidden", "message": "当前账号没有重刷权限"}, 403)
        q = parse_qs(u.query)
        try:
            cref = int((q.get("course_ref") or ["0"])[0])
        except (TypeError, ValueError):
            cref = 0
        return self._json(_rebuild(cref))

    def _student_post(self, u):
        if not self._auth():
            return self._json({"error": "unauthorized"}, 401)
        if u.path == "/api/refresh":
            kind, who = self._viewer()
            q = parse_qs(u.query)
            try:
                aid = int((q.get("account_id") or ["0"])[0])
            except (TypeError, ValueError):
                aid = 0
            if not (kind == "user" or (kind == "scope" and int(who) == aid)):
                return self._json({"error": "forbidden", "message": "需要后台查看权限或有效的查询凭证"}, 403)
            now = time.time()
            with _refresh_cd_lock:
                last = float(_refresh_last.get(aid, 0) or 0)
                if now - last < REFRESH_COOLDOWN:
                    remain = int(REFRESH_COOLDOWN - (now - last)) + 1
                    return self._json({"ok": False, "error": "rate_limited", "remain": remain,
                                       "message": f"刷新太频繁，请 {remain} 秒后再试"}, 429)
                _refresh_last[aid] = now
            res = _refresh(aid)
            if not res.get("ok"):
                # 没真正发起刷新（例如账号没有可用会话）不占用冷却
                with _refresh_cd_lock:
                    if _refresh_last.get(aid) == now:
                        _refresh_last.pop(aid, None)
            return self._json(res)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        role = self._role()
        if role == "notice":
            if u.path.startswith("/api/ipadmin/"):
                return self._ipadmin_post(u)
            return self._json({"error": "method_not_allowed"}, 405)
        if role == "order":
            return self._order_post(u)
        if role == "student":
            if not self._portal_rate_guard(u):
                return
            # 查课端口不接受后台写操作，也不提供重刷入口（重刷统一收进后台控制台）
            if u.path == "/api/rebuild" or u.path.startswith("/api/admin/"):
                return self._json({"error": "not_found"}, 404)
            return self._student_post(u)
        if role == "admin":
            if u.path != "/api/rebuild" and not u.path.startswith("/api/admin/"):
                return self._json({"error": "not_found", "message": "后台端口只提供 /api/admin/* 与 /api/rebuild"}, 404)
            if not self._admin_gate():
                return
            if u.path == "/api/rebuild":
                return self._post_rebuild(u)
            return self._admin_post(u)
        # ---- 单端口兼容模式 ----
        if u.path.startswith("/api/admin/"):
            if not self._admin_gate():
                return
            return self._admin_post(u)
        if u.path == "/api/rebuild":
            if not self._admin_gate():
                return
            return self._post_rebuild(u)
        return self._student_post(u)


def _change_port(new_port: int, new_admin_port: int | None = None,
                 new_notice_port: int | None = None,
                 new_order_port: int | None = None) -> dict:
    """后台改端口：存配置 → 停旧服务（查课 + 后台 + 封禁提示 + 自助下单）→ 在新端口重启。"""
    global _port, _admin_port, _notice_port, _order_port
    try:
        new_port = int(new_port)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_port"}
    if not (1024 <= new_port <= 65535):
        return {"ok": False, "error": "bad_port"}
    split = _admin_httpd is not None
    ap = int(new_admin_port) if new_admin_port is not None else (_admin_port if split else None)
    np = int(new_notice_port) if new_notice_port is not None else (
        _notice_port if _notice_httpd is not None else None)
    op = int(new_order_port) if new_order_port is not None else (
        _order_port if _order_httpd is not None else None)
    if ap is not None:
        if not (1024 <= ap <= 65535) or ap == new_port:
            return {"ok": False, "error": "bad_admin_port"}
    if np is not None:
        if not (1024 <= np <= 65535) or np == new_port or (ap is not None and np == ap):
            return {"ok": False, "error": "bad_notice_port"}
    if op is not None:
        if (not (1024 <= op <= 65535) or op == new_port
                or (ap is not None and op == ap) or (np is not None and op == np)):
            return {"ok": False, "error": "bad_order_port"}
    old_student, old_admin, old_notice, old_order = _httpd, _admin_httpd, _notice_httpd, _order_httpd
    old_ports = (int(_port), int(_admin_port), int(_notice_port), int(_order_port))

    def _do() -> None:
        global _port, _admin_port, _notice_port, _order_port
        time.sleep(0.6)
        for srv in (old_order, old_notice, old_admin, old_student):
            if srv is None:
                continue
            try:
                srv.shutdown()
                srv.server_close()   # shutdown 只停循环，server_close 才释放监听端口
            except Exception:  # noqa: BLE001
                logger.exception("old web server shutdown failed during port change")
        try:
            start(_host, int(new_port), _token, admin_port=ap, notice_port=np, order_port=op)
        except Exception:  # noqa: BLE001
            logger.exception("web server restart failed on new ports student=%s admin=%s notice=%s order=%s", new_port, ap, np, op)
            _log_event("ERROR", f"网页服务改端口失败，正在恢复旧端口 查课 {old_ports[0]} / 后台 {old_ports[1]}")
            # 回滚全局端口与配置，并按旧端口重启，避免“服务全下线但配置指向新端口”。
            _port, _admin_port, _notice_port, _order_port = old_ports
            try:
                ConfigRepo.set("web.port", str(old_ports[0]))
                ConfigRepo.set("web.admin_port", str(old_ports[1]))
                ConfigRepo.set("web.notice_port", str(old_ports[2]))
                ConfigRepo.set("web.order_port", str(old_ports[3]))
            except Exception:  # noqa: BLE001
                logger.exception("restore old port config failed")
            try:
                start(_host, old_ports[0], _token,
                      admin_port=old_ports[1] if old_admin is not None else None,
                      notice_port=old_ports[2] if old_notice is not None else None,
                      order_port=old_ports[3] if old_order is not None else None)
            except Exception:  # noqa: BLE001
                logger.exception("restore old web ports failed")

    # 先记录新端口到配置/全局变量，短暂 0.6s 内服务仍可用；_do 中失败会回滚。
    _port = new_port
    if ap is not None:
        _admin_port = ap
    if np is not None:
        _notice_port = np
    if op is not None:
        _order_port = op
    try:
        ConfigRepo.set("web.port", str(new_port))
        if ap is not None:
            ConfigRepo.set("web.admin_port", str(ap))
        if np is not None:
            ConfigRepo.set("web.notice_port", str(np))
        if op is not None:
            ConfigRepo.set("web.order_port", str(op))
    except Exception:  # noqa: BLE001
        pass
    threading.Thread(target=_do, daemon=True, name="web-port-restart").start()
    out = {"ok": True, "port": int(new_port), "note": "服务将在新端口重启"}
    if ap is not None:
        out["admin_port"] = ap
    if np is not None:
        out["notice_port"] = np
    if op is not None:
        out["order_port"] = op
    return out



def _make_server(host: str, port: int, role: str) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, int(port)), Handler)
    srv.portal_role = role  # 供 Handler._role() 区分查课端口 / 后台端口 / 封禁提示端口
    return srv


def _close_quiet(servers: tuple) -> None:
    for srv in servers:
        if srv is None:
            continue
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def start(host: str = "127.0.0.1", port: int = 8600,
          token: str = "", admin_port: int | None = None,
          notice_port: int | None = None,
          order_port: int | None = None) -> ThreadingHTTPServer:
    """启动网页服务。

    - ``admin_port`` 不为 None：**多端口模式**：
      * 查课端口（学员页，无口令，记录访问 IP）；
      * 后台端口（/admin + /api/admin/*，账号登录 + 可选口令门槛）；
      * 封禁提示端口（``notice_port``；``None`` 时随机分配一个空闲端口，桌面端/CLI 默认 8602）：
        被**永久封禁**的 IP 访问查课端口会被 302 到这里；
      * 自助下单端口（``order_port``；``None`` 时随机分配一个空闲端口，桌面端/CLI 默认 8888）：
        只提供自助下单页与 /api/order/*，仅学习通账号密码登录、只同步课程列表，订单须后台审核。
      返回查课端口的 httpd；其余端口用 :func:`get_admin_port` / :func:`get_notice_port` / :func:`get_order_port` 读取。
    - ``admin_port`` 为 None：单端口兼容模式（旧调用 / 测试），同一端口提供学员/后台路由，不启动提示/下单端口。
    - 默认只监听回环地址；监听非回环地址且未给口令时强制生成随机口令（仅用于保护后台端口）。
    """
    global _token, _httpd, _admin_httpd, _notice_httpd, _order_httpd
    global _host, _port, _admin_port, _notice_port, _order_port
    global _bootstrap_password, _started_at
    host = (host or "").strip() or "127.0.0.1"
    token = (token or "").strip()
    if not token and not _is_loopback(host):
        token = secrets.token_urlsafe(18)      # 内网监听时后台端口不接受空口令（查课端口不受影响）
    _setup_logging()
    _ensure_visit_table()
    _rate_limit_reset()
    _load_manual_bans()
    _order_rate_reset()
    _token = token
    _host = host
    # 初始管理员密码只从返回值取一次；auth 内部不再保留副本，重启服务不会重复提示旧密码
    _bootstrap_password = auth.ensure_schema() or ""

    if admin_port is not None:
        ap_req = int(admin_port)
        np_req = int(notice_port) if notice_port is not None else 0
        op_req = int(order_port) if order_port is not None else 0
        if ap_req == int(port) and port != 0:
            raise ValueError("查课端口与后台端口不能相同")
        if np_req and (np_req == ap_req or (port != 0 and np_req == int(port))):
            raise ValueError("封禁提示端口不能与查课/后台端口相同")
        servers: list = []
        try:
            student = _make_server(host, port, "student")
            servers.append(student)
            _httpd = student
            _port = int(student.server_address[1])
            admin = _make_server(host, ap_req, "admin")
            servers.append(admin)
            _admin_httpd = admin
            _admin_port = int(admin.server_address[1])
            if _admin_port == _port:                          # port=0 且随机端口撞车（极低概率）时换一个
                _close_quiet((admin,))
                servers.remove(admin)
                admin = _make_server(host, 0, "admin")
                servers.append(admin)
                _admin_httpd = admin
                _admin_port = int(admin.server_address[1])
            if np_req and np_req in (_port, _admin_port):
                raise ValueError("封禁提示端口不能与查课/后台端口相同")
            notice = _make_server(host, np_req, "notice")
            servers.append(notice)
            _notice_httpd = notice
            _notice_port = int(notice.server_address[1])
            if _notice_port in (_port, _admin_port):          # 随机端口撞车（极低概率）时换一个
                _close_quiet((notice,))
                servers.remove(notice)
                notice = _make_server(host, 0, "notice")
                servers.append(notice)
                _notice_httpd = notice
                _notice_port = int(notice.server_address[1])
            _order_httpd = None   # 自助下单已拆为独立服务（app.orders.server），查课服务不再监听
        except Exception:
            _close_quiet(tuple(servers))
            _httpd = None
            _admin_httpd = None
            _notice_httpd = None
            _order_httpd = None
            raise
        _started_at = time.time()
        threading.Thread(target=student.serve_forever, daemon=True, name="web-student").start()
        threading.Thread(target=admin.serve_forever, daemon=True, name="web-admin").start()
        threading.Thread(target=notice.serve_forever, daemon=True, name="web-notice").start()
        logger.info("web server started (multi-port): student=%s:%s admin=%s:%s notice=%s:%s token=%s admin_enabled=%s",
                    host, _port, host, _admin_port, host, _notice_port,
                    "set" if token else "none", _admin_enabled())
        return student

    httpd = _make_server(host, port, "both")
    _httpd = httpd
    _admin_httpd = None
    _notice_httpd = None
    _order_httpd = None
    _port = int(httpd.server_address[1])      # port=0 时记录实际分配的端口
    _started_at = time.time()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    logger.info("web server started (single-port): host=%s port=%s token=%s admin_enabled=%s",
                host, _port, "set" if token else "none(loopback only)", _admin_enabled())
    return httpd


def get_token() -> str:
    """当前生效的后台访问口令（非回环监听即使传空也会自动生成）。"""
    return _token


def get_admin_port() -> int:
    """后台端口；单端口兼容模式下等于查课端口。"""
    return int(_admin_port) if _admin_httpd is not None else int(_port)


def get_notice_port() -> int:
    """黑名单提示页面端口；单端口兼容模式未启动时返回 0。"""
    return int(_notice_port) if _notice_httpd is not None else 0


def get_order_port() -> int:
    """兼容旧调用：自助下单已独立到 app.orders.server，查课服务不再提供下单端口（返回 0）。"""
    return 0


def is_split() -> bool:
    return _admin_httpd is not None


def get_bootstrap_password() -> str:
    global _bootstrap_password
    value = _bootstrap_password
    _bootstrap_password = ""
    return value


def is_running() -> bool:
    return (_httpd is not None or _admin_httpd is not None or _notice_httpd is not None
            or _order_httpd is not None)


def stop_current() -> None:
    global _httpd, _admin_httpd, _notice_httpd, _order_httpd
    servers = (_order_httpd, _notice_httpd, _admin_httpd, _httpd)
    _httpd = None
    _admin_httpd = None
    _notice_httpd = None
    _order_httpd = None
    for srv in servers:
        if srv is None:
            continue
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def main() -> None:
    from ..core import db  # noqa: PLC0415

    from .. import paths  # noqa: PLC0415

    p = argparse.ArgumentParser(description="CxStudy 内网查课系统")
    p.add_argument("--host", default="127.0.0.1",
                   help="监听地址（默认 127.0.0.1 仅本机；0.0.0.0 表示内网可访问）")
    p.add_argument("--port", type=int, default=8600, help="查课端口（学员页，无口令，记录访问 IP）")
    p.add_argument("--admin-port", type=int, default=8601, help="后台端口（/admin，账号登录 + 可选口令）")
    p.add_argument("--notice-port", type=int, default=8602,
                   help="黑名单提示页面端口（被列入黑名单的 IP 访问查课端口会 302 跳转到此端口）")
    p.add_argument("--token", default="", help="后台访问口令（非回环监听且不填时自动生成；查课端口不需要）")
    p.add_argument("--db", default="", help="cxstudy.db 路径（默认 data/cxstudy.db）")
    args = p.parse_args()

    if args.db:
        db.init_db(args.db)
    else:
        paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
        db.init_db(paths.DB_PATH)

    httpd = start(args.host, args.port, args.token, admin_port=args.admin_port, notice_port=args.notice_port)
    effective_token = get_token()
    bootstrap = get_bootstrap_password()
    show_host = args.host if args.host not in ("0.0.0.0", "") else "本机内网IP"
    print(f"查课页（学员端，无需口令）：http://{show_host}:{get_port()}/")
    admin_url = f"http://{show_host}:{get_admin_port()}/admin"
    if effective_token and _admin_require_token():
        admin_url += f"?token={effective_token}"
    print(f"后台管理（账号登录）：{admin_url}")
    print(f"黑名单提示页端口：{get_notice_port()}（被列入黑名单的 IP 访问查课端口会自动跳转到此端口）")
    if effective_token and effective_token != args.token:
        print("已为非回环监听自动生成后台访问口令（仅保护后台端口，查课页不受影响）。")
    if bootstrap:
        print(f"首次后台管理员：admin，初始密码：{bootstrap}（请登录后立即修改）")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        stop_current()


def get_port() -> int:
    return int(_port)


if __name__ == "__main__":
    main()
