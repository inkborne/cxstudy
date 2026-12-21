# -*- coding: utf-8 -*-
"""刷课监控页：队列状态 + 单任务控制 + 实时日志。"""

from __future__ import annotations

import html
import time
from collections import deque
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.bus import EV_ACCOUNT, EV_LOG, EV_QUEUE, EV_RUN, EV_TASK, bus
from ...core.repo import AccountRepo, CourseRepo
from ..theme import attach_empty_hint, color, level_color
from ...scheduler.task import UnitState

UNIT_LABEL = {
    UnitState.QUEUED: "排队中",
    UnitState.RUNNING: "运行中",
    UnitState.PAUSED: "已暂停",
    UnitState.FINISHED: "已完成",
    UnitState.FAILED: "失败",
    UnitState.STOPPED: "已停止",
    UnitState.CANCELLED: "已取消",
}

# 日志级别配色走主题 token（theme.level_color），深浅主题自动适配。


from ..anim import MotionButton, CenteredComboBox

def _duration_text(value) -> str:
    if value is None:
        return "估算中"
    seconds = max(0, int(round(float(value))))
    if seconds < 60:
        return "不足1分钟"
    if seconds < 3600:
        return f"{seconds // 60}分钟"
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    return f"{hours}小时{minutes:02d}分"


def _hms(seconds) -> str:
    """秒 → H:M:S（如 640 → 0:10:40）。

    已耗时是实时跳动的精确计时，用时:分:秒比裸秒数（640.4s）好读。
    """
    total = max(0, int(round(float(seconds or 0))))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes}:{secs}"


def _finish_text(timestamp) -> str:
    if timestamp is None:
        return "—"
    finish = datetime.fromtimestamp(float(timestamp))
    today = datetime.now().date()
    if finish.date() == today:
        return finish.strftime("%H:%M")
    if finish.date() == today + timedelta(days=1):
        return finish.strftime("明天 %H:%M")
    return finish.strftime("%m-%d %H:%M")


class MonitorPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.scheduler = None
        self._rows: dict[str, int] = {}
        self._account_labels: dict[int, str] = {}
        # 多账号：实时横幅/日志按「聚焦账号」隔离，避免互相抢覆盖；
        # None = 全部（保留旧行为，但点击行/下拉可聚焦单个账号）
        self._log_account: int | None = None
        self._unit_account: dict[str, int] = {}
        self._dismissed: set[str] = set()      # 用户手动移除的行（unit_id）
        self._task_by_account: dict[int, str] = {}  # 每账号最近的实时横幅文本
        self._last_task_text = "空闲"
        self._refresh_account_labels()
        self._build()
        bus.on(EV_QUEUE, self._on_queue)
        bus.on(EV_LOG, self._on_log)
        bus.on(EV_TASK, self._on_task)
        bus.on(EV_RUN, self._on_run)
        bus.on(EV_ACCOUNT, lambda _p: self._refresh_account_labels())

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        bar = QHBoxLayout()
        title = QLabel("运行监控")
        title.setObjectName("pageTitle")
        bar.addWidget(title)
        bar.addSpacing(16)
        self.global_bar = QProgressBar()
        self.global_bar.setRange(0, 100)
        self.global_bar.setValue(0)
        self.global_bar.setFixedWidth(280)
        bar.addWidget(self.global_bar)
        self.global_text = QLabel("全局 0 / 0")
        self.global_text.setObjectName("pageSubtitle")
        # 固定宽度：进度文本长度随数字位数变化，不固定会推动整行布局
        self.global_text.setFixedWidth(170)
        bar.addWidget(self.global_text)
        bar.addStretch(1)

        self.btn_pause = MotionButton("暂停选中")
        self.btn_pause.clicked.connect(lambda: self._act("pause"))
        self.btn_resume = MotionButton("继续选中")
        self.btn_resume.clicked.connect(lambda: self._act("resume"))
        self.btn_stop = MotionButton("停止选中")
        self.btn_stop.clicked.connect(lambda: self._act("stop"))
        self.btn_stop_all = MotionButton("全部停止")
        self.btn_stop_all.setObjectName("danger")
        self.btn_stop_all.clicked.connect(self._stop_all)
        for b in (self.btn_pause, self.btn_resume, self.btn_stop, self.btn_stop_all):
            bar.addWidget(b)
        root.addLayout(bar)

        # 当前正在做什么 —— 视频要播几分钟，没有这一行用户会以为卡死
        self.current_task = QLabel("空闲")
        self.current_task.setObjectName("infoBanner")
        self.current_task.setMinimumHeight(20)
        # 动态长文本（章节 · 任务标题 — mm:ss / mm:ss）不能撑布局最小宽度，
        # 否则每条任务状态都把窗口宽度推一次（“同步时 UI 宽度变化”的同款问题）
        self.current_task.setMinimumWidth(0)
        self.current_task.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        root.addWidget(self.current_task)

        splitter = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels([
            "任务单元", "状态", "进度", "已耗时",
            "预计剩余", "预计完成", "错误", "unit_id", "操作",
        ])
        for i in (4, 5):
            item = self.table.horizontalHeaderItem(i)
            if item is not None:
                item.setToolTip(
                    "按本轮已完成/跳过/失败任务的平均耗时估算；"
                    "任务类型差异较大时会随进度逐步修正。")
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        # 固定列宽：耗时/预计文本随时间每秒变化，ResizeToContents 会持续
        # 重算列宽导致整表宽度抖动
        for i, w in ((1, 72), (2, 88), (3, 92), (4, 104), (5, 150), (6, 150), (8, 76)):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.Fixed)
            self.table.horizontalHeader().resizeSection(i, w)
        self.table.setColumnHidden(7, True)
        # 点击行 → 聚焦该账号（实时横幅 + 日志都锁定到它）
        self.table.itemSelectionChanged.connect(self._on_row_selected)
        splitter.addWidget(self.table)
        self._table_hint = attach_empty_hint(
            self.table, "暂无运行任务，去「课程」页勾选课程后开始刷课")
        # 快捷键：Esc 停止选中任务
        _esc = QShortcut(QKeySequence("Escape"), self)
        _esc.activated.connect(lambda: self._act("stop"))
        self._esc_sc = _esc

        log_box = QWidget()
        ll = QVBoxLayout(log_box)
        ll.setContentsMargins(0, 6, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("运行日志"))
        # 账号筛选：多账号时只看聚焦账号的日志，避免两条日志混在一起
        self.account_box = CenteredComboBox()
        self.account_box.setMinimumWidth(110)
        self.account_box.addItem("全部账号", None)
        for aid in sorted(self._account_labels):
            self.account_box.addItem(self._account_labels[aid], aid)
        self.account_box.currentIndexChanged.connect(self._on_account_filter_changed)
        row.addWidget(self.account_box)
        self.level_box = CenteredComboBox()
        self.level_box.addItems(["全部", "INFO", "WARN", "ERROR"])
        self.level_box.setMinimumWidth(96)
        # 级别筛选要对已有日志也生效：保留最近的原始 payload，切换筛选时重渲染
        self._log_buffer: deque = deque(maxlen=800)
        self.level_box.currentTextChanged.connect(lambda _t: self._rerender_logs())
        row.addWidget(self.level_box)
        row.addStretch(1)
        self.btn_clear_log = MotionButton("清空")
        self.btn_clear_log.setObjectName("ghost")
        self.btn_clear_log.clicked.connect(lambda: self.log_view.clear())
        row.addWidget(self.btn_clear_log)
        ll.addLayout(row)
        self.log_view = QTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        ll.addWidget(self.log_view)
        # 打开程序时先把最近 300 条历史日志载入（含各账号名称），实时日志继续追加；
        # 这样重启后或刚打开监控页时也能看到最近在刷的账号的日志，而不是从空白开始。
        self._preload_recent_logs()
        splitter.addWidget(log_box)
        splitter.setSizes([320, 300])
        root.addWidget(splitter, 1)

    def set_scheduler(self, scheduler) -> None:
        self.scheduler = scheduler

    # ---------------------------------------------------------- 队列渲染
    def _on_queue(self, snapshot: dict) -> None:
        # 每秒一次的快照刷新：按 unit_id 差量更新，同一批行只改单元格文本，
        # 只有新增/删除才动表结构，避免整表重建的卡顿与选中/滚动丢失
        selected = self._selected_unit()
        vbar = self.table.verticalScrollBar()
        saved_scroll = vbar.value() if vbar else 0
        units = [*snapshot.get("running", []), *snapshot.get("queued", [])]
        units += snapshot.get("finished", [])[-15:]
        want: dict[str, dict] = {}
        order: list[str] = []
        for u in units:
            uid = u["unit_id"]
            if uid in want or uid in self._dismissed:
                continue
            want[uid] = u
            order.append(uid)
            self._unit_account[uid] = u.get("account_id")
        # 全局进度只统计「运行监控里这些科目」（去重 course_ref），
        # 不含早已刷完、不在监控里的课程（否则会被历史完成课拉高）
        self._refresh_global(want)

        current = self._row_id_map()
        if list(current) == order:
            # 行集与顺序都没变（绝大多数心跳）：只更新文本
            for uid in order:
                self._update_row(current[uid], want[uid])
            self._table_hint.refresh()
            return

        # 1) 只删消失的行（从后往前删，行号不漂移）
        for row in sorted((current[uid] for uid in current if uid not in want),
                          reverse=True):
            self.table.removeRow(row)
        current = self._row_id_map()
        # 2) 只插新增的行、更新已有行；顺序对不上时回退全量重建
        for i, uid in enumerate(order):
            if uid in current and current[uid] == i:
                self._update_row(i, want[uid])
                continue
            if uid in current:
                self._rebuild_rows(order, want, selected, saved_scroll, vbar)
                return
            self.table.insertRow(i)
            self._fill_row(i, want[uid])
            current = self._row_id_map()
        self._rows = current
        # 结构变动后还原选中与滚动
        if selected is not None and selected in self._rows:
            self.table.selectRow(self._rows[selected])
        if vbar:
            vbar.setValue(saved_scroll)
        self._table_hint.refresh()

    def _rebuild_rows(self, order: list[str], want: dict[str, dict],
                      selected: str | None, saved_scroll: int, vbar) -> None:
        """顺序变动兜底：全量重建（老行为），并还原选中与滚动。"""
        self.table.setRowCount(0)
        self._rows.clear()
        restore_row = -1
        for uid in order:
            if uid == selected:
                restore_row = self.table.rowCount()
            row = self.table.rowCount()
            self.table.insertRow(row)
            self._fill_row(row, want[uid])
            self._rows[uid] = row
        if restore_row >= 0:
            self.table.selectRow(restore_row)
        if vbar:
            vbar.setValue(saved_scroll)
        if restore_row >= 0:
            sel_item = self.table.item(restore_row, 0)
            if sel_item is not None:
                self.table.scrollToItem(sel_item, QAbstractItemView.EnsureVisible)
        self._table_hint.refresh()

    def _row_id_map(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 7)
            if item is not None:
                out[item.text()] = row
        return out

    def _row_cells(self, u: dict) -> list[str]:
        stat = u.get("stat") or {}
        total = stat.get("total") or 0
        done = stat.get("done") or 0
        skipped = stat.get("skipped") or 0
        progress_text = f"{done}/{total}" if total else "—"
        if skipped:
            progress_text += f"（跳过 {skipped}）"
        return [
            u["label"], UNIT_LABEL.get(u["state"], u["state"]),
            progress_text,
            _hms(u.get("elapsed", 0)),
            _duration_text(u.get("remaining")),
            _finish_text(u.get("estimated_finish_at")),
            u.get("error") or "",
            u["unit_id"],
        ]

    def _fill_row(self, row: int, u: dict) -> None:
        for col, text in enumerate(self._row_cells(u)):
            self.table.setItem(row, col, QTableWidgetItem(str(text)))
        # 错误列长文本会截断，挂 tooltip 悬停看全文
        err = u.get("error") or ""
        if err:
            self.table.item(row, 6).setToolTip(err)
        # 「操作」列放移除按钮（紧邻错误列）：清掉不需要再看的已停止/已完成行
        btn = MotionButton("移除")
        btn.setObjectName("ghost")
        btn.setMinimumWidth(btn.sizeHint().width())
        uid = u["unit_id"]
        btn.clicked.connect(lambda _=None, uid=uid: self._dismiss(uid))
        self.table.setCellWidget(row, 8, btn)

    def _update_row(self, row: int, u: dict) -> None:
        for col, text in enumerate(self._row_cells(u)):
            item = self.table.item(row, col)
            text = str(text)
            if item is None:
                self.table.setItem(row, col, QTableWidgetItem(text))
            elif item.text() != text:
                item.setText(text)
        err = u.get("error") or ""
        err_item = self.table.item(row, 6)
        if err_item is not None and err_item.toolTip() != err:
            err_item.setToolTip(err)

    def _selected_unit(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 7)
        return item.text() if item else None

    def _act(self, action: str) -> None:
        unit_id = self._selected_unit()
        if not unit_id or not self.scheduler:
            return
        ok = getattr(self.scheduler, action)(unit_id)
        if not ok:
            # 静默无效让用户以为按钮坏了（对排队行点“暂停”、对终态行点任何键）
            self.current_task.setText(
                "该操作对当前状态无效（暂停/继续仅对运行中任务，停止仅对排队/运行中任务）")

    def _stop_all(self) -> None:
        if self.scheduler:
            self.scheduler.stop_all()

    # ---------------------------------------------------------- 账号聚焦/行操作
    def _on_row_selected(self) -> None:
        """点击任务行 → 聚焦该账号（实时横幅 + 日志锁定到它）。

        多账号时两条任务抢同一个横幅/日志；点击哪行就锁定哪个账号，
        避免互相覆盖。同步到账号下拉，保持两处一致。
        """
        uid = self._selected_unit()
        if uid is None:
            return
        account_id = self._unit_account.get(uid)
        if account_id is None:
            return
        idx = self.account_box.findData(account_id)
        if idx >= 0 and self.account_box.currentIndex() != idx:
            self.account_box.setCurrentIndex(idx)   # 触发 _on_account_filter_changed

    def _on_account_filter_changed(self) -> None:
        self._log_account = self.account_box.currentData()
        self._rerender_logs()
        self._update_banner()

    def _dismiss(self, uid: str) -> None:
        """移除一行（已停止/已完成的任务单元）：只隐藏，不再进表。"""
        self._dismissed.add(uid)
        self._unit_account.pop(uid, None)
        row = self._rows.get(uid)
        if row is not None:
            self.table.removeRow(row)
            self._rows = self._row_id_map()

    # ---------------------------------------------------------- 事件
    def _refresh_account_labels(self) -> None:
        # 名称优先级与主窗口左侧账号列表一致：备注（用户可自定义）→ 学习通姓名 → uid
        # 这样把账号改名后，日志里的 [姓名] 前缀与筛选下拉也同步显示新名字。
        self._account_labels = {
            int(account["id"]): (
                account.get("remark")
                or (account.get("extra") or {}).get("name")
                or account.get("uid")
                or f"账号{account['id']}"
            )
            for account in AccountRepo.list_all()
        }
        # 账号新增/删除/改名后，日志筛选下拉必须同步重建（以前只在 _build 里填一次，
        # 后添加的账号不在下拉里，点任务行也无法聚焦它的日志）。
        if hasattr(self, "account_box"):
            self._rebuild_account_box()

    def refresh_accounts(self) -> None:
        """外部（主窗口 reload_accounts / 账号增删改）调用：刷新日志账号下拉与显示名称。"""
        self._refresh_account_labels()

    def _rebuild_account_box(self) -> None:
        box = self.account_box
        cur = self._log_account
        box.blockSignals(True)
        box.clear()
        box.addItem("全部账号", None)
        for aid in sorted(self._account_labels):
            box.addItem(self._account_labels[aid], aid)
        idx = box.findData(cur) if cur is not None else 0
        box.setCurrentIndex(idx if idx >= 0 else 0)
        box.blockSignals(False)
        new_sel = box.currentData()
        if new_sel != self._log_account:
            # 之前聚焦的账号被删除 → 回到「全部账号」并重渲染
            self._log_account = new_sel
            self._rerender_logs()

    def _preload_recent_logs(self) -> None:
        """载入最近的历史运行日志（最多 300 条，按时间正序追加到缓冲区）。"""
        try:
            from ...core.repo import LogRepo  # noqa: PLC0415

            rows = LogRepo.tail(300) or []
        except Exception:  # noqa: BLE001
            return
        for row in reversed(rows):
            self._on_log({
                "level": row.get("level") or "INFO",
                "module": row.get("module") or "",
                "message": row.get("message") or "",
                "account_id": row.get("account_id"),
            })

    def _on_log(self, payload: dict) -> None:
        self._log_buffer.append(dict(payload))
        if not self._log_matches(payload):
            return
        self._append_log_html(payload)

    def _rerender_logs(self) -> None:
        """切换级别/账号筛选时重放最近日志（旧日志也要被过滤）。"""
        self.log_view.clear()
        for payload in self._log_buffer:
            if not self._log_matches(payload):
                continue
            self._append_log_html(payload)

    def _log_matches(self, payload: dict) -> bool:
        """级别 + 账号双重筛选：聚焦账号时只显示它的日志。"""
        flt = self.level_box.currentText()
        level = payload.get("level", "INFO")
        if flt != "全部" and level != flt:
            return False
        if self._log_account is not None:
            if payload.get("account_id") != self._log_account:
                return False
        return True

    def _append_log_html(self, payload: dict) -> None:
        level = payload.get("level", "INFO")
        lvl_color = level_color(level)
        ts = time.strftime("%H:%M:%S")
        module = payload.get("module", "")
        message = str(payload.get("message", ""))
        account_id = payload.get("account_id")
        account_name = self._account_labels.get(account_id, f"账号{account_id}") \
            if account_id else ""
        prefix = f"[{account_name}] " if account_name else ""
        # HTML 转义：message 含 <& 等字符会破坏富文本渲染（脚本注入到日志视图）
        esc = html.escape
        self.log_view.append(
            f'<span style="color:{color("textTertiary")}">{ts}</span> '
            f'<span style="color:{lvl_color}">[{esc(str(level))}]</span> '
            f'<span style="color:{color("textSecondary")}">{esc(str(module))}</span> '
            f"{esc(prefix)}{esc(message)}"
        )
        # 限制行数，长时间跑不掉帧
        if self.log_view.document().blockCount() > 2000:
            cursor = self.log_view.textCursor()
            cursor.movePosition(QTextCursor.Start)
            cursor.movePosition(QTextCursor.Down, QTextCursor.KeepAnchor, 500)
            cursor.removeSelectedText()

    def _refresh_global(self, want: dict[str, dict] | None = None) -> None:
        """全局进度 = 与桌面顶部「总学习进度」、网页端/后台完全相同的全应用口径。

        统一调用 ``engines.progress.global_progress()``：统计本地已同步的全部课程
        （所有账号，不论是否勾选参与刷课/已完成），done/total 取课程服务端任务点并
        done 钳到 ≤ total。以前这里只累加「运行监控里的课程」，导致顶部 31% 与
        监控 18% 对不上、总任务点也不一致；现在所有端是同一组数字。
        ``want`` 参数保留仅为兼容旧调用。
        """
        from ...engines.progress import global_progress  # noqa: PLC0415

        g = global_progress()
        total = int(g.get("total") or 0)
        done = int(g.get("done") or 0)
        pct = float(g.get("percent") or 0.0)
        self.global_bar.setValue(int(pct))
        self.global_text.setText(f"全局 {pct:.0f}%  {done} / {total}")

    def _on_task(self, payload: dict) -> None:
        state = payload.get("state")
        account_id = payload.get("account_id")
        title = (payload.get("title") or "")[:36]
        chapter = (payload.get("chapter") or "")[:24]
        if state == "playing":
            cur = int(payload.get("current_time") or 0)
            dur = int(payload.get("duration") or 0)
            media = int(payload.get("media_count") or 0)
            if media:
                text = f"▶ {chapter} · {title} — {self._mmss(cur)} / {self._mmss(dur)}"
            else:
                text = f"⏳ {chapter} · {title} — 等待学习通上报（无媒体元素）"
        elif state == "running":
            text = f"… {chapter} · {title}"
        elif state in ("done", "failed"):
            mark = "✓" if state == "done" else "✗"
            text = f"{mark} {title}"
        else:
            return
        # 每账号各记一份最近横幅，切账号筛选时能立刻显示它自己的
        if account_id is not None:
            self._task_by_account[int(account_id)] = text
        self._last_task_text = text
        self._update_banner()

    def _update_banner(self) -> None:
        """按聚焦账号显示实时横幅；聚焦时只显示该账号，多账号不再抢覆盖。"""
        if self._log_account is not None:
            text = self._task_by_account.get(self._log_account, "空闲")
        else:
            text = self._last_task_text
        self.current_task.setText(text)
        # 横幅文本可能被裁剪，悬停看全文（显示补全）
        self.current_task.setToolTip(text)

    @staticmethod
    def _mmss(seconds: int) -> str:
        seconds = max(0, int(seconds))
        return f"{seconds // 60:d}:{seconds % 60:02d}"

    def _on_run(self, payload: dict) -> None:
        if payload.get("all_done"):
            self.log_view.append(f'<span style="color:{color("success")}">== 全部任务已结束 ==</span>')
