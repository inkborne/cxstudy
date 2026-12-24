# -*- coding: utf-8 -*-
"""查询系统设置（内网查课 · 运营面板）：启停双端口 Web 服务、访问入口、服务配置与访问数据。

对应 `app/server/` 的 Web 服务：
- 查课端口（默认 8600）：学员端，无需口令，按 IP 记录访问；
- 后台端口（默认 8601）：只提供 /admin 管理后台，账号登录 + 可选口令；
- 本页只读本机数据库 `portal_visit` 做访问统计（今日/累计访问量、独立 IP、封禁 IP、最近访问记录、
  IP 统计、每日访问量），不拉学习通数据。
"""
from __future__ import annotations

import socket

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core import db
from ...core.repo import ConfigRepo
from ..anim import MotionButton
from ..theme import color as theme_color


def open_firewall(port: int) -> bool:
    """通过 UAC 提权调用 netsh 加入站放行规则。

    同网其它设备打不开 99% 是 Windows 防火墙拦了入站。``ShellExecuteW`` 的
    ``runas`` 会弹 UAC，用户点「是」后规则即生效；返回 False 表示未提权成功。
    """
    try:
        import ctypes  # noqa: PLC0415

        args = (f'advfirewall firewall add rule name="CxStudy Web {int(port)}" '
                f"dir=in action=allow protocol=TCP localport={int(port)}")
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "netsh", args, None, 0)
        return rc > 32
    except Exception:  # noqa: BLE001
        return False


def qr_pixmap(text: str, size: int = 150):
    """把分享地址画成二维码位图（用已有 qrcode 依赖；失败返回 None，不影响其它功能）。"""
    try:
        import io  # noqa: PLC0415

        import qrcode  # noqa: PLC0415

        img = qrcode.make(text)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        pm = QPixmap()
        if not pm.loadFromData(buf.getvalue(), "PNG"):
            return None
        return pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception:  # noqa: BLE001
        return None


def firewall_rule_exists(port: int) -> bool:
    """检查指定端口是否已有本程序的入站放行规则（避免重复弹 UAC）。"""
    try:
        import subprocess  # noqa: PLC0415

        out = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule",
             f"name=CxStudy Web {int(port)}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return f"CxStudy Web {int(port)}" in (out or "")
    except Exception:  # noqa: BLE001
        return False


#: portal_visit.path → 中文行为（与 web 后台「访问记录」一致）
VISIT_KIND = {"page": "打开查课页", "lookup": "学号查询", "refresh": "手动回源刷新", "ban": "封禁 10 分钟",
              "manual_ban": "永久封禁 IP", "manual_unban": "手动解禁 IP"}


