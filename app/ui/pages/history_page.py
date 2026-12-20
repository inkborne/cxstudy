# -*- coding: utf-8 -*-
"""持久化历史日志：筛选、查看完整报文和导出。"""

from __future__ import annotations

import csv
import json
from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableView,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ...core.repo import AccountRepo, LogRepo
from ..theme import level_color
from ..workers import run_async

# 日志级别配色走主题 token（theme.level_color），深浅主题自动适配。


from ..anim import MotionButton, CenteredComboBox

class _LogTableModel(QAbstractTableModel):
    """虚拟化日志表；只绘制可见行，不为每一格创建 QWidgetItem。"""

    HEADERS = ("时间", "级别", "模块", "账号", "内容")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self.accounts: dict[int, str] = {}

    def set_rows(self, rows: list[dict], accounts: dict[int, str]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.accounts = accounts
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):  # noqa: N802
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            if 0 <= section < len(self.HEADERS):
                return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self.rows)):
            return None
        record = self.rows[index.row()]
        col = index.column()
        if role == Qt.DisplayRole:
            if col == 0:
                return record.get("created_at") or ""
            if col == 1:
                return record.get("level") or "INFO"
            if col == 2:
                return record.get("module") or ""
            if col == 3:
                account_id = record.get("account_id")
                return self.accounts.get(account_id, "—") if account_id else "—"
            text = str(record.get("message") or "")
            return " ".join(text.splitlines())
        if role == Qt.ForegroundRole and col == 1:
            level = str(record.get("level") or "INFO")
            return QColor(level_color(level))
        if role == Qt.TextAlignmentRole and col in (0, 1):
            return int(Qt.AlignCenter)
        if role == Qt.UserRole:
            return record.get("id")
        return None


class HistoryPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._accounts: dict[int, str] = {}
        self._loaded = False
        self._loading = False
        self._reload_pending = False
        self._generation = 0
        self._internal_selection = False       # 程序化改选中不算「用户操作」
        self._user_cleared_selection = False   # 用户手动清空过选择就别抢行
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(self.reload)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(220)
        self._filter_timer.timeout.connect(self.reload)

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 18)
        outer.setSpacing(12)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(3)
        title = QLabel("历史日志")
        title.setObjectName("pageTitle")
        subtitle = QLabel("页面加载、视频上报、文档完成与测验提交的记录，保存在本机。")
        subtitle.setObjectName("pageSubtitle")
        heading.addWidget(title)
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        self.btn_refresh = MotionButton("刷新")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_export = MotionButton("导出 CSV")
        self.btn_export.clicked.connect(self.export_csv)
        header.addWidget(self.btn_refresh, 0, Qt.AlignBottom)
        header.addWidget(self.btn_export, 0, Qt.AlignBottom)
        outer.addLayout(header)

        filters = QFrame()
        filters.setObjectName("sectionCard")
        fl = QHBoxLayout(filters)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(10)

        self.account_box = CenteredComboBox()
        self.account_box.addItem("全部账号", None)
        self.account_box.setMinimumWidth(150)
        self.level_box = CenteredComboBox()
        self.level_box.addItem("全部级别", "")
        self.level_box.setMinimumWidth(110)
        for level in ("INFO", "WARN", "ERROR", "DEBUG"):
            self.level_box.addItem(level, level)
        self.module_box = CenteredComboBox()
        self.module_box.addItem("全部模块", "")
        self.module_box.setMinimumWidth(120)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索内容、模块、时间或报文…")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.reload)
        self.btn_search = MotionButton("筛选")
        self.btn_search.setObjectName("primary")
        self.btn_search.clicked.connect(self.reload)

        fl.addWidget(QLabel("账号"))
        fl.addWidget(self.account_box)
        fl.addWidget(QLabel("级别"))
        fl.addWidget(self.level_box)
        fl.addWidget(QLabel("模块"))
        fl.addWidget(self.module_box)
        fl.addWidget(self.search, 1)
        fl.addWidget(self.btn_search)
        outer.addWidget(filters)

        self.summary = QLabel("打开页面后加载最近日志")
        self.summary.setObjectName("pageSubtitle")
        # 动态摘要（条数/导出路径）不定宽会把窗口最小宽度顶来顶去
        self.summary.setMinimumWidth(0)
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        outer.addWidget(self.summary)

        self.model = _LogTableModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.Interactive)
        head.setSectionResizeMode(1, QHeaderView.Fixed)
        head.setSectionResizeMode(2, QHeaderView.Interactive)
        head.setSectionResizeMode(3, QHeaderView.Interactive)
        head.setSectionResizeMode(4, QHeaderView.Stretch)
        head.resizeSection(0, 155)
        head.resizeSection(1, 72)
        head.resizeSection(2, 100)
        head.resizeSection(3, 130)
        self.table.selectionModel().currentRowChanged.connect(self._show_detail)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        outer.addWidget(self.table, 1)

        self.detail = QTextEdit()
        self.detail.setObjectName("logView")
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("选择一条日志查看完整内容与 payload。")
        self.detail.setMinimumHeight(120)
        self.detail.setMaximumHeight(220)
        outer.addWidget(self.detail)

        for widget in (self.account_box, self.level_box, self.module_box):
            widget.currentIndexChanged.connect(self._schedule_reload)

    # ---------------------------------------------------------- 数据
    def _filters(self) -> dict:
        return {
            "account_id": self.account_box.currentData(),
            "level": self.level_box.currentData() or None,
            "module": self.module_box.currentData() or None,
            "query": self.search.text(),
        }

    @staticmethod
    def _fetch(filters: dict) -> dict:
        labels = AccountRepo.list_labels()
        modules = LogRepo.modules()
        rows = LogRepo.search(limit=1000, **filters)
        return {"accounts": labels, "modules": modules, "rows": rows}

    def _schedule_reload(self, *_args) -> None:
        self._filter_timer.start()

    def reload(self) -> None:
        if self._loading:
            self._reload_pending = True
            return
        self._loading = True
        self._generation += 1
        generation = self._generation
        filters = self._filters()
        self.btn_refresh.setEnabled(False)
        self.btn_search.setEnabled(False)
        self.summary.setText("正在后台读取日志…")
        run_async(
            self._fetch, self._apply_result,
            lambda message, gen=generation: self._load_failed(gen, message),
            filters,
        )

    def _on_selection_changed(self, *_args) -> None:
        """记录用户是否手动清空了选择：轮询刷新后不再强行 selectRow(0) 打断。"""
        if self._internal_selection:
            return
        self._user_cleared_selection = not self.table.selectionModel().hasSelection()

    def _apply_result(self, result: dict) -> None:
        # run_async 的 done 回调在 Qt 主线程执行。
        self._loaded = True
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.btn_search.setEnabled(True)
        self._sync_filters(result.get("accounts") or {}, result.get("modules") or [])
        # 用「实际选中行」而非 currentIndex：用户清空选择后 currentIndex 还在，
        # 轮询刷新会把它当原选中行抢回来
        selected_rows = self.table.selectionModel().selectedRows()
        selected_id = (
            self._rows[selected_rows[0].row()].get("id")
            if selected_rows and 0 <= selected_rows[0].row() < len(self._rows)
            else None
        )
        self._rows = result.get("rows") or []
        # 程序化改选中不算「用户清空选择」，别误伤刷新后的选中还原
        self._internal_selection = True
        try:
            self.model.set_rows(self._rows, self._accounts)
            selected_row = next(
                (i for i, row in enumerate(self._rows)
                 if selected_id is not None and row.get("id") == selected_id),
                -1,
            )
            if selected_row >= 0:
                self.table.selectRow(selected_row)
            elif self._rows and selected_id is None and not self._user_cleared_selection:
                self.table.selectRow(0)
            elif selected_id is not None:
                self.table.clearSelection()
                self.detail.clear()
            elif not self._rows:
                self.detail.clear()
        finally:
            self._internal_selection = False
        now = datetime.now().strftime("%H:%M:%S")
        self.summary.setText(f"显示最近 {len(self._rows)} 条日志 · 更新于 {now}")
        if self._reload_pending:
            self._reload_pending = False
            self._schedule_reload()

    def _sync_filters(self, labels: dict[int, str], modules: list[str]) -> None:
        if labels != self._accounts:
            current = self.account_box.currentData()
            self.account_box.blockSignals(True)
            self.account_box.clear()
            self.account_box.addItem("全部账号", None)
            for account_id, name in labels.items():
                self.account_box.addItem(f"{name}（{account_id}）", account_id)
            idx = self.account_box.findData(current)
            self.account_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.account_box.blockSignals(False)
            self._accounts = labels

        current = self.module_box.currentData()
        existing = [self.module_box.itemData(i) for i in range(self.module_box.count())]
        if existing[1:] != modules:
            self.module_box.blockSignals(True)
            self.module_box.clear()
            self.module_box.addItem("全部模块", "")
            for module in modules:
                self.module_box.addItem(module, module)
            idx = self.module_box.findData(current)
            self.module_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.module_box.blockSignals(False)

    def _load_failed(self, generation: int, message: str) -> None:
        if generation != self._generation:
            return
        self._loading = False
        self.btn_refresh.setEnabled(True)
        self.btn_search.setEnabled(True)
        self.summary.setText(f"日志加载失败：{message[:120]}")

    def _show_detail(self, current=None, _previous=None) -> None:
        index = current if isinstance(current, QModelIndex) else self.table.currentIndex()
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            self.detail.clear()
            return
        summary = self._rows[index.row()]
        record = LogRepo.get(int(summary["id"])) or summary
        lines = [
            f"时间：{record.get('created_at') or '—'}",
            f"级别：{record.get('level') or 'INFO'}",
            f"模块：{record.get('module') or '—'}",
            f"账号：{record.get('account_id') or '—'}",
            "",
            record.get("message") or "",
        ]
        payload = record.get("payload")
        if payload:
            try:
                payload = json.dumps(json.loads(payload), ensure_ascii=False, indent=2)
            except (ValueError, TypeError):
                payload = str(payload)
            lines.extend(["", "Payload：", payload])
        self.detail.setPlainText("\n".join(lines))

    def export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出历史日志", "cxstudy_logs.csv", "CSV 文件 (*.csv)")
        if not path:
            return
        try:
            rows = LogRepo.search(
                limit=1000, include_payload=True, **self._filters())
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["时间", "级别", "模块", "账号ID", "内容", "Payload"])
                for record in rows:
                    writer.writerow([
                        self._csv_safe(record.get("created_at")),
                        self._csv_safe(record.get("level")),
                        self._csv_safe(record.get("module")),
                        self._csv_safe(record.get("account_id")),
                        self._csv_safe(record.get("message")),
                        self._csv_safe(record.get("payload")),
                    ])
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        self.summary.setText(f"已导出 {len(rows)} 条日志：{path}")

    @staticmethod
    def _csv_safe(value) -> str:
        text = "" if value is None else str(value)
        if text.startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + text
        return text

    def showEvent(self, event) -> None:  # noqa: N802
        self.reload()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._filter_timer.stop()
        super().hideEvent(event)
