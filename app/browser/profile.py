# -*- coding: utf-8 -*-
"""浏览器 Profile 管理：每个账号一份物理隔离的会话。

QtWebEngine 的 ``QWebEngineProfile`` 决定 Cookie / Cache / LocalStorage 落盘位置，
所以「一个账号 = 一个 Profile 目录 = 一份独立会话」，这是多账号不串号的根本保证。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import shutil

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineUrlRequestInterceptor

from .. import paths
from ..constants import DESKTOP_UA
from ..core.repo import ConfigRepo

#: 一次性 Profile 回收池：ephemeral_profile 每次 new 一个 QWebEngineProfile，
#: 不登记回收会一直占内存；统一挂在这里，close_all/clear_all 时 deleteLater。
_EPHEMERAL_PROFILES: list = []


def seed_profile_cookies(profile: QWebEngineProfile, cookies: dict) -> int:
    """把账号 Cookie 灌进 Profile。

    这一步是**必须**的：账号密码登录只写数据库，不会自动出现在浏览器 Profile 里，
    导致页面模式打开章节时是未登录状态 → 学习通返回错误页 → ``loadFinished(False)``
    （表现就是日志里的「页面加载失败」）。返回**提交写入**的条数——
    setCookie 异步入库、单条失败仅记 DEBUG 日志，实际成功条数不可知。
    """
    if not cookies or profile is None:
        return 0
    store = profile.cookieStore()
    count = 0
    for name, value in cookies.items():
        if value is None:
            continue
        try:
            cookie = QNetworkCookie(str(name).encode(), str(value).encode())
            cookie.setDomain(".chaoxing.com")
            cookie.setPath("/")
            # setCookie 是异步入库：带回调的重载能拿到写入结果，
            # 失败静默会让极端时序下首个导航没带上 Cookie、落到登录页。
            try:
                from PySide6.QtCore import QUrl

                store.setCookie(cookie, QUrl(), _cookie_set_callback(name))
            except (TypeError, RuntimeError):
                store.setCookie(cookie)   # 旧重载无回调
            count += 1
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True); continue
    # 主动排一次异步队列，降低「灌完立刻 load」的竞态窗口
    try:
        store.loadAllCookies()
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    return count


def _cookie_set_callback(name: str):
    def _cb(ok: bool) -> None:
        if not ok:
            try:
                from ..core.bus import emit_log

                emit_log("DEBUG", "browser", f"Cookie 写入被拒绝：{name}")
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
    return _cb


class RiskNotifyInterceptor(QWebEngineUrlRequestInterceptor):
    """吞掉学习通的风控弹窗请求。

    学习通会在 ``detect.chaoxing.com/api/monitor_temp`` 上调 alert()：
    「您的账号于 xx:xx 在一台谷歌内核浏览器设备登入章节页面…」
    alert 会挂起页面 JS（我们的注入脚本跟着停摆），而且每次进章节都弹一次。
    这里直接 block 掉这类「只上报、不影响学习」的监控请求。
    """

    PATTERNS = ("detect.chaoxing.com", "/api/monitor_temp")

    def interceptRequest(self, info) -> None:  # noqa: N802 (Qt 虚函数)
        try:
            url = info.requestUrl().toString()
        except Exception:
            return
        for pattern in self.PATTERNS:
            if pattern in url:
                info.block(True)
                return


class ProfileManager(QObject):
    """Profile 缓存池。所有方法必须在 GUI 主线程调用。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._profiles: dict[str, QWebEngineProfile] = {}
        self._interceptors: dict[str, RiskNotifyInterceptor] = {}

    def profile_for(self, account_uid: str) -> QWebEngineProfile:
        key = account_uid or "anonymous"
        if key in self._profiles:
            return self._profiles[key]
        storage = paths.profile_dir(key)
        profile = QWebEngineProfile(key, self)
        profile.setPersistentStoragePath(str(storage / "storage"))
        profile.setCachePath(str(storage / "cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        profile.setHttpUserAgent(ConfigRepo.get("browser.ua") or DESKTOP_UA)
        profile.setHttpAcceptLanguage("zh-CN,zh;q=0.9")
        # 关掉明显可被识别的自动化特征
        profile.setHttpCacheType(QWebEngineProfile.DiskHttpCache)
        # 屏蔽风控弹窗上报（否则每次进章节都会被 alert 打断）
        # 注意：拦截器对每个请求都会回调，曾怀疑它引起栈溢出，先做成可关闭
        if ConfigRepo.get("browser.block_risk_notify", "1") == "1":
            interceptor = RiskNotifyInterceptor(profile)
            profile.setUrlRequestInterceptor(interceptor)
            self._interceptors[key] = interceptor  # 必须保活，否则被回收后拦截失效
        self._profiles[key] = profile
        return profile

    def ephemeral_profile(self) -> QWebEngineProfile:
        """一次性 Profile：用于不落盘的临时校验。"""
        profile = QWebEngineProfile(self)
        _EPHEMERAL_PROFILES.append(profile)   # 保活并登记，close_all 时统一回收
        return profile

    def drop(self, account_uid: str) -> None:
        profile = self._profiles.pop(account_uid, None)
        # 拦截器也要清：留着会随字典保活泄漏，Profile 废弃后拦截也没意义
        self._interceptors.pop(account_uid, None)
        if profile is not None:
            try:
                profile.deleteLater()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    def purge(self, account_uid: str) -> None:
        """Drop a profile and best-effort delete its on-disk login state."""
        storage = paths.profile_dir(account_uid)
        self.drop(account_uid)

        def _remove() -> None:
            try:
                shutil.rmtree(storage, ignore_errors=False)
            except FileNotFoundError:
                pass
            except OSError:
                # A live QtWebEngine process can keep files open briefly. The
                # next startup orphan sweep will retry.
                pass

        QTimer.singleShot(250, _remove)

    def clear_all(self) -> None:
        for key in list(self._profiles):
            self.drop(key)
        drain_ephemeral_profiles()


def drain_ephemeral_profiles() -> None:
    """回收所有一次性 Profile（close_all/clear_all 时调用）。"""
    while _EPHEMERAL_PROFILES:
        profile = _EPHEMERAL_PROFILES.pop()
        try:
            profile.deleteLater()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)


def close_all() -> None:
    """退出清理：回收常驻与一次性 Profile。"""
    profile_manager.clear_all()


profile_manager = ProfileManager()