class WebSettingsPage(QWidget):
    """内网查课系统设置页（运营面板）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._httpd = None
        self._running_url = ""      # 查课地址（学员端，公开无口令）
        self._clean_url = ""        # 同 _running_url（兼容旧命名）
        self._admin_url = ""        # 后台地址（独立端口，账号登录 + 可选口令；含 ?token=）
        self._build()
        self._load()
        self._refresh_visits()
        self._visit_timer = QTimer(self)
        self._visit_timer.setInterval(5000)
        self._visit_timer.timeout.connect(self._auto_refresh_visits)
        self._visit_timer.start()

    # ---------------------------------------------------------- 小工具
    @staticmethod
    def _repolish(w: QWidget) -> None:
        try:
            w.style().unpolish(w)
            w.style().polish(w)
            w.update()
        except Exception:  # noqa: BLE001
            pass

    def _set_status(self, text: str, online: bool) -> None:
        self.status.setText(text)
        self.status.setObjectName("svcPillOn" if online else "svcPillOff")
        self._repolish(self.status)

    def _make_table(self, headers: list[str]) -> QTableWidget:
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(30)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.SingleSelection)
        t.setShowGrid(False)
        t.setAlternatingRowColors(True)
        t.setFrameShape(QFrame.NoFrame)
        t.setFocusPolicy(Qt.NoFocus)
        hdr = t.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hdr.setStretchLastSection(False)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        t.setWordWrap(False)
        t.setTextElideMode(Qt.ElideRight)
        t.setMinimumHeight(212)
        t.setMaximumHeight(232)
        return t

    @staticmethod
    def _fill_table(table: QTableWidget, rows: list[tuple], stretch_col: int | None = None) -> None:
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                item = QTableWidgetItem("" if val is None else str(val))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                if c == len(row) - 1 and isinstance(val, str) and len(val) > 20:
                    item.setToolTip(val)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        hdr = table.horizontalHeader()
        last = max(0, table.columnCount() - 1)
        for c in range(last):
            if hdr.sectionSize(c) > 210:
                table.setColumnWidth(c, 210)
        # 默认最后一列自适应剩余宽度并省略号截断，绝不出现横向滚动条；
        # IP 统计表指定「当前状态」列（5）拉伸、「操作」列（6）固定窄列放按钮
        sc = last if stretch_col is None else stretch_col
        for c in range(table.columnCount()):
            hdr.setSectionResizeMode(c, QHeaderView.Interactive)
        hdr.setSectionResizeMode(sc, QHeaderView.Stretch)
        if sc != last:
            hdr.setSectionResizeMode(last, QHeaderView.Fixed)
            table.setColumnWidth(last, 86)

    @staticmethod
    def _ban_info(ip: str) -> dict:
        """该 IP 当前封禁情况：{banned, manual, indefinite, remaining}（来自 http_server 内存 + portal_ban）。"""
        try:
            from ...server import http_server  # noqa: PLC0415

            return dict(http_server._ip_ban_info(ip))
        except Exception:  # noqa: BLE001
            return {"banned": False, "manual": False, "indefinite": False, "remaining": 0}

    def _stat_tile(self, title: str, hint: str) -> tuple[QFrame, QLabel, QLabel]:
        tile = QFrame()
        tile.setObjectName("statTile")
        tile.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        tile.setMinimumHeight(92)
        lay = QVBoxLayout(tile)
        lay.setContentsMargins(16, 11, 16, 11)
        lay.setSpacing(1)
        lab = QLabel(title)
        lab.setObjectName("statTileLabel")
        val = QLabel("0")
        val.setObjectName("statTileValue")
        hint_lab = QLabel(hint)
        hint_lab.setObjectName("statTileHint")
        lay.addWidget(lab)
        lay.addWidget(val)
        lay.addWidget(hint_lab)
        return tile, val, hint_lab

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        content = QWidget()
        outer = QVBoxLayout(content)
        outer.setContentsMargins(26, 20, 26, 18)
        outer.setSpacing(16)

        # ---------- 顶部标题 + 服务状态胶囊 ----------
        header = QHBoxLayout()
        header.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(3)
        title = QLabel("查询系统设置")
        title.setObjectName("pageTitle")
        subtitle = QLabel("内网查课服务 · 查课端免口令公开查询并记录访问 IP，后台端独立端口仅管理员可进。")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        left.addWidget(title)
        left.addWidget(subtitle)
        header.addLayout(left, 1)
        self.status = QLabel("● 未启动")
        self.status.setObjectName("svcPillOff")
        header.addWidget(self.status, 0, Qt.AlignTop | Qt.AlignRight)
        outer.addLayout(header)

        # ---------- 第一行：访问入口（左） + 服务配置（右） ----------
        row1 = QHBoxLayout()
        row1.setSpacing(16)

        access, abody = self._card("访问入口", "查课地址 / 二维码发给学生；后台地址只发给管理员。")
        inner = QHBoxLayout()
        inner.setSpacing(16)

        col = QVBoxLayout()
        col.setSpacing(10)

        # 查课入口
        portal_row = QFrame()
        portal_row.setObjectName("endpointRow")
        pl = QHBoxLayout(portal_row)
        pl.setContentsMargins(14, 10, 10, 10)
        pl.setSpacing(10)
        pv = QVBoxLayout()
        pv.setSpacing(2)
        ptag = QLabel("查课入口 · 学员端")
        ptag.setObjectName("endpointTag")
        self.url_label = QLabel("服务未启动")
        self.url_label.setObjectName("endpointUrlMuted")
        self.url_label.setWordWrap(True)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.url_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        phint = QLabel("无需口令 · 打开即查 · 自动记录访问 IP")
        phint.setObjectName("endpointHint")
        pv.addWidget(ptag)
        pv.addWidget(self.url_label)
        pv.addWidget(phint)
        pl.addLayout(pv, 1)
        self.btn_copy = MotionButton("复制")
        self.btn_copy.setObjectName("ghost")
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.setEnabled(False)
        self.btn_copy.clicked.connect(self._copy)
        pl.addWidget(self.btn_copy, 0, Qt.AlignVCenter)
        col.addWidget(portal_row)

        # 后台入口
        admin_row = QFrame()
        admin_row.setObjectName("endpointRow")
        al = QHBoxLayout(admin_row)
        al.setContentsMargins(14, 10, 10, 10)
        al.setSpacing(10)
        av = QVBoxLayout()
        av.setSpacing(2)
        atag = QLabel("后台入口 · 管理端")
        atag.setObjectName("endpointTag")
        self.admin_url_label = QLabel("服务未启动")
        self.admin_url_label.setObjectName("endpointUrlMuted")
        self.admin_url_label.setWordWrap(True)
        self.admin_url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.admin_url_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        ahint = QLabel("仅管理员使用 · 账号登录 · 口令门槛只保护此端口")
        ahint.setObjectName("endpointHint")
        av.addWidget(atag)
        av.addWidget(self.admin_url_label)
        av.addWidget(ahint)
        al.addLayout(av, 1)
        self.btn_copy_admin = MotionButton("复制")
        self.btn_copy_admin.setObjectName("ghost")
        self.btn_copy_admin.setCursor(Qt.PointingHandCursor)
        self.btn_copy_admin.setEnabled(False)
        self.btn_copy_admin.clicked.connect(self._copy_admin)
        al.addWidget(self.btn_copy_admin, 0, Qt.AlignVCenter)
        col.addWidget(admin_row)

        self.token_hint = QLabel("")
        self.token_hint.setObjectName("dashHint")
        self.token_hint.setWordWrap(True)
        col.addWidget(self.token_hint)
        col.addStretch(1)
        inner.addLayout(col, 1)

        # 二维码列
        qr_col = QVBoxLayout()
        qr_col.setSpacing(6)
        qr_wrap = QFrame()
        qr_wrap.setObjectName("qrFrame")
        qr_wrap.setFixedSize(156, 156)
        qr_lay = QVBoxLayout(qr_wrap)
        qr_lay.setContentsMargins(8, 8, 8, 8)
        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setHidden(True)
        self.qr_placeholder = QLabel("启动服务后\n在此生成查课二维码")
        self.qr_placeholder.setObjectName("qrCaption")
        self.qr_placeholder.setAlignment(Qt.AlignCenter)
        self.qr_placeholder.setWordWrap(True)
        qr_lay.addWidget(self.qr_label)
        qr_lay.addWidget(self.qr_placeholder)
        qr_col.addWidget(qr_wrap, 0, Qt.AlignHCenter)
        qcap = QLabel("手机扫码打开查课页")
        qcap.setObjectName("qrCaption")
        qcap.setAlignment(Qt.AlignHCenter)
        qr_col.addWidget(qcap)
        qr_col.addStretch(1)
        inner.addLayout(qr_col, 0)
        abody.addLayout(inner)
        row1.addWidget(access, 3)

        # 服务配置
        svc, body = self._card("服务配置", "修改后需重新启动服务生效。")
        self.host = QLineEdit()
        self.host.setPlaceholderText("127.0.0.1")
        self.host.setToolTip("127.0.0.1 = 仅本机（默认）；0.0.0.0 = 同网设备可访问。")
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(8600)
        self.port.setAlignment(Qt.AlignCenter)
        self.admin_port = QSpinBox()
        self.admin_port.setRange(1024, 65535)
        self.admin_port.setValue(8601)
        self.admin_port.setAlignment(Qt.AlignCenter)
        self.notice_port = QSpinBox()
        self.notice_port.setRange(1024, 65535)
        self.notice_port.setValue(8602)
        self.notice_port.setAlignment(Qt.AlignCenter)
        self.order_port = QSpinBox()
        self.order_port.setRange(1024, 65535)
        self.order_port.setValue(8888)
        self.order_port.setAlignment(Qt.AlignCenter)

        tok_wrap = QWidget()
        tl = QHBoxLayout(tok_wrap)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(2)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("留空自动生成")
        self.token.setToolTip("后台访问口令：仅保护后台端口；非本机监听留空会自动生成随机口令。")
        self.btn_token_eye = MotionButton("显示")
        self.btn_token_eye.setObjectName("tokenEye")
        self.btn_token_eye.setCursor(Qt.PointingHandCursor)
        self.btn_token_eye.setFixedWidth(46)
        self.btn_token_eye.setToolTip("显示 / 隐藏后台访问口令")
        self.btn_token_eye.clicked.connect(self._toggle_token_visible)
        tl.addWidget(self.token, 1)
        tl.addWidget(self.btn_token_eye, 0)

        self._row(body, "监听地址", "127.0.0.1 仅本机；0.0.0.0 同网可访问。", self.host)
        self._row(body, "查课端口", "学员端，无需口令，记录访问 IP。", self.port)
        self._row(body, "后台端口", "只提供 /admin 管理后台。", self.admin_port)
        self._row(body, "封禁提示端口", "被永久封禁的 IP 访问查课端口会跳转到此端口的提示页。", self.notice_port)
        self._row(body, "自助下单端口", "学员自助下单页（默认 8888）：仅学习通账号密码登录、只同步课程列表；订单需后台审核通过后才开始刷课。", self.order_port)
        self._row(body, "后台访问口令", "仅保护后台端口；非本机留空自动生成。", tok_wrap, last=True)
        row1.addWidget(svc, 2)
        outer.addLayout(row1)

        # ---------- 服务控制条 ----------
        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_start = MotionButton("启动查课服务")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self._start)
        self.btn_stop = MotionButton("停止服务")
        self.btn_stop.setObjectName("ghost")
        self.btn_stop.clicked.connect(self._stop)
        self.btn_stop.setEnabled(False)
        self.btn_open = MotionButton("打开查课页")
        self.btn_open.setObjectName("ghost")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(self._open)
        self.btn_open_admin = MotionButton("打开后台")
        self.btn_open_admin.setObjectName("ghost")
        self.btn_open_admin.setEnabled(False)
        self.btn_open_admin.clicked.connect(self._open_admin)
        self.btn_fw = MotionButton("开放防火墙端口")
        self.btn_fw.setObjectName("ghost")
        self.btn_fw.setToolTip("同一网络下别的设备打不开？点这里：通过管理员权限为查课端口与后台端口加入站放行规则")
        self.btn_fw.clicked.connect(self._open_firewall)
        for b in (self.btn_start, self.btn_stop, self.btn_open, self.btn_open_admin, self.btn_fw):
            btns.addWidget(b)
        btns.addStretch(1)
        self.action_hint = QLabel("提示：修改监听地址 / 端口后请先停止再重新启动。")
        self.action_hint.setObjectName("dashHint")
        btns.addWidget(self.action_hint, 0, Qt.AlignVCenter)
        outer.addLayout(btns)

        # ---------- 访问统计与记录 ----------
        data, dbody = self._card(
            "访问统计与记录",
            "查课端口的每次页面打开、学号查询、手动刷新与封禁都会记录来源 IP；同一 IP 同类请求 60 秒内合并为一条，仅保留最近 5000 条。")
        dhead = QHBoxLayout()
        dhead.setSpacing(8)
        live = QLabel("数据直接读取本机数据库 · 每 5 秒自动刷新")
        live.setObjectName("dashHint")
        dhead.addWidget(live, 1)
        self.btn_refresh_visits = MotionButton("刷新数据")
        self.btn_refresh_visits.setObjectName("ghost")
        self.btn_refresh_visits.clicked.connect(self._refresh_visits)
        dhead.addWidget(self.btn_refresh_visits, 0, Qt.AlignRight)
        dbody.addLayout(dhead)
        dbody.addSpacing(6)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(12)
        tile, self.stat_today_value, self.stat_today_hint = self._stat_tile("今日访问量", "累计 0 次")
        stats_row.addWidget(tile, 1)
        tile, self.stat_ips_value, self.stat_ips_hint = self._stat_tile("今日独立 IP", "累计 0 个 IP")
        stats_row.addWidget(tile, 1)
        tile, self.stat_lookup_value, self.stat_lookup_hint = self._stat_tile("今日学号查询", "累计 0 次")
        stats_row.addWidget(tile, 1)
        tile, self.stat_ban_value, self.stat_ban_hint = self._stat_tile("当前封禁 IP", "当前没有被封禁的 IP")
        self._ban_tile = tile
        stats_row.addWidget(tile, 1)
        dbody.addLayout(stats_row)
        dbody.addSpacing(8)

        self.visit_tabs = QTabWidget()
        self.visit_tabs.setObjectName("visitTabs")
        self.visit_tabs.setDocumentMode(True)

        self.visit_table = self._make_table(["时间", "IP", "行为", "学号 / 账号", "状态", "User-Agent"])
        self.visit_empty = QLabel("暂无访问记录。启动查课服务并把查课地址发给学生后，这里会出现访问明细。")
        self.visit_empty.setObjectName("emptyHint")
        self.visit_empty.setAlignment(Qt.AlignCenter)
        self.visit_tabs.addTab(self._tab_page(self.visit_table, self.visit_empty), "最近访问记录")

        self.ip_table = self._make_table(["IP 地址", "访问次数", "学号查询", "首次访问", "最近访问", "当前状态", "操作"])
        self.ip_table.verticalHeader().setDefaultSectionSize(36)
        self.ip_table.setMinimumHeight(240)
        self.ip_table.setMaximumHeight(260)
        self.ip_table.setToolTip("封禁 / 解禁：只影响查课端口；手动封禁持续到解禁（重启仍生效），自动封禁 10 分钟。点「操作」列的封禁/解禁即可。")
        self.ip_table.cellClicked.connect(self._on_ip_cell_clicked)
        self.ip_empty = QLabel("暂无 IP 记录。")
        self.ip_empty.setObjectName("emptyHint")
        self.ip_empty.setAlignment(Qt.AlignCenter)
        self.visit_tabs.addTab(self._ip_tab_page(), "IP 统计")

        self.daily_table = self._make_table(["日期", "访问量", "独立 IP", "学号查询"])
        self.daily_empty = QLabel("暂无每日访问量数据。")
        self.daily_empty.setObjectName("emptyHint")
        self.daily_empty.setAlignment(Qt.AlignCenter)
        self.visit_tabs.addTab(self._tab_page(self.daily_table, self.daily_empty), "每日访问量")
        dbody.addWidget(self.visit_tabs)
        outer.addWidget(data)
        outer.addStretch(1)

        scroll.setWidget(content)
        root.addWidget(scroll)

    @staticmethod
    def _tab_page(table: QTableWidget, empty: QLabel) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(table)
        lay.addWidget(empty)
        return w

    def _ip_tab_page(self) -> QWidget:
        """IP 统计页签：上方手动封禁/解禁输入栏，下方 IP 表（每行带「封禁 / 解禁」按钮）。"""
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.ban_ip_input = QLineEdit()
        self.ban_ip_input.setPlaceholderText("输入 IP 地址，如 192.168.1.100")
        self.ban_ip_input.setClearButtonEnabled(True)
        self.ban_ip_input.setFixedWidth(230)
        self.ban_ip_input.setToolTip("输入要永久封禁 / 解禁的 IPv4 或 IPv6 地址；回车即永久封禁")
        self.ban_ip_input.returnPressed.connect(self._ban_from_input)
        self.btn_ban_input = MotionButton("永久封禁此 IP")
        self.btn_ban_input.setObjectName("ghost")
        self.btn_ban_input.clicked.connect(self._ban_from_input)
        self.btn_unban_input = MotionButton("解禁此 IP")
        self.btn_unban_input.setObjectName("ghost")
        self.btn_unban_input.clicked.connect(self._unban_from_input)
        bar.addWidget(self.ban_ip_input)
        bar.addWidget(self.btn_ban_input)
        bar.addWidget(self.btn_unban_input)
        bar.addSpacing(6)
        hint = QLabel("永久封禁直到解禁（重启仍生效；被永久封禁访问查课会直接跳转到封禁提示端口）· 自动封禁 10 分钟 · 仅限制查课端口")
        hint.setObjectName("dashHint")
        bar.addWidget(hint, 1)
        lay.addLayout(bar)
        lay.addWidget(self.ip_table)
        lay.addWidget(self.ip_empty)
        return w

    def _card(self, title: str, subtitle: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("sectionCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 12)
        layout.setSpacing(0)
        title_label = QLabel(title)
        title_label.setObjectName("cardTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("cardSubtitle")
        subtitle_label.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addSpacing(3)
        layout.addWidget(subtitle_label)
        layout.addSpacing(10)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        layout.addLayout(body)
        return card, body

    def _row(self, body: QVBoxLayout, title: str, desc: str,
             control: QWidget, last: bool = False) -> None:
        row = QFrame()
        row.setObjectName("settingRow")
        row.setMinimumHeight(56)
        if last:
            row.setStyleSheet("QFrame#settingRow { border-bottom: none; }")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 6, 0, 6)
        layout.setSpacing(12)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        label = QLabel(title)
        label.setObjectName("settingLabel")
        detail = QLabel(desc)
        detail.setObjectName("settingDesc")
        detail.setWordWrap(True)
        labels.addWidget(label)
        labels.addWidget(detail)
        layout.addLayout(labels, 1)
        control.setMinimumWidth(186)
        control.setMaximumWidth(236)
        layout.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        body.addWidget(row)

    # ---------------------------------------------------------- 配置
    def _load(self) -> None:
        self.host.setText(ConfigRepo.get("web.host", "127.0.0.1") or "127.0.0.1")
        try:
            port = int(ConfigRepo.get("web.port", "8600") or 8600)
        except (TypeError, ValueError):
            port = 8600
        self.port.setValue(port)
        try:
            admin_port = int(ConfigRepo.get("web.admin_port", "8601") or 8601)
        except (TypeError, ValueError):
            admin_port = 8601
        self.admin_port.setValue(admin_port)
        try:
            notice_port = int(ConfigRepo.get("web.notice_port", "8602") or 8602)
        except (TypeError, ValueError):
            notice_port = 8602
        self.notice_port.setValue(notice_port)
        try:
            order_port = int(ConfigRepo.get("web.order_port", "8888") or 8888)
        except (TypeError, ValueError):
            order_port = 8888
        if not (1024 <= order_port <= 65535):
            order_port = 8888
        self.order_port.setValue(order_port)
        self.token.setText(ConfigRepo.get("web.token", "") or "")

    def _lan_ip(self) -> str:
        """取本机内网 IP（用于把 0.0.0.0 换成可访问的真实地址）。"""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.connect(("8.8.8.8", 80))
                return sock.getsockname()[0]
            finally:
                sock.close()
        except OSError:
            return "127.0.0.1"

    def _is_running(self) -> bool:
        from ...server import http_server  # noqa: PLC0415

        return self._httpd is not None and http_server.is_running()

    def _toggle_token_visible(self) -> None:
        if self.token.echoMode() == QLineEdit.Password:
            self.token.setEchoMode(QLineEdit.Normal)
            self.btn_token_eye.setText("隐藏")
        else:
            self.token.setEchoMode(QLineEdit.Password)
            self.btn_token_eye.setText("显示")

    # ---------------------------------------------------------- 访问数据
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._refresh_visits()

    def _auto_refresh_visits(self) -> None:
        if self.isVisible():
            self._refresh_visits()

    def _refresh_visits(self) -> None:
        """刷新访问统计卡与三张表（最近访问记录 / IP 统计 / 每日访问量）。"""
        try:
            today = dict(db.query_one(
                "SELECT COUNT(*) AS c, COUNT(DISTINCT ip) AS ips, "
                "COALESCE(SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END),0) AS lookups "
                "FROM portal_visit WHERE created_at >= date('now','localtime')") or {})
            total = dict(db.query_one(
                "SELECT COUNT(*) AS c, COUNT(DISTINCT ip) AS ips, "
                "COALESCE(SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END),0) AS lookups "
                "FROM portal_visit") or {})
            recs = [dict(r) for r in db.query(
                "SELECT created_at, ip, path, query_key, status, ua FROM portal_visit ORDER BY created_at DESC, id DESC LIMIT 200")]
            ips = [dict(r) for r in db.query(
                "SELECT ip, COUNT(*) AS hits, "
                "COALESCE(SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END),0) AS lookups, "
                "COALESCE(SUM(CASE WHEN path='ban' THEN 1 ELSE 0 END),0) AS bans, "
                "MIN(created_at) AS first_seen, MAX(created_at) AS last_seen "
                "FROM portal_visit GROUP BY ip ORDER BY last_seen DESC, MAX(id) DESC LIMIT 200")]
            daily = [dict(r) for r in db.query(
                "SELECT substr(created_at,1,10) AS day, COUNT(*) AS hits, COUNT(DISTINCT ip) AS ips, "
                "COALESCE(SUM(CASE WHEN path='lookup' THEN 1 ELSE 0 END),0) AS lookups "
                "FROM portal_visit GROUP BY substr(created_at,1,10) ORDER BY day DESC LIMIT 7")]
        except Exception:  # noqa: BLE001
            today = {"c": 0, "ips": 0, "lookups": 0}
            total = {"c": 0, "ips": 0, "lookups": 0}
            recs, ips, daily = [], [], []

        banned = 0
        try:
            from ...server import http_server  # noqa: PLC0415

            banned = int(http_server._banned_ip_count())
        except Exception:  # noqa: BLE001
            banned = 0

        self.stat_today_value.setText(str(int(today.get("c") or 0)))
        self.stat_today_hint.setText("累计 " + str(int(total.get("c") or 0)) + " 次")
        self.stat_ips_value.setText(str(int(today.get("ips") or 0)))
        self.stat_ips_hint.setText("累计 " + str(int(total.get("ips") or 0)) + " 个 IP")
        self.stat_lookup_value.setText(str(int(today.get("lookups") or 0)))
        self.stat_lookup_hint.setText("累计 " + str(int(total.get("lookups") or 0)) + " 次")
        self.stat_ban_value.setText(str(banned))
        want = "statTileValueWarn" if banned > 0 else "statTileValue"
        if self.stat_ban_value.objectName() != want:
            self.stat_ban_value.setObjectName(want)
            self._repolish(self.stat_ban_value)
        self.stat_ban_hint.setText("含永久封禁与自动封禁 · 可在下方解禁" if banned else "当前没有被封禁的 IP")

        rows = []
        for r in recs:
            ua = (r.get("ua") or "").strip()
            rows.append((r.get("created_at") or "", r.get("ip") or "", VISIT_KIND.get(r.get("path") or "", r.get("path") or ""),
                         r.get("query_key") or "—", str(r.get("status") or ""), ua or "—"))
        self._fill_table(self.visit_table, rows)
        self.visit_empty.setVisible(not rows)

        ip_rows = []
        ip_meta: list[tuple[str, dict]] = []
        for r in ips:
            ip_addr = str(r.get("ip") or "")
            info = self._ban_info(ip_addr)
            if info.get("banned"):
                if info.get("permanent"):
                    st = "永久封禁"
                elif info.get("manual"):
                    st = f"手动封禁 · 剩余 {int(info.get('remaining') or 0)} 秒"
                else:
                    st = f"封禁中 · 剩余 {int(info.get('remaining') or 0)} 秒"
            else:
                st = "正常"
            action_txt = "解禁" if info.get("banned") else "永久封禁"
            ip_rows.append((ip_addr, str(int(r.get("hits") or 0)), str(int(r.get("lookups") or 0)),
                            r.get("first_seen") or "", r.get("last_seen") or "", st, action_txt))
        self._fill_table(self.ip_table, ip_rows, stretch_col=5)
        # 「操作」列用可点击的单元格文本（不用 cellWidget，避免定时刷新时旧控件残留重影）
        for row in range(len(ip_rows)):
            it = self.ip_table.item(row, 6)
            if it is None:
                continue
            it.setTextAlignment(Qt.AlignCenter)
            txt = it.text()
            try:
                it.setForeground(QBrush(QColor(theme_color("accent" if txt == "解禁" else "danger"))))
            except Exception:  # noqa: BLE001
                pass
            it.setToolTip("点击解除该 IP 的封禁（含永久封禁与自动封禁），立即恢复访问" if txt == "解禁"
                          else "点击永久封禁该 IP（直到手动解禁；访问查课端口会跳转到封禁提示页面）")
        self.ip_empty.setVisible(not ip_rows)

        day_rows = [(str(r.get("day") or ""), str(int(r.get("hits") or 0)), str(int(r.get("ips") or 0)),
                     str(int(r.get("lookups") or 0))) for r in daily]
        self._fill_table(self.daily_table, day_rows)
        self.daily_empty.setVisible(not day_rows)

    # ---------------------------------------------------------- 启停
    def _start(self) -> None:
        if self._is_running():
            return
        host = self.host.text().strip() or "127.0.0.1"
        port = int(self.port.value())
        admin_port = int(self.admin_port.value())
        notice_port = int(self.notice_port.value())
        order_port = int(self.order_port.value())
        token = self.token.text().strip()
        if len({port, admin_port, notice_port, order_port}) != 4:
            QMessageBox.warning(self, "启动失败", "查课端口、后台端口、封禁提示端口与自助下单端口必须互不相同，请改成四个不同的端口。")
            return
        try:
            from ...server import http_server  # noqa: PLC0415

            self._httpd = http_server.start(host, port, token, admin_port=admin_port, notice_port=notice_port,
                                            order_port=order_port)
            # 监听非回环地址且未填口令时，服务端会强制生成随机口令（仅保护后台端口）：取回生效值回填并持久化
            effective = http_server.get_token()
            real_admin_port = http_server.get_admin_port()
            real_notice_port = http_server.get_notice_port()
            real_order_port = http_server.get_order_port()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self, "启动失败",
                f"端口 {port}（查课）/ {admin_port}（后台）/ {notice_port}（封禁提示）/ {order_port}（自助下单）可能被占用、地址不可用或互相冲突：\n{exc}")
            self._httpd = None
            return
        token = effective
        if self.token.text().strip() != token:
            self.token.setText(token)
        ConfigRepo.set("web.host", host)
        ConfigRepo.set("web.port", str(port))
        ConfigRepo.set("web.admin_port", str(real_admin_port))
        ConfigRepo.set("web.notice_port", str(real_notice_port))
        ConfigRepo.set("web.order_port", str(real_order_port))
        ConfigRepo.set("web.token", token)
        # 只有监听非回环地址时才需要入站放行（查课、后台、封禁提示与自助下单四个端口都要）；仅本机访问不弹 UAC。
        from ...server.http_server import _is_loopback  # noqa: PLC0415

        if not _is_loopback(host):
            for p in (port, real_admin_port, real_notice_port, real_order_port):
                if not firewall_rule_exists(p):
                    open_firewall(p)
        show_host = host if host not in ("0.0.0.0", "") else self._lan_ip()
        clean = f"http://{show_host}:{port}/"
        self._clean_url = clean
        self._running_url = clean          # 查课页：无口令，公开地址
        require_token = True
        try:
            require_token = ConfigRepo.get("web.admin_require_token", "1") != "0"
        except Exception:  # noqa: BLE001
            require_token = True
        admin_display = f"http://{show_host}:{real_admin_port}/admin"
        full_admin = admin_display + (f"?token={token}" if token and require_token else "")
        self._admin_url = full_admin
        self._set_status("● 运行中", True)
        self.url_label.setText(clean)
        self.url_label.setObjectName("endpointUrl")
        self._repolish(self.url_label)
        self.admin_url_label.setText(admin_display)
        self.admin_url_label.setObjectName("endpointUrl")
        self._repolish(self.admin_url_label)
        self.token_hint.setText(
            "后台访问口令已生效：仅保护后台端口，点右侧「显示」可查看；请只发给管理员。"
            if token else "未设置后台访问口令：后台仅凭账号登录（非本机监听会自动生成口令）。")
        pm = qr_pixmap(clean, 140)         # 二维码只编码查课地址（干净、无口令）
        if pm is not None:
            self.qr_label.setPixmap(pm)
            self.qr_label.setHidden(False)
            self.qr_placeholder.setHidden(True)
        else:
            self.qr_label.setHidden(True)
            self.qr_placeholder.setHidden(False)
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        for b in (self.btn_open, self.btn_open_admin, self.btn_copy, self.btn_copy_admin):
            b.setEnabled(True)
        self.action_hint.setText("服务运行中：查课地址可直接发给学生；后台地址只发给管理员。")
        self._refresh_visits()
        bootstrap = http_server.get_bootstrap_password()
        if bootstrap and self.isVisible():
            QMessageBox.information(
                self, "后台初始管理员",
                "已创建网页后台管理员 admin。\n初始密码：" + bootstrap +
                "\n请登录后立即修改。")

    def _stop(self) -> None:
        if not self._is_running():
            return
        from ...server import http_server  # noqa: PLC0415

        http_server.stop_current()
        self._httpd = None
        self._running_url = ""
        self._clean_url = ""
        self._admin_url = ""
        self.qr_label.clear()
        self.qr_label.setHidden(True)
        self.qr_placeholder.setHidden(False)
        self._set_status("● 未启动", False)
        for lab in (self.url_label, self.admin_url_label):
            lab.setText("服务未启动")
            lab.setObjectName("endpointUrlMuted")
            self._repolish(lab)
        self.token_hint.setText("")
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        for b in (self.btn_open, self.btn_open_admin, self.btn_copy, self.btn_copy_admin):
            b.setEnabled(False)
        self.action_hint.setText("服务已停止。历史访问记录仍保留在下方，随时可重新启动。")
        self._refresh_visits()

    # ---------------------------------------------------------- 手动封禁 / 解禁 IP
    def _ask(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def _do_ban(self, ip: str) -> bool:
        try:
            from ...server import http_server  # noqa: PLC0415

            res = http_server.permanent_ban_ip(ip, actor="桌面端")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "永久封禁失败", f"封禁 IP 时出错：{exc}")
            return False
        if not res.get("ok"):
            QMessageBox.warning(self, "永久封禁失败", str(res.get("message") or res.get("error") or "未知错误"))
            return False
        port = http_server.get_notice_port()
        where = f"（提示端口 {port}）" if port else ""
        self.action_hint.setText(f"已永久封禁 IP {res['ip']}，直到手动解禁；该 IP 访问查课端口会直接跳转到封禁提示页面{where}，后台端口不受影响。")
        self._refresh_visits()
        return True

    def _do_unban(self, ip: str) -> bool:
        try:
            from ...server import http_server  # noqa: PLC0415

            res = http_server.manual_unban_ip(ip, actor="桌面端")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "解禁失败", f"解禁 IP 时出错：{exc}")
            return False
        if not res.get("ok"):
            QMessageBox.warning(self, "解禁失败", str(res.get("message") or res.get("error") or "未知错误"))
            return False
        tail = "" if res.get("was_banned") else "（该 IP 当时未被封禁）"
        self.action_hint.setText(f"已解禁 IP {res['ip']}{tail}，立即恢复访问查课端口。")
        self._refresh_visits()
        return True

    def _on_ip_cell_clicked(self, row: int, col: int) -> None:
        """IP 表「操作」列（第 7 列，索引 6）点击：封禁 ↔ 解禁。"""
        if col != 6:
            return
        it = self.ip_table.item(row, 0)
        if it is not None and it.text():
            self._on_ip_action(it.text())

    def _on_ip_action(self, ip: str) -> None:
        """行内按钮：当前封禁中 → 解禁；正常 → 封禁（均先确认）。"""
        info = self._ban_info(ip)
        if info.get("banned"):
            if not self._ask("解禁 IP", f"确定解禁 IP {ip}？\n解禁后该 IP 立即恢复访问查课端口。\n"
                                       "（若为自动限速封禁，会同时清空其违规计数与额度。）"):
                return
            self._do_unban(ip)
        else:
            if not self._ask("永久封禁 IP", f"确定永久封禁 IP {ip}？\n封禁后该 IP 访问查课端口会被直接跳转到封禁提示页面"
                                           "「您的IP已被永久封禁，如有问题请联系管理员」，直到你点击「解禁」为止；后台端口不受影响。"):
                return
            self._do_ban(ip)

    def _ban_from_input(self) -> None:
        from ...server import http_server  # noqa: PLC0415

        ip = self.ban_ip_input.text().strip()
        if not ip:
            QMessageBox.information(self, "提示", "请输入要永久封禁的 IP 地址。")
            return
        if not http_server._valid_ip(ip):
            QMessageBox.warning(self, "IP 地址格式不正确", "请输入合法的 IPv4 或 IPv6 地址，例如 192.168.1.100。")
            return
        info = self._ban_info(ip)
        if info.get("banned"):
            QMessageBox.information(self, "提示", f"IP {ip} 当前已在封禁中，无需重复封禁；如需解除请点「解禁此 IP」。")
            return
        if not self._ask("永久封禁 IP", f"确定永久封禁 IP {ip}？\n封禁后该 IP 访问查课端口会被直接跳转到封禁提示页面"
                                       "「您的IP已被永久封禁，如有问题请联系管理员」，直到你点击「解禁」为止；后台端口不受影响。"):
            return
        if self._do_ban(ip):
            self.ban_ip_input.clear()

    def _unban_from_input(self) -> None:
        from ...server import http_server  # noqa: PLC0415

        ip = self.ban_ip_input.text().strip()
        if not ip:
            QMessageBox.information(self, "提示", "请输入要解禁的 IP 地址。")
            return
        if not http_server._valid_ip(ip):
            QMessageBox.warning(self, "IP 地址格式不正确", "请输入合法的 IPv4 或 IPv6 地址，例如 192.168.1.100。")
            return
        info = self._ban_info(ip)
        if info.get("banned"):
            tip = "解禁后该 IP 立即恢复访问查课端口。" + ("（自动限速封禁会同时清空其违规计数与额度。）" if not info.get("manual") else "")
        else:
            tip = "该 IP 当前未被封禁；仍会清除可能残留的违规计数。"
        if not self._ask("解禁 IP", f"确定解禁 IP {ip}？\n{tip}"):
            return
        if self._do_unban(ip):
            self.ban_ip_input.clear()

    def _open(self) -> None:
        if not self._is_running():
            QMessageBox.information(self, "提示", "请先启动查课服务")
            return
        QDesktopServices.openUrl(QUrl(self._running_url))

    def _open_admin(self) -> None:
        if not self._is_running() or not self._admin_url:
            QMessageBox.information(self, "提示", "请先启动网页服务")
            return
        QDesktopServices.openUrl(QUrl(self._admin_url))

    def _open_firewall(self) -> None:
        ports = [int(self.port.value()), int(self.admin_port.value()), int(self.notice_port.value()),
                 int(self.order_port.value())]
        opened = [open_firewall(p) for p in ports if not firewall_rule_exists(p)]
        if all(opened) or not opened:
            QMessageBox.information(
                self, "已请求开放",
                f"已请求以管理员权限开放入站：查课端口 {ports[0]}、后台端口 {ports[1]}、封禁提示端口 {ports[2]}、自助下单端口 {ports[3]}。\n"
                "若弹出 UAC 请点「是」，之后同一网络下的其他设备即可访问查课页、封禁提示页与自助下单页。")
        else:
            QMessageBox.warning(
                self, "开放失败",
                "未能自动提权。请右键程序「以管理员身份运行」，或手动执行：\n\n"
                + "\n".join(
                    f'netsh advfirewall firewall add rule name="CxStudy Web {p}" '
                    f"dir=in action=allow protocol=TCP localport={p}" for p in ports))

    def _copy(self) -> None:
        if not self._is_running() or not self._running_url:
            QMessageBox.information(self, "提示", "请先启动查课服务")
            return
        from PySide6.QtWidgets import QApplication  # noqa: PLC0415

        # 查课地址永远不含口令（公开给学员）
        QApplication.clipboard().setText(self._clean_url)
        self.action_hint.setText("查课地址已复制到剪贴板，可直接发给学员。")

    def _copy_admin(self) -> None:
        if not self._is_running() or not self._admin_url:
            QMessageBox.information(self, "提示", "请先启动网页服务")
            return
        from PySide6.QtWidgets import QApplication  # noqa: PLC0415

        # 后台地址（含 ?token= 时）只复制给管理员
        QApplication.clipboard().setText(self._admin_url)
        self.action_hint.setText("后台地址已复制到剪贴板（含后台口令时请只发给管理员）。")

    def shutdown(self) -> None:
        """主窗口关闭时调用，避免服务线程挂着。"""
        try:
            self._visit_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._stop()
