# -*- coding: utf-8 -*-
"""大学搜题酱内置扫码登录窗。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import io

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..core.bus import emit_log
from ..engines.daxue import (
    DaxueQrLogin,
    create_daxue_qr_login,
    poll_daxue_qr_login,
    verify_daxue_cookies,
)
from ..ui.anim import MotionButton
from ..ui.workers import run_async

MODULE = "daxue"
QR_LIFETIME_SECONDS = 120


class DaxueLoginDialog(QDialog):
    """在应用内显示官方扫码二维码，并轮询登录结果。"""

    logged_in = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("大学搜题酱 · 内置扫码登录")
        self.setMinimumSize(520, 650)
        self.resize(560, 700)
        self._login: DaxueQrLogin | None = None
        self._serial = 0
        self._polling = False
        self._poll_serial: int | None = None   # 在途轮询的 serial（≠None 时禁止关 Session）
        self._stale_logins: list = []          # 轮询在途时被换下的 login，回调落地后关
        self._remaining = QR_LIFETIME_SECONDS
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)

        title = QLabel("扫码登录大学搜题酱")
        title.setObjectName("pageTitle")
        title.setAlignment(Qt.AlignCenter)
        subtitle = QLabel(
            "打开大学搜题酱 App，进入「我的」页，点击「电脑端扫码」。")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.qr_label = QLabel("正在获取二维码…")
        self.qr_label.setObjectName("daxueQrBox")
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setMinimumSize(336, 336)
        self.qr_label.setMaximumSize(336, 336)
        layout.addWidget(self.qr_label, 0, Qt.AlignHCenter)

        self.status = QLabel("正在连接官方扫码服务")
        self.status.setObjectName("infoBanner")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.btn_refresh = MotionButton("刷新二维码")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.clicked.connect(self.refresh_qr)
        self.btn_close = MotionButton("取消")
        self.btn_close.setObjectName("primary")
        self.btn_close.clicked.connect(self.reject)
        buttons.addStretch(1)
        buttons.addWidget(self.btn_refresh)
        buttons.addWidget(self.btn_close)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.refresh_qr()

    def _stop_qr(self) -> None:
        self.timer.stop()
        self._polling = False
        self._serial += 1
        if self._login is not None:
            if self._poll_serial is not None:
                # 轮询在途：requests.Session 不能被并发使用/关闭（daxue.py
                # 契约「只应按顺序使用」），等回调落地后由 _flush_stale_logins 关
                self._stale_logins.append(self._login)
            else:
                self._login.close()
            self._login = None

    def _flush_stale_logins(self) -> None:
        while self._stale_logins:
            try:
                self._stale_logins.pop().close()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    def refresh_qr(self) -> None:
        self._stop_qr()
        self._remaining = QR_LIFETIME_SECONDS
        serial = self._serial
        self.qr_label.clear()
        self.qr_label.setText("正在获取二维码…")
        self.status.setText("正在连接官方扫码服务")
        self.btn_refresh.setEnabled(False)
        run_async(
            create_daxue_qr_login,
            lambda result, s=serial: self._on_qr_created(s, result),
            lambda message, s=serial: self._on_qr_error(s, message),
        )

    def _on_qr_created(self, serial: int, result: dict) -> None:
        if self._closed or serial != self._serial:
            login = result.get("login") if isinstance(result, dict) else None
            if login is not None:
                login.close()
            return
        if not isinstance(result, dict) or not result.get("ok"):
            reason = result.get("reason") if isinstance(result, dict) else "未知错误"
            self._show_failure(f"获取二维码失败：{reason}")
            return
        self._login = result.get("login")
        if self._login is None:
            self._show_failure("获取二维码失败：接口返回为空")
            return
        try:
            self._show_qr(self._login.qr_url)
        except Exception as exc:
            self._show_failure(f"二维码渲染失败：{exc}")
            return
        self.btn_refresh.setEnabled(True)
        self.status.setText(
            f"等待扫码 · 二维码 {self._remaining} 秒内有效")
        self.timer.start()
        self.timer.setProperty("ticks", 0)

    def _show_qr(self, qr_url: str) -> None:
        import qrcode

        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=3,
        )
        qr.add_data(qr_url)
        qr.make(fit=True)
        image = qr.make_image(
            fill_color="black", back_color="white").convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        pixmap = QPixmap()
        if not pixmap.loadFromData(buffer.getvalue(), "PNG"):
            raise ValueError("PNG 解码失败")
        self.qr_label.setPixmap(pixmap.scaled(
            320, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _on_qr_error(self, serial: int, message: str) -> None:
        if self._closed or serial != self._serial:
            return
        self._show_failure(f"获取二维码异常：{message}")

    def _show_failure(self, message: str) -> None:
        self._stop_qr()
        self.qr_label.setText("二维码不可用\n请点击下方刷新")
        self.status.setText(message)
        self.btn_refresh.setEnabled(True)
        emit_log("WARN", MODULE, message)

    def _tick(self) -> None:
        if self._closed or self._login is None:
            return
        self._remaining -= 1
        if self._remaining <= 0:
            self.timer.stop()
            self._show_failure("二维码已过期，请点击「刷新二维码」")
            return
        ticks = int(self.timer.property("ticks") or 0) + 1
        self.timer.setProperty("ticks", ticks)
        if not self._polling and ticks % 2 == 0:
            self._poll_once()
        elif not self._polling:
            self.status.setText(
                f"等待扫码 · 二维码 {self._remaining} 秒内有效")

    def _poll_once(self) -> None:
        login = self._login
        if login is None:
            return
        serial = self._serial
        self._polling = True
        self._poll_serial = serial
        run_async(
            poll_daxue_qr_login,
            lambda result, s=serial: self._on_poll_result(s, result),
            lambda message, s=serial: self._on_poll_error(s, message),
            login,
        )

    def _on_poll_result(self, serial: int, result: dict) -> None:
        if self._poll_serial == serial:
            self._poll_serial = None
        self._flush_stale_logins()
        if self._closed or serial != self._serial:
            return
        self._polling = False
        state = str((result or {}).get("state") or "")
        if state == "waiting":
            self.status.setText(
                f"等待扫码 · 二维码 {self._remaining} 秒内有效")
            return
        if state == "success":
            self.timer.stop()
            self.status.setText("扫码成功，正在校验登录态…")
            self.btn_refresh.setEnabled(False)
            cookies = (result.get("cookies") or {})
            run_async(
                verify_daxue_cookies,
                lambda verified, s=serial, c=cookies:
                self._on_verified(s, c, verified),
                lambda message, s=serial:
                self._on_poll_error(s, message),
                cookies,
            )
            return
        reason = str((result or {}).get("reason") or "扫码登录失败")
        self._show_failure(reason)

    def _on_poll_error(self, serial: int, message: str) -> None:
        if self._poll_serial == serial:
            self._poll_serial = None
        self._flush_stale_logins()
        if self._closed or serial != self._serial:
            return
        self._polling = False
        self._show_failure(f"扫码状态查询异常：{message}")

    def _on_verified(self, serial: int, cookies: dict, result: dict) -> None:
        if self._closed or serial != self._serial:
            return
        self._polling = False
        if not isinstance(result, dict):
            result = {}
        if not result.get("ok"):
            self._show_failure(
                f"登录态校验失败：{result.get('reason') or '未知错误'}")
            return
        name = str(result.get("name") or "")
        uid = str(result.get("uid") or "")
        payload = {
            "cookies": dict(cookies),
            "storage": {"dxuss": str(cookies.get("DXUSS") or "")},
            "uid": uid,
            "name": name,
        }
        emit_log(
            "INFO", MODULE,
            f"大学搜题酱登录成功：{name or uid or '已授权'}",
        )
        self._stop_qr()
        self.logged_in.emit(payload)
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closed = True
        self._stop_qr()
        self.timer.stop()
        super().closeEvent(event)
