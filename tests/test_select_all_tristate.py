# -*- coding: utf-8 -*-
"""「全选」三态复选框点击回归。

PySide6 6.12 里 QCheckBox.stateChanged 传的是 int（0/1/2），而 Qt.Checked 是枚举，
`int == enum` 恒 False —— 旧代码 `state == Qt.Checked` 永远不成立，点全选只会取消全部。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from app.ui.pages.course_page import CoursePage


class _Stub:
    """只带 _toggle_all 需要的 tree / _persist_checks 的替身。"""

    def __init__(self, n=3):
        self.tree = QTreeWidget()
        for i in range(n):
            it = QTreeWidgetItem([f"课程{i}"])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(0, Qt.Unchecked)
            self.tree.addTopLevelItem(it)

    def _persist_checks(self):
        pass


def _states(stub):
    return [stub.tree.topLevelItem(i).checkState(0)
            for i in range(stub.tree.topLevelItemCount())]


def test_toggle_all_checks_everything_from_unchecked():
    """未勾选 → 点一下「全选」→ 全部勾上（旧代码这里永远是取消，全选点不上）。"""
    stub = _Stub()
    CoursePage._toggle_all(stub, 1)   # 半选(PartiallyChecked) —— 三态第一步
    assert _states(stub) == [Qt.Checked] * 3
    CoursePage._toggle_all(stub, 2)   # 到达 Checked 再点也是全选
    assert _states(stub) == [Qt.Checked] * 3


def test_toggle_all_unchecks_when_unchecked_state():
    """全选状态再点一下（state=0 Unchecked）→ 全部取消。"""
    stub = _Stub()
    CoursePage._toggle_all(stub, 1)
    CoursePage._toggle_all(stub, 0)
    assert _states(stub) == [Qt.Unchecked] * 3


def test_toggle_all_accepts_enum_too():
    """就算以后 Qt 改回传枚举，也不能退化成恒 False。"""
    stub = _Stub()
    CoursePage._toggle_all(stub, Qt.PartiallyChecked)
    assert _states(stub) == [Qt.Checked] * 3
    CoursePage._toggle_all(stub, Qt.Unchecked)
    assert _states(stub) == [Qt.Unchecked] * 3
