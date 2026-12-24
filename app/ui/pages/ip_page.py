# -*- coding: utf-8 -*-
"""桌面端独立「IP 管理系统」页：访问记录 / IP 统计 / 每日访问量 / 永久封禁与解禁。

数据与控制接口与独立 IP 访问管理系统（默认 8602 的 /admin）共用同一数据库与 IP 管理函数；
查课系统页面/设置里不再出现任何 IP 入口。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...core import db
from ..anim import MotionButton


class IpManagePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(12)

        title = QLabel("IP 管理系统（独立系统 · 默认 8602）")
        title.setObjectName("pageTitle")
        root.addWidget(title)
        sub = QLabel("查课访问记录、IP 统计、自动限速封禁（10 分钟）、永久封禁/解禁、封禁提示页均归本系统管理。独立网页管理后台：http://主机IP:8602/admin ；封禁提示页：http://主机IP:8602/ 。本页与网页端操作的是同一份数据。")
        sub.setObjectName("pageSub")
        sub.setWordWrap(True)
        root.addWidget(sub)

        # 统计卡
        stats = QHBoxLayout()
        self.stat_today = self._stat("今日访问量", "0")
        self.stat_ips = self._stat("独立 IP 数", "0")
        self.stat_banned = self._stat("当前封禁 IP（含永久与自动）", "0")
        for w in (self.stat_today[0], self.stat_ips[0], self.stat_banned[0]):
            stats.addWidget(w, 1)
        root.addLayout(stats)

        # 封禁输入 + 刷新
        bar_card = QFrame()
        bar_card.setObjectName("sectionCard")
        bl = QHBoxLayout(bar_card)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(8)
        self.ban_input = QLineEdit()
        self.ban_input.setPlaceholderText("输入要永久封禁 / 解禁的 IP（IPv4 / IPv6）")
        self.ban_input.setClearButtonEnabled(True)
        self.ban_input.returnPressed.connect(self._ban_from_input)
        bl.addWidget(self.ban_input, 1)
        self.btn_ban = MotionButton("永久封禁此 IP")
        self.btn_ban.setObjectName("danger")
        self.btn_ban.clicked.connect(self._ban_from_input)
        bl.addWidget(self.btn_ban)
        self.btn_refresh = MotionButton("刷新数据")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.clicked.connect(self._refresh)
        bl.addWidget(self.btn_refresh)
        root.addWidget(bar_card)
        hint = QLabel("永久封禁直到手动解禁（重启仍生效）；被永久封禁的 IP 访问查课端口会 302 跳转到 8602 端口的封禁提示页「您的IP已被永久封禁，如有问题请联系管理员」。自动封禁：查课端口限速额度耗尽后 120 秒内 5 次高强度访问 → 封禁 10 分钟。")
        hint.setObjectName("dashHint")
        hint.setWordWrap(True)
        root.addWidget(hint)

        # 页签：访问记录 / IP 统计 / 每日访问量
        self.tabs = QTabWidget()
        self.tabs.setObjectName("webTabs")
        # 最近访问
        visits_page = QWidget()
        vl = QVBoxLayout(visits_page)
        vl.setContentsMargins(0, 8, 0, 0)
        vf = QHBoxLayout()
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("按 IP 筛选…")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.setFixedWidth(220)
        self.filter_input.returnPressed.connect(self._refresh)
        vf.addWidget(self.filter_input)
        btn_filter = MotionButton("筛选")
        btn_filter.setObjectName("ghost")
        btn_filter.clicked.connect(self._refresh)
        vf.addWidget(btn_filter)
        vf.addStretch(1)
        vl.addLayout(vf)
        self.visit_table = self._table(["时间", "IP", "行为", "学号 / 账号", "状态", "User-Agent"])
        vl.addWidget(self.visit_table, 1)
        self.tabs.addTab(visits_page, "最近访问记录")
        # IP统计
        self.ip_table = self._table(["IP 地址", "访问次数", "学号查询", "首次访问", "最近访问", "当前状态", "操作"])
        self.tabs.addTab(self.ip_table, "IP 统计 / 封禁")
        # 每日
        self.daily_table = self._table(["日期", "访问量", "独立 IP", "学号查询"])
        self.tabs.addTab(self.daily_table, "每日访问量")
        root.addWidget(self.tabs, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._auto_refresh)
        self._timer.start()
        self._refresh()

    def _stat(self, label: str, value: str):
        card = QFrame()
        card.setObjectName("sectionCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 10, 16, 10)
        lay.setSpacing(2)
        val = QLabel(value)
        val.setObjectName("statValue")
        lab = QLabel(label)
        lab.setObjectName("statLabel")
        lay.addWidget(val)
        lay.addWidget(lab)
        return card, val

    def _table(self, headers: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(36)
        t.setWordWrap(True)
        hh = t.horizontalHeader()
        for i in range(len(headers)):
            hh.setSectionResizeMode(i, QHeaderView.Stretch)
        if len(headers) >= 2:
            hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        return t

    def _auto_refresh(self) -> None:
        try:
            if self.isVisible():
                self._refresh()
        except Exception:  # noqa: BLE001
            pass

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._refresh)

    def _ban_info(self, ip: str) -> dict:
        try:
            from ...server import http_server  # noqa: PLC0415
            return http_server._ip_ban_info(ip)
        except Exception:  # noqa: BLE001
            return {"banned": False}

    @staticmethod
    def _ban_status(info: dict) -> str:
        if not info.get("banned"):
            return "正常"
        if info.get("permanent"):
            return "永久封禁"
        if info.get("manual"):
            return f"手动封禁 · 剩余 {int(info.get('remaining') or 0)} 秒"
        return f"自动封禁 · 剩余 {int(info.get('remaining') or 0)} 秒"

    def _refresh(self) -> None:
        try:
            today = int((db.query_one("SELECT COUNT(*) AS n FROM portal_visit WHERE created_at >= date('now','localtime')") or {"n": 0})["n"] or 0)
            distinct = int((db.query_one("SELECT COUNT(DISTINCT ip) AS n FROM portal_visit") or {"n": 0})["n"] or 0)
            banned = int((db.query_one("SELECT COUNT(*) AS n FROM portal_ban WHERE banned_until=0 OR banned_until>strftime('%s','now')") or {"n": 0})["n"] or 0)
        except Exception:  # noqa: BLE001
            today = distinct = banned = 0
        self.stat_today[1].setText(str(today))
        self.stat_ips[1].setText(str(distinct))
        self.stat_banned[1].setText(str(banned))

        ipf = self.filter_input.text().strip()
        try:
            if ipf:
                visits = db.query("SELECT * FROM portal_visit WHERE ip=? ORDER BY id DESC LIMIT 300", (ipf,))
            else:
                visits = db.query("SELECT * FROM portal_visit ORDER BY id DESC LIMIT 300")
            ips = db.query(
                "SELECT ip, COUNT(*) AS hits, SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END) AS lookups, "
                "MIN(created_at) AS first_seen, MAX(created_at) AS last_seen FROM portal_visit GROUP BY ip ORDER BY last_seen DESC LIMIT 300")
            daily = db.query(
                "SELECT substr(created_at,1,10) AS day, COUNT(*) AS hits, COUNT(DISTINCT ip) AS ips, "
                "SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END) AS lookups FROM portal_visit GROUP BY day ORDER BY day DESC LIMIT 14")
        except Exception:  # noqa: BLE001
            visits, ips, daily = [], [], []

        # 访问记录
        vt = self.visit_table
        vt.setRowCount(len(visits))
        kind_map = {"page": "打开查课页", "lookup": "学号查询", "refresh": "手动刷新", "manual_ban": "永久封禁 IP", "manual_unban": "手动解禁 IP", "ban": "自动封禁"}
        for r, v in enumerate(visits):
            vals = [str(v["created_at"] or ""), str(v["ip"] or ""), kind_map.get(str(v["path"] or ""), str(v["path"] or "")),
                    str(v["query_key"] or "—"), str(v["status"] or ""), str(v["ua"] or "—")[:120]]
            for c, val in enumerate(vals):
                vt.setItem(r, c, QTableWidgetItem(val))
        # IP 统计
        it = self.ip_table
        it.setRowCount(len(ips))
        for r, row in enumerate(ips):
            ip = str(row["ip"] or "")
            info = self._ban_info(ip)
            vals = [ip, str(row["hits"] or 0), str(row["lookups"] or 0), str(row["first_seen"] or ""), str(row["last_seen"] or ""), self._ban_status(info)]
            for c, val in enumerate(vals):
                it.setItem(r, c, QTableWidgetItem(val))
            is_banned = bool(info.get("banned"))
            btn = MotionButton("解禁" if is_banned else "永久封禁")
            btn.setObjectName("ghost" if is_banned else "danger")
            btn.setMinimumHeight(28)
            btn.clicked.connect(lambda _c=False, _ip=ip, _b=is_banned: self._ip_action(_ip, _b))
            wrap = QWidget()
            wl = QHBoxLayout(wrap)
            wl.setContentsMargins(2, 1, 2, 1)
            wl.addWidget(btn)
            it.setCellWidget(r, 6, wrap)
        # 每日
        dt = self.daily_table
        dt.setRowCount(len(daily))
        for r, row in enumerate(daily):
            vals = [str(row["day"] or ""), str(row["hits"] or 0), str(row["ips"] or 0), str(row["lookups"] or 0)]
            for c, val in enumerate(vals):
                dt.setItem(r, c, QTableWidgetItem(val))

    def _ip_action(self, ip: str, is_banned: bool) -> None:
        title = "解禁 IP" if is_banned else "永久封禁 IP"
        text = (f"确认解禁 IP {ip}？解禁后立即恢复访问（同时清除自动限速封禁）。" if is_banned
                else f"确认永久封禁 IP {ip}？封禁直到手动解禁（重启仍生效）；该 IP 访问查课端口会 302 跳转到封禁提示页「您的IP已被永久封禁，如有问题请联系管理员」。后台端口/其他系统不受影响。")
        ans = QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            from ...server import http_server  # noqa: PLC0415
            res = (http_server.manual_unban_ip(ip, actor="桌面端") if is_banned
                   else http_server.permanent_ban_ip(ip, actor="桌面端"))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, title + "失败", f"操作失败：{exc}")
            return
        if not res.get("ok"):
            QMessageBox.warning(self, title + "失败", str(res.get("message") or res.get("error") or "未知错误"))
        self._refresh()

    def _ban_from_input(self) -> None:
        ip = self.ban_input.text().strip()
        if not ip:
            QMessageBox.information(self, "提示", "请输入要永久封禁的 IP 地址。")
            return
        self._ip_action(ip, False)
        self.ban_input.clear()
