# -*- coding: utf-8 -*-
"""后台系统管理：在桌面端直接管理 Web 后台登录账号（角色、权限、启停、解锁）。

与网页端 `/admin` 操作同一份 `web_user` 表；这里走本地库，不需要先启动查课服务。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core.bus import emit_log
from ...core.repo import ConfigRepo
from ...server import auth
from ..theme import attach_empty_hint, color

MODULE = "web-admin"
ROLE_LABEL = {"admin": "管理员", "user": "普通用户"}


from ..anim import MotionButton, CenteredComboBox

class WebAdminPage(QWidget):
    """后台账号管理页。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._build()
        self._bootstrap_password = ""
        emit_log("INFO", MODULE, "后台系统管理就绪")
        self.refresh()

    # ---------------------------------------------------------- 布局
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 20, 26, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(3)
        title = QLabel("后台系统管理")
        title.setObjectName("pageTitle")
        subtitle = QLabel(
            "管理后台登录账号：角色、权限、启停、改密码与解锁。管理员不可删除或停用。")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        heading.addWidget(title)
        heading.addWidget(subtitle)
        header.addLayout(heading, 1)
        self.ck_admin = QCheckBox("启用网页后台（/admin）")
        self.ck_admin.setToolTip(
            "关闭后，别人通过网址访问 /admin 与后台接口都会 404；"
            "本页管理不受影响。")
        self.ck_admin.toggled.connect(self._toggle_admin)
        header.addWidget(self.ck_admin, 0, Qt.AlignTop)
        self.btn_refresh = MotionButton("刷新")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.clicked.connect(self.refresh)
        header.addWidget(self.btn_refresh, 0, Qt.AlignTop)
        root.addLayout(header)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["账号", "角色", "状态", "权限", "锁定", "操作"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in ((1, 96), (2, 80), (3, 150), (4, 100), (5, 330)):
            head.setSectionResizeMode(i, QHeaderView.Fixed)
            head.resizeSection(i, w)
        root.addWidget(self.table, 1)
        self._hint = attach_empty_hint(self.table, "还没有后台账号")

        form = QHBoxLayout()
        form.setSpacing(10)
        self.in_name = QLineEdit()
        self.in_name.setPlaceholderText("新账号名…")
        self.in_name.setMinimumWidth(140)
        self.in_pwd = QLineEdit()
        self.in_pwd.setPlaceholderText("密码（≥8 位，含字母和数字）")
        self.in_pwd.setEchoMode(QLineEdit.Password)
        self.in_pwd.setMinimumWidth(150)
        self.in_role = CenteredComboBox()
        self.in_role.addItems(["普通用户", "管理员"])
        self.ck_view = QCheckBox("查看")
        self.ck_view.setChecked(True)
        self.ck_rebuild = QCheckBox("重刷")
        self.btn_create = MotionButton("创建用户")
        self.btn_create.setObjectName("primary")
        self.btn_create.clicked.connect(self._create)
        form.addWidget(self.in_name)
        form.addWidget(self.in_pwd)
        form.addWidget(self.in_role)
        form.addWidget(self.ck_view)
        form.addWidget(self.ck_rebuild)
        form.addWidget(self.btn_create)
        form.addStretch(1)
        root.addLayout(form)

    # ---------------------------------------------------------- 数据
    def _toggle_admin(self, on: bool) -> None:
        ConfigRepo.set("web.admin_enabled", "1" if on else "0")
        emit_log("INFO", MODULE, f"网页后台（/admin）已{'启用' if on else '关闭'}")

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._show_bootstrap_password()

    def _show_bootstrap_password(self) -> None:
        password = self._bootstrap_password or auth.take_bootstrap_password()
        if not password:
            return
        if not self.isVisible():
            self._bootstrap_password = password
            return
        app = QApplication.instance()
        if app is not None and bool(app.property("cx_smoke")):
            self._bootstrap_password = ""
            auth.take_bootstrap_password()
            return
        self._bootstrap_password = ""
        QMessageBox.information(
            self, "后台初始管理员",
            "已创建网页后台管理员 admin。\n初始密码：" + password +
            "\n请登录后立即修改。")

    def refresh(self) -> None:
        try:
            bootstrap = auth.ensure_schema()  # 首次进来建表并生成一次性管理员密码
            if bootstrap:
                self._bootstrap_password = bootstrap
            users = auth.list_users()
            self._show_bootstrap_password()
        except Exception as exc:  # noqa: BLE001
            emit_log("ERROR", MODULE, f"读取后台账号失败：{exc}")
            users = []
        # 同步「网页后台」总开关状态（避免刷新时把用户刚改的勾选洗掉）
        self.ck_admin.blockSignals(True)
        self.ck_admin.setChecked(ConfigRepo.get("web.admin_enabled", "1") != "0")
        self.ck_admin.blockSignals(False)
        now = time.time()
        self.table.setRowCount(len(users))
        for row, user in enumerate(users):
            perms = user.get("perms") or {}
            locked = (user.get("lock_until") or 0) > now
            if locked:
                lock_txt = f"锁定 {int((user['lock_until'] - now) // 60) + 1} 分"
            elif user.get("lock_level"):
                lock_txt = f"等级 {user['lock_level']}"
            else:
                lock_txt = "—"
            if user["role"] == "admin":
                perm_txt = "全部权限"
            else:
                perm_txt = ("查看" + ("✓" if perms.get("view") else "✗")
                            + " 重刷" + ("✓" if perms.get("rebuild") else "✗"))
            cells = [
                user["username"],
                ROLE_LABEL.get(user["role"], user["role"]),
                "启用" if user.get("state") == "active" else "停用",
                perm_txt,
                lock_txt,
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(str(text))
                item.setData(Qt.UserRole, int(user["id"]))
                if col == 1 and user["role"] == "admin":
                    item.setForeground(QColor(color("warning")))
                if col == 2:
                    item.setForeground(
                        QColor(color("success") if user.get("state") == "active" else color("danger")))
                if col == 4 and locked:
                    item.setForeground(QColor(color("danger")))
                self.table.setItem(row, col, item)
            self.table.setCellWidget(row, 5, self._ops(user))
        self._hint.refresh()

    def _ops(self, user: dict) -> QWidget:
        uid = int(user["id"])
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(2, 0, 2, 0)
        lay.setSpacing(4)

        def add(text, fn, name="ghost"):
            btn = MotionButton(text)
            btn.setObjectName(name)
            btn.setMinimumWidth(btn.sizeHint().width())
            btn.clicked.connect(fn)
            lay.addWidget(btn)
            return btn

        if user["role"] == "admin":
            add("改密码", lambda: self._reset_pwd(uid))
        else:
            add("改权限", lambda: self._edit_perms(uid, user), "primary")
            add("改密码", lambda: self._reset_pwd(uid))
            add("启停", lambda: self._toggle_state(uid, user))
            add("删除", lambda: self._delete(uid, user))
        add("解锁", lambda: self._unlock(uid))
        lay.addStretch(1)
        return box

    # ---------------------------------------------------------- 操作
    def _create(self) -> None:
        name = self.in_name.text().strip()
        pwd = self.in_pwd.text()
        role = "admin" if self.in_role.currentIndex() == 1 else "user"
        res = auth.create_user(
            name, pwd, role=role,
            perms={"view": 1 if self.ck_view.isChecked() else 0,
                   "rebuild": 1 if self.ck_rebuild.isChecked() else 0})
        if not res.get("ok"):
            QMessageBox.warning(self, "创建失败", res.get("error") or "未知错误")
            return
        self.in_name.clear()
        self.in_pwd.clear()
        emit_log("INFO", MODULE, f"已创建后台账号：{name}")
        self.refresh()

    def _edit_perms(self, uid: int, user: dict) -> None:
        perms = user.get("perms") or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(f"编辑权限 — {user['username']}")
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)
        ck_view = QCheckBox("查看：可查看账号与课程数据")
        ck_view.setChecked(bool(perms.get("view")))
        ck_rebuild = QCheckBox("重刷：可触发课程重刷")
        ck_rebuild.setChecked(bool(perms.get("rebuild")))
        lay.addWidget(ck_view)
        lay.addWidget(ck_rebuild)
        btns = QHBoxLayout()
        ok = MotionButton("保存")
        ok.setObjectName("primary")
        cancel = MotionButton("取消")
        cancel.setObjectName("ghost")
        ok.clicked.connect(dlg.accept)
        cancel.clicked.connect(dlg.reject)
        btns.addStretch(1)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)
        if dlg.exec() != QDialog.Accepted:
            return
        auth.update_user(uid, perms={
            "view": 1 if ck_view.isChecked() else 0,
            "rebuild": 1 if ck_rebuild.isChecked() else 0,
        })
        emit_log("INFO", MODULE, f"已更新权限：{user['username']}")
        self.refresh()

    def _reset_pwd(self, uid: int) -> None:
        pwd, ok = QInputDialog.getText(
            self, "重置密码", "新密码（至少 8 位，含字母和数字）：", QLineEdit.Password)
        if not ok or not pwd:
            return
        res = auth.update_user(uid, password=pwd)
        if not res.get("ok"):
            QMessageBox.warning(self, "失败", res.get("error") or "未知错误")
            return
        QMessageBox.information(self, "完成", "密码已重置：对方旧会话已全部失效，首次登录须改密")

    def _toggle_state(self, uid: int, user: dict) -> None:
        new_state = "disabled" if user.get("state") == "active" else "active"
        res = auth.update_user(uid, state=new_state)
        if not res.get("ok"):
            QMessageBox.warning(self, "失败", res.get("error") or "未知错误")
            return
        emit_log("INFO", MODULE,
                 f"已{'停用' if new_state == 'disabled' else '启用'}：{user['username']}")
        self.refresh()

    def _delete(self, uid: int, user: dict) -> None:
        if QMessageBox.question(
                self, "删除用户",
                f"确定删除后台账号「{user['username']}」？") != QMessageBox.Yes:
            return
        res = auth.delete_user(uid)
        if not res.get("ok"):
            QMessageBox.warning(self, "失败", res.get("error") or "未知错误")
            return
        emit_log("INFO", MODULE, f"已删除后台账号：{user['username']}")
        self.refresh()

    def _unlock(self, uid: int) -> None:
        auth.reset_fails(uid)
        emit_log("INFO", MODULE, "已解锁账号")
        self.refresh()
