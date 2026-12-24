# -*- coding: utf-8 -*-
"""桌面端「自助下单」独立页：只管理独立的下单系统（默认 8888），与查课系统设置完全分离。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from ...core.repo import ConfigRepo
from ..anim import MotionButton


class OrderPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(14)

        title = QLabel("自助下单系统（独立服务）")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        sub = QLabel("与查课系统完全分离：独立端口、独立学员下单页、独立审核后台。学员仅用学习通账号密码登录，只同步课程列表不同步进度；管理员在审核后台通过后自动进入桌面端刷课程序开始刷课（需桌面端保持运行）。")
        sub.setObjectName("pageSub")
        sub.setWordWrap(True)
        root.addWidget(sub)

        card = QFrame()
        card.setObjectName("sectionCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(QLabel("下单端口"))
        from PySide6.QtWidgets import QSpinBox  # noqa: PLC0415

        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        try:
            p = int(ConfigRepo.get("order.port", "8888") or 8888)
        except (TypeError, ValueError):
            p = 8888
        self.port.setValue(p if 1024 <= p <= 65535 else 8888)
        self.port.setFixedWidth(120)
        self.port.setAlignment(Qt.AlignCenter)
        row.addWidget(self.port)
        row.addSpacing(12)
        self.btn_start = MotionButton("启动下单系统")
        self.btn_start.setObjectName("primary")
        self.btn_stop = MotionButton("停止")
        self.btn_stop.setObjectName("ghost")
        self.btn_stop.setEnabled(False)
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        row.addWidget(self.btn_start)
        row.addWidget(self.btn_stop)
        self.status = QLabel("未启动")
        self.status.setObjectName("mutedText")
        row.addWidget(self.status)
        row.addStretch(1)
        lay.addLayout(row)

        self.customer_label = QLabel("学员下单地址：未启动")
        self.customer_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.review_label = QLabel("审核后台地址：未启动")
        self.review_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.customer_label)
        lay.addWidget(self.review_label)

        btns = QHBoxLayout()
        self.btn_open_customer = MotionButton("打开发下页")
        self.btn_open_customer.setText("打开学员下单页")
        self.btn_open_customer.setObjectName("ghost")
        self.btn_copy_customer = MotionButton("复制学员地址")
        self.btn_copy_customer.setObjectName("ghost")
        self.btn_open_review = MotionButton("打开审核后台")
        self.btn_open_review.setObjectName("ghost")
        self.btn_copy_review = MotionButton("复制审核地址")
        self.btn_copy_review.setObjectName("ghost")
        for b in (self.btn_open_customer, self.btn_copy_customer, self.btn_open_review, self.btn_copy_review):
            b.setEnabled(False)
            btns.addWidget(b)
        btns.addStretch(1)
        self.btn_open_customer.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._customer_url)))
        self.btn_open_review.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._review_url)))
        self.btn_copy_customer.clicked.connect(lambda: QApplication.clipboard().setText(self._customer_url))
        self.btn_copy_review.clicked.connect(lambda: QApplication.clipboard().setText(self._review_url))
        lay.addLayout(btns)
        hint = QLabel("说明：学员下单后须由管理员在独立审核后台（默认 /review，使用网页后台管理员账号登录）审核；通过后系统重新登录学习通、仅同步所选课程章节/任务点并直接提交刷课。审核后台不在查课后台里，也不在「查询系统设置」里。")
        hint.setObjectName("dashHint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        root.addWidget(card)
        root.addStretch(1)

        self._host_text = "127.0.0.1"
        self._customer_url = ""
        self._review_url = ""
        self._sync_state()

    def _sync_state(self) -> None:
        try:
            from ...orders import server as order_server  # noqa: PLC0415

            running = order_server.is_running()
            port = order_server.get_port() if running else 0
        except Exception:  # noqa: BLE001
            running, port = False, 0
        if running and port:
            self._host_text = "127.0.0.1"
            self._customer_url = f"http://{self._host_text}:{port}/"
            self._review_url = f"http://{self._host_text}:{port}/review"
            self.status.setText("● 运行中")
            self.customer_label.setText(f"学员下单地址：{self._customer_url}")
            self.review_label.setText(f"审核后台地址：{self._review_url}")
            self.btn_start.setEnabled(False)
            self.btn_stop.setEnabled(True)
            for b in (self.btn_open_customer, self.btn_copy_customer, self.btn_open_review, self.btn_copy_review):
                b.setEnabled(True)
        else:
            self._customer_url = ""
            self._review_url = ""
            self.status.setText("未启动")
            self.customer_label.setText("学员下单地址：未启动")
            self.review_label.setText("审核后台地址：未启动")
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)
            for b in (self.btn_open_customer, self.btn_copy_customer, self.btn_open_review, self.btn_copy_review):
                b.setEnabled(False)

    def _start(self) -> None:
        port = int(self.port.value())
        try:
            from ...orders import server as order_server  # noqa: PLC0415

            order_server.start("0.0.0.0", port)
            ConfigRepo.set("order.port", str(port))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "启动失败", f"自助下单系统启动失败（端口 {port} 可能被占用）：\n{exc}")
        self._sync_state()

    def _stop(self) -> None:
        try:
            from ...orders import server as order_server  # noqa: PLC0415

            order_server.stop()
        except Exception:  # noqa: BLE001
            pass
        self._sync_state()
