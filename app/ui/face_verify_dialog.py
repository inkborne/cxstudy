# -*- coding: utf-8 -*-
"""学习通人脸采集提示窗。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from .workers import run_async


from .anim import MotionButton

class FaceVerifyDialog(QDialog):
    """展示学习通人脸采集二维码，不尝试绕过身份验证。"""

    def __init__(self, payload: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("学习通 · 人脸信息采集")
        self.resize(540, 650)
        self.qr_url = str((payload or {}).get("qr_url") or "")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(14)

        title = QLabel("需要完成人脸信息采集")
        title.setObjectName("pageTitle")
        title.setAlignment(Qt.AlignCenter)
        subtitle = QLabel(
            "课程视频已被学习通的人脸验证拦截。请使用手机学习通 App "
            "扫描下方二维码，由账号本人完成采集后，再重新开始该课程。")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.qr = QLabel("正在获取人脸采集二维码…")
        self.qr.setObjectName("daxueQrBox")
        self.qr.setAlignment(Qt.AlignCenter)
        self.qr.setMinimumSize(320, 320)
        self.qr.setMaximumSize(320, 320)
        layout.addWidget(self.qr, 0, Qt.AlignHCenter)

        self.status = QLabel("二维码由学习通官方页面生成")
        self.status.setObjectName("infoBanner")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status)

        row = QHBoxLayout()
        self.btn_refresh = MotionButton("重新加载")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.clicked.connect(self.reload_qr)
        self.btn_done = MotionButton("我已完成采集")
        self.btn_done.setObjectName("primary")
        self.btn_done.clicked.connect(self.accept)
        row.addStretch(1)
        row.addWidget(self.btn_refresh)
        row.addWidget(self.btn_done)
        row.addStretch(1)
        layout.addLayout(row)

        self.reload_qr()

    def reload_qr(self, qr_url=None) -> None:
        # 既做「重新加载」按钮的槽（clicked 会带一个 checked 布尔），
        # 也接受外部转发进来的新二维码地址（只认字符串）。
        if isinstance(qr_url, str):
            self.qr_url = qr_url
        if not self.qr_url:
            self.qr.setText("二维码不可用\n请在学习通 App 中手动完成人脸采集")
            self.status.setText(
                "完成采集后关闭此窗口，并重新开始课程。")
            return
        self.btn_refresh.setEnabled(False)
        self.status.setText("正在加载人脸采集二维码…")
        run_async(
            self._fetch,
            self._show_image,
            self._show_error,
            self.qr_url,
        )

    @staticmethod
    def _fetch(url: str) -> bytes:
        import requests

        session = requests.Session()
        session.trust_env = False
        try:
            response = session.get(
                url,
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=20,
            )
            response.raise_for_status()
            return response.content
        finally:
            session.close()

    def _show_image(self, data: bytes) -> None:
        self.btn_refresh.setEnabled(True)
        pix = QPixmap()
        if not pix.loadFromData(data or b""):
            self._show_error("二维码图片解析失败")
            return
        self.qr.setPixmap(pix.scaled(
            300, 300, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.status.setText(
            "扫码完成人脸采集后，关闭窗口并重新开始该课程。")

    def _show_error(self, message: str) -> None:
        self.btn_refresh.setEnabled(True)
        self.qr.setText("二维码加载失败\n请稍后重试")
        self.status.setText(
            f"{message}；也可以直接打开学习通 App 完成人脸采集。")
