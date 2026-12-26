# -*- coding: utf-8 -*-
"""内置登录窗：加载学习通官方登录页，由用户确认后提取会话。

支持密码、扫码、滑块等全部官方交互——因为这就是真浏览器，不做任何注入式劫持。

修过的两个坑：
1. **Profile 必须显式塞给 page**：``QWebEngineView()`` 默认挂在 ``defaultProfile()`` 上，
   如果只建了独立 profile 却没 ``setPage``，Cookie 提取监听的和页面实际用的不是同一个
   profile（表现为窗口白屏 + 抓不到 Cookie）；
2. **加载失败要说话**：``loadFinished(False)`` 时给出重试入口，而不是干瞪着一个黑框。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import base64
import json
import re

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..constants import PASSPORT_URL
from ..ui.anim import MotionButton
from ..core.bus import emit_log

MODULE = "browser"


def uid_from_cookies(cookies: dict) -> str:
    """从普通 UID Cookie 或登录令牌中恢复用户 ID。"""
    for key in ("_uid", "UID", "uid", "puid"):
        value = str((cookies or {}).get(key) or "").strip()
        if value.isdigit():
            return value

    token = str((cookies or {}).get("p_auth_token") or "")
    parts = token.split(".")
    if len(parts) >= 2:
        try:
            raw = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(raw).decode("utf-8"))
            uid = str(payload.get("uid") or "").strip()
            if uid.isdigit():
                return uid
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

    stash = str((cookies or {}).get("DSSTASH_LOG") or "")
    match = re.search(r"(?:^|[-_])US_(\d+)(?:[-_]|$)", stash)
    return match.group(1) if match else ""


def parse_page_login_state(raw: str) -> dict:
    """解析页面 localStorage、visible cookies 和登录全局变量。"""
    try:
        data = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return {"storage": {"_raw": str(raw)[:2000]}, "cookies": {}, "globals": {}}
    if not isinstance(data, dict):
        data = {}
    return {
        "storage": data.get("storage") if isinstance(data.get("storage"), dict) else {},
        "cookies": data.get("cookies") if isinstance(data.get("cookies"), dict) else {},
        "globals": data.get("globals") if isinstance(data.get("globals"), dict) else {},
    }


class LoginDialog(QDialog):
    """独立登录窗口。成功后 ``logged_in`` 携带 {uid, cookies, storage}。"""

    logged_in = Signal(dict)

    #: 身份类 Cookie：基线里的旧值绝不带出 payload，防止新旧账号串号。
    #: DSSTASH_LOG 内含 US_<uid>（uid_from_cookies 会从中提取 uid），
    #: 同样不能把旧账号的值带出去。
    _IDENTITY_KEYS = ("_uid", "UID", "uid", "puid", "vc", "uf", "fid",
                      "DSSTASH_LOG")

    def __init__(self, profile: QWebEngineProfile, parent=None):
        super().__init__(parent)
        self.setWindowTitle("登录学习通（扫码 / 滑块 / 密码均可）")
        self.resize(1080, 780)
        self.profile = profile
        self._cookies: dict[str, str] = {}
        self._cookies_scoped: dict[tuple, str] = {}   # (name, domain) → value
        self._baseline: dict[str, str] = {}   # loadAllCookies 历史基线（分三次拍）
        self._baseline_scoped: dict[tuple, str] = {}
        self._captured = False
        self._loaded_once = False
        self._pending_extract = False
        self._poll_kicked = False
        self._page_state: dict = {}
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 6, 8, 6)
        self.tip = QLabel(
            "在下方页面完成登录（密码 / 扫码 / 滑块），完成后点击右侧按钮提取会话。")
        self.tip.setStyleSheet("color:#8a8f99;")
        self.tip.setWordWrap(True)
        self.btn_retry = MotionButton("重新加载")
        self.btn_retry.setObjectName("ghost")
        self.btn_retry.clicked.connect(self.reload_page)
        self.btn_retry.hide()
        self.btn_done = MotionButton("我已登录，提取会话")
        self.btn_done.setObjectName("primary")
        self.btn_done.clicked.connect(self._extract_and_finish)
        bar.addWidget(self.tip, 1)
        bar.addWidget(self.btn_retry)
        bar.addWidget(self.btn_done)
        layout.addLayout(bar)

        # 关键：自己建 page 并绑定到独立 profile，再交给 view
        self.page = QWebEnginePage(profile, self)
        settings = self.page.settings()
        for attr in (
            QWebEngineSettings.WebAttribute.JavascriptEnabled,
            QWebEngineSettings.WebAttribute.LocalStorageEnabled,
            QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows,
            QWebEngineSettings.WebAttribute.PluginsEnabled,
        ):
            try:
                settings.setAttribute(attr, True)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        self.page.loadFinished.connect(self._on_load_finished)

        self.view = QWebEngineView(self)
        self.view.setPage(self.page)
        layout.addWidget(self.view, 1)

        # Cookie 收集：监听的就是页面实际在用的 profile
        store = profile.cookieStore()
        store.cookieAdded.connect(self._on_cookie)
        store.loadAllCookies()
        # 基线快照：loadAllCookies 会把 Profile 全部历史 Cookie 异步回放进
        # _cookies。稍后拍基线，之后只信任「与基线不同」的新增/变更 Cookie，
        # 否则没登录点提取会拿旧账号的 _uid 误判登录成功（串号）。
        # 分三次拍（400/900/1400ms）：回放可能慢于单次固定延迟，漏拍的旧
        # Cookie 会被当成「本次新增」；三次都远早于用户可能完成的登录动作，
        # 不会吞掉真正的新 Cookie。
        for delay in (400, 900, 1400):
            QTimer.singleShot(delay, self._snapshot_baseline)
        self.page.urlChanged.connect(self._on_url)

        self.reload_page()

    # ---------------------------------------------------------- Cookie
    def _snapshot_baseline(self) -> None:
        if self._captured or self._pending_extract:
            return
        self._baseline = dict(self._cookies)
        self._baseline_scoped = dict(self._cookies_scoped)

    def _delta_cookies(self) -> dict[str, str]:
        """本次会话新增或变更的 Cookie（与基线做差集）。

        name→value 维度 + (name,domain) 维度取并集：同名跨域 Cookie 会在
        name 维度互相覆盖，scoped 维度补上漏网的变更。
        """
        out = {k: v for k, v in self._cookies.items()
               if self._baseline.get(k) != v}
        scoped = getattr(self, "_cookies_scoped", None) or {}
        base_scoped = getattr(self, "_baseline_scoped", None) or {}
        for (name, _domain), value in scoped.items():
            if base_scoped.get((name, _domain)) != value:
                out.setdefault(name, value)
        return out

    def _payload_cookies(self) -> dict[str, str]:
        """带出的会话 Cookie：页面可见优先，HttpOnly 用差集补充。

        基线里的身份类 Cookie（_uid/uf/vc 等）若没在本次会话里重新签发，
        一律不带出——那是旧账号的残留，混进 payload 会串号。
        """
        out = {k: v for k, v in self._baseline.items()
               if k not in self._IDENTITY_KEYS}
        out.update(self._page_state.get("cookies") or {})
        out.update(self._delta_cookies())
        return out

    def _on_cookie(self, cookie) -> None:
        try:
            name = bytes(cookie.name()).decode("utf-8", "ignore")
            value = bytes(cookie.value()).decode("utf-8", "ignore")
            domain = str(cookie.domain() or "")
        except Exception:
            name, value, domain = (str(cookie.name()), str(cookie.value()),
                                  str(cookie.domain() or ""))
        if not name:
            return
        # 同名 Cookie（UID/_uid 在 .chaoxing.com 与 passport 域）会互相覆盖，
        # delta/uid 判定被带偏。按 name+domain 独立保存；name→value 仍保留
        # 一份给 uid_from_cookies 用（它按名字查），跨域覆盖时以**最后签发**为准。
        self._cookies[name] = value
        self._cookies_scoped[(name, domain)] = value

    # ---------------------------------------------------------- 页面状态
    def reload_page(self) -> None:
        self.tip.setText("正在加载学习通登录页…")
        self.btn_retry.hide()
        self._loaded_once = False
        self.page.load(QUrl(PASSPORT_URL))

    def _on_load_finished(self, ok: bool) -> None:
        if ok:
            self._loaded_once = True
            self.tip.setText(
                "登录页已加载。完成登录后点击「我已登录，提取会话」；"
                "若长时间空白，点「重新加载」。")
            self.btn_retry.hide()
        else:
            self.tip.setText(
                "登录页加载失败（可能被网络/代理/安全软件拦截）。"
                "可以点「重新加载」重试，或关闭本窗口改用「账号密码登录」。"
            )
            self.btn_retry.show()
            emit_log("WARN", MODULE, "内置浏览器加载学习通登录页失败")

    # ---------------------------------------------------------- 跳转判定
    def _on_url(self, url: QUrl) -> None:
        link = url.toString()
        if self._captured:
            return
        if ("i.mooc.chaoxing.com" in link
                or "mooc2-ans.chaoxing.com/mooc2-ans" in link
                or "mooc1.chaoxing.com" in link):
            # 不根据 URL 自动提交：旧 Profile、SSO 或历史 Cookie 都可能让页面
            # 在用户尚未扫码时提前跳到学习通。必须由用户明确点击按钮。
            if not self._pending_extract:
                self.tip.setText("页面已跳转。若确认登录完成，请点击「我已登录，提取会话」。")

    # ---------------------------------------------------------- 提取
    def _extract_and_finish(self) -> None:
        if self._captured or self._pending_extract:
            return
        self._pending_extract = True
        self._poll_kicked = False
        self._page_state = {}
        self.btn_done.setEnabled(False)
        self.tip.setText("正在读取 Cookie 和页面登录状态…")
        self.profile.cookieStore().loadAllCookies()
        self.page.runJavaScript(
            r"""
