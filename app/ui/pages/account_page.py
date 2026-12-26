# -*- coding: utf-8 -*-
"""账号管理页：新增（内置浏览器登录）/ 校验 / 同步 / 删除。"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...constants import AccountState
from ...core.bus import EV_ACCOUNT, EV_COURSE, bus, emit_log
from ...core.repo import AccountRepo, CourseRepo
from ...engines.account import AccountSession, account_manager
from ...engines.course import CourseSync
from ..add_account_dialog import AddAccountDialog
from ..theme import attach_empty_hint, status_color
from ..workers import run_async

STATE_LABEL = {
    AccountState.ONLINE.value: "正常",
    AccountState.NEED_LOGIN.value: "需登录",
    AccountState.EXPIRED.value: "已过期",
    AccountState.RISK.value: "风控暂停",
    AccountState.DISABLED.value: "已停用",
}


from ..anim import MotionButton

def seed_profile_cookies(profile, cookies: dict) -> None:
    """把数据库里的 Cookie 灌回浏览器 Profile，保证页面模式与 API 模式身份一致。"""
    store = profile.cookieStore()
    for name, value in (cookies or {}).items():
        try:
            cookie = QNetworkCookie(str(name).encode(), str(value).encode())
            cookie.setDomain(".chaoxing.com")
            cookie.setPath("/")
            store.setCookie(cookie)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True); continue


class AccountPage(QWidget):
    account_selected = Signal(int)
    accounts_changed = Signal()

    def __init__(self, profiles, parent=None):
        super().__init__(parent)
        self.profiles = profiles
        self._build()
        # 页面首次显示时就要反映数据库里的账号；此前只依赖后续账号事件，
        # 启动后直接切到账号页会短暂（甚至一直）只显示空表头。
        self.refresh()
        bus.on(EV_ACCOUNT, lambda _p: self.refresh())
        bus.on(EV_COURSE, lambda _p: self.refresh())

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(12)

        bar = QHBoxLayout()
        title = QLabel("账号管理")
        title.setObjectName("pageTitle")
        bar.addWidget(title)
        bar.addStretch(1)

        self.btn_add = MotionButton("添加账号")
        self.btn_add.setObjectName("primary")
        self.btn_add.clicked.connect(self.add_account)
        self.btn_verify = MotionButton("校验会话")
        self.btn_verify.clicked.connect(self.verify_selected)
        self.btn_sync = MotionButton("同步课程列表")
        self.btn_sync.setToolTip("只刷新课程清单；章节/任务点在「课程」页按需同步")
        self.btn_sync.clicked.connect(self.sync_selected)
        self.btn_del = MotionButton("删除")
        self.btn_del.setObjectName("danger")
        self.btn_del.clicked.connect(self.delete_selected)
        for b in (self.btn_add, self.btn_verify, self.btn_sync, self.btn_del):
            bar.addWidget(b)
        root.addLayout(bar)

        self.tip = QLabel("添加账号会打开内置浏览器，登录后自动保存会话。")
        self.tip.setObjectName("pageSubtitle")
        # 动态状态文本（同步进度/失败原因）不撑布局最小宽度
        self.tip.setMinimumWidth(0)
        self.tip.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        root.addWidget(self.tip)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["备注", "UID", "状态", "课程数", "最后登录", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        # 固定列宽：ResizeToContents 会在每次 refresh 后按内容重算，
        # 备注/UID 变长时整表宽度抖动。操作列要放「选择」「编辑备注」两个按钮，
        # 宽度不足会把按钮挤扁、文字裁成方框（看着像乱码），给足 160px。
        for i, w in ((1, 130), (2, 80), (3, 84), (4, 130), (5, 300)):
            header.setSectionResizeMode(i, QHeaderView.Fixed)
            header.resizeSection(i, w)
        self.table.itemSelectionChanged.connect(self._on_select)
        root.addWidget(self.table, 1)
        self._table_hint = attach_empty_hint(self.table, "还没有账号，点右上「添加账号」登录")

    # ---------------------------------------------------------- 数据
    def refresh(self) -> None:
        accounts = AccountRepo.list_all()
        self.table.setRowCount(len(accounts))
        for row, acc in enumerate(accounts):
            courses = CourseRepo.list_for_account(acc["id"])
            state = acc.get("state") or ""
            name = acc.get("remark") or (acc.get("extra") or {}).get("name") or ""
            cells = [
                name or "—",
                acc["uid"],
                STATE_LABEL.get(state, state),
                str(len(courses)),
                acc.get("last_login_at") or "—",
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                # 行里存 account_id：取账号一律用 data()，不用行号索引 list_all()，
                # 否则 refresh() 重建表格的瞬间点行会取到别的账号
                item.setData(Qt.UserRole, int(acc["id"]))
                if col == 2:
                    item.setForeground(QColor(status_color("done") if state == AccountState.ONLINE.value else status_color("skipped")))
                # 备注/最后登录在固定宽度列里会截断，挂 tooltip 悬停看全文
                if col in (0, 4):
                    item.setToolTip(str(text))
                self.table.setItem(row, col, item)
            ops = QWidget()
            op_layout = QHBoxLayout(ops)
            # 上下留白：不给的话按钮高度=行高，圆角被行边界切平、上下行按钮贴在一起
            op_layout.setContentsMargins(6, 5, 6, 5)
            op_layout.setSpacing(6)
            # 会话失效的账号：行内加「重登」按钮（打开登录框重新登录）
            if state != AccountState.ONLINE.value:
                btn_relogin = MotionButton("重登")
                btn_relogin.setObjectName("primary")
                btn_relogin.setMinimumWidth(btn_relogin.sizeHint().width())
                btn_relogin.setToolTip("会话已失效，重新登录该账号")
                btn_relogin.clicked.connect(
                    lambda _c=False, a=acc["id"]: self._relogin(a))
                op_layout.addWidget(btn_relogin)
            btn_select = MotionButton("选择")
            btn_select.setObjectName("ghost")
            btn_select.setMinimumWidth(btn_select.sizeHint().width())
            btn_select.clicked.connect(
                lambda _c=False, a=acc["id"]: self.account_selected.emit(a))
            btn_edit = MotionButton("编辑备注")
            btn_edit.setObjectName("ghost")
            btn_edit.setMinimumWidth(btn_edit.sizeHint().width())
            btn_edit.clicked.connect(
                lambda _c=False, a=acc["id"]: self._edit_remark(a))
            # 删除也放行内（与编辑备注一致，别只放顶部），危险操作带确认
            btn_del = MotionButton("删除")
            btn_del.setObjectName("ghost")
            btn_del.setMinimumWidth(btn_del.sizeHint().width())
            btn_del.clicked.connect(
                lambda _c=False, a=acc: self._delete_account(a))
            op_layout.addWidget(btn_select)
            op_layout.addWidget(btn_edit)
            op_layout.addWidget(btn_del)
            self.table.setCellWidget(row, 5, ops)
        self.table.resizeRowsToContents()   # 行高跟着带留白的操作按钮走（否则默认行高把按钮夹扁）
        self._table_hint.refresh()

    def _selected_account_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        value = item.data(Qt.UserRole)
        return int(value) if value is not None else None

    def _on_select(self) -> None:
        account_id = self._selected_account_id()
        if account_id is None:
            return
        self.account_selected.emit(account_id)

    def _selected_account(self) -> dict | None:
        account_id = self._selected_account_id()
        acc = AccountRepo.get(account_id) if account_id is not None else None
        if acc:
            return acc
        QMessageBox.information(self, "提示", "请先在表格里选中一个账号")
        return None

    def _edit_remark(self, account_id: int) -> None:
        acc = AccountRepo.get(int(account_id))
        if not acc:
            return
        current = str(acc.get("remark") or "")
        text, ok = QInputDialog.getText(
            self, "修改备注", "账号备注：", text=current)
        if not ok:
            return
        remark = str(text or "").strip()[:80]
        AccountRepo.set_remark(int(account_id), remark)
        session = account_manager.get(int(account_id))
        if session is not None:
            session.record["remark"] = remark
        emit_log("INFO", "ui",
                 f"账号备注已更新：uid={acc['uid']} remark={remark or '（空）'}")
        bus.emit(EV_ACCOUNT, {"account_id": int(account_id)})
        self.refresh()
        self.accounts_changed.emit()

    # ---------------------------------------------------------- 动作
    def add_account(self, default_tab: int = 0) -> None:
        dlg = AddAccountDialog(self.profiles, self, default_tab=default_tab)
        dlg.account_added.connect(self._on_account_added)
        dlg.exec()

    def _relogin(self, account_id: int) -> None:
        """重登：密码登录的用存好的账号密码自动登；扫码的打开登录框默认扫码。"""
        acc = AccountRepo.get(int(account_id))
        if not acc:
            return
        extra = acc.get("extra") or {}
        if extra.get("pwd_enc"):
            who = extra.get("name") or acc.get("uid") or ""
            self.tip.setText(f"正在自动重登 {who}…")
            run_async(
                lambda: account_manager.relogin(int(account_id)),
                on_done=self._after_relogin,
                on_error=lambda msg: self.tip.setText(f"重登失败：{msg}"),
            )
        else:
            # 扫码登录的没存密码，打开登录框默认扫码 tab
            self.add_account(default_tab=1)

    def _after_relogin(self, result: dict) -> None:
        result = result or {}
        if result.get("ok"):
            self.tip.setText("重登成功")
            self.refresh()
            self.accounts_changed.emit()
        else:
            msg = result.get("message") or result.get("reason") or "未知错误"
            self.tip.setText(f"重登失败：{msg}")
            QMessageBox.warning(
                self, "重登失败",
                f"自动重登失败：{msg}\n可点「重登」重新用登录框登录。")

    def _on_account_added(self, account_id: int) -> None:
        """新账号入库后：刷新列表 → 后台同步课程。"""
        self.refresh()
        self.accounts_changed.emit()
        self._sync_account(account_id)

    def _sync_account(self, account_id: int) -> None:
        """登录后只拉课程列表（快）；章节/任务点由课程页按需同步。

        一门课几十个章节、每章一次请求 + 视频元数据，34 门课要跑一小时，用户等不了。
        所以拆成「先出课程清单 → 勾选后同步选中课程」两步。
        """
        self.tip.setText("正在拉取课程列表…")

        def _work():
            session = account_manager.get(account_id)
            if not session:
                raise RuntimeError("账号会话不存在")
            return CourseSync(session).sync_courses()

        run_async(_work, on_done=self._after_courses,
                  on_error=lambda msg: self._on_sync_error(msg))

    def _after_courses(self, courses: list) -> None:
        self.refresh()
        self.accounts_changed.emit()
        count = len(courses or [])
        self.tip.setText(f"已同步 {count} 门课程")
        emit_log("INFO", "ui", f"课程列表同步完成：{count} 门")
        if count:
            QMessageBox.information(
                self, "课程列表已同步",
                f"共 {count} 门课程。\n\n"
                "下一步到「课程」页：勾选要刷的课 → 点「同步选中课程」拉章节和任务点，"
                "然后再点「开始刷课」。\n\n"
                "（单门课全量同步约 1~2 分钟，按需同步比一次拉全部快得多）",
            )
        else:
            QMessageBox.information(
                self, "没有课程",
                "账号已添加，但没拉到进行中的课程。可在「配置」里关闭「隐藏已结束课程」后重试。",
            )

    def _on_sync_error(self, msg: str) -> None:
        self.tip.setText(f"课程同步失败：{msg}")
        emit_log("ERROR", "ui", f"课程同步失败：{msg}")
        self.refresh()

    def _after_sync(self, stat: dict) -> None:
        self.refresh()
        self.accounts_changed.emit()
        emit_log("INFO", "ui", f"同步完成：{stat}")
        self.tip.setText("同步完成")
        if stat.get("failed"):
            QMessageBox.warning(
                self, "部分课程同步失败",
                "以下课程未能同步：\n" + "\n".join(stat.get("failed", [])),
            )
        elif not stat.get("courses"):
            QMessageBox.information(
                self, "同步完成",
                "账号已添加，但没拉到课程。可能是该账号本学期没有进行中的课程，"
                "或需要在「配置」里关闭「隐藏已结束课程」后再同步。",
            )
        else:
            QMessageBox.information(
                self, "同步完成",
                f"课程 {stat.get('courses', 0)} 门，任务点 {stat.get('tasks', 0)} 个。",
            )

    def verify_selected(self) -> None:
        acc = self._selected_account()
        if not acc:
            return

        def _work():
            session = account_manager.get(int(acc["id"]))
            return session.verify() if session else False

        run_async(_work, on_done=lambda ok: self._after_verify(ok),
                  on_error=self._on_verify_error)

    def _after_verify(self, ok: bool) -> None:
        self.refresh()
        QMessageBox.information(self, "会话校验", "会话有效" if ok else "会话已失效，请重新登录")

    def _on_verify_error(self, msg: str) -> None:
        # 校验异常不能静默吞掉：记日志 + 页面提示，让用户知道账号没校验成功
        self.refresh()
        self.tip.setText(f"会话校验失败：{msg}")
        emit_log("ERROR", "ui", f"会话校验异常：{msg}")

    def sync_selected(self) -> None:
        """只刷新课程列表（不拉章节），章节同步在课程页按需做。"""
        acc = self._selected_account()
        if not acc:
            return
        self.tip.setText(f"正在拉取账号 {acc['uid']} 的课程列表…")

        def _work():
            session: AccountSession | None = account_manager.get(int(acc["id"]))
            if not session:
                raise RuntimeError("账号会话不存在")
            return CourseSync(session).sync_courses()

        run_async(_work, on_done=self._after_courses,
                  on_error=lambda msg: QMessageBox.warning(self, "同步失败", msg))

    def delete_selected(self) -> None:
        acc = self._selected_account()
        if acc:
            self._delete_account(acc)

    def _delete_account(self, acc: dict) -> None:
        # 运行/排队中的账号不能直接删：client 被抽走会让工作线程莫名 FAILED，
        # course/task 也会留下幽灵数据。先停任务再删。
        running_ids = set()
        provider = getattr(self, "running_accounts_provider", None)
        if callable(provider):
            try:
                running_ids = set(provider() or ())
            except Exception:
                running_ids = set()
        if int(acc["id"]) in running_ids:
            QMessageBox.warning(
                self, "无法删除",
                "该账号有正在运行/排队的刷课任务。\n"
                "请先在「运行监控」停止该账号的任务，再删除。")
            return
        if QMessageBox.question(self, "确认", f"删除账号 {acc['uid']} 及其本地缓存？") != \
                QMessageBox.Yes:
            return
        account_manager.remove(int(acc["id"]))
        try:
            self.profiles.purge(str(acc.get("uid") or ""))
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        emit_log("INFO", "ui", f"账号已删除：uid={acc['uid']}")
        # 与 _edit_remark 同口径发 EV_ACCOUNT（页面自身和主窗口都订阅了它），
        # 只发这一次事件，不再叠加 refresh()/accounts_changed，避免 reload 双跑
        bus.emit(EV_ACCOUNT, {"account_id": int(acc["id"])})
