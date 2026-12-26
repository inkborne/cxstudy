"""IP 访问控制：令牌桶限速、自动封禁、黑名单/白名单与手动封禁。

从 http_server.py 拆出的独立模块（P1 可维护性）；http_server 通过 re-export 保持原有公有/测试接口不变。
"""
from __future__ import annotations

import ipaddress
import logging
import threading
import time

from ..core import db

logger = logging.getLogger("cxstudy.web")


def _emit_event(level: str, message: str, account_id=None) -> None:
    try:
        from ..core.bus import emit_log
        emit_log(level, "web", message, account_id)
    except Exception:
        logger.log(logging.WARNING if level in ("WARN", "ERROR") else logging.INFO, "%s: %s", level, message)


def _push_security_notify(title: str, desp: str) -> None:
    try:
        from ..core.notify import notify_event
        notify_event("security", title, desp)
    except Exception:
        logger.debug("notify security event failed", exc_info=True)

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
        _emit_event("WARN" if action.endswith("_add") else "INFO", _logmsg)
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
        _emit_event("WARN", f"管理员 {actor} 手动封禁 IP {target}：{scope}")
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
        _emit_event("INFO", f"管理员 {actor} 手动解禁 IP {target}" + ("" if was_banned else "（该 IP 当时未被封禁）"))
    except Exception:  # noqa: BLE001
        logger.exception("record manual unban failed")
    logger.info("manual ip unban: ip=%s by=%s was_banned=%s", target, actor, was_banned)
    return {"ok": True, "ip": target, "was_banned": was_banned}


