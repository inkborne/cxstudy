# -*- coding: utf-8 -*-
"""桌面端「自助下单」独立页：只管理独立的下单系统（默认 8888），与查课系统设置完全分离。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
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
        self.btn_fw = MotionButton("开放下单端口防火墙")
        self.btn_fw.setObjectName("ghost")
        self.btn_fw.setToolTip("请求以管理员权限放行自助下单端口的入站 TCP（局域网学员可访问 http://本机IP:端口/）")
        self.btn_start.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        self.btn_fw.clicked.connect(self._open_firewall)
        row.addWidget(self.btn_start)
        row.addWidget(self.btn_stop)
        row.addWidget(self.btn_fw)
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

        # ------------------------------------------------ 桌面端直接审核（不用打开网页也能通过/拒绝）
        review_card = QFrame()
        review_card.setObjectName("sectionCard")
        rl = QVBoxLayout(review_card)
        rl.setContentsMargins(18, 16, 18, 14)
        rl.setSpacing(8)
        rhead = QHBoxLayout()
        rtitle = QLabel("订单审核")
        rtitle.setObjectName("cardTitle")
        rhead.addWidget(rtitle)
        rhead.addSpacing(10)
        self.order_filter = QComboBox()
        self.order_filter.addItem("全部订单", "")
        self.order_filter.addItem("待审核", "pending")
        self.order_filter.addItem("已通过", "approved")
        self.order_filter.addItem("已拒绝", "rejected")
        self.order_filter.setFixedWidth(120)
        self.order_filter.currentIndexChanged.connect(lambda _i: self._refresh_orders())
        rhead.addWidget(self.order_filter)
        self.btn_order_refresh = MotionButton("刷新订单")
        self.btn_order_refresh.setObjectName("ghost")
        self.btn_order_refresh.clicked.connect(self._refresh_orders)
        rhead.addWidget(self.btn_order_refresh)
        self.order_summary = QLabel("")
        self.order_summary.setObjectName("mutedText")
        rhead.addWidget(self.order_summary)
        rhead.addStretch(1)
        rl.addLayout(rhead)
        self.order_hint = QLabel("学员在学员下单页提交的订单会显示在这里：点「通过并开始刷课」将自动重新登录学习通、同步所选课程章节/任务点并直接提交刷课程序开始刷课；点「拒绝」可填写原因（学员下单页可见）。无需打开网页审核后台。")
        self.order_hint.setObjectName("dashHint")
        self.order_hint.setWordWrap(True)
        rl.addWidget(self.order_hint)
        self.order_table = QTableWidget(0, 9)
        self.order_table.setHorizontalHeaderLabels(["订单号", "下单时间", "学员", "学号 / 手机", "所选课程", "学员备注", "状态", "审核信息", "操作"])
        self.order_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.order_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.order_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.order_table.verticalHeader().setVisible(False)
        self.order_table.setMinimumHeight(290)
        self.order_table.setWordWrap(True)
        hh = self.order_table.horizontalHeader()
        for col in range(8):
            hh.setSectionResizeMode(col, QHeaderView.Stretch)
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(6, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(8, QHeaderView.ResizeToContents)
        rl.addWidget(self.order_table, 1)
        root.addWidget(review_card, 1)

        self._orders: list[dict] = []
        self._order_timer = QTimer(self)
        self._order_timer.setInterval(3000)
        self._order_timer.timeout.connect(self._auto_refresh_orders)
        self._order_timer.start()

        self._host_text = "127.0.0.1"
        self._customer_url = ""
        self._review_url = ""
        self._sync_state()

    def _auto_refresh_orders(self) -> None:
        # 仅在当前页可见时自动刷新，避免后台无谓查库
        try:
            if self.isVisible():
                self._refresh_orders()
        except Exception:  # noqa: BLE001
            pass

    def _refresh_orders(self) -> None:
        try:
            from ...orders import service as order_service  # noqa: PLC0415

            status = str(self.order_filter.currentData() or "") if hasattr(self, "order_filter") else ""
            data = order_service.admin_list(status)
        except Exception as exc:  # noqa: BLE001
            try:
                self.order_summary.setText(f"加载订单失败：{exc}")
            except Exception:  # noqa: BLE001
                pass
            return
        orders = data.get("orders") or []
        self._orders = orders
        summary = data.get("summary") or {}
        self.order_summary.setText(
            f"待审核 {int(summary.get('pending') or 0)} 笔 · 已通过 {int(summary.get('approved') or 0)} 笔 · 已拒绝 {int(summary.get('rejected') or 0)} 笔")
        status_text = {"pending": "待审核", "approved": "已通过", "rejected": "已拒绝"}
        table = self.order_table
        table.setRowCount(len(orders))
        for row, o in enumerate(orders):
            approving = bool(o.get("approving"))
            courses = "、".join(str(c.get("name") or f"课程#{c.get('course_ref')}") for c in (o.get("courses") or [])) or "（无）"
            course_item = QTableWidgetItem(f"{courses}（共 {int(o.get('course_count') or 0)} 门）")
            course_item.setToolTip(courses)
            ident = " / ".join(x for x in (str(o.get("account_uname") or ""), str(o.get("account_phone") or "")) if x) or "—"
            review_bits = []
            if o.get("reviewed_by"):
                review_bits.append(f"审核人：{o.get('reviewed_by')}" + (f" {o.get('reviewed_at') or ''}" if o.get("reviewed_at") else ""))
            if o.get("review_remark"):
                review_bits.append(f"备注：{o.get('review_remark')}")
            if o.get("started_at"):
                review_bits.append(f"开始刷课：{o.get('started_at')}")
            vals = [
                str(o.get("order_no") or ""), str(o.get("created_at") or ""),
                str(o.get("account_name") or ""), ident, course_item,
                str(o.get("note") or "—"),
                ("审核处理中…" if approving else status_text.get(str(o.get("status") or ""), str(o.get("status") or ""))),
                "\n".join(review_bits) or "—",
            ]
            for col, val in enumerate(vals):
                item = course_item if col == 4 else QTableWidgetItem(val)
                if col == 7:
                    item.setToolTip(str(o.get("review_remark") or ""))
                table.setItem(row, col, item)
            if str(o.get("status") or "") == "pending" and not approving:
                wrap = QWidget()
                wl = QHBoxLayout(wrap)
                wl.setContentsMargins(4, 2, 4, 2)
                wl.setSpacing(6)
                ok_btn = MotionButton("通过并开始刷课")
                ok_btn.setObjectName("primary")
                ok_btn.setMinimumHeight(28)
                no_btn = MotionButton("拒绝")
                no_btn.setObjectName("ghost")
                no_btn.setMinimumHeight(28)
                oid = int(o.get("id") or 0)
                ono = str(o.get("order_no") or "")
                ok_btn.clicked.connect(lambda _checked=False, _id=oid, _no=ono: self._approve_order(_id, _no))
                no_btn.clicked.connect(lambda _checked=False, _id=oid, _no=ono: self._reject_order(_id, _no))
                wl.addWidget(ok_btn)
                wl.addWidget(no_btn)
                table.setCellWidget(row, 8, wrap)
            else:
                table.setCellWidget(row, 8, None)
                item = QTableWidgetItem("审核处理中…" if approving else "—")
                item.setTextAlignment(Qt.AlignCenter)
                table.setItem(row, 8, item)
            table.setRowHeight(row, max(52, table.rowHeight(row)))
        if not orders:
            # 空表时也给出提示行
            self.order_hint.setText("暂无订单。学员在学员下单页提交订单后会出现在这里；点「刷新订单」可立即更新。")
        else:
            self.order_hint.setText("点「通过并开始刷课」将重新登录学习通、同步所选课程章节/任务点并直接提交刷课程序开始刷课；点「拒绝」可填写原因（学员下单页可见）。无需打开网页审核后台。")

    def _approve_order(self, order_id: int, order_no: str) -> None:
        ans = QMessageBox.question(
            self, "通过订单",
            f"确认通过订单 {order_no or ('#' + str(order_id))}？\n\n"
            "系统将重新登录该学习通账号，仅同步所选课程的章节/任务点，然后直接提交到刷课程序开始刷课。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        from ...orders import service as order_service  # noqa: PLC0415

        res = order_service.approve_order(int(order_id), "桌面端审核", "desktop")
        if res.get("ok"):
            self.order_hint.setText(f"订单 {order_no} 已通过：正在同步所选课程并提交刷课…")
            self._refresh_orders()
            QTimer.singleShot(1200, self._refresh_orders)
            QTimer.singleShot(3500, self._refresh_orders)
            QTimer.singleShot(7000, self._refresh_orders)
        else:
            QMessageBox.warning(self, "审核失败", str(res.get("message") or res.get("error") or "未知错误"))
            self._refresh_orders()

    def _reject_order(self, order_id: int, order_no: str) -> None:
        text, ok = QInputDialog.getText(self, "拒绝订单", f"拒绝订单 {order_no or ('#' + str(order_id))} 的原因（可留空，默认“审核未通过”）：", text="审核未通过")
        if not ok:
            return
        from ...orders import service as order_service  # noqa: PLC0415

        res = order_service.reject_order(int(order_id), "桌面端审核", str(text or "审核未通过"), "desktop")
        if res.get("ok"):
            self.order_hint.setText(f"订单 {order_no} 已拒绝。")
            self._refresh_orders()
        else:
            QMessageBox.warning(self, "拒绝失败", str(res.get("message") or res.get("error") or "未知错误"))
            self._refresh_orders()

    def _sync_state(self) -> None:
        try:
            from ...orders import server as order_server  # noqa: PLC0415

            running = order_server.is_running()
            port = order_server.get_port() if running else 0
        except Exception:  # noqa: BLE001
            running, port = False, 0
        if running and port:
            # 下单系统绑定 0.0.0.0（局域网可访问），桌面展示使用本机内网 IP（与查询系统地址一致），
            # 不能显示 127.0.0.1（其他设备打不开）。
            self._host_text = self._lan_ip()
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
            # 下单系统独立监听 0.0.0.0（局域网学员访问），启动时自动放行该端口入站规则
            try:
                from .web_settings_page import firewall_rule_exists, open_firewall  # noqa: PLC0415
                if not firewall_rule_exists(port):
                    open_firewall(port)
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "启动失败", f"自助下单系统启动失败（端口 {port} 可能被占用）：\n{exc}")
        self._sync_state()

    @staticmethod
    def _lan_ip() -> str:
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
        except OSError:
            pass
        return "127.0.0.1"

    def _open_firewall(self) -> None:
        """放行自助下单端口的入站 TCP（防火墙规则名 CxStudy Order）。"""
        from .web_settings_page import firewall_rule_exists, open_firewall  # noqa: PLC0415

        port = int(self.port.value())
        try:
            opened = True if firewall_rule_exists(port) else bool(open_firewall(port))
        except Exception:  # noqa: BLE001
            opened = False
        if opened:
            QMessageBox.information(
                self, "已请求开放",
                f"已放行自助下单端口 {port}（TCP 入站）。\n"
                "若弹出 UAC 请点「是」，之后同一局域网的其他设备即可访问学员下单页与审核后台。")
        else:
            QMessageBox.warning(
                self, "开放失败",
                "未能自动提权。请右键程序「以管理员身份运行」，或手动执行：\n\n"
                f'netsh advfirewall firewall add rule name="CxStudy Order {port}" '
                f"dir=in action=allow protocol=TCP localport={port}")

    def _stop(self) -> None:
        try:
            from ...orders import server as order_server  # noqa: PLC0415

            order_server.stop()
        except Exception:  # noqa: BLE001
            pass
        self._sync_state()
