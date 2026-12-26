# -*- coding: utf-8 -*-
"""账号与会话管理。

- ``AccountSession``：一个账号 = 一份 HttpClient + 一份 ChaoxingAPI；
  Cookie 来自数据库（AES 解密），登录时由内置浏览器回填。
- ``AccountManager``：账号级 CRUD、会话校验、保活。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import threading
import time
import shutil

from .. import paths
from ..constants import AccountState
from ..core.bus import EV_ACCOUNT, EV_ERROR, bus, emit_log
from ..core.http import HttpClient
from ..core.repo import AccountRepo, ConfigRepo
from .chaoxing_api import ChaoxingAPI

MODULE = "account"


def _invalidate_browser(uid: str) -> None:
    """Cookie 更新后让 CDP 浏览器实例丢掉旧会话，下次按新 Cookie 重建。

    runner 按 uid 缓存到进程退出，且 ensure() 不重灌 Cookie——不主动作废的
    话，重新登录后页面任务会一直用旧 Cookie 跑到进程结束。
    page_runner 侧同理：清掉 _cx_seeded 标记才会重新补种 Cookie。
    """
    try:
        from ..browser.cdp_runner import close_for

        close_for(uid)
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    try:
        from ..browser.page_runner import PageRunnerService

        inst = getattr(PageRunnerService, "_instance", None)
        if inst is not None:
            inst.invalidate_seeds(uid)
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)


class AccountSession:
    """运行时账号上下文（不落库）。"""

    def __init__(self, record: dict):
        self.record = record
        self.account_id: int = int(record["id"])
        self.uid: str = record["uid"]
        self.state: str = record.get("state") or AccountState.NEED_LOGIN.value
        self._lock = threading.Lock()
        self._state_lock = threading.RLock()
        ua = ConfigRepo.get("browser.ua") or ""
        # 脏配置值（"3次"/"3.5"）不能让 AccountSession 构造炸掉——那会
        # 连坐 load_all/verify_all，所有账号都不可用。
        try:
            retries = int(float(ConfigRepo.get("study.retry_times", "3") or 3))
        except (TypeError, ValueError):
            retries = 3
        self.client = HttpClient(
            cookies=record.get("cookies") or {},
            ua=ua or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            retries=max(0, min(10, retries)),
            # 同步/查询是只读批量请求，间隔压得很低；真正的防封节奏在页面模式里
            jitter=(0.12, 0.3),
        )
        self.api = ChaoxingAPI(self.client)
        self.fail_streak = 0            # 连续失败数，用于熔断
        self.last_active = time.time()

    # ---------------------------------------------------------- 状态
    def set_state(self, state: str, note: str | None = None) -> None:
        with self._state_lock:
            self.state = state
            AccountRepo.set_state(self.account_id, state, note)
        bus.emit(EV_ACCOUNT, {"account_id": self.account_id, "uid": self.uid,
                              "state": state, "note": note})

    def as_dict(self) -> dict:
        d = dict(self.record)
        d.update({"state": self.state, "fail_streak": self.fail_streak,
                  "nick": (self.record.get("extra") or {}).get("name", "")})
        return d

    # ---------------------------------------------------------- Cookie
    def update_cookies(self, cookies: dict, storage: dict | None = None) -> None:
        """内置浏览器抓到的 Cookie 回填到会话 + 数据库。"""
        with self._lock:
            self.client.set_cookies(cookies, clear=True)
            AccountRepo.upsert(
                uid=self.uid,
                phone=self.record.get("phone", ""),
                remark=self.record.get("remark", ""),
                cookies=cookies,
                storage=storage or self.record.get("storage") or {},
                state=AccountState.ONLINE.value,
            )
            self.record["cookies"] = cookies
            if storage:
                self.record["storage"] = storage
        _invalidate_browser(self.uid)
        emit_log("INFO", MODULE, f"Cookie 已更新（{len(cookies)} 条）", self.account_id)

    def cookies(self) -> dict:
        return self.client.cookies_dict()

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

    # ---------------------------------------------------------- 校验 / 保活
    def verify(self) -> bool:
        info = self.api.check_session()
        if info.get("ok"):
            with self._state_lock:
                self.fail_streak = 0
                # 保活/会话校验不能把风控熔断（risk）或管理员禁用（disabled）
                # 的房间状态洗回 online；只有登录失效类状态可以恢复为在线。
                if self.state in (AccountState.RISK.value, AccountState.DISABLED.value):
                    return True
                self.set_state(AccountState.ONLINE.value)
            if info.get("name") and not (self.record.get("extra") or {}).get("name"):
                extra = dict(self.record.get("extra") or {})
                extra["name"] = info["name"]
                AccountRepo.upsert(uid=self.uid, cookies=self.cookies(), extra=extra,
                                   state=AccountState.ONLINE.value)
                self.record["extra"] = extra
            return True
        if info.get("reason") == "request_error":
            # 网络/服务端故障是暂时性的，不能伪装成“请重新登录”。
            return False
        with self._state_lock:
            if self.state in (AccountState.RISK.value, AccountState.DISABLED.value):
                return False
            self.set_state(AccountState.NEED_LOGIN.value, "会话失效，请重新登录")
        return False

    def keep_alive(self) -> bool:
        self.last_active = time.time()
        return self.verify()

    def note_failure(self, message: str = "") -> int:
        """记录一次失败；返回当前连续失败次数（供熔断判断）。"""
        with self._state_lock:
            self.fail_streak += 1
            streak = self.fail_streak
        emit_log("WARN", MODULE, f"失败计数 {streak}：{message}", self.account_id)
        return streak

    def reset_failures(self) -> None:
        with self._state_lock:
            self.fail_streak = 0


class AccountManager:
    """账号集合管理器：进程内单例使用。"""

    def __init__(self) -> None:
        self._sessions: dict[int, AccountSession] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------- 加载
    def load_all(self) -> list[AccountSession]:
        sessions = []
        for rec in AccountRepo.list_all():
            with self._lock:
                s = self._sessions.get(int(rec["id"]))
                if s is None:
                    s = AccountSession(rec)
                    self._sessions[int(rec["id"])] = s
                else:
                    s.record = rec
            sessions.append(s)
        return sessions

    def get(self, account_id: int) -> AccountSession | None:
        with self._lock:
            s = self._sessions.get(int(account_id))
            if s is not None:
                return s
        rec = AccountRepo.get(account_id)
        if not rec:
            return None
        s = AccountSession(rec)
        with self._lock:
            # 双检：并发首建时后到者复用先到者的会话，把多造的那个
            # HttpClient 关掉（否则连接池泄漏）。
            existing = self._sessions.get(int(account_id))
            if existing is not None:
                try:
                    s.client.close()
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)
                return existing
            self._sessions[int(account_id)] = s
        return s

    def worker_session(self, account_id: int) -> AccountSession | None:
        """为 Web/后台工作线程创建独立会话，避免共享 requests.Session。"""
        rec = AccountRepo.get(int(account_id))
        return AccountSession(rec) if rec else None

    def register_cookies(self, uid: str, cookies: dict, storage: dict | None = None,
                         phone: str = "", remark: str = "") -> AccountSession:
        """内置浏览器登录成功后调用：落库 → 建会话 → 校验 → 返回。"""
        account_id = AccountRepo.upsert(
            uid=uid, phone=phone, remark=remark, cookies=cookies,
            storage=storage or {}, state=AccountState.ONLINE.value,
        )
        rec = AccountRepo.get(account_id)
        s = AccountSession(rec)
        with self._lock:
            self._sessions[account_id] = s
        _invalidate_browser(uid)
        if not s.verify():
            emit_log("WARN", MODULE, "Cookie 写入完成但会话校验未通过", account_id)
        return s

    # ---------------------------------------------------------- 账号密码登录
    def login_with_password(self, phone: str, password: str, remark: str = "") -> dict:
        """直接账号密码登录（不走内置浏览器）。

        返回 ``{"ok": bool, "message": str, "session": AccountSession|None,
        "need_captcha": bool}``。
        """
        from .login import PasswordLogin
        from ..core.crypto import box

        res = PasswordLogin().login(phone, password)
        if not res.ok:
            emit_log("WARN", MODULE, f"账号密码登录失败：{res.message}")
            return {"ok": False, "message": res.message,
                    "need_captcha": res.need_captcha, "session": None}

        extra = {
            "name": res.realname,
            "uname": res.uname,
            "schoolid": res.schoolid,
            "login": "password",
            "phone": res.phone,
            # 加密存密码：供「重登」自动登录（扫码登录的没密码，走登录框）
            "pwd_enc": box().encrypt(password),
        }
        account_id = AccountRepo.upsert(
            uid=res.uid, phone=res.phone or phone,
            remark=remark or res.realname or phone,
            cookies=res.cookies, storage={}, state=AccountState.ONLINE.value,
            extra=extra,
        )
        rec = AccountRepo.get(account_id)
        session = AccountSession(rec)
        with self._lock:
            self._sessions[account_id] = session
        _invalidate_browser(res.uid)
        ok = session.verify()
        emit_log("INFO", MODULE,
                 f"账号密码登录成功：{res.realname or phone}（uid={res.uid}）"
                 + ("" if ok else "，但会话校验未通过"))
        return {"ok": True, "message": res.message, "need_captcha": False,
                "session": session, "verify": ok}

    def relogin(self, account_id: int) -> dict:
        """用保存的账号密码自动重登；扫码登录的没存密码，返回 no_password 让 UI 开登录框。"""
        from ..core.crypto import box  # noqa: PLC0415
        acc = AccountRepo.get(int(account_id))
        if not acc:
            return {"ok": False, "reason": "not_found"}
        extra = acc.get("extra") or {}
        pwd_enc = str(extra.get("pwd_enc") or "")
        if not pwd_enc:
            return {"ok": False, "reason": "no_password"}
        try:
            pwd = box().decrypt(pwd_enc)
        except Exception:
            return {"ok": False, "reason": "decrypt_failed"}
        phone = str(extra.get("phone") or acc.get("phone") or "")
        return self.login_with_password(phone, pwd, remark=acc.get("remark") or "")

    def remove(self, account_id: int) -> None:
        with self._lock:
            s = self._sessions.pop(int(account_id), None)
        if s:
            # Stop cached CDP browsers before deleting the database row. Their
            # temporary profiles contain this account's cookies.
            _invalidate_browser(s.uid)
            s.client.close()
            shutil.rmtree(paths.profile_dir(s.uid), ignore_errors=True)
        AccountRepo.delete(account_id)

    def verify_all(self) -> dict[int, bool]:
        out = {}
        for s in self.load_all():
            try:
                out[s.account_id] = s.verify()
            except Exception as exc:
                emit_log("ERROR", MODULE, f"会话校验异常: {exc}", s.account_id)
                bus.emit(EV_ERROR, {"account_id": s.account_id, "error": str(exc)})
                out[s.account_id] = False
        return out

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.client.close()


account_manager = AccountManager()
