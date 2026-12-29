# -*- coding: utf-8 -*-
"""课程列表页：勾选课程 → 提交调度 → 展示章节任务明细。"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..theme import attach_empty_hint, color as theme_color, status_color

from ...constants import TASK_TYPE_LABEL, TaskType
from ...core.bus import EV_PROGRESS, EV_SYNC, EV_TASK, bus, emit_log
from ...core.repo import AccountRepo, ChapterRepo, ConfigRepo, CourseRepo, TaskRepo
from ...engines.account import account_manager
from ...engines.course import CourseSync, sync_accounts_parallel
from ...engines.progress import chapter_progress, course_progress
from ..workers import run_async

STATUS_LABEL = {"pending": "待完成", "running": "进行中", "done": "已完成",
                "failed": "失败", "skipped": "跳过"}
# 状态配色走主题 token（theme.status_color），深浅主题自动适配，不再写死色值。

#: 顶部标题的固定宽度。标题内容是动态文本（课程统计 / 同步进度），
#: 若随文本伸缩，布局最小宽度会跟着文本长度变化，把整个窗口宽度
#: 来回牵动（“同步课程时 UI 宽度变化”就是这么来的）。
TITLE_WIDTH = 520


from ..anim import MotionButton, StyledMenu, CenteredComboBox

def _is_hidden_course(course: dict, hide_unstarted: bool) -> bool:
    """课程是否应从列表隐藏。

    ⚠️ 只隐藏「未开始」；**已完成（finished）永不隐藏**——以前这里把 finished
    也筛掉，一门课刷完就从列表消失，用户以为课程丢了。
    """
    return bool(hide_unstarted and str(course.get("status") or "") == "not_started")


def classify_unstartable(refs: list[int]) -> tuple[list[int], list[int]]:
    """把「不能直接开始刷课」的勾选课程分成两类。

    返回 ``(unsynced, no_points)``：

    - ``unsynced``：真还没同步过（没有章节、没有任务点、也没被标成 empty）→ 要先去同步；
    - ``no_points``：已同步（有章节或已标 empty），但本课开放 0 个任务点 →
      本来就没有可刷内容，**自动跳过即可，不能拦着其它能刷的课**。

    判定「有任务可刷」看两处：服务端任务点数 ``total_points > 0`` **或本地已有任务条**
    （``TaskRepo.counts``）。有的课程服务端汇总写 0/0、卡片却抓到了一堆任务点
    （total_points 没跟上），这种当然算有任务，不能在开始前被拦下。
    """
    unsynced: list[int] = []
    no_points: list[int] = []
    for r in refs:
        course = CourseRepo.get(r) or {}
        total_pts = int(course.get("total_points") or 0)
        try:
            local_tasks = int((TaskRepo.counts(r) or {}).get("total") or 0)
        except Exception:
            local_tasks = 0
        if total_pts > 0 or local_tasks > 0:
            continue
        has_chapters = bool(ChapterRepo.list_for_course(r))
        if has_chapters or str(course.get("status") or "") == "empty":
            no_points.append(r)
        else:
            unsynced.append(r)
    return unsynced, no_points


class CoursePage(QWidget):
    start_requested = Signal(list)   # [course_ref, ...]
    # 启动模式：""=完整刷课，"quiz"=仅答题，"video"=仅视频，"ppt"=仅PPT
    only_mode_requested = Signal(str)
    batch_progress = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.account_id: int | None = None
        self._courses: list[dict] = []
        self._tree_signature: list | None = None
        self._pending_progress: dict | None = None
        # EV_PROGRESS 高频触发（每课多次）：300ms 去抖合并刷新
        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(300)
        self._progress_timer.timeout.connect(self._apply_progress)
        self._build()
        self.batch_progress.connect(self._on_batch_progress)
        bus.on(EV_PROGRESS, self._on_progress)
        bus.on(EV_TASK, self._on_task)
        bus.on(EV_SYNC, self._on_sync_progress)

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        bar = QHBoxLayout()
        self.title = QLabel("课程")
        self.title.setObjectName("pageTitle")
        # 固定宽度：标题是动态文本（课程统计/同步进度），固定宽度 +
        # 省略号显示，文本长度变化不再牵动整个窗口宽度。
        self.title.setFixedWidth(TITLE_WIDTH)
        bar.addWidget(self.title)
        bar.addSpacing(12)
        self.filter_box = CenteredComboBox()
        self.filter_box.addItems(["全部课程", "只显示未完成", "只显示进行中"])
        self.filter_box.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.filter_box)
        self.chk_select_all = QCheckBox("全选")
        self.chk_select_all.stateChanged.connect(self._toggle_all)
        bar.addWidget(self.chk_select_all)
        bar.addStretch(1)

        # 次级动作收进「更多」菜单，顶栏只留主按钮，避免一排按钮太挤
        self.btn_more = MotionButton("更多 ▾")
        self.btn_more.setObjectName("ghost")
        menu = StyledMenu(self.btn_more)
        self.btn_sync = menu.addAction("同步选中课程")
        self.btn_sync.setToolTip("拉取当前账号勾选课程的章节与任务点（已同步章节走增量缓存，单门约 1~2 分钟）")
        self.btn_sync.triggered.connect(self._sync_selected)
        self.btn_sync_accounts = menu.addAction("多账号同步（并行）")
        self.btn_sync_accounts.setToolTip("所有在线账号同时同步：不同账号并行，同一账号内部逐门同步课程")
        self.btn_sync_accounts.triggered.connect(self._sync_accounts)
        self.btn_sync_force = menu.addAction("强制刷新选中课程（全量）")
        self.btn_sync_force.setToolTip("忽略增量缓存，重新抓取选中课程的全部章节与任务点（可发现教师新加附件，速度较慢）")
        self.btn_sync_force.triggered.connect(lambda: self._sync_selected(force=True))
        self.btn_quiz_only = menu.addAction("仅答题")
        self.btn_quiz_only.setToolTip(
            "只做测验/作业，跳过所有视频和 PPT。\n"
            "视频接口被限流时用这个，题目照样能答完。")
        self.btn_quiz_only.triggered.connect(lambda: self._start_with_mode("quiz"))
        self.btn_video_only = menu.addAction("仅视频")
        self.btn_video_only.setToolTip("只刷视频/音频，跳过 PPT 和测验。")
        self.btn_video_only.triggered.connect(lambda: self._start_with_mode("video"))
        self.btn_ppt_only = menu.addAction("仅 PPT")
        self.btn_ppt_only.setToolTip("只刷 PPT/文档，跳过视频和测验。")
        self.btn_ppt_only.triggered.connect(lambda: self._start_with_mode("ppt"))
        self.btn_refresh = menu.addAction("刷新列表")
        self.btn_refresh.setToolTip("重新拉取当前账号的课程清单，不刷新章节和任务点")
        self.btn_refresh.triggered.connect(self._refresh_courses)
        self.btn_more.setMenu(menu)

        self.btn_start = MotionButton("开始刷课")
        self.btn_start.setObjectName("primary")
        self.btn_start.clicked.connect(self._start)
        self.btn_start.setEnabled(False)
        self.btn_sync.setEnabled(False)
        self.btn_sync_accounts.setEnabled(False)
        self.btn_sync_force.setEnabled(False)
        self._mode_actions = (self.btn_quiz_only, self.btn_video_only, self.btn_ppt_only)
        self._set_mode_enabled(False)
        bar.addWidget(self.btn_more)
        bar.addWidget(self.btn_start)
        root.addLayout(bar)

        # 快捷键：Ctrl+Enter 开始刷课
        _start_sc = QShortcut(QKeySequence("Ctrl+Return"), self)
        _start_sc.activated.connect(self._start)
        self._start_sc = _start_sc

        splitter = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["课程 / 章节", "类型", "进度", "状态"])
        self.tree.setRootIsDecorated(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        # 列 1~3 用固定宽度：ResizeToContents 会随内容（“3/12（25%）”↔
        # “12/12（100%）”）反复重算列宽，同步/进度刷新时整棵树宽度跟着抖。
        for i, w in ((1, 72), (2, 150), (3, 96)):
            self.tree.header().setSectionResizeMode(i, QHeaderView.Fixed)
            self.tree.header().resizeSection(i, w)
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        splitter.addWidget(self.tree)
        self._tree_hint = attach_empty_hint(self.tree, "点左侧选择账号 → 勾选课程 → 「更多▾」同步")

        detail_box = QWidget()
        dl = QVBoxLayout(detail_box)
        dl.setContentsMargins(0, 6, 0, 0)
        self.detail_title = QLabel("章节任务明细")
        self.detail_title.setObjectName("sectionLabel")
        # 章节名会拼进这行文本：同样不允许撑布局最小宽度
        self.detail_title.setMinimumWidth(0)
        self.detail_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        dl.addWidget(self.detail_title)
        self.detail = QTableWidget(0, 5)
        self.detail.setHorizontalHeaderLabels(["章节", "任务类型", "任务点", "状态", "说明"])
        self.detail.verticalHeader().setVisible(False)
        self.detail.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.detail.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.detail.setAlternatingRowColors(True)
        self.detail.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        dl.addWidget(self.detail)
        self._detail_hint = attach_empty_hint(self.detail, "点上方课程查看章节任务明细")
        splitter.addWidget(detail_box)
        splitter.setSizes([420, 260])
        root.addWidget(splitter, 1)

    # ---------------------------------------------------------- 账号绑定
    def _set_title(self, text: str, append: bool = False) -> None:
        """写标题（固定宽度 + 超长省略号）。

        所有标题写入都走这里：直接 setText 会把长文本（同步进度含课程名
        和章节名）撑宽布局最小宽度，牵动整个窗口宽度抖动。完整文本保存在
        ``_title_full``，追加语义（append=True）基于完整文本而不是已截断的
        显示文本，避免“截断文本上再拼接”越拼越怪。
        """
        if append and getattr(self, "_title_full", ""):
            text = f"{self._title_full} {text}"
        self._title_full = text
        elided = self.title.fontMetrics().elidedText(text, Qt.ElideRight, TITLE_WIDTH - 8)
        self.title.setText(elided)
        # 标题被省略号截断时，悬停可看全文（显示补全）
        self.title.setToolTip(text)

    def set_account(self, account_id: int | None) -> None:
        self.account_id = account_id
        self.reload()

    def reload(self) -> None:
        self._courses = CourseRepo.list_for_account(self.account_id) if self.account_id else []
        self.refresh()

    def _refresh_courses(self) -> None:
        """从服务端刷新课程清单，并给出明确的界面与日志反馈。"""
        if not self.account_id:
            QMessageBox.information(self, "提示", "请先在左侧选择一个账号")
            return

        account_id = self.account_id
        self.btn_refresh.setEnabled(False)
        self.btn_refresh.setText("刷新中…")
        self._set_title("正在刷新课程列表…")
        emit_log("INFO", "course", "开始刷新课程列表", account_id)

        def _work():
            session = account_manager.get(account_id)
            if not session:
                raise RuntimeError("账号会话不存在")
            return CourseSync(session).sync_courses()

        run_async(
            _work,
            on_done=lambda courses: self._after_refresh_courses(account_id, courses),
            on_error=lambda msg: self._on_refresh_courses_error(account_id, msg),
        )

    def _after_refresh_courses(self, account_id: int, courses: list) -> None:
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("刷新列表")
        if self.account_id != account_id:
            return
        self.reload()
        count = len(courses or [])
        if count:
            self._set_title(f"· 已刷新 {count} 门课程", append=True)
            emit_log("INFO", "course", f"课程列表刷新完成：{count} 门", account_id)
        elif self._courses:
            self._set_title(
                f"· 服务端未返回课程，已保留本地 {len(self._courses)} 门",
                append=True)
            emit_log(
                "WARN", "course",
                "课程列表刷新返回 0 门，已保留本地缓存",
                account_id,
            )
        else:
            self._set_title("· 已刷新，暂无课程", append=True)
            emit_log("INFO", "course", "课程列表刷新完成：暂无课程", account_id)

    def _on_refresh_courses_error(self, account_id: int, msg: str) -> None:
        self.btn_refresh.setEnabled(True)
        self.btn_refresh.setText("刷新列表")
        if self.account_id != account_id:
            return
        self.reload()
        self._set_title(
            f"· 刷新失败，已保留本地 {len(self._courses)} 门", append=True)
        emit_log("ERROR", "course", f"课程列表刷新失败：{msg}", account_id)
        QMessageBox.warning(self, "刷新列表失败", msg)

    # ---------------------------------------------------------- 渲染
    def refresh(self) -> None:
        mode = self.filter_box.currentIndex()
        saved_expand, saved_scroll = self._save_tree_state()
        # 先收集渲染数据并算签名 [(course_id, done, total, 章节计数)…]：
        # 进度事件高频触发，30+ 课时每次全树重建会把 UI 打卡顿；
        # 内容没变化就只更新标题与按钮，不重建树。
        rows = []
        signature = []
        total_done = total_all = 0
        # 只隐藏「未开始」的课；**已完成的课程始终显示**（以前把 finished 也过滤掉，
        # 结果一门课刷完就从列表里消失，用户以为丢了）。总开关仍是 sync.filter_finished。
        hide_unstarted = str(
            ConfigRepo.get("sync.filter_finished", "1")) == "1"
        hidden = 0
        for course in self._courses:
            if _is_hidden_course(course, hide_unstarted):
                hidden += 1
                continue
            prog = course_progress(course["id"])
            chapters = chapter_progress(course["id"])
            total_all += prog["total"]
            total_done += prog["done"]
            if mode == 1 and prog["total"] and prog["done"] >= prog["total"]:
                continue
            if mode == 2 and course.get("status") != "running":
                continue
            rows.append((course, prog, chapters))
            signature.append((
                course["id"], prog["done"], prog["total"],
                tuple((c["chapter_ref"], c["done"], c["total"]) for c in chapters),
            ))
        # 同步期间不能改标题/按钮：_on_sync_progress 正用标题显示同步进度，
        # refresh()（EV_PROGRESS 去抖触发）若在这里覆盖，标题会在
        # “正在同步《…》第 x/y 章”和“课程（N 门…）”之间来回跳；
        # 按钮的“禁用”状态也会被冲掉。
        if getattr(self, "_syncing", False):
            return
        self._set_title(
            f"课程（{len(self._courses) - hidden} 门 / {total_done}/{total_all} 任务点）"
            + (f"，已按设置隐藏 {hidden} 门未开始课程（可在配置里关闭「隐藏未开始课程」）"
               if hidden else ""))
        self.btn_start.setEnabled(bool(self._courses))
        # 「同步选中课程」菜单动作也要在有课程时启用——初始 setEnabled(False)，
        # 之前漏了这里，导致没同步过就一直灰（同步按钮无法点击）。
        self.btn_sync.setEnabled(bool(self._courses))
        self.btn_sync_accounts.setEnabled(True)
        self.btn_sync_force.setEnabled(bool(self._courses))
        self._set_mode_enabled(bool(self._courses))
        if signature == self._tree_signature:
            return
        self._tree_signature = signature
        self.tree.blockSignals(True)
        self.tree.clear()
        for course, prog, chapters in rows:
            # 有章节但 0 任务点（旧数据 status 可能还是 running）也算「无任务点」，
            # 别再显示「未同步」误导用户。
            has_chapters = bool(chapters) or bool(ChapterRepo.list_for_course(course["id"]))
            empty_course = course.get("status") == "empty" or prog["total"] == 0
            item = QTreeWidgetItem([
                course["name"], "课程",
                f"{prog['done']}/{prog['total']}（{prog['percent']:.0f}%）",
                ("无任务点" if prog["total"] == 0 and has_chapters else
                 "暂无章节" if course.get("status") == "empty" else
                 "未同步" if prog["total"] == 0 else
                 "已完成" if prog["done"] >= prog["total"] else "进行中"),
            ])
            item.setData(0, Qt.UserRole, course["id"])
            if prog["total"] == 0 and has_chapters:
                item.setToolTip(0, "该课程本课开放 0 个任务点（教师未发布任务点），没有可刷内容")
            elif course.get("status") == "empty":
                item.setToolTip(0, "该课程教师未发布章节内容，或课程已归档，无法刷课")
            elif prog["total"] == 0:
                item.setToolTip(0, "尚未拉取章节/任务点，勾选后点「同步选中课程」")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(0, Qt.Checked if course.get("enabled") else Qt.Unchecked)
            if empty_course:
                item.setForeground(3, QColor(status_color("skipped")))
            self.tree.addTopLevelItem(item)
            # 章节子节点
            for ch in chapters:
                child = QTreeWidgetItem([
                    ch["chapter_name"], "章节",
                    f"{ch['done']}/{ch['total']}（{ch['percent']:.0f}%）", "",
                ])
                child.setForeground(0, QColor(theme_color("textTertiary")))
                item.addChild(child)
        self.tree.blockSignals(False)
        self._restore_tree_state(saved_expand, saved_scroll)
        self._tree_hint.refresh()
        self._sync_select_all()

    def _sync_select_all(self) -> None:
        """按子项真实勾选状态刷新「全选」的三态。

        旧代码从不回写表头：新账号加进来时所有课程默认 `enabled=1`（全是勾上的），
        表头却还是未勾选，用户看到的就是「没勾全选，课程却全勾上了」；
        反过来手动取消几门，表头也不会变成半选。
        """
        total = self.tree.topLevelItemCount()
        if total == 0:
            state = Qt.Unchecked
        else:
            checked = sum(1 for i in range(total)
                          if self.tree.topLevelItem(i).checkState(0) == Qt.Checked)
            state = (Qt.Checked if checked == total
                     else Qt.PartiallyChecked if checked else Qt.Unchecked)
        self.chk_select_all.blockSignals(True)
        self.chk_select_all.setTristate(True)
        self.chk_select_all.setCheckState(state)
        self.chk_select_all.blockSignals(False)

    # ---------------------------------------------------------- 树状态保存/恢复
    def _save_tree_state(self) -> tuple[dict, int]:
        """刷新前记录各课程的展开状态与滚动位置，避免进度刷新时整树折叠/跳动。"""
        state: dict = {}
        vbar = self.tree.verticalScrollBar()
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            cid = item.data(0, Qt.UserRole)
            if cid is not None:
                state[cid] = item.isExpanded()
        return state, (vbar.value() if vbar else 0)

    def _restore_tree_state(self, state: dict, scroll: int) -> None:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            cid = item.data(0, Qt.UserRole)
            if cid in state:
                item.setExpanded(state[cid])
        vbar = self.tree.verticalScrollBar()
        if vbar:
            vbar.setValue(scroll)

    def _toggle_all(self, state: int) -> None:
        # PySide6 6.12 实测：stateChanged 传进来的是 **int**（0/1/2），而 Qt.Checked 是
        # CheckState 枚举 —— `int == enum` 恒为 False，旧代码 `state == Qt.Checked`
        # 永远不成立 → 点「全选」只会把全部取消（选不上）。
        # 三态点击顺序：Unchecked(0) → PartiallyChecked(1) → Checked(2) → Unchecked(0)。
        # 只要不是 0 就视为「要全选」；全选状态再点一下（→0）才取消。
        value = getattr(state, "value", state)
        try:
            checked = int(value) != 0
        except (TypeError, ValueError):
            checked = bool(state)
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        self.tree.blockSignals(False)
        self._persist_checks()

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0 or item.parent() is not None:
            return
        course_ref = item.data(0, Qt.UserRole)
        if course_ref:
            CourseRepo.set_enabled(int(course_ref), item.checkState(0) == Qt.Checked)
        self._sync_select_all()

    def _persist_checks(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            self._on_item_changed(self.tree.topLevelItem(i), 0)

    def checked_courses(self) -> list[int]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item.checkState(0) == Qt.Checked:
                ref = item.data(0, Qt.UserRole)
                if ref:
                    out.append(int(ref))
        return out

    # ---------------------------------------------------------- 明细
    def _on_double_click(self, item: QTreeWidgetItem, _col: int) -> None:
        course_ref = item.data(0, Qt.UserRole) or (item.parent().data(0, Qt.UserRole)
                                                  if item.parent() else None)
        if course_ref:
            self._show_detail(int(course_ref), item.text(0))

    def _show_detail(self, course_ref: int, name: str = "") -> None:
        self.detail_title.setText(f"章节任务明细 — {name}")
        tasks = TaskRepo.list_for_course(course_ref)
        self.detail.setRowCount(len(tasks))
        for row, t in enumerate(tasks):
            label = TASK_TYPE_LABEL.get(TaskType(t["task_type"]) if t["task_type"] in
                                        {x.value for x in TaskType} else TaskType.UNKNOWN, "其它")
            cells = [t.get("chapter_name") or "—", label, t.get("title") or "—",
                     STATUS_LABEL.get(t["status"], t["status"]), t.get("last_error") or ""]
            for col, text in enumerate(cells):
                it = QTableWidgetItem(str(text))
                # 行内记 task_id：EV_TASK 按 id 精确匹配，同名任务不错行
                it.setData(Qt.UserRole, t.get("id"))
                if col == 3:
                    it.setForeground(QColor(status_color(t["status"])))
                # 章节/任务点/说明在固定列里会截断，挂 tooltip 悬停看全文
                if col in (0, 2, 4):
                    it.setToolTip(str(text))
                self.detail.setItem(row, col, it)
        self._detail_hint.refresh()

    # ---------------------------------------------------------- 同步选中课程
    def _sync_selected(self, force: bool = False) -> None:
        if not self.account_id:
            QMessageBox.information(self, "提示", "请先在左侧选择一个账号")
            return
        refs = self.checked_courses()
        if not refs:
            if QMessageBox.question(
                self, "同步全部课程",
                f"没有勾选任何课程，是否同步全部 {len(self._courses)} 门？\n"
                "（每门约 1~2 分钟，可能很久，建议先勾选）",
            ) != QMessageBox.Yes:
                return
            refs = [int(c["id"]) for c in self._courses]
        if not refs:
            return
        self.btn_sync.setEnabled(False)
        self.btn_sync_accounts.setEnabled(False)
        self.btn_sync_force.setEnabled(False)
        self.btn_start.setEnabled(False)
        self._set_mode_enabled(False)
        self._syncing = True
        self._set_title(f"正在同步 {len(refs)} 门课程的章节…（进度见运行日志）")

        # 关键：点击时快照 account_id。同步要跑几分钟，中途切账号后再读
        # self.account_id 会拿 B 的会话去同步 A 的课程 ref，服务端返回空章节
        # 时还会把 A 的课程写成 empty（参考 _refresh_courses 的写法）。
        account_id = self.account_id

        def _work():
            session = account_manager.get(account_id)
            if not session:
                raise RuntimeError("账号会话不存在")
            sync = CourseSync(session)
            sync.incremental_sync = True   # 已成功同步的章节跳过；force=True 才全量重抓
            out = []
            for i, ref in enumerate(refs, 1):
                emit_log("INFO", "sync", f"同步第 {i}/{len(refs)} 门课程（ref={ref}）…")
                try:
                    if force:
                        result = sync.sync_course_detail(int(ref), force=True)
                    else:
                        result = sync.sync_course_detail(int(ref))
                except Exception as exc:
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                out.append((int(ref), result))
            return out

        run_async(
            _work,
            on_done=lambda results: self._after_sync_selected(account_id, results),
            on_error=self._on_sync_error,
        )

    def _after_sync_selected(self, account_id: int, results: list) -> None:
        self._syncing = False
        self.btn_sync.setEnabled(True)
        self.reload()
        if self.account_id != account_id:
            # 同步期间切了账号：结果属于旧账号，跳过标题/弹窗等 UI 刷新
            return
        ok = sum(1 for _ref, r in results if r.get("ok"))
        empty = sum(1 for _ref, r in results if r.get("empty"))
        nopoint = sum(1 for _ref, r in results if r.get("no_points"))
        tasks = sum(r.get("tasks", 0) for _ref, r in results if r.get("ok"))
        title = f"同步完成：{ok}/{len(results)} 门，共 {tasks} 个任务点"
        if nopoint:
            title += f"（{nopoint} 门服务端 0 个任务点，无内容可刷）"
        elif empty:
            title += f"（{empty} 门无章节内容，非失败）"
        self._set_title(title)
        failed = [(ref, r.get("error", "")) for ref, r in results
                  if not r.get("ok") and not r.get("empty")]
        if failed:
            QMessageBox.warning(
                self, "部分课程同步失败",
                "\n".join(f"ref={ref}: {err}" for ref, err in failed[:8]),
            )
        else:
            QMessageBox.information(
                self, "同步完成",
                f"{ok} 门课程，共 {tasks} 个任务点"
                + (f"（其中 {empty} 门暂无章节内容，教师未发布/已归档）" if empty else "")
                + "。现在可以点「开始刷课」。",
            )

    def _on_sync_error(self, msg: str) -> None:
        self._syncing = False
        self.btn_sync.setEnabled(True)
        self.btn_sync_accounts.setEnabled(True)
        self.btn_sync_force.setEnabled(True)
        self.btn_start.setEnabled(bool(self._courses))
        self._set_mode_enabled(bool(self._courses))
        self._set_title(f"同步失败：{msg}")
        QMessageBox.warning(self, "同步失败", msg)

    def _on_batch_progress(self, text: str) -> None:
        if getattr(self, "_syncing", False):
            self._set_title(str(text or ""))

    def _sync_accounts(self) -> None:
        """多账号并行同步：所有在线账号同时开始，不同账号互不排队。"""
        if getattr(self, "_syncing", False):
            return
        accounts = [a for a in AccountRepo.list_all()
                    if str(a.get("state") or "") == "online"]
        if not accounts:
            QMessageBox.information(self, "提示", "当前没有在线账号可同步")
            return
        names = "、".join(str(a.get("remark") or a.get("uid") or f"账号{a.get('id')}")[:10]
                          for a in accounts[:6])
        more = f" 等 {len(accounts)} 个" if len(accounts) > 6 else ""
        if QMessageBox.question(
            self, "多账号同步",
            f"将并行同步 {len(accounts)} 个在线账号的已启用未完成课程：\n"
            f"{names}{more}\n\n"
            "不同账号同时进行；同一账号内部逐门同步（每门课程章节 4 线程）。继续？",
        ) != QMessageBox.Yes:
            return
        ids = [int(a["id"]) for a in accounts]
        self._syncing = True
        self.btn_sync.setEnabled(False)
        self.btn_sync_accounts.setEnabled(False)
        self.btn_sync_force.setEnabled(False)
        self.btn_start.setEnabled(False)
        self._set_mode_enabled(False)
        self._set_title(f"多账号同步：{len(accounts)} 个账号并行同步中…")
        emit_log("INFO", "sync", f"开始多账号并行同步：{len(accounts)} 个在线账号")
        run_async(
            lambda: sync_accounts_parallel(ids, on_progress=self.batch_progress.emit),
            on_done=self._after_sync_accounts,
            on_error=self._on_sync_accounts_error,
        )

    def _after_sync_accounts(self, result: dict) -> None:
        self._syncing = False
        rows = list((result or {}).get("accounts") or [])
        self.reload()
        ok_accounts = sum(1 for r in rows if r.get("ok"))
        lines = []
        for r in rows:
            line = (f"{r.get('account_label') or ('账号#' + str(r.get('account_id')))}："
                    f"成功 {r.get('courses_ok', 0)} 门 / 失败 {r.get('courses_failed', 0)} 门"
                    f" / 任务点 {r.get('tasks', 0)}")
            if r.get("error"):
                line += f"（{str(r.get('error'))[:80]}）"
            lines.append(line)
        self._set_title(
            f"多账号同步完成：{ok_accounts}/{len(rows)} 个账号正常，"
            f"成功 {int((result or {}).get('courses_ok') or 0)} 门 / "
            f"失败 {int((result or {}).get('courses_failed') or 0)} 门"
        )
        text = "\n".join(lines[:12])
        if len(rows) > 12:
            text += f"\n… 其余 {len(rows) - 12} 个账号略"
        if not (result or {}).get("ok"):
            QMessageBox.warning(self, "多账号同步部分失败", text or "有账号同步失败")
        else:
            QMessageBox.information(self, "多账号同步完成", text or "全部账号同步完成")

    def _on_sync_accounts_error(self, msg: str) -> None:
        self._syncing = False
        self.reload()
        self._set_title(f"多账号同步失败：{msg}")
        QMessageBox.warning(self, "多账号同步失败", msg)

    def _on_sync_progress(self, payload: dict) -> None:
        """章节级进度反馈：没有这个，用户点完同步会以为卡死了。"""
        if payload.get("account_id") != self.account_id:
            return
        if payload.get("finished"):
            return
        cur, total = payload.get("current", 0), payload.get("total", 0)
        chapter = str(payload.get("chapter") or "")[:24]
        pct = int(cur / total * 100) if total else 0
        # course_name 可能是 None（DB 值透传），str() 兜住，[:16] 别切崩。
        # 走 _set_title：同步进度是高频动态文本，必须固定宽度显示，
        # 否则每章进度都把窗口宽度推一次。
        self._set_title(
            f"正在同步《{str(payload.get('course_name') or '')[:16]}》"
            f"第 {cur}/{total} 章（{pct}%）· {chapter}"
        )

    # ---------------------------------------------------------- 启动
    def _set_mode_enabled(self, enabled: bool) -> None:
        for b in self._mode_actions:
            b.setEnabled(enabled)

    def _start(self) -> None:
        self._start_with_mode("")

    def _start_with_mode(self, mode: str) -> None:
        """按模式启动：""=完整刷课，"quiz"=仅答题，"video"=仅视频，"ppt"=仅PPT。"""
        if not self.account_id:
            QMessageBox.information(self, "提示", "请先在左侧选择一个账号")
            return
        refs = self.checked_courses()
        if not refs:
            QMessageBox.information(self, "提示", "至少勾选一门课程")
            return
        # 区分「真没同步过」和「同步过但本课 0 个任务点」：
        # 后者没有可刷内容，自动跳过，不能把其它能刷的课一起拦下。
        unsynced, no_points = classify_unstartable(refs)
        if unsynced:
            names = "、".join(
                str((CourseRepo.get(r) or {}).get("name") or "")[:14] for r in unsynced[:8])
            tail = f" 等 {len(unsynced)} 门" if len(unsynced) > 8 else ""
            emit_log("WARN", "course",
                     f"开始刷课被拦：{len(unsynced)} 门勾选的课程尚未同步章节/任务点"
                     f"（{names}{tail}）")
            if QMessageBox.question(
                self, "课程还没有任务点",
                f"有 {len(unsynced)} 门勾选的课程尚未同步章节/任务点（{names}{tail}），"
                "无法开始。\n\n是否现在同步这些课程？（单门约 1~2 分钟）",
            ) == QMessageBox.Yes:
                self._sync_selected()
            return
        if no_points:
            names = "、".join(
                str((CourseRepo.get(r) or {}).get("name") or "")[:14] for r in no_points[:6])
            tail = f" 等 {len(no_points)} 门" if len(no_points) > 6 else ""
            QMessageBox.information(
                self, "已跳过无任务点的课程",
                f"{len(no_points)} 门勾选的课程没有可刷的任务点（{names}{tail}），"
                "已自动跳过，继续刷其余课程。")
            refs = [r for r in refs if r not in set(no_points)]
            if not refs:
                return
        self.only_mode_requested.emit(mode)
        self.start_requested.emit(refs)

    # ---------------------------------------------------------- 事件
    def _on_progress(self, report: dict) -> None:
        if not self.account_id:
            return
        # EV_PROGRESS 每课多次触发且每课两次全表 JOIN：300ms 去抖合并，
        # 一次事件循环最多重建一次，避免 30+ 课时的课程页被打卡顿
        self._pending_progress = report
        self._progress_timer.start()

    def _apply_progress(self) -> None:
        report = self._pending_progress
        self._pending_progress = None
        if report is None or not self.account_id:
            return
        for acc in report.get("accounts", []):
            if acc.get("account_id") == self.account_id:
                self._courses = acc.get("course_list") or self._courses
                break
        self.refresh()

    def _on_task(self, payload: dict) -> None:
        if payload.get("account_id") != self.account_id:
            return
        # 播放中的心跳不更新状态列（那不是任务状态）
        state = payload.get("state")
        if state not in ("pending", "running", "done", "failed", "skipped"):
            return
        # 只刷新明细里对应行，避免整表重建；同时同步状态文字与颜色。
        # 优先按行里存的 task_id 匹配，同名任务不再错行；无 id 再退回 title。
        task_id = payload.get("task_id")
        for row in range(self.detail.rowCount()):
            item = self.detail.item(row, 2)
            if not item:
                continue
            row_task_id = item.data(Qt.UserRole)
            if task_id is not None and row_task_id is not None:
                if int(row_task_id) != int(task_id):
                    continue
            elif item.text() != payload.get("title"):
                continue
            status = self.detail.item(row, 3)
            if status:
                status.setText(STATUS_LABEL.get(state, state))
                status.setForeground(QColor(status_color(state)))

