# -*- coding: utf-8 -*-
"""配置中心：按运行、视频、答题和同步四个场景分组。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import json

from PySide6.QtCore import QTime, Qt, QUrl, Signal
from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ...constants import DEFAULT_CONFIG
from ...core.bus import emit_log
from ...core.repo import ConfigRepo


from ..anim import MotionButton, CenteredComboBox
from ..workers import run_async

class SettingsPage(QWidget):
    #: 配置保存成功后发出；主窗口据此重启用停保活定时器等。
    saved = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._widgets: dict[str, QWidget] = {}
        self._daxue_dialog = None
        self._build()
        self.load()

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 20, 26, 18)
        outer.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(16)

        heading = QVBoxLayout()
        heading.setSpacing(3)
        title = QLabel("配置中心")
        title.setObjectName("pageTitle")
        subtitle = QLabel("开关立即生效；其余设置点「保存配置」后生效。")
        subtitle.setObjectName("pageSubtitle")
        heading.addWidget(title)
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)

        self.btn_reload = MotionButton("恢复已保存")
        self.btn_reload.setObjectName("ghost")
        self.btn_reload.clicked.connect(self.load)
        self.btn_tray = MotionButton("托盘显示设置")
        self.btn_tray.setObjectName("ghost")
        self.btn_tray.setToolTip("打开 Windows 任务栏设置，将 CxStudy 图标设为始终显示")
        self.btn_tray.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:taskbar")))
        self.btn_save = MotionButton("保存配置")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self.save)
        header.addWidget(self.btn_reload, 0, Qt.AlignBottom)
        header.addWidget(self.btn_tray, 0, Qt.AlignBottom)
        header.addWidget(self.btn_save, 0, Qt.AlignBottom)
        outer.addLayout(header)

        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 2, 8, 16)
        content_layout.setSpacing(14)

        runtime, runtime_body = self._card(
            "运行控制",
            "控制账号并发、失败重试与会话保活。",
        )
        self._add_setting(
            runtime_body, "最大并发账号", "不同账号各占一个并发槽位、同时运行；同一账号始终串行不并刷。",
            self._spin("study.max_concurrency", 1, 8),
        )
        self._add_setting(
            runtime_body, "任务重试次数", "单个任务失败后的额外重试次数。",
            self._spin("study.retry_times", 0, 10),
        )
        self._add_setting(
            runtime_body, "熔断阈值", "连续失败达到次数后暂停该账号。",
            self._spin("study.fuse_failures", 1, 20),
        )
        self._add_setting(
            runtime_body, "会话保活", "按固定间隔校验 Cookie 是否有效。",
            self._check("runtime.keep_alive", "开启"),
        )
        self._add_setting(
            runtime_body, "保活间隔", "建议保持 10 分钟以上。",
            self._spin("runtime.keep_alive_interval", 60, 3600),
            last=True,
        )

        mcp, mcp_body = self._card(
            "MCP 服务（AI 客户端接入）",
            "把 CxStudy 作为本机 MCP Server（Streamable HTTP，读写工具），供 Claude/Cursor 等支持 MCP 的 AI 客户端调用查询。",
        )
        self.mcp_enabled = self._check("mcp.enabled", "开启 MCP 服务（本机 Streamable HTTP）")
        self.mcp_enabled.setToolTip(
            "默认关闭。勾选后立即在 127.0.0.1 上启动 MCP 服务；只监听本机回环地址，不暴露到局域网/公网。"
            "支持 initialize / tools/list / tools/call / resources/list；写工具可启动/暂停/继续/停止任务及管理 IP 名单。")
        self._add_setting(
            mcp_body, "启用 MCP 服务",
            "开启后 AI 客户端可连接 http://127.0.0.1:<端口>/mcp 查询账号、课程、运行状态、日志和 IP 名单。",
            self.mcp_enabled,
        )
        self.mcp_allow_write = self._check("mcp.allow_write", "允许写入（启动/暂停/继续/停止任务、管理 IP 名单）")
        self.mcp_allow_write.setToolTip(
            "默认关闭：关闭时所有写工具都返回 write_disabled，仅允许查询；开启后 AI 客户端可控制刷课任务和 IP 黑名单/白名单。")
        self._add_setting(
            mcp_body, "允许写入",
            "默认关闭。开启后 MCP 客户端可调用写工具：账号密码登录、同步/筛选/勾选课程、开始刷课、暂停/继续/停止任务、IP 名单增删。",
            self.mcp_allow_write,
        )
        self.mcp_allow_delete = self._check("mcp.allow_delete", "允许删除（删除账号/课程/日志/访问记录）")
        self.mcp_allow_delete.setToolTip(
            "默认关闭：删除工具需要同时开启「允许写入」和「允许删除」。开启后 MCP 可删除本地账号、课程、旧日志与 IP 访问记录，请谨慎。")
        self._add_setting(
            mcp_body, "允许删除",
            "默认关闭；需同时开启「允许写入」。开启后 delete_account / delete_course / delete_logs / delete_ip_visit_logs 可用。",
            self.mcp_allow_delete,
        )
        self._add_setting(
            mcp_body, "MCP 端口",
            "默认 8765；修改端口后点「保存配置」重启 MCP 服务。",
            self._spin("mcp.port", 1024, 65535),
        )
        self._add_setting(
            mcp_body, "访问 Token（可选）",
            "留空则仅本机任意客户端可连；填写后客户端需带 Authorization: Bearer <token>。",
            self._line("mcp.token", ""), last=True,
        )
        self.mcp_hint = QLabel("当前 MCP：默认关闭；默认禁止写入/删除（仅查询）。端点 http://127.0.0.1:8765/mcp（保存/勾选后生效）。")
        self.mcp_hint.setObjectName("dashHint")
        self.mcp_hint.setWordWrap(True)
        mcp_body.addWidget(self.mcp_hint)

        media, media_body = self._card(
            "视频与媒体",
            "HTTP 秒刷、页面倍速播放和失败回退分别控制，可自由组合。",
        )
        self.speed_mode = self._check("study.speed_mode", "启用秒刷")
        self.speed_mode.setToolTip(
            "按学习通签名规则直接发送媒体进度。\n"
            "若账号触发验证码，服务端可能拒绝上报，需要先完成一次人工验证。"
        )
        self._add_setting(
            media_body, "HTTP 秒刷", "只直接发送进度；不会自动打开播放器。",
            self.speed_mode,
        )

        self.page_speed_mode = self._check(
            "study.page_speed_mode", "启用页面倍速播放")
        self.page_speed_mode.setToolTip(
            "仅控制真实播放器是否使用倍速；关闭后按 1× 播放。")
        self._add_setting(
            media_body, "页面倍速播放", "与 HTTP 秒刷独立，可只开其中一种或同时开启。",
            self.page_speed_mode,
        )

        self.speed_combo = CenteredComboBox()
        for label, value in (
            ("1× 正常", "1"), ("1.5×", "1.5"), ("2× 稳妥", "2"),
            ("4× 极速", "4"),
        ):
            self.speed_combo.addItem(label, value)
        self.speed_combo.setToolTip("启用页面倍速播放时使用的播放速度（不支持时自动降级重试）。")
        self._widgets["study.video_speed"] = self.speed_combo
        self._add_setting(
            media_body, "页面播放倍速", "倍速过高时容易受 CDN 带宽与缓冲限制。",
            self.speed_combo,
        )
        self.speed_fallback = self._check(
            "study.speed_fallback_page", "秒刷未通过后回退页面")
        self.speed_fallback.setToolTip(
            "建议开启。HTTP 未确认时交给真实播放器处理；关闭后该视频会直接跳过。")
        self._add_setting(
            media_body, "秒刷失败回退",
            "默认开启，避免服务端拒绝单包后整批视频被跳过。",
            self.speed_fallback,
        )
        self._add_setting(
            media_body, "上报间隔", "仅影响旧 API 媒体上报路径。",
            self._double("study.video_interval", 5, 300, 1, suffix=" 秒"),
        )
        self._add_setting(
            media_body, "随机浮动", "为请求节奏增加少量随机抖动。",
            self._double("study.jitter_ratio", 0, 0.6, 2, suffix=" 比例"),
        )
        self._add_setting(
            media_body, "完成后二次校验", "课程结束后回查服务端完成字段。",
            self._check("study.verify_on_complete", "开启"),
            last=True,
        )

        answer, answer_body = self._card(
            "答题与提交",
            "本地题库、通用在线接口和 AI 独立开关，固定按"
            " 本地题库 → 在线接口 → AI 执行；大学搜题酱在下方单独配置。",
        )
        self.use_local = self._check("answer.use_local", "开启")
        self.use_local.setToolTip(
            "开启后查询本地题库；AI 答过的题会自动写入，后续同题免费。")
        self._add_setting(
            answer_body, "使用本地题库",
            "关闭后完全不读取本地题库。建议保持开启。",
            self.use_local,
        )
        self.use_online = self._check("answer.use_online", "开启")
        self.use_online.setToolTip(
            "开启后查询“题库与搜题”页配置的通用在线接口，"
            "不包含下方独立的大学搜题酱。")
        self._add_setting(
            answer_body, "使用在线接口",
            "只控制通用在线接口；大学搜题酱由下方独立开关控制。",
            self.use_online,
        )
        self.use_ai = self._check("answer.use_ai", "开启")
        self.use_ai.setToolTip(
            "开启后在本地和在线来源都未命中时调用 DeepSeek；关闭后不会产生 AI 费用。")
        self._add_setting(
            answer_body, "使用 AI 答题",
            "关闭后即使配置了 API Key 也不会调用 AI。",
            self.use_ai,
        )
        self.ai_model_edit = self._line(
            "answer.ai_model", DEFAULT_CONFIG["answer.ai_model"])
        self._add_setting(
            answer_body, "AI 模型", "默认使用响应更快的 deepseek-flash。",
            self.ai_model_edit,
        )
        self.ai_key_container = self._secret_line("answer.ai_key")
        self._add_setting(
            answer_body, "DeepSeek API Key",
            "仅在本机使用，并以 AES-GCM 加密保存在配置数据库中。",
            self.ai_key_container,
        )
        self.use_ai.toggled.connect(self._sync_ai_controls)
        self.ai_correct = self._check("answer.ai_correct", "开启")
        self.ai_correct.setToolTip(
            "开启后会在作答前额外调用 AI 还原字体混淆产生的形近错字；"
            "默认关闭。需要配置 DeepSeek API Key，会增加一次 AI 请求/费用。")
        self._add_setting(
            answer_body, "AI 纠错（形近字还原）",
            "独立于「使用 AI 答题」，默认关闭；仅在配置 API Key 时生效，会增加 AI 调用。",
            self.ai_correct,
        )
        self._add_setting(
            answer_body, "题库命中阈值", "越高越保守；0.86 适合大多数同义题干。",
            self._double("answer.bank_threshold", 0.5, 1.0, 2),
        )
        self._add_setting(
            answer_body, "每题最短等待", "控制答题节奏，避免连续提交。",
            self._double("answer.min_delay", 1, 120, 1, suffix=" 秒"),
        )
        self._add_setting(
            answer_body, "每题最长等待", "必须不小于最短等待。",
            self._double("answer.max_delay", 2, 300, 1, suffix=" 秒"),
        )
        self._add_setting(
            answer_body, "在线搜题超时", "未配置在线接口时不会发起请求。",
            self._double("answer.online_timeout", 3, 60, 0, suffix=" 秒"),
        )
        self._add_setting(
            answer_body, "自动提交测验", "关闭时只求解，不提交整卷。",
            self._check("answer.auto_submit", "开启"),
            last=True,
        )

        daxue, daxue_body = self._card(
            "大学搜题酱",
            "独立登录态与在线搜题优先接口；扫码 Cookie 使用 AES-GCM 加密保存。",
        )
        self.use_daxue = self._check("answer.use_daxuesoutijiang", "启用")
        self._add_setting(
            daxue_body, "启用大学搜题酱",
            "开启后仍受服务端每日额度限制；关闭后不会向该接口发请求。",
            self.use_daxue,
        )
        daxue_controls = QWidget()
        daxue_row = QHBoxLayout(daxue_controls)
        daxue_row.setContentsMargins(0, 0, 0, 0)
        daxue_row.setSpacing(10)
        self.daxue_status = QLabel("未登录")
        self.daxue_status.setObjectName("infoBanner")
        self.daxue_status.setWordWrap(True)
        self.btn_daxue_login = MotionButton("内置扫码登录")
        self.btn_daxue_login.setObjectName("primary")
        self.btn_daxue_login.clicked.connect(self._daxue_login)
        self.btn_daxue_logout = MotionButton("退出登录")
        self.btn_daxue_logout.setObjectName("ghost")
        self.btn_daxue_logout.clicked.connect(self._daxue_logout)
        self.use_daxue.toggled.connect(self._refresh_daxue_status)
        daxue_row.addWidget(self.daxue_status, 1)
        daxue_row.addWidget(self.btn_daxue_login)
        daxue_row.addWidget(self.btn_daxue_logout)
        self._add_wide_setting(
            daxue_body, "登录状态",
            "使用大学搜题酱 App 扫码。登录只提高该账号可用额度，不保证无限。",
            daxue_controls,
        )

        sync, sync_body = self._card(
            "同步与浏览器",
            "控制课程列表过滤与页面请求身份。",
        )
        self._add_setting(
            sync_body, "隐藏未开始课程", "只显示已开始的课程；已完成的课程始终保留在列表里。",
            self._check("sync.filter_finished", "开启"),
        )
        self._add_wide_setting(
            sync_body, "浏览器 User-Agent",
            "页面模式和 API 请求共用该身份；修改后建议重新登录一次。",
            self._line("browser.ua", DEFAULT_CONFIG["browser.ua"]),
        )
        self._add_setting(
            sync_body, "配置生效时机", "并发数在下次提交时读取，其余参数在任务开始时读取。",
            QLabel("自动"),
            last=True,
        )

        # 外观（深/浅主题）：单独一卡放最上面——视觉类设置最容易找。
        appearance, appearance_body = self._card(
            "外观",
            "深色 / 浅色两套主题，选中即生效并记住选择。",
        )
        self._add_setting(
            appearance_body, "界面主题",
            "深色：低眩光，适合长时间刷课；浅色：明亮清晰，白天或亮光下更易读。",
            self._theme_combo(),
        )
        self._add_setting(
            appearance_body, "界面动效",
            "按钮悬停高光、下拉菜单淡入。关闭后全部即时切换（减弱动效）。",
            self._check("ui.motion", "开启"), last=True,
        )

        schedule, schedule_body = self._card(
            "定时刷课",
            "默认关闭。开启后每天在开始时间自动启动所有在线账号下已勾选且未完成的课程，到结束时间自动停止；"
            "支持跨夜（如 23:00 → 07:00）。时间可调，开始与结束不能相同。",
        )
        self._add_setting(
            schedule_body, "启用定时刷课",
            "默认关闭；开启后到点自动开始，到结束时间自动停止本轮定时启动的任务。",
            self._check("schedule.enabled", "开启"),
        )
        self._add_setting(
            schedule_body, "开始时间", "默认 07:00（早上 7 点）。",
            self._time("schedule.start"),
        )
        self._add_setting(
            schedule_body, "结束时间", "默认 23:30（晚上 11 点半）；开始与结束相同会被拒绝保存。",
            self._time("schedule.end"), last=True,
        )
        self.schedule_state_label = QLabel("")
        self.schedule_state_label.setObjectName("settingDesc")
        self.schedule_state_label.setWordWrap(True)
        schedule_body.addSpacing(2)
        schedule_body.addWidget(self.schedule_state_label)
        schedule_body.addSpacing(4)
        self._widgets["schedule.enabled"].toggled.connect(lambda _c: self._refresh_schedule_state())

        notify, notify_body = self._card(
            "消息推送（Server酱）",
            "默认关闭。在 https://sct.ftqq.com/ 用微信扫码登录后复制专属 SendKey（通常以 SCT 开头）填入下方，"
            "打开开关即可把刷课结果推送到微信。免费版每天 5 条，以官方为准。",
        )
        self._add_setting(
            notify_body, "启用消息推送",
            "默认关闭；打开后按下方勾选的事件推送到 Server酱（微信）。",
            self._check("notify.enabled", "开启"),
        )
        self._add_setting(
            notify_body, "Server酱 SendKey",
            "在 sct.ftqq.com 获取；只保存在本机配置，不写入日志或打包/发布内容。",
            self._secret_line("notify.serverchan_key", "粘贴 Server酱 SendKey（SCT 开头）"),
        )
        event_wrap = QWidget()
        ev = QHBoxLayout(event_wrap)
        ev.setContentsMargins(0, 0, 0, 0)
        ev.setSpacing(14)
        for key, label in (
            ("notify.event_run_done", "任务完成"),
            ("notify.event_run_failed", "任务失败/异常"),
            ("notify.event_account_alert", "账号异常"),
            ("notify.event_schedule", "定时刷课"),
            ("notify.event_security", "安全告警"),
        ):
            ev.addWidget(self._check(key, label))
        ev.addStretch(1)
        self._add_wide_setting(
            notify_body, "推送事件",
            "勾选需要推送到微信的事件（开关即时生效）。「账号异常」= 需重登/登录过期/风控/人脸验证；"
            "「安全告警」= IP 自动封禁/永久封禁。",
            event_wrap,
        )
        self.btn_notify_test = MotionButton("发送测试推送")
        self.btn_notify_test.setObjectName("ghost")
        self.btn_notify_test.clicked.connect(self._send_notify_test)
        self._add_setting(
            notify_body, "测试推送",
            "先填好 SendKey 并保存配置，再点这里立即向 Server酱发送一条测试消息验证是否可用。",
            self.btn_notify_test, last=True,
        )
        self.notify_state_label = QLabel("")
        self.notify_state_label.setObjectName("settingDesc")
        self.notify_state_label.setWordWrap(True)
        notify_body.addSpacing(2)
        notify_body.addWidget(self.notify_state_label)
        notify_body.addSpacing(4)
        self._widgets["notify.enabled"].toggled.connect(lambda _c: self._refresh_notify_state())
        key_widget = self._widgets.get("notify.serverchan_key")
        if isinstance(key_widget, QLineEdit):
            key_widget.textChanged.connect(lambda _t: self._refresh_notify_state())

        self.hint = QLabel("当前展示的是本地数据库中的已保存配置。")
        self.hint.setObjectName("infoBanner")
        self.hint.setWordWrap(True)

        # 全宽单列卡片：每组设置一行到底，标题/说明在左、控件在右，符合宽屏阅读。
        content_layout.addWidget(self._section_label("常用设置"))
        content_layout.addWidget(runtime)
        content_layout.addWidget(media)
        content_layout.addWidget(sync)
        content_layout.addWidget(answer)
        content_layout.addWidget(self._section_label("自动化与扩展"))
        content_layout.addWidget(schedule)
        content_layout.addWidget(notify)
        content_layout.addWidget(mcp)
        content_layout.addWidget(self._section_label("其他设置"))
        content_layout.addWidget(daxue)
        content_layout.addWidget(appearance)
        content_layout.addWidget(self.hint)

        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

    def _section_label(self, text: str) -> QLabel:
        """配置分组标题：不占卡片，只做视觉分区。"""
        lab = QLabel(text)
        lab.setStyleSheet("font-weight:700; padding:6px 2px 0 2px;")
        return lab

    def _card(self, title: str, subtitle: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("sectionCard")
        card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        card.setMinimumWidth(390)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 16, 18, 10)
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

        # 让调用方直接向卡片 body 添加设置行。
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        layout.addLayout(body)
        return card, body

    def _add_setting(self, body: QVBoxLayout, title: str, desc: str,
                     control: QWidget, last: bool = False) -> None:
        row = QFrame()
        row.setObjectName("settingRow")
        row.setMinimumHeight(62)
        if last:
            row.setStyleSheet("QFrame#settingRow { border-bottom: none; }")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(14)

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

        control.setMinimumWidth(164)
        control.setMaximumWidth(220)
        if isinstance(control, QCheckBox):
            control.setMinimumWidth(80)
        layout.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
        body.addWidget(row)

    def _add_wide_setting(self, body: QVBoxLayout, title: str, desc: str,
                          control: QWidget) -> None:
        row = QFrame()
        row.setObjectName("settingRow")
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 10, 0, 12)
        layout.setSpacing(5)
        label = QLabel(title)
        label.setObjectName("settingLabel")
        detail = QLabel(desc)
        detail.setObjectName("settingDesc")
        detail.setWordWrap(True)
        layout.addWidget(label)
        layout.addWidget(detail)
        layout.addSpacing(3)
        layout.addWidget(control)
        body.addWidget(row)

    # ---------------------------------------------------------- 控件工厂
    def _theme_combo(self) -> QComboBox:
        """主题选择：选中即应用 + 落库（ui.theme = dark / light）。"""
        widget = CenteredComboBox()
        widget.addItem("深色（默认）", "dark")
        widget.addItem("浅色", "light")
        self._widgets["ui.theme"] = widget
        widget.currentIndexChanged.connect(self._apply_theme_choice)
        return widget

    def _apply_theme_choice(self, *_args) -> None:
        """切换主题：写配置 → 重新 apply_theme（立即生效）。"""
        widget = self._widgets.get("ui.theme")
        if widget is None:
            return
        name = str(widget.currentData() or "dark")
        try:
            from PySide6.QtWidgets import QApplication

            from ..theme import apply_theme

            ConfigRepo.set("ui.theme", name)
            app = QApplication.instance()
            if app is not None:
                apply_theme(app, name)
                # 表格/树里的 setForeground 是渲染时的 QColor 快照，不会跟 QSS 自动变；
                # 主题切换后让各页重新渲染一次，颜色立刻对齐新主题。
                for w in app.allWidgets():
                    fn = getattr(w, "reload", None) or getattr(w, "refresh", None)
                    if callable(fn):
                        try:
                            fn()
                        except Exception:
                            logger.debug("ignored exception (best-effort)", exc_info=True)
            emit_log("INFO", "ui", f"界面主题已切换：{name}")
        except Exception as exc:
            emit_log("WARN", "ui", f"切换主题失败：{exc}")

    def _spin(self, key: str, lo: int, hi: int) -> QSpinBox:
        widget = QSpinBox()
        widget.setRange(lo, hi)
        widget.setAlignment(Qt.AlignCenter)   # 数字居中；列宽变化（拉伸）时仍保持居中
        self._widgets[key] = widget
        return widget

    def _time(self, key: str) -> QTimeEdit:
        """定时刷课时间控件（HH:mm）。默认开始 07:00 / 结束 23:30，随「保存配置」写入。"""
        widget = QTimeEdit()
        widget.setDisplayFormat("HH:mm")
        widget.setTime(QTime(7, 0) if key.endswith("start") else QTime(23, 30))
        widget.setAlignment(Qt.AlignCenter)
        widget.timeChanged.connect(lambda _t: self._refresh_schedule_state())
        self._widgets[key] = widget
        return widget

    def _refresh_schedule_state(self) -> None:
        if not hasattr(self, "schedule_state_label"):
            return
        on_widget = self._widgets.get("schedule.enabled")
        start_w = self._widgets.get("schedule.start")
        end_w = self._widgets.get("schedule.end")
        if on_widget is None or start_w is None or end_w is None:
            return
        start = start_w.time().toString("HH:mm")
        end = end_w.time().toString("HH:mm")
        if not on_widget.isChecked():
            text = "当前状态：已关闭（默认）。"
        elif start == end:
            text = "当前状态：时间无效（开始时间与结束时间相同），不会触发，请调整时间后保存。"
        else:
            overnight = start > end
            text = f"当前状态：已开启 · 每天 {start} → {end}" + ("（跨夜，次日结束）" if overnight else "") + "；时间修改后点「保存配置」生效。"
        self.schedule_state_label.setText(text)

    def _refresh_notify_state(self) -> None:
        if not hasattr(self, "notify_state_label"):
            return
        on_w = self._widgets.get("notify.enabled")
        key_w = self._widgets.get("notify.serverchan_key")
        if on_w is None or key_w is None:
            return
        cfg_key = str(ConfigRepo.get("notify.serverchan_key", "") or "").strip()
        cur_key = key_w.text().strip() if isinstance(key_w, QLineEdit) else ""
        if not on_w.isChecked():
            text = "当前状态：已关闭（默认）。"
        elif not (cur_key or cfg_key):
            text = "当前状态：已开启，但尚未填写 Server酱 SendKey，推送不会发送。"
        elif cur_key != cfg_key:
            text = "当前状态：已开启 · 将推送到 Server酱（微信）；SendKey 修改后请点「保存配置」。"
        else:
            text = "当前状态：已开启 · 将推送到 Server酱（微信），已保存 SendKey。"
        self.notify_state_label.setText(text)

    def _send_notify_test(self) -> None:
        key_w = self._widgets.get("notify.serverchan_key")
        key = key_w.text().strip() if isinstance(key_w, QLineEdit) else ""
        if not key:
            QMessageBox.information(
                self, "提示",
                "请先填写 Server酱 SendKey（在 sct.ftqq.com/ 用微信扫码登录后复制，通常以 SCT 开头）。")
            return
        btn = self.btn_notify_test
        btn.setEnabled(False)
        btn.setText("发送中…")
        from ...core.notify import notifier  # noqa: PLC0415

        run_async(notifier.send_test_sync, on_done=self._after_notify_test,
                  on_error=self._notify_test_error, send_key=key)

    def _after_notify_test(self, res) -> None:
        btn = getattr(self, "btn_notify_test", None)
        if btn is not None:
            btn.setEnabled(True)
            btn.setText("发送测试推送")
        res = res or {}
        if res.get("ok"):
            self.notify_state_label.setText("测试推送已发送：请查看微信「Server酱」消息。")
            QMessageBox.information(self, "已发送", "Server酱 测试推送已发送成功，请查看微信。")
        else:
            err = str(res.get("error") or "未知错误")
            self.notify_state_label.setText(f"测试推送失败：{err}")
            QMessageBox.warning(
                self, "发送失败",
                f"Server酱 测试推送失败：{err}\n请检查 SendKey 是否正确、网络是否可用。")

    def _notify_test_error(self, msg: str) -> None:
        btn = getattr(self, "btn_notify_test", None)
        if btn is not None:
            btn.setEnabled(True)
            btn.setText("发送测试推送")
        self.notify_state_label.setText(f"测试推送失败：{msg}")
        QMessageBox.warning(self, "发送失败", f"Server酱 测试推送异常：{msg}")

    def _double(self, key: str, lo: float, hi: float, decimals: int,
                suffix: str = "") -> QDoubleSpinBox:
        widget = QDoubleSpinBox()
        widget.setRange(lo, hi)
        widget.setDecimals(decimals)
        widget.setSingleStep(0.1 if decimals else 1)
        widget.setSuffix(suffix)
        widget.setAlignment(Qt.AlignCenter)   # 数字居中；列宽变化（拉伸）时仍保持居中
        self._widgets[key] = widget
        return widget

    def _check(self, key: str, text: str = "") -> QCheckBox:
        widget = QCheckBox(text)
        self._widgets[key] = widget
        # 开关类勾选**立即写配置生效**（不必点保存）——否则勾选只改界面、
        # 没落库，用户以为开了其实没生效（实测：勾了「使用 AI 答题」却没进答题链、
        # 关了大学搜题却还在跑）。
        widget.toggled.connect(
            lambda checked, k=key, w=widget: self._persist_toggle(k, checked, w))
        return widget

    _ANSWER_SWITCHES = (
        "answer.use_local",
        "answer.use_online",
        "answer.use_ai",
        "answer.use_daxuesoutijiang",
    )

    def _persist_toggle(self, key: str, checked: bool, widget: QCheckBox) -> None:
        """Persist switches immediately without allowing an invalid all-off state."""
        if key in self._ANSWER_SWITCHES and not checked:
            controls = [
                self._widgets.get(name)
                for name in self._ANSWER_SWITCHES
                if name != key
            ]
            if not any(
                    isinstance(control, QCheckBox) and control.isChecked()
                    for control in controls):
                blocker = QSignalBlocker(widget)  # noqa: F841
                widget.setChecked(True)
                del blocker
                emit_log("WARN", "config",
                         "至少需要保留一个答题来源，本次关闭操作已撤销")
                return
        ConfigRepo.set(key, "1" if checked else "0")
        if key in ("mcp.enabled", "mcp.port", "mcp.token", "mcp.allow_write", "mcp.allow_delete"):
            self._apply_mcp()

    def _apply_mcp(self) -> None:
        """立即应用 MCP 设置（开启/关闭/改端口/改 token 后重启服务）。"""
        try:
            from ...server import mcp_server  # noqa: PLC0415
            st = mcp_server.apply_config()
            if getattr(self, "mcp_hint", None) is not None:
                if st.get("enabled"):
                    self.mcp_hint.setText(
                        f"当前 MCP：已开启 · 端点 {st.get('endpoint') or ('http://127.0.0.1:' + str(st.get('port')) + '/mcp')}"
                        + (" · 需要 Bearer Token 鉴权" if st.get("auth") else " · 无 Token（仅本机）")
                        + (" · 写入：允许" if st.get("allow_write") else " · 写入：禁止（仅查询）")
                        + (" · 删除：允许" if st.get("allow_delete") else " · 删除：禁止"))
                else:
                    err = st.get("error")
                    self.mcp_hint.setText("当前 MCP：未开启" + (f"（启动失败：{err}）" if err else " · 勾选「启用 MCP 服务」即可启动"))
        except Exception as exc:  # noqa: BLE001
            if getattr(self, "mcp_hint", None) is not None:
                self.mcp_hint.setText(f"当前 MCP：应用设置失败：{exc}")

    def _line(self, key: str, value: str = "") -> QLineEdit:
        widget = QLineEdit(value)
        widget.setClearButtonEnabled(True)
        self._widgets[key] = widget
        return widget

    def _secret_line(self, key: str, placeholder: str = "粘贴 API Key") -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        line = QLineEdit()
        line.setEchoMode(QLineEdit.Password)
        line.setClearButtonEnabled(True)
        line.setPlaceholderText(placeholder)
        show = QCheckBox("显示")
        show.toggled.connect(
            lambda checked: line.setEchoMode(QLineEdit.Normal if checked else QLineEdit.Password)
        )
        layout.addWidget(line, 1)
        layout.addWidget(show)
        self._widgets[key] = line
        return container

    # ---------------------------------------------------------- 读写
    @staticmethod
    def _fallback_number(key: str, cast):
        """脏配置回退默认值；默认值也解析不了就退 0，不让配置页构造炸掉。"""
        raw = DEFAULT_CONFIG.get(key, "0") or "0"
        try:
            return cast(float(raw))
        except (TypeError, ValueError, OverflowError):
            return cast(0)

    def load(self) -> None:
        cfg = ConfigRepo.load_all()
        for key, widget in self._widgets.items():
            value = cfg.get(key, DEFAULT_CONFIG.get(key, ""))
            if isinstance(widget, QTimeEdit):
                parsed_time = QTime.fromString(str(value or "").strip(), "HH:mm")
                if not parsed_time.isValid():
                    emit_log("WARN", "config", f"配置 {key}={value!r} 不是有效时间，已回退默认值")
                    fallback = str(DEFAULT_CONFIG.get(key, "07:00" if key.endswith("start") else "23:30"))
                    parsed_time = QTime.fromString(fallback, "HH:mm")
                    if not parsed_time.isValid():
                        parsed_time = QTime(7, 0) if key.endswith("start") else QTime(23, 30)
                widget.setTime(parsed_time)
            elif isinstance(widget, QSpinBox):
                try:
                    widget.setValue(int(float(value or 0)))
                except (TypeError, ValueError, OverflowError):
                    # 脏配置容错：解析失败回退默认值并记日志，
                    # 不能让 SettingsPage 构造抛 ValueError 把主窗口带崩
                    emit_log("WARN", "config",
                             f"配置 {key}={value!r} 不是有效数字，已回退默认值")
                    widget.setValue(self._fallback_number(key, int))
            elif isinstance(widget, QDoubleSpinBox):
                try:
                    parsed = float(value or 0)
                    if parsed != parsed or parsed in (float("inf"), float("-inf")):
                        raise ValueError("非有限数值")
                    widget.setValue(parsed)
                except (TypeError, ValueError, OverflowError):
                    emit_log("WARN", "config",
                             f"配置 {key}={value!r} 不是有效数字，已回退默认值")
                    widget.setValue(self._fallback_number(key, float))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(str(value) in ("1", "true", "True"))
            elif isinstance(widget, QComboBox):
                data_index = widget.findData(str(value))
                text_index = widget.findText(str(value))
                if key == "study.video_speed" and data_index < 0:
                    data_index = widget.findData("4")
                widget.setCurrentIndex(data_index if data_index >= 0 else
                                       text_index if text_index >= 0 else 0)
            elif hasattr(widget, "setText"):
                widget.setText(str(value))
        if hasattr(self, "hint"):
            self.hint.setText("已读取本地配置。开关即时保存，其他参数点击“保存配置”后写入。")
        try:
            self._apply_mcp()
        except Exception:  # noqa: BLE001
            pass
        self._sync_ai_controls(self.use_ai.isChecked())
        self._refresh_daxue_status()
        self._refresh_schedule_state()
        self._refresh_notify_state()

    def _sync_ai_controls(self, enabled: bool) -> None:
        self.ai_model_edit.setEnabled(enabled)
        # 只禁用 key 输入框；「显示」复选框保持可用——它只切明文/密文，
        # 任何时候都该能点开查看已保存的 key（否则 AI 关闭时点「显示」毫无反应）。
        self._widgets["answer.ai_key"].setEnabled(enabled)

    def _load_daxue_accounts(self) -> list[dict]:
        """读取大学搜题酱登录账号列表（兼容旧的单 dict 格式）。"""
        raw_cookie = ConfigRepo.get("answer.daxuesoutijiang_cookie", "")
        raw_name = ConfigRepo.get("answer.daxuesoutijiang_name", "")
        cookies_list: list[dict] = []
        if raw_cookie:
            try:
                parsed = json.loads(raw_cookie)
                if isinstance(parsed, list):
                    cookies_list = [c for c in parsed if isinstance(c, dict)]
                elif isinstance(parsed, dict) and parsed:
                    cookies_list = [parsed]
            except (TypeError, ValueError):
                pass
        names: list[str] = []
        if raw_name:
            try:
                pn = json.loads(raw_name)
                names = [str(x) for x in pn] if isinstance(pn, list) else [str(raw_name)]
            except (TypeError, ValueError):
                names = [str(raw_name)]
        return [{"cookies": ck, "name": names[i] if i < len(names) else ""}
                for i, ck in enumerate(cookies_list)]

    def _refresh_daxue_status(self, *_args) -> None:
        enabled = self.use_daxue.isChecked()
        accounts = self._load_daxue_accounts()
        if not enabled:
            self.daxue_status.setText("已停用")
        elif accounts:
            names = [a["name"] for a in accounts if a["name"]]
            label = "、".join(names) if names else "已保存登录态"
            prefix = f"已登录 {len(accounts)} 个账号" if len(accounts) > 1 else "已登录"
            self.daxue_status.setText(f"{prefix}：{label}")
        else:
            self.daxue_status.setText("未登录，使用匿名额度")
        self.btn_daxue_logout.setEnabled(bool(accounts))

    def _daxue_login(self) -> None:
        from ...browser.daxue_login_dialog import DaxueLoginDialog

        dialog = DaxueLoginDialog(self)
        dialog.logged_in.connect(self._on_daxue_login)
        self._daxue_dialog = dialog
        try:
            dialog.exec()
        finally:
            self._daxue_dialog = None

    def _on_daxue_login(self, payload: dict) -> None:
        cookies = payload.get("cookies") or {}
        name = str(payload.get("name") or payload.get("uid") or "")
        # 追加为多账号（不覆盖旧账号）：某账号次数用完会自动切下一个接着答
        accounts = self._load_daxue_accounts()
        if cookies and cookies not in [a["cookies"] for a in accounts]:
            accounts.append({"cookies": cookies, "name": name})
        # 只保存登录态（cookie/账号），**不强制改「启用」开关**——
        # 否则用户关闭大学搜题后一登录（加账号）就被强制重新打开（用户实测 bug）。
        # 启用与否一律由「启用」开关决定。
        ConfigRepo.set_many({
            "answer.daxuesoutijiang_cookie": json.dumps(
                [a["cookies"] for a in accounts], ensure_ascii=False),
            "answer.daxuesoutijiang_name": json.dumps(
                [a["name"] for a in accounts], ensure_ascii=False),
        })
        self._refresh_daxue_status()
        emit_log("INFO", "config",
                 f"大学搜题酱登录态已保存（共 {len(accounts)} 个账号）")

    def _daxue_logout(self) -> None:
        if QMessageBox.question(
                self, "退出大学搜题酱",
                "清除本机保存的全部大学搜题酱登录态并停用该接口？"
        ) != QMessageBox.Yes:
            return
        ConfigRepo.set_many({
            "answer.daxuesoutijiang_cookie": "",
            "answer.daxuesoutijiang_name": "",
            "answer.use_daxuesoutijiang": "0",
        })
        self.use_daxue.setChecked(False)
        self._refresh_daxue_status()
        emit_log("INFO", "config", "大学搜题酱登录态已清除")

    def save(self) -> None:
        values: dict[str, str] = {}
        for key, widget in self._widgets.items():
            if isinstance(widget, QTimeEdit):
                values[key] = widget.time().toString("HH:mm")
            elif isinstance(widget, QSpinBox):
                values[key] = str(widget.value())
            elif isinstance(widget, QDoubleSpinBox):
                values[key] = f"{widget.value():g}"
            elif isinstance(widget, QCheckBox):
                values[key] = "1" if widget.isChecked() else "0"
            elif isinstance(widget, QComboBox):
                data = widget.currentData()
                values[key] = str(data) if data is not None else widget.currentText()
            else:
                values[key] = widget.text().strip()
        if float(values.get("answer.min_delay", "3")) > float(values.get("answer.max_delay", "10")):
            QMessageBox.warning(self, "参数不合法", "每题最短等待不能大于最长等待。")
            return
        if values.get("schedule.start") and values.get("schedule.start") == values.get("schedule.end"):
            QMessageBox.warning(self, "时间不合法", "定时刷课的开始时间与结束时间不能相同。")
            return
        if not any(values.get(key) == "1" for key in (
                "answer.use_local", "answer.use_online", "answer.use_ai",
                "answer.use_daxuesoutijiang")):
            QMessageBox.warning(
                self, "答题来源未启用",
                "本地题库、通用在线接口、AI 和大学搜题酱"
                "至少需要开启一个。")
            return
        try:
            ConfigRepo.set_many(values)
        except Exception as exc:
            # 保存失败必须显式提示：以前只有笼统“程序异常”弹窗，
            # 提示条还显示旧状态，用户以为已保存。
            emit_log("ERROR", "config", f"配置保存失败：{exc}")
            QMessageBox.critical(self, "保存失败",
                                 f"配置写入数据库失败：{str(exc)[:120]}")
            return
        self._refresh_daxue_status()
        self._refresh_schedule_state()
        self._refresh_notify_state()
        self._apply_mcp()
        emit_log("INFO", "config", "配置已保存")
        self.hint.setText("配置已保存。并发数在下次提交任务时生效，其余参数在下一轮任务开始时生效。")
        self.saved.emit()
