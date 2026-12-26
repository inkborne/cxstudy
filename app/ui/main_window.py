# -*- coding: utf-8 -*-
"""主窗口：左账号 / 右功能页 / 底状态栏。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import threading
import time

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStyledItemDelegate,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..constants import AccountState
from ..core.bus import (
    EV_ACCOUNT,
    EV_ERROR,
    EV_FACE_VERIFY,
    EV_PROGRESS,
    EV_QUEUE,
    EV_RUN,
    bus,
    emit_log,
)
from ..core.notify import notify_event
from ..core.repo import AccountRepo, ConfigRepo, CourseRepo
from ..engines.account import account_manager
from ..scheduler.schedule import ScheduleRunner, collect_scheduled_units
from ..scheduler.scheduler import Scheduler
from ..scheduler.task import UnitState
from .pages import (
    AccountPage,
    BankPage,
    CoursePage,
    HistoryPage,
    IpManagePage,
    MonitorPage,
    OrderPage,
    SettingsPage,
    WebAdminPage,
    WebSettingsPage,
)
from .theme import apply_theme, color as theme_color  # noqa: F401  (供 main 复用)
from .workers import run_async

from .anim import MotionButton, StyledMenu

class _OrderSubmitSignal(QObject):
    """后台审核通过 → 主线程提交刷课（工作线程 emit，Qt 自动排队到主线程槽）。"""

    units = Signal(object)


class _AccountDelegate(QStyledItemDelegate):
    """账号项自定义绘制：姓名（大·亮）+ 学号（小·灰）。

    ⚠️ 不用 setItemWidget：widget 在 ::item QSS（padding+margin+border+radius 组合）
    下会让中文**重影**（实测隔离确认）。自定义 delegate 直接画则始终干净。
    """

    def paint(self, painter, option, index):
        # 先让基类画背景/选中态（::item:selected 的圆角框），再画文字
        super().paint(painter, option, index)
        name = str(index.data(Qt.UserRole + 1) or "")
        xh = str(index.data(Qt.UserRole + 2) or "")
        rect = option.rect
        painter.save()
        # 像素字号而不是磅值：15pt/10pt/9pt 在 96dpi 是 20/13.33/12px，13.33 落在分数像素上会发虚
        f_name = QFont("Microsoft YaHei")
        f_name.setPixelSize(20)
        f_small = QFont("Microsoft YaHei")
        f_small.setPixelSize(12)
        # 姓名
        painter.setFont(f_name)
        painter.setPen(QColor(theme_color("text")))
        painter.drawText(rect.adjusted(12, 2, -12, -22),
                         Qt.AlignLeft | Qt.AlignVCenter, name)
        # 学号
        painter.setFont(f_small)
        painter.setPen(QColor(theme_color("textSecondary")))
        painter.drawText(rect.adjusted(12, 22, -12, -2),
                         Qt.AlignLeft | Qt.AlignVCenter, xh)
        # 会话失效的账号在右侧标「需重登」，一眼看出哪些没校验通过
        if bool(index.data(Qt.UserRole + 3)):
            painter.setFont(f_small)
            painter.setPen(QColor(theme_color("danger")))
            painter.drawText(rect.adjusted(0, 2, -12, -22),
                             Qt.AlignRight | Qt.AlignVCenter, "需重登")
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(0, 52)


STATE_DOT = {
    AccountState.ONLINE.value: "🟢",
    AccountState.NEED_LOGIN.value: "🟡",
    AccountState.EXPIRED.value: "🟠",
    AccountState.RISK.value: "🔴",
    AccountState.DISABLED.value: "⚪",
}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CxStudy · 学习通自动化")
        self.resize(1360, 860)
        self.current_account_id: int | None = None
        self.config = ConfigRepo.load_all()

        # 混合执行器：文档/PPT 用内置 Chromium（不弹窗口），视频用外置 Edge
        # （内置 QtWebEngine 没有 H.264 解码器，播不了学习通的 mp4）
        from ..browser.mixed import mixed_executor_factory

        try:
            _mc = int(float(self.config.get("study.max_concurrency", "3") or 3))
        except (TypeError, ValueError):
            _mc = 3   # 脏配置值不能让主窗口构造直接炸掉（设置页有容错，主窗也要有）
        self.scheduler = Scheduler(
            max_concurrency=max(1, min(8, _mc)),
            config=self.config,
            page_executor_factory=mixed_executor_factory,
        )
        try:  # 内网查课页/后台「运行状态」只读读取桌面端正在跑的单元
            from ..scheduler.scheduler import set_live_scheduler

            set_live_scheduler(self.scheduler)
        except Exception:  # noqa: BLE001
            pass
        try:  # 自助下单审核通过 → 主线程提交调度器开始刷课
            from ..server.order_service import set_order_start_handler

            self._order_signal = _OrderSubmitSignal(self)
            self._order_signal.units.connect(self._on_order_submit_request)
            set_order_start_handler(self._order_start_handler)
        except Exception:  # noqa: BLE001
            pass

        self._build()
        self._wire()
        self._startup()

    # ============================================================== 布局
    def _build(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶部
        header = QFrame()
        header.setObjectName("header")
        header.setMinimumHeight(72)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 11, 20, 11)
        hl.setSpacing(12)

        mark = QLabel("C")
        mark.setObjectName("brandMark")
        mark.setFixedSize(38, 38)
        mark.setAlignment(Qt.AlignCenter)

        brand = QVBoxLayout()
        brand.setSpacing(1)
        title = QLabel("CxStudy")
        title.setObjectName("headerTitle")
        from .. import VERSION_TAG

        sub = QLabel("多账号自动刷课")
        sub.setObjectName("headerSub")
        brand.addWidget(title)
        brand.addWidget(sub)

        # 版本号不做成顶栏徽标（badge），放状态栏右侧当一行灰字
        version = QLabel(VERSION_TAG)
        version.setObjectName("statusVersion")
        version.setToolTip("当前版本号")
        self._version_label = version

        hl.addWidget(mark)
        hl.addLayout(brand)
        hl.addStretch(1)

        progress_card = QFrame()
        progress_card.setObjectName("progressCard")
        progress_card.setFixedWidth(286)
        progress_layout = QVBoxLayout(progress_card)
        progress_layout.setContentsMargins(13, 8, 13, 9)
        progress_layout.setSpacing(5)

        progress_head = QHBoxLayout()
        progress_head.setSpacing(8)
        progress_title = QLabel("总学习进度")
        progress_title.setObjectName("progressLabel")
        self.header_text = QLabel("0%")
        self.header_text.setObjectName("progressValue")
        progress_head.addWidget(progress_title)
        progress_head.addStretch(1)
        progress_head.addWidget(self.header_text)

        self.header_bar = QProgressBar()
        self.header_bar.setRange(0, 100)
        self.header_bar.setTextVisible(False)
        progress_layout.addLayout(progress_head)
        progress_layout.addWidget(self.header_bar)
        hl.addWidget(progress_card, 0, Qt.AlignVCenter)
        root.addWidget(header)

        # 主体
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_side())
        splitter.addWidget(self._build_tabs())
        splitter.setSizes([278, 1082])
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)
        self.setCentralWidget(central)

        # 状态栏
        self.status_label = QLabel("就绪")
        # 动态状态文本不定宽会把窗口最小宽度顶来顶去
        self.status_label.setMinimumWidth(0)
        self.status_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.statusBar().addWidget(self.status_label, 1)
        self.queue_label = QLabel("队列 0")
        self.queue_label.setFixedWidth(160)
        self.statusBar().addPermanentWidget(self.queue_label)
        self.statusBar().addPermanentWidget(self._version_label)

        self._build_tray()

    def _build_side(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("sidePanel")
        panel.setMinimumWidth(244)
        panel.setMaximumWidth(320)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setContentsMargins(2, 0, 0, 0)
        row.setSpacing(8)
        heading = QVBoxLayout()
        heading.setSpacing(1)
        label = QLabel("账号")
        label.setObjectName("sideTitle")
        heading.addWidget(label)
        row.addLayout(heading, 1)

        self.btn_new = MotionButton("添加账号")
        self.btn_new.setObjectName("addAccount")
        self.btn_new.setMinimumWidth(86)
        self.btn_new.setFixedHeight(34)
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_new.setToolTip("添加学习通账号（账号密码登录或内置浏览器扫码登录）")
        row.addWidget(self.btn_new, 0, Qt.AlignTop)
        layout.addLayout(row)

        self.account_list = QListWidget()
        self.account_list.setObjectName("accountList")
        self.account_list.setIconSize(QSize(10, 10))
        self.account_list.setSpacing(4)
        self.account_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.account_list.setItemDelegate(_AccountDelegate(self.account_list))
        # 右击账号：弹出该账号全部可显示信息 + 操作
        self.account_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.account_list.customContextMenuRequested.connect(self._account_context_menu)
        layout.addWidget(self.account_list, 1)

        self.btn_refresh_all = MotionButton("校验全部会话")
        self.btn_refresh_all.setObjectName("ghost")
        layout.addWidget(self.btn_refresh_all)
        return panel

    def _build_tabs(self) -> QWidget:
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(False)
        self.course_page = CoursePage()
        self.monitor_page = MonitorPage()
        self.bank_page = BankPage()
        self.history_page = HistoryPage()
        self.settings_page = SettingsPage()
        self.web_settings_page = WebSettingsPage()
        self.order_page = OrderPage()
        self.ip_manage_page = IpManagePage()
        self.web_admin_page = WebAdminPage()
        self.account_page = AccountPage(self.profiles())
        self.monitor_page.set_scheduler(self.scheduler)

        self.tabs.addTab(self.course_page, "课程")
        self.tabs.addTab(self.monitor_page, "运行监控")
        self.tabs.addTab(self.account_page, "账号管理")
        self.tabs.addTab(self.bank_page, "题库")
        self.tabs.addTab(self.history_page, "历史日志")
        self.tabs.addTab(self.settings_page, "配置")
        self.tabs.addTab(self.web_settings_page, "查询系统设置")
        self.tabs.addTab(self.order_page, "自助下单")
        self.tabs.addTab(self.ip_manage_page, "IP管理系统")
        self.tabs.addTab(self.web_admin_page, "后台系统管理")
        self.tabs.tabBar().setExpanding(False)
        return self.tabs

    def profiles(self):
        from ..browser.profile import profile_manager

        return profile_manager

    # ============================================================== 托盘
    def _app_icon(self) -> QIcon:
        """应用图标：优先用打包进来的 PNG，取不到就用代码画一个。

        原来用 ``style().standardIcon(SP_ComputerIcon)``，在某些 Windows 主题下
        会返回一个**空/全透明的图标**，最小化到托盘后就看不见了。
        """
        from .. import paths

        # Windows 托盘优先使用包含多分辨率的 ICO，避免系统缩放后只取到
        # 单张 PNG 并显示成模糊或不可见的小图标。
        for name in ("app.ico", "app_icon_256.png"):
            path = paths.resource(name)
            try:
                if path.exists():
                    icon = QIcon(str(path))
                    if not icon.isNull() and not icon.pixmap(32, 32).isNull():
                        return icon
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True); continue
        # 兜底：直接画（不依赖任何文件和系统主题）
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap

        pix = QPixmap(64, 64)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#2f6fed"))
        painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
        pen = QPen(QColor("#ffffff"))
        pen.setWidth(8)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        tick = QPainterPath()
        tick.moveTo(QPointF(17, 34))
        tick.lineTo(QPointF(28, 46))
        tick.lineTo(QPointF(47, 19))
        painter.drawPath(tick)
        painter.end()
        return QIcon(pix)

    def _build_tray(self) -> None:
        icon = self._app_icon()
        app = QApplication.instance() or self
        self._tray_icon = icon
        self.setWindowIcon(icon)                    # 任务栏图标也用它
        # 托盘必须比主窗口显示/隐藏状态更长寿。挂到 QApplication 上，并在
        # Python 侧保留 icon/menu 强引用，避免窗口隐藏后对象被回收。
        self.tray = QSystemTrayIcon(icon, app)
        menu = StyledMenu(self)
        self.tray_menu = menu
        self.act_show = QAction("显示主窗口", self)
        self.act_show.triggered.connect(self._restore)
        self.act_show_tray = QAction("显示托盘图标", self)
        self.act_show_tray.triggered.connect(self._show_tray_icon)
        self.act_tray_settings = QAction("托盘图标不可见？打开系统设置", self)
        self.act_tray_settings.triggered.connect(self._open_tray_settings)
        self.act_quit = QAction("退出", self)
        self.act_quit.triggered.connect(self._quit_app)
        menu.addAction(self.act_show)
        menu.addAction(self.act_show_tray)
        menu.addAction(self.act_tray_settings)
        menu.addSeparator()
        menu.addAction(self.act_quit)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("CxStudy 学习通自动化")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.messageClicked.connect(self._restore)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._restore()

    def _show_tray_icon(self) -> bool:
        """确保图标已添加；Windows 是否放入溢出区由系统设置决定。"""
        tray = getattr(self, "tray", None)
        available = QSystemTrayIcon.isSystemTrayAvailable()
        if tray is not None and available:
            icon = getattr(self, "_tray_icon", None)
            if icon is None or icon.isNull():
                icon = self._app_icon()
                self._tray_icon = icon
            tray.setIcon(icon)
            tray.setToolTip("CxStudy 学习通自动化")
            if not tray.isVisible():
                tray.show()
            # 某些 Windows 11 外壳会在最后一个可见窗口隐藏后清掉图标；
            # 无条件重申一次 visible，让 Shell_NotifyIcon 重新登记。
            tray.setVisible(True)
        return bool(tray is not None and available and tray.isVisible())

    def _refresh_tray_after_minimize(self) -> None:
        """最小化后重申托盘，同时保留任务栏按钮作为可见兜底。"""
        if self.isVisible() and not self.isMinimized():
            return
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = self.tray
        # Windows 11 有时保留 Qt 的 visible=True，却已从通知区域移除图标。
        # 这里对 Shell 做一次真正的取消登记/重新登记。
        try:
            tray.setVisible(False)
            tray.setIcon(self._tray_icon)
            tray.setToolTip("CxStudy 学习通自动化")
            tray.setVisible(True)
        except Exception:
            self._show_tray_icon()

    def _open_tray_settings(self) -> None:
        QDesktopServices.openUrl(QUrl("ms-settings:taskbar"))

    def _minimize_to_tray(self) -> None:
        if not self._show_tray_icon():
            self.status_label.setText("系统托盘不可用，窗口保持在任务栏")
            return
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage(
                "CxStudy 正在托盘运行",
                "如果任务栏没有看到 C 图标，请点任务栏右下角 ^，或右键托盘图标打开“托盘图标不可见？打开系统设置”。",
                QSystemTrayIcon.Information,
                6000,
            )
        # 不再 hide() 主窗口。Windows 可能把 QSystemTrayIcon 放进“^”溢出区，
        # 若同时隐藏任务栏按钮，用户就完全看不到应用入口。保留正常最小化按钮，
        # 同时维护托盘图标，两个恢复入口至少始终有一个可见。
        self.status_label.setText("已最小化：任务栏与托盘图标保持可见")
        for delay in (0, 250, 900):
            QTimer.singleShot(delay, self._refresh_tray_after_minimize)

    def _quit_app(self) -> None:
        timer = getattr(self, "tray_watchdog", None)
        if timer is not None:
            timer.stop()
        if self.tray:
            self.tray.hide()
        self.close()

        QApplication.quit()

    # ============================================================== 信号
    def _wire(self) -> None:
        self.account_list.currentItemChanged.connect(self._on_account_item)
        self.btn_new.clicked.connect(self.account_page.add_account)
        self.btn_refresh_all.clicked.connect(self._verify_all)
        # 快捷键：F5 校验全部会话
        _f5 = QShortcut(QKeySequence("F5"), self)
        _f5.activated.connect(self._verify_all)
        self._f5_sc = _f5
        self.account_page.account_selected.connect(self._select_account_by_id)
        self.account_page.accounts_changed.connect(self.reload_accounts)
        # 删除账号前查调度器：运行/排队中的账号不允许删（防止抽走工作线程的 client）
        self.account_page.running_accounts_provider = self._running_account_ids
        self.course_page.start_requested.connect(self._start_courses)
        self.course_page.only_mode_requested.connect(self._set_only_mode)

        bus.on(EV_ACCOUNT, self._on_account_change)
        bus.on(EV_PROGRESS, self._on_progress)
        bus.on(EV_QUEUE, self._on_queue)
        # 配置保存后重启用停保活定时器（以前保存后不生效直到重启）
        self.settings_page.saved.connect(self._apply_keep_alive)
        bus.on(EV_RUN, self._on_run)
        bus.on(EV_ERROR, self._on_error_event)
        bus.on(EV_FACE_VERIFY, self._on_face_verify)

    # ============================================================== 启动
    def _startup(self) -> None:
        self.reload_accounts()
        QTimer.singleShot(600, self._verify_all)

        self.keep_timer = QTimer(self)
        self.keep_timer.timeout.connect(self._keep_alive)
        self._apply_keep_alive()

        # 定时刷课：默认关闭（schedule.enabled=0）；每 15 秒读一次配置判定，启动后延迟检查一次
        self._schedule_runner = ScheduleRunner(
            cfg_get=ConfigRepo.load_all,
            enqueue_all=self._auto_start_scheduled,
            stop_all=self._schedule_stop_all,
            active_count=self._schedule_active_count,
            on_event=self._on_schedule_event,
        )
        self._schedule_timer = QTimer(self)
        self._schedule_timer.setInterval(15000)
        self._schedule_timer.timeout.connect(self._check_schedule)
        self._schedule_timer.start()
        QTimer.singleShot(2500, self._check_schedule)

        self._tray_hint_shown = False
        QTimer.singleShot(300, self._show_tray_icon)
        # 常驻看门狗：窗口可见或已隐藏都保持托盘登记；退出时由 _quit_app 停止。
        self.tray_watchdog = QTimer(self)
        self.tray_watchdog.setInterval(3000)
        self.tray_watchdog.timeout.connect(self._check_tray_alive)
        self.tray_watchdog.start()
        emit_log("INFO", "app", "程序启动完成")

    def _check_tray_alive(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if not self._show_tray_icon() and not self.isVisible():
            # 极端情况下重新建立一次，避免 Qt 内部 visible 标记与 Shell 状态脱节。
            try:
                self.tray.hide()
                self.tray.setIcon(self._tray_icon)
                self.tray.show()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    def _verify_all(self) -> None:
        self.status_label.setText("正在校验会话…")
        run_async(account_manager.verify_all, on_done=self._after_verify_all,
                  on_error=lambda m: self.status_label.setText(f"校验失败：{m}"))

    def _after_verify_all(self, result: dict) -> None:
        ok = sum(1 for v in (result or {}).values() if v)
        self.status_label.setText(f"会话校验完成：{ok}/{len(result or {})} 有效")
        self.reload_accounts()

    def _keep_alive(self) -> None:
        def _work():
            for s in account_manager.load_all():
                try:
                    s.keep_alive()
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True); continue
            return True

        run_async(_work)

    def _apply_keep_alive(self) -> None:
        """按当前配置启停保活定时器（启动和设置保存后都要调用）。

        以前只在启动读一次：保存后开启/取消都不生效到重启，与设置页
        “下一次任务开始时生效”的文案不符。
        """
        try:
            interval = int(float(ConfigRepo.get("runtime.keep_alive_interval", "600") or 600))
        except (TypeError, ValueError):
            interval = 600
        if ConfigRepo.get("runtime.keep_alive", "1") == "1":
            self.keep_timer.start(max(60, interval) * 1000)
        else:
            self.keep_timer.stop()

    # ============================================================== 账号列表
    def reload_accounts(self) -> None:
        accounts = AccountRepo.list_all()
        self.account_list.blockSignals(True)
        self.account_list.clear()
        current_valid = False
        for acc in accounts:
            extra = acc.get("extra") or {}
            name = acc.get("remark") or extra.get("name") or str(acc["uid"])
            xh = extra.get("uname") or acc["uid"]
            # 美化：用自定义 widget 渲染（QListWidgetItem 直接放富文本会当纯文本显示
            # <div...> 代码）。只显示 姓名（加粗）+ 学号（灰色小字）。
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 52))
            item.setData(Qt.UserRole, int(acc["id"]))
            # 姓名/学号交给 _AccountDelegate 画（不用 setItemWidget——widget 在
            # ::item QSS 组合下会让中文重影）。
            item.setData(Qt.UserRole + 1, name)
            item.setData(Qt.UserRole + 2, f"学号 {xh}")
            item.setData(Qt.UserRole + 3, acc.get("state") != AccountState.ONLINE.value)
            item.setToolTip(f"{name}\n学号: {xh}\nUID: {acc['uid']}\n"
                            f"状态: {acc.get('state')}\n最后登录: {acc.get('last_login_at') or '—'}")
            self.account_list.addItem(item)
            if self.current_account_id == acc["id"]:
                self.account_list.setCurrentItem(item)
                current_valid = True
        self.account_list.blockSignals(False)
        # 删除的账号若正是当前选中账号：解绑课程页，避免拿已删的幽灵账号去提交刷课
        if not current_valid and self.current_account_id is not None:
            self.current_account_id = None
            self.course_page.set_account(None)
            self.status_label.setText("就绪（当前账号已删除）")
        if accounts and self.current_account_id is None:
            self.account_list.setCurrentRow(0)
        # 账号新增 / 删除 / 改名后同步运行监控的日志账号下拉与显示名称
        monitor = getattr(self, "monitor_page", None)
        if monitor is not None:
            try:
                monitor.refresh_accounts()
            except Exception:  # noqa: BLE001
                pass

    def _on_account_item(self, current: QListWidgetItem, _prev) -> None:
        if current is None:
            return
        account_id = int(current.data(Qt.UserRole))
        self._select_account(account_id)

    def _account_context_menu(self, pos) -> None:
        """右击账号：把该账号所有能显示的信息都列出来 + 常用操作。"""
        item = self.account_list.itemAt(pos)
        if item is None:
            return
        account_id = int(item.data(Qt.UserRole))
        acc = AccountRepo.get(account_id)
        if not acc:
            return
        extra = acc.get("extra") or {}
        name = acc.get("remark") or extra.get("name") or str(acc["uid"])
        xh = extra.get("uname") or acc["uid"]
        try:
            n_courses = len(CourseRepo.list_for_account(account_id))
        except Exception:
            n_courses = 0
        state_label = {"online": "在线", "offline": "离线",
                       "expired": "会话过期"}.get(
            str(acc.get("state") or ""), acc.get("state") or "—")
        rows = [
            ("姓名", extra.get("name") or "—"),
            ("备注", acc.get("remark") or "—"),
            ("学号/工号", xh),
            ("UID", acc.get("uid") or "—"),
            ("学校ID", extra.get("schoolid") or "—"),
            ("手机号", acc.get("phone") or extra.get("phone") or "—"),
            ("登录方式", {"password": "账号密码", "browser": "内置浏览器"}.get(
                str(extra.get("login") or ""), extra.get("login") or "—")),
            ("状态", state_label),
            ("最后登录", acc.get("last_login_at") or "—"),
            ("课程数", str(n_courses)),
        ]
        menu = StyledMenu(self)
        head = menu.addAction(f"  {name}")
        head.setEnabled(False)
        menu.addSeparator()
        for label, value in rows:
            act = menu.addAction(f"   {label}：{value}")
            act.setEnabled(False)
        menu.addSeparator()
        if acc.get("state") != AccountState.ONLINE.value:
            menu.addAction("重新登录该账号",
                           lambda: self.account_page._relogin(account_id))
            menu.addSeparator()
        menu.addAction("选择该账号", lambda: self._select_account_by_id(account_id))
        menu.addAction("复制学号", lambda: self._copy_text(str(xh)))
        menu.addAction("复制 UID", lambda: self._copy_text(str(acc.get("uid") or "")))
        menu.addAction("刷新账号列表", self.reload_accounts)
        menu.exec(self.account_list.viewport().mapToGlobal(pos))

    @staticmethod
    def _copy_text(text: str) -> None:
        from PySide6.QtWidgets import QApplication  # noqa: PLC0415
        QApplication.clipboard().setText(text)

    def _select_account_by_id(self, account_id: int) -> None:
        for i in range(self.account_list.count()):
            item = self.account_list.item(i)
            if int(item.data(Qt.UserRole)) == account_id:
                self.account_list.setCurrentItem(item)
                return

    def _select_account(self, account_id: int) -> None:
        self.current_account_id = account_id
        self.course_page.set_account(account_id)
        acc = AccountRepo.get(account_id)
        if acc:
            self.status_label.setText(f"当前账号：{acc['uid']}")

    # ============================================================== 刷课
    def _set_only_mode(self, mode: str) -> None:
        """课程页「仅答题/仅视频/仅PPT」→ 写 study.only_types 任务类型过滤。

        mode: ""=完整刷课，"quiz"=仅答题，"video"=仅视频，"ppt"=仅PPT。
        会持久化到配置（下次启动保持），但**已在队列里的任务不受影响**——
        每个任务单元在提交时快照配置（TaskUnit.config）。
        """
        mapping = {
            "quiz": "quiz,homework",
            "video": "video,audio",
            "ppt": "ppt,document",
        }
        ConfigRepo.set("study.only_types", mapping.get(mode, ""))
        ConfigRepo.set("study.quiz_only", "0")   # 清旧布尔标志，避免与 only_types 并存干扰
        if mode == "quiz":
            self.status_label.setText("仅答题模式：只做测验/作业，跳过视频和 PPT")
        elif mode == "video":
            self.status_label.setText("仅视频模式：只刷视频/音频，跳过 PPT 和测验")
        elif mode == "ppt":
            self.status_label.setText("仅 PPT 模式：只刷 PPT/文档，跳过视频和测验")
        else:
            self.status_label.setText("完整刷课模式：按顺序处理 PPT / 测验 / 视频")

    def _start_courses(self, course_refs: list) -> None:
        if not self.current_account_id:
            return
        acc = AccountRepo.get(self.current_account_id)
        label = ((acc or {}).get("remark")
                 or ((acc or {}).get("extra") or {}).get("name")
                 or (acc or {}).get("uid", ""))
        units = []
        for ref in course_refs:
            course = CourseRepo.get(int(ref))
            if not course:
                continue
            units.append({
                "account_id": self.current_account_id,
                "course_ref": int(ref),
                "course_name": course.get("name", ""),
                "account_label": label,
            })
        if not units:
            return
        accepted = self._submit_units(units)
        self.status_label.setText(f"已提交 {accepted} 个课程任务")

    def _submit_units(self, units: list[dict], *, switch_tab: bool = True) -> int:
        """把课程单元提交给调度器（手动开始 / 定时刷课共用）。返回实际提交数量。"""
        if not units:
            return 0
        self.scheduler.config = ConfigRepo.load_all()
        try:
            self.scheduler.set_max_concurrency(
                int(float(ConfigRepo.get("study.max_concurrency", "3") or 3)))
        except (TypeError, ValueError):
            self.scheduler.set_max_concurrency(3)
        accepted = 0
        accepted_ids: list[str] = []
        seen: set[str] = set()
        for u in units:
            key = f"{u['account_id']}:{u['course_ref']}"
            if key in seen:
                continue   # 重复提交会被 scheduler 去重，不计入“已提交 N 个”
            seen.add(key)
            snap = self.scheduler.snapshot()
            before = {x.get("unit_id") for x in snap.get("queued", [])}
            before |= {x.get("unit_id") for x in snap.get("running", [])}
            unit = self.scheduler.submit(**u)
            if getattr(unit, "unit_id", None) and unit.unit_id not in before:
                accepted += 1
                accepted_ids.append(unit.unit_id)
        self._last_submit_ids = accepted_ids
        if switch_tab:
            self.tabs.setCurrentWidget(self.monitor_page)
        return accepted

    def _order_start_handler(self, units) -> dict:
        """后台审核线程调用：排队到主线程提交，并等待明确回执（成功/失败）。

        ⚠️ 不能用 QMetaObject.invokeMethod(self, lambda...)（PySide6 会抛 TypeError，
        导致审核通过后总是「主线程不可用」）；改为 Qt Signal(queued) + threading.Event 等待主线程槽回执。
        """
        clean = [u for u in (units or []) if isinstance(u, dict)]
        if not clean:
            return {"ok": False, "error": "没有可提交的课程"}
        # 已在主线程（例如测试/直接调用）→ 直接执行
        try:
            from PySide6.QtCore import QThread  # noqa: PLC0415
            from PySide6.QtWidgets import QApplication  # noqa: PLC0415

            app = QApplication.instance()
            if app is not None and QThread.currentThread() == app.thread():
                return self._submit_order_on_main(clean)
        except Exception:  # noqa: BLE001
            pass
        holder = {"__order_req__": True, "units": clean, "result": {}, "event": threading.Event()}
        try:
            self._order_signal.units.emit(holder)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"主线程不可用：{type(exc).__name__}: {exc}"}
        if not holder["event"].wait(20.0):
            return {"ok": False, "error": "主线程提交超时（20 秒无响应）"}
        res = holder.get("result") or {}
        return res if isinstance(res, dict) else {"ok": False, "error": "主线程回执无效"}

    def _on_order_submit_request(self, payload) -> None:
        """主线程槽：处理审核线程的提交请求并把回执写回 holder；兼容直接传 units 列表。"""
        if not (isinstance(payload, dict) and payload.get("__order_req__")):
            self._on_order_units_approved(payload)
            return
        try:
            res = self._submit_order_on_main(payload.get("units") or [])
            payload["result"] = res
        except Exception as exc:  # noqa: BLE001
            payload["result"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            ev = payload.get("event")
            if ev is not None:
                try:
                    ev.set()
                except Exception:  # noqa: BLE001
                    pass

    def _submit_order_on_main(self, clean: list[dict]) -> dict:
        try:
            self.reload_accounts()
        except Exception:  # noqa: BLE001
            pass
        try:
            accepted = int(self._submit_units(clean, switch_tab=True))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if accepted > 0:
            self.status_label.setText(f"后台审核通过，已提交 {accepted} 个课程任务")
            emit_log("INFO", "order", f"后台审核通过：已自动提交 {accepted} 个课程任务开始刷课")
            return {"ok": True, "accepted": accepted, "error": ""}
        return {"ok": False, "error": "调度器未接收任务（可能已在队列中）"}

    def _on_order_units_approved(self, units) -> None:
        """兼容旧调用：主线程直接接收 units 提交。"""
        try:
            clean = [u for u in (units or []) if isinstance(u, dict)]
            if not clean:
                return
            try:
                self.reload_accounts()
            except Exception:  # noqa: BLE001
                pass
            accepted = self._submit_units(clean, switch_tab=True)
            self.status_label.setText(f"后台审核通过，已提交 {accepted} 个课程任务")
            emit_log("INFO", "order", f"后台审核通过：已自动提交 {accepted} 个课程任务开始刷课")
        except Exception as exc:  # noqa: BLE001
            emit_log("WARN", "order", f"后台审核订单提交刷课失败：{type(exc).__name__}: {exc}")

    # ============================================================== 定时刷课
    def _auto_start_scheduled(self) -> int:
        """定时刷课到点自动启动：提交所有在线账号下已启用的未完成课程，返回提交数量。"""
        units = collect_scheduled_units()
        if not units:
            return 0
        accepted = self._submit_units(units, switch_tab=True)
        self._last_scheduled_units = list(units) if accepted else []
        self._scheduled_unit_ids = list(getattr(self, "_last_submit_ids", []))
        if accepted:
            self.status_label.setText(f"定时刷课已自动提交 {accepted} 个课程任务")
        return accepted

    def _schedule_stop_all(self) -> None:
        # 只停止定时启动的单元，不误杀用户手动启动的任务。
        try:
            ids = [u.get("unit_id") for u in self.scheduler.snapshot().get("running", [])]
        except Exception:  # noqa: BLE001
            ids = []
        tracked = getattr(self, "_scheduled_unit_ids", None)
        if tracked:
            for uid in list(tracked):
                self.scheduler.stop(uid)
            return
        # 没有跟踪信息时退化为停止全部，保证到点行为可用。
        self.scheduler.stop_all()

    def _schedule_active_count(self) -> int:
        try:
            return int(self.scheduler.active_count)
        except Exception:  # noqa: BLE001
            return 0

    def _check_schedule(self, now=None) -> str:
        """定时刷课判定（QTimer 每 15 秒调用一次；now 注入仅用于测试）。"""
        try:
            return self._schedule_runner.tick(now)
        except Exception as exc:  # noqa: BLE001
            emit_log("ERROR", "schedule", f"定时刷课判定异常：{type(exc).__name__}: {exc}")
            return "error"

    def _on_run(self, payload: dict) -> None:
        if payload.get("all_done"):
            self.status_label.setText("全部刷课任务已结束")
            self.tray.showMessage("CxStudy", "全部刷课任务已结束", QSystemTrayIcon.Information,
                                  3000)
            self.bank_page.refresh_bank_tables()
            self.reload_accounts()
            self._notify_run_done(payload.get("finished") or [])
            return
        unit = payload.get("unit") or {}
        if isinstance(unit, dict) and str(unit.get("state") or "") == "failed":
            from ..core.notify import notify_event  # noqa: PLC0415

            err = str(unit.get("error") or "引擎执行失败")
            aid = unit.get("account_id")
            name = self._account_display_name(aid) if aid is not None else str(unit.get("account_label") or "")
            ref = unit.get("course_ref")
            course = CourseRepo.get(int(ref)) if ref else None
            cname = str(unit.get("course_name") or (course or {}).get("name") or unit.get("label") or "课程任务")
            stat = unit.get("stat") or {}
            detail = []
            if course and int(course.get("total_points") or 0) > 0:
                cdone = int(course.get("done_points") or 0); ctot = int(course.get("total_points") or 0)
                detail.append(f"课程进度 {cdone}/{ctot}（{cdone / ctot * 100:.0f}%）")
            if int(stat.get("total") or 0) > 0:
                detail.append(f"本次处理 {int(stat.get('done') or 0)}/{int(stat.get('total') or 0)}（失败 {int(stat.get('failed') or 0)}）")
            notify_event(
                "run_failed",
                f"CxStudy 任务失败：{name} / {cname}"[:60],
                "**刷课任务失败**\n\n"
                + (f"- 账号：{name}\n" if name else "")
                + f"- 科目：{cname}\n"
                + ("- " + "；".join(detail) + "\n" if detail else "")
                + f"- 原因：{err[:300]}\n"
                + f"- 当前剩余队列：{payload.get('remaining', 0)}\n"
                + f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            )

    # ============================================================== 消息推送事件
    def _account_display_name(self, account_id) -> str:
        try:
            acc = AccountRepo.get(int(account_id)) if account_id not in (None, "") else None
        except Exception:  # noqa: BLE001
            acc = None
        if not acc:
            return str(account_id or "未知账号")
        extra = acc.get("extra") or {}
        return str(acc.get("remark") or extra.get("name") or acc.get("uid") or f"账号{acc.get('id')}")

    @staticmethod
    def _fmt_elapsed(seconds) -> str:
        try:
            total = max(0, int(round(float(seconds or 0))))
        except (TypeError, ValueError):
            total = 0
        h, rest = divmod(total, 3600)
        m, s = divmod(rest, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    def _notify_run_done(self, finished=None) -> None:
        """全部刷课任务结束推送：总进度 + 每个账号（姓名/学号）+ 本次科目明细（进度/耗时/失败原因）。"""
        try:
            from ..core.notify import notify_event  # noqa: PLC0415
            from ..engines.progress import account_progress, global_progress  # noqa: PLC0415
            from ..scheduler.task import UnitState  # noqa: PLC0415

            g = global_progress()
            pct = float(g.get("percent") or 0.0)
            units = [u for u in (finished or []) if isinstance(u, dict)]
            lines = ["**全部刷课任务已结束**", "",
                     f"**总学习进度：{pct:.0f}%**（{g.get('done', 0)} / {g.get('total', 0)} 任务点 · {g.get('courses', 0)} 门课程）", ""]
            state_text = {
                UnitState.FINISHED: "已完成", UnitState.FAILED: "失败",
                UnitState.STOPPED: "已停止", UnitState.CANCELLED: "已取消",
                UnitState.PAUSED: "已暂停", UnitState.RUNNING: "运行中",
            }
            state_icon = {UnitState.FINISHED: "✅", UnitState.FAILED: "❌", UnitState.STOPPED: "⏹"}

            if units:
                groups: dict[int, list[dict]] = {}
                for u in units:
                    try:
                        key = int(u.get("account_id") or 0)
                    except (TypeError, ValueError):
                        key = 0
                    groups.setdefault(key, []).append(u)
                ok_n = sum(1 for u in units if str(u.get("state") or "") == UnitState.FINISHED)
                fail_n = sum(1 for u in units if str(u.get("state") or "") == UnitState.FAILED)
                other_n = len(units) - ok_n - fail_n
                summ = f"**本次运行：{len(groups)} 个账号 · {len(units)} 门科目**（完成 {ok_n}"
                if fail_n:
                    summ += f" / 失败 {fail_n}"
                if other_n:
                    summ += f" / 其它 {other_n}"
                lines += [summ + "）", ""]

                def _acc_name(aid: int, fallback: str = "") -> str:
                    if aid <= 0:
                        return fallback or "未知账号"
                    return self._account_display_name(aid)

                for aid in sorted(groups, key=lambda x: _acc_name(x)):
                    us = groups[aid]
                    name = _acc_name(aid, str(us[0].get("account_label") or ""))
                    acc_info = AccountRepo.get(aid) if aid > 0 else None
                    extra = (acc_info or {}).get("extra") or {}
                    uname = str(extra.get("uname") or "")
                    ap = account_progress(aid) if aid > 0 else {"percent": 0.0, "done": 0, "total": 0, "courses": 0}
                    lines.append(f"### 账号：{name}" + (f"（学号 {uname}）" if uname else ""))
                    lines.append(f"- 账号进度：{float(ap.get('percent') or 0):.0f}%（{ap.get('done', 0)} / {ap.get('total', 0)} 任务点 · {ap.get('courses', 0)} 门课程）")
                    for u in us:
                        state = str(u.get("state") or "")
                        ref = u.get("course_ref")
                        try:
                            course = CourseRepo.get(int(ref)) if ref else None
                        except (TypeError, ValueError):
                            course = None
                        cname = str(u.get("course_name") or (course or {}).get("name") or u.get("label") or f"课程#{ref}")
                        icon = state_icon.get(state, "▪")
                        st_txt = state_text.get(state, state or "结束")
                        bits: list[str] = []
                        if course and int(course.get("total_points") or 0) > 0:
                            cdone = int(course.get("done_points") or 0)
                            ctot = int(course.get("total_points") or 0)
                            cst = "已完成" if cdone >= ctot else ("进行中" if cdone > 0 else "未开始")
                            bits.append(f"课程进度 {cdone} / {ctot} 任务点（{cdone / ctot * 100:.0f}%，{cst}）")
                        elif course:
                            bits.append("课程进度 0 / 0（暂无任务点）")
                        stat = u.get("stat") or {}
                        st_total = int(stat.get("total") or 0)
                        if st_total > 0:
                            st_bits = [f"本次处理 {int(stat.get('done') or 0)} / {st_total} 任务点"]
                            if int(stat.get("skipped") or 0):
                                st_bits.append(f"跳过 {int(stat.get('skipped') or 0)}")
                            if int(stat.get("failed") or 0):
                                st_bits.append(f"失败 {int(stat.get('failed') or 0)}")
                            bits.append("，".join(st_bits))
                        try:
                            elapsed = float(u.get("elapsed") or 0.0)
                        except (TypeError, ValueError):
                            elapsed = 0.0
                        if elapsed > 0:
                            bits.append(f"耗时 {self._fmt_elapsed(elapsed)}")
                        if state == UnitState.FAILED and u.get("error"):
                            bits.append(f"原因：{str(u.get('error'))[:160]}")
                        lines.append(f"- {icon} **{cname}** — {st_txt}" + ("：" + "；".join(bits) if bits else ""))
                    lines.append("")
            else:
                # 兜底（拿不到本次批次明细时）：按账号列出进度与已完成科目
                for acc in AccountRepo.list_all():
                    aid = int(acc["id"])
                    ap = account_progress(aid)
                    if not ap["courses"]:
                        continue
                    extra = acc.get("extra") or {}
                    name = str(acc.get("remark") or extra.get("name") or acc.get("uid") or f"账号{aid}")
                    uname = str(extra.get("uname") or "")
                    lines.append(f"### 账号：{name}" + (f"（学号 {uname}）" if uname else ""))
                    lines.append(f"- 账号进度：{float(ap.get('percent') or 0):.0f}%（{ap.get('done', 0)} / {ap.get('total', 0)} 任务点 · {ap.get('courses', 0)} 门课程）")
                    done_courses = []
                    for c in CourseRepo.list_for_account(aid):
                        tot = int(c.get("total_points") or 0)
                        dn = min(int(c.get("done_points") or 0), tot)
                        if str(c.get("status") or "") == "finished" or (tot > 0 and dn >= tot):
                            done_courses.append(f"{c.get('name') or '未命名'}（{dn}/{tot}）")
                    if done_courses:
                        shown = "、".join(done_courses[:15]) + (" 等" if len(done_courses) > 15 else "")
                        lines.append(f"- 已完成科目（{len(done_courses)} 门）：{shown}")
                    lines.append("")
            lines.append(f"时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
            desp = "\n".join(lines).strip()[:30000]
            notify_event("run_done", "CxStudy 刷课全部完成", desp)
        except Exception as exc:  # noqa: BLE001
            emit_log("DEBUG", "notify", f"任务完成推送事件异常：{type(exc).__name__}")

    def _on_schedule_event(self, level: str, msg: str) -> None:
        emit_log(level, "schedule", msg)
        try:
            from ..core.notify import notify_event  # noqa: PLC0415

            lines = ["**定时刷课**", "", f"- {msg}"]
            units = list(getattr(self, "_last_scheduled_units", []) or [])
            if units and ("自动启动" in msg or "自动提交" in msg):
                groups: dict[str, list[str]] = {}
                for u in units:
                    groups.setdefault(str(u.get("account_label") or "未知账号"), []).append(str(u.get("course_name") or f"课程#{u.get('course_ref')}"))
                lines.append(f"- 本次自动启动：{len(groups)} 个账号 · {len(units)} 门科目")
                for name in sorted(groups):
                    names = "、".join(groups[name][:15]) + (" 等" if len(groups[name]) > 15 else "")
                    lines.append(f"  - {name}：{names}")
                try:
                    self._last_scheduled_units = []
                except Exception:  # noqa: BLE001
                    pass
            lines.append(f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
            notify_event("schedule", "CxStudy 定时刷课通知", "\n".join(lines))
        except Exception:  # noqa: BLE001
            pass

    def _on_account_change(self, payload: dict) -> None:
        self.reload_accounts()
        try:
            data = payload or {}
            state = str(data.get("state") or "")
            if state not in ("need_login", "expired", "risk", "disabled"):
                return
            from ..core.notify import notify_event  # noqa: PLC0415

            aid = data.get("account_id")
            name = self._account_display_name(aid)
            labels = {"need_login": "需要重新登录", "expired": "登录已过期", "risk": "触发风控", "disabled": "已停用"}
            note = str(data.get("note") or "").strip()
            acc = AccountRepo.get(int(aid)) if aid not in (None, "") else None
            extra = (acc or {}).get("extra") or {}
            uname = str(extra.get("uname") or "")
            uid = str((acc or {}).get("uid") or "")
            identity = " / ".join(x for x in ((f"学号 {uname}" if uname else ""), (f"UID {uid}" if uid else "")) if x)
            notify_event(
                "account_alert",
                f"CxStudy 账号异常：{name}"[:60],
                "**学习通账号状态异常**\n\n"
                f"- 账号：{name}" + (f"（{identity}）" if identity else "") + "\n"
                f"- 状态：{labels.get(state, state)}（{state}）\n"
                + (f"- 说明：{note[:300]}\n" if note else "")
                + f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            )
        except Exception:  # noqa: BLE001
            pass

    def _on_error_event(self, payload: dict) -> None:
        try:
            data = payload or {}
            err = str(data.get("error") or "运行异常")
            aid = data.get("account_id")
            name = self._account_display_name(aid) if aid is not None else ""
            from ..core.notify import notify_event  # noqa: PLC0415

            notify_event(
                "run_failed",
                "CxStudy 运行异常",
                "**运行异常**\n\n"
                + (f"- 账号：{name}\n" if name else "")
                + f"- 错误：{err[:300]}\n"
                + (f"- 任务：{data.get('unit')}\n" if data.get("unit") else "")
                + f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            )
        except Exception:  # noqa: BLE001
            pass

    def _on_face_verify(self, payload: dict) -> None:
        from .face_verify_dialog import FaceVerifyDialog

        try:
            from ..core.notify import notify_event  # noqa: PLC0415

            data = payload or {}
            aid = data.get("account_id")
            name = self._account_display_name(aid) if aid is not None else ""
            notify_event(
                "account_alert",
                "CxStudy 需要人脸验证",
                "**学习通要求人脸信息采集验证**\n\n"
                + (f"- 账号：{name}\n" if name else "")
                + (f"- 任务：{str(data.get('task_title') or '')[:120]}\n" if data.get("task_title") else "")
                + "- 处理：请打开 CxStudy 桌面端，用学习通 App 扫描弹窗二维码完成验证后任务会继续。\n"
                + f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
            )
        except Exception:  # noqa: BLE001
            pass

        current = getattr(self, "_face_dialog", None)
        if current is not None and current.isVisible():
            # 已有弹窗时不能丢弃新 payload：旧二维码可能已失效，
            # 把新的 qr_url 转发给弹窗刷新，扫旧码无效的问题就是这里来的。
            qr_url = str((payload or {}).get("qr_url") or "")
            if qr_url:
                current.reload_qr(qr_url)
            return
        self.status_label.setText(
            "学习通要求人脸采集，课程已暂停；请扫码完成验证")
        if self.isMinimized() or not self.isVisible():
            self._restore()
        dialog = FaceVerifyDialog(payload or {}, self)
        self._face_dialog = dialog
        dialog.finished.connect(
            lambda _result: self._on_face_dialog_finished(dialog))
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _on_face_dialog_finished(self, dialog) -> None:
        """弹窗用完即销毁，不残留隐藏的 Dialog。"""
        if getattr(self, "_face_dialog", None) is dialog:
            self._face_dialog = None
        dialog.deleteLater()

    # ============================================================== 进度
    def _on_progress(self, report: dict) -> None:
        g = report.get("global", {})
        pct = float(g.get("percent") or 0)
        self.header_bar.setValue(int(pct))
        self.header_text.setText(f"{pct:.0f}%")
        self._refresh_queue_label()

    def _on_queue(self, _snap: dict) -> None:
        """队列事件也刷新计数：只挂 EV_PROGRESS 的话，入队/取消后计数滞后。"""
        self._refresh_queue_label()

    def _refresh_queue_label(self) -> None:
        snap = self.scheduler.snapshot()
        self.queue_label.setText(
            f"运行 {len(snap['running'])} / 排队 {len(snap['queued'])}"
        )

    def _running_account_ids(self) -> set[int]:
        """调度器里还有任务的账号 id（运行 + 排队 + 暂停）。"""
        snap = self.scheduler.snapshot()
        out: set[int] = set()
        for group in ("running", "queued"):
            for unit in snap.get(group) or []:
                try:
                    out.add(int(unit.get("account_id")))
                except (TypeError, ValueError):
                    continue
        return out

    # ============================================================== 窗口事件
    def _restore(self) -> None:
        self.setWindowState(
            (self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            if QSystemTrayIcon.isSystemTrayAvailable():
                QTimer.singleShot(150, self._minimize_to_tray)
            else:
                self.status_label.setText("系统托盘不可用，窗口保持在任务栏")
        super().changeEvent(event)

    def _shutdown_services(self) -> None:
        """退出前的统一清理（closeEvent 调用；也可单独调用做回归测试）。

        X = 退出：跑完这里就应该让进程结束，不能只清理不退出留下僵尸进程。
        """
        from . import workers

        workers.shutdown()   # 先断一次性任务回调，避免触达已销毁控件
        try:
            self.scheduler.shutdown()
            account_manager.close_all()
            from ..browser.cdp_runner import close_all as _close_cdp
            from ..browser.page_runner import PageRunnerService

            PageRunnerService.instance(self.profiles()).shutdown()
            _close_cdp()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        for name in ("tray_watchdog", "keep_timer"):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        bus.clear()   # 解绑全部事件订阅，避免退出途中残留回调

    def closeEvent(self, event) -> None:  # noqa: N802
        # X = 退出：清理后台资源后结束事件循环。
        # （最小化到托盘走 changeEvent → _minimize_to_tray，不经过这里）
        page = getattr(self, "web_settings_page", None)
        if page is not None:
            page.shutdown()
        self._shutdown_services()
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.hide()
        event.accept()
        # setQuitOnLastWindowClosed(False) 下必须显式 quit，否则进程残留
        QApplication.quit()