(() => {
  const storage = {};
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      storage[k] = localStorage.getItem(k);
    }
  } catch (e) {}
  const cookies = {};
  try {
    (document.cookie || '').split(';').forEach(part => {
      const i = part.indexOf('=');
      if (i > 0) cookies[part.slice(0, i).trim()] = part.slice(i + 1).trim();
    });
  } catch (e) {}
  const globals = {};
  for (const k of ['_uid','UID','uid','userId','personId','personid',
                   'puid','studentId']) {
    try {
      if (window[k] !== undefined && window[k] !== null) globals[k] = String(window[k]);
    } catch (e) {}
  }
  return JSON.stringify({storage, cookies, globals});
})()
""",
            0,
            self._on_page_state,
        )
        # JS 回调异常时也不能永久卡住按钮。回调成功时 _poll_kicked 已置位，
        # 这条兜底链不再重复启动第二条轮询链（双链会翻倍 loadAllCookies）。
        QTimer.singleShot(1200, self._fallback_poll)

    def _fallback_poll(self) -> None:
        if self._poll_kicked:
            return
        self._poll_kicked = True   # 迟到的 JS 回调不再另起一条轮询链
        self._poll_cookies(0)

    def _on_page_state(self, result) -> None:
        self._page_state = parse_page_login_state(result or "{}")
        visible = self._page_state.get("cookies") or {}
        for name, value in visible.items():
            if name and value is not None:
                self._cookies[str(name)] = str(value)
        self._poll_kicked = True
        self._poll_cookies(0)

    def _poll_cookies(self, attempt: int) -> None:
        if self._captured or getattr(self, "_closed", False):
            return
        # 提取 uid 只信任「本次会话新增或变更」的 Cookie（与基线 diff）。
        # 页面可见 Cookie/全局变量也可能是旧账号自动登录留下的，未 diff 前
        # 同样不可信——否则没登录点提取会拿旧账号 _uid 误判登录成功（串号）。
        delta = self._delta_cookies()
        uid = uid_from_cookies(delta)
        if not uid and delta:
            # 确实有本次会话的新 Cookie（登录动作发生过）才看页面状态兜底
            for key in ("_uid", "UID", "uid", "puid"):
                value = str((self._page_state.get("globals") or {}).get(key) or "")
                if value.isdigit():
                    uid = value
                    break
        if not uid and delta:
            storage_text = json.dumps(
                self._page_state.get("storage") or {}, ensure_ascii=False)
            match = re.search(r'"(?:_uid|uid|personId)"\s*:\s*"?(\d{5,})', storage_text)
            if match:
                uid = match.group(1)
        if uid:
            self._finish_login(uid)
            return
        if attempt < 25:
            if attempt % 5 == 0:
                self.profile.cookieStore().loadAllCookies()
            QTimer.singleShot(200, lambda: self._poll_cookies(attempt + 1))
            return
        self._pending_extract = False
        self.btn_done.setEnabled(True)
        self.tip.setText(
            "未检测到登录态：本次会话没有出现新的登录 Cookie。"
            "请先在本窗口完成登录（扫码 / 密码 / 滑块），"
            "再点「我已登录，提取会话」。")

    def _finish_login(self, uid: str) -> None:
        storage = self._page_state.get("storage") or {}
        self._captured = True
        self._pending_extract = False
        payload = {"uid": uid, "cookies": self._payload_cookies(), "storage": storage}
        emit_log("INFO", MODULE, f"已捕获会话 uid={uid} cookies={len(self._cookies)}")
        self.logged_in.emit(payload)
        self.accept()

    # ---------------------------------------------------------- 窗口事件
    def closeEvent(self, event) -> None:  # noqa: N802
        # 关窗即终止一切轮询/回调：对话框带 WA_DeleteOnClose，残留的
        # QTimer 链触发 _finish_login 会触达已销毁 QObject（RuntimeError，
        # 某些 PySide6 版本槽内未捕获异常直接 abort）。
        self._closed = True
        try:
            self.profile.cookieStore().cookieAdded.disconnect(self._on_cookie)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(event)
