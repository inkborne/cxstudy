# -*- coding: utf-8 -*-
"""添加账号对话框。

两个入口，默认走账号密码（稳、快、不依赖页面渲染）：

1. **账号密码**：直接调 passport 接口，成功后自动入库；
2. **内置浏览器**：扫码 / 滑块 / 图形验证码等只能人机交互的场景。

两条路都汇到 ``account_added(account_id)``，由账号页统一触发课程同步。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from .theme import color as theme_color
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.bus import emit_log
from ..engines.account import account_manager
from ..browser.login_dialog import LoginDialog
from .workers import run_async


class AddAccountDialog(QDialog):
    account_added = Signal(int)

    def __init__(self, profiles, parent=None, default_tab: int = 0):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DeleteOnClose, True)  # 用完即销毁，不残留隐藏对话框
        self.profiles = profiles
        self.setWindowTitle("添加账号")
        self.resize(520, 360)
        self._browser_dialog: LoginDialog | None = None
        self._busy = False
        self._build()
        # default_tab=1 时默认展示「内置浏览器（扫码/滑块）」，用于扫码登录账号的重登
        if default_tab:
            self.tabs.setCurrentIndex(default_tab)

    def _animate_tab_switch(self, _index: int) -> None:
        try:
            from .anim import fade_in_page

            fade_in_page(self.tabs.currentWidget())
        except Exception:
            pass

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_password_tab(), "账号密码登录")
        self.tabs.addTab(self._build_browser_tab(), "内置浏览器（扫码/滑块）")
        root.addWidget(self.tabs, 1)
        self.tabs.currentChanged.connect(self._animate_tab_switch)

        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{theme_color('textSecondary')};")
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)     # 不确定进度
        self.progress.setTextVisible(False)
        self.progress.hide()
        root.addWidget(self.progress)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.reject)
        row.addWidget(self.btn_cancel)
        root.addLayout(row)

    def _build_password_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(8)
        self.ed_phone = QLineEdit()
        self.ed_phone.setPlaceholderText("学习通绑定的手机号")
        self.ed_phone.setClearButtonEnabled(True)
        self.ed_pwd = QLineEdit()
        self.ed_pwd.setPlaceholderText("密码")
        self.ed_pwd.setEchoMode(QLineEdit.Password)
        self.ed_remark = QLineEdit()
        self.ed_remark.setPlaceholderText("备注（可空，默认用真实姓名）")
        form.addRow("手机号", self.ed_phone)
        form.addRow("密码", self.ed_pwd)
        form.addRow("备注", self.ed_remark)
        layout.addLayout(form)

        self.chk_show = QCheckBox("显示密码")
        self.chk_show.stateChanged.connect(
            lambda s: self.ed_pwd.setEchoMode(QLineEdit.Normal if s else QLineEdit.Password)
        )
        layout.addWidget(self.chk_show)

        hint = QLabel("使用学习通官方 passport 接口登录，Cookie 加密存本地。"
                      "若提示需要安全验证，请改用内置浏览器完成。")
        hint.setStyleSheet(f"color:{theme_color('textSecondary')};")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)

        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_login = QPushButton("登录")
        self.btn_login.setObjectName("primary")
        self.btn_login.setMinimumWidth(110)
        self.btn_login.clicked.connect(self._do_password_login)
        row.addWidget(self.btn_login)
        layout.addLayout(row)

        self.ed_phone.returnPressed.connect(lambda: self.ed_pwd.setFocus())
        self.ed_pwd.returnPressed.connect(self._do_password_login)
        return page

    def _build_browser_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 10, 4, 4)
        layout.setSpacing(10)

        info = QLabel(
            "适用于：扫码登录、滑块验证、图片验证码、账号密码登录被风控拦截的情况。\n\n"
            "点下方按钮会打开一个独立浏览器窗口，加载学习通官方登录页；"
            "你在里面正常登录，程序自动抓取 Cookie 并入库。"
        )
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{theme_color('textSecondary')};")
        layout.addWidget(info)

        self.btn_browser = QPushButton("打开内置浏览器登录")
        self.btn_browser.clicked.connect(self._open_browser)
        layout.addWidget(self.btn_browser)
        layout.addStretch(1)
        return page

    # ---------------------------------------------------------- 账号密码
    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.btn_login.setEnabled(not busy)
        self.btn_browser.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)   # 登录中途取消会留下半入库账号
        self.progress.setVisible(busy)
        self.status.setText(message)
        if busy:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        else:
            self._restore_cursor()

    @staticmethod
    def _restore_cursor() -> None:
        # 幂等恢复：全局 WaitCursor 若无人恢复，整个应用鼠标转圈直到重启。
        try:
            while QApplication.overrideCursor() is not None:
                QApplication.restoreOverrideCursor()
        except Exception:
            pass

    def reject(self) -> None:  # noqa: N802
        if getattr(self, "_busy", False):
            # 登录后台仍在跑：此刻关窗既会留下“已写库但界面无提示”的账号，
            # 又会把全局等待光标卡死。等它结束（一般 1~5 秒）。
            self.status.setText("登录进行中，请稍候…")
            return
        self._restore_cursor()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._restore_cursor()
        super().closeEvent(event)

    def _do_password_login(self) -> None:
        phone = self.ed_phone.text().strip()
        password = self.ed_pwd.text()
        if not phone or not password:
            self.status.setText("手机号和密码都要填")
            return
        if not (phone.isdigit() and 7 <= len(phone) <= 15):
            self.status.setText("手机号格式不正确：请输入 7-15 位数字")
            return
        self._set_busy(True, "正在登录…")
        remark = self.ed_remark.text().strip()[:80]  # 与账号页一致，限 80 字符

        def _work():
            return account_manager.login_with_password(phone, password, remark)

        run_async(_work, on_done=self._on_login_done, on_error=self._on_login_error)

    def _on_login_done(self, result: dict) -> None:
        self._set_busy(False, "")
        if not result.get("ok"):
            message = result.get("message") or "登录失败"
            self.status.setText(message)
            if result.get("need_captcha"):
                self.tabs.setCurrentIndex(1)
                QMessageBox.information(self, "需要安全验证", message)
            return
        session = result["session"]
        emit_log("INFO", "ui", f"账号添加成功：{session.uid}")
        # 账号密码登录只写数据库，不会自动出现在浏览器 Profile 里；
        # 不补这一步，页面模式打开章节会是未登录状态 → 页面加载失败
        try:
            from ..browser.profile import seed_profile_cookies

            n = seed_profile_cookies(self.profiles.profile_for(session.uid),
                                     session.cookies())
            emit_log("INFO", "ui", f"已向浏览器 Profile 注入 {n} 条 Cookie")
        except Exception as exc:
            emit_log("WARN", "ui", f"注入 Cookie 失败：{exc}")
        self.status.setText("登录成功，正在载入账号…")
        self.account_added.emit(int(session.account_id))
        self.accept()

    def _on_login_error(self, message: str) -> None:
        self._set_busy(False, f"登录异常：{message}")

    # ---------------------------------------------------------- 浏览器
    def _open_browser(self) -> None:
        # 添加账号必须用一次性 Profile：持久化的 browser_login 会残留旧账号
        # Cookie，可能在用户还没扫码时自动登录并误加旧账号。
        profile = self.profiles.ephemeral_profile()
        dlg = LoginDialog(profile, self)
        dlg.setAttribute(Qt.WA_DeleteOnClose, True)  # 用完即销毁，不残留隐藏的 WebEngineView
        dlg.logged_in.connect(self._on_browser_login)
        self._browser_dialog = dlg
        # profile 不能 exec() 后立刻删：LoginDialog 的 QWebEnginePage 还引用它，
        # 立刻删就是野指针，退出时崩。挂到 dlg 销毁之后再释放。
        dlg.destroyed.connect(profile.deleteLater)
        try:
            dlg.exec()
        finally:
            self._browser_dialog = None
            try:
                dlg.deleteLater()   # 兜底；WA_DeleteOnClose 已销毁时会抛 RuntimeError
            except RuntimeError:
                pass

    def _on_browser_login(self, payload: dict) -> None:
        uid = payload.get("uid", "")
        cookies = payload.get("cookies") or {}
        storage = payload.get("storage") or {}
        if not uid:
            return
        self._set_busy(True, "正在校验会话…")

        def _work():
            # register_cookies 内含网络 verify，必须丢后台线程，
            # 主线程同步调会把界面冻住
            return account_manager.register_cookies(uid, cookies, storage)

        run_async(
            _work,
            on_done=lambda session: self._on_browser_registered(uid, cookies, session),
            on_error=self._on_browser_register_error,
        )

    def _on_browser_registered(self, uid: str, cookies: dict, session) -> None:
        self._set_busy(False, "")
        try:
            # 把 Cookie 灌回该账号专属 Profile，页面模式与 API 模式身份一致
            from .pages.account_page import seed_profile_cookies

            seed_profile_cookies(self.profiles.profile_for(uid), cookies)
        except Exception as exc:
            emit_log("WARN", "ui", f"注入 Cookie 失败：{exc}")
        emit_log("INFO", "ui", f"浏览器登录成功，账号 uid={uid} 已入库")
        self.account_added.emit(int(session.account_id))
        self.accept()

    def _on_browser_register_error(self, message: str) -> None:
        self._set_busy(False, "")
        emit_log("ERROR", "ui", f"浏览器登录会话校验失败：{message}")
        self.status.setText(f"会话校验失败：{message}")
        QMessageBox.warning(self, "登录失败", message)
