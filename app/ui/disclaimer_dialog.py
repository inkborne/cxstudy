# -*- coding: utf-8 -*-
"""First-run acknowledgment for the full project disclaimer."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from .. import paths
from ..core.bus import emit_log
from ..core.repo import ConfigRepo

DISCLAIMER_CONFIG_KEY = "legal.disclaimer_version"
DISCLAIMER_VERSION = "2026-12-06-v1"


from .anim import MotionButton

def disclaimer_path():
    return paths.resource("DISCLAIMER.md")


def disclaimer_text() -> str:
    try:
        return disclaimer_path().read_text(encoding="utf-8")
    except OSError:
        return (
            "免责声明文件缺失。\n\n"
            "本项目按“现状”提供，不附带任何担保。使用本项目可能违反平台规则、"
            "学校规定或适用法律，并可能导致账号处罚、数据丢失或学业处分。"
            "用户必须自行确认使用行为合法、合规并自担全部风险。"
        )


class DisclaimerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("免责声明与使用条款")
        self.setModal(True)
        self.resize(920, 720)

        layout = QVBoxLayout(self)
        heading = QLabel("使用 CxStudy 前必须阅读并同意完整免责声明")
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)

        summary = QLabel(
            "本项目与超星、学习通、学校及任何第三方平台无关联。自动化操作可能违反"
            "平台协议、学术规范或法律，并可能导致账号风控、课程数据回滚、学业处分"
            "或数据丢失。答案与完成状态不作任何准确性或认可保证。"
        )
        summary.setWordWrap(True)
        summary.setObjectName("infoBanner")
        layout.addWidget(summary)

        browser = QTextBrowser()
        browser.setOpenExternalLinks(True)
        browser.setMarkdown(disclaimer_text())
        layout.addWidget(browser, 1)

        self.accept_check = QCheckBox(
            "我已完整阅读并理解免责声明，确认使用行为合法合规，并同意自行承担全部风险"
        )
        layout.addWidget(self.accept_check)

        row = QHBoxLayout()
        open_full = MotionButton("打开完整声明文件")
        open_full.setObjectName("ghost")
        open_full.clicked.connect(self._open_full)
        row.addWidget(open_full)
        row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.Cancel | QDialogButtonBox.Ok, self
        )
        self._buttons = buttons
        buttons.button(QDialogButtonBox.Cancel).setText("不同意并退出")
        buttons.button(QDialogButtonBox.Ok).setText("我已阅读并同意")
        buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        self.accept_check.toggled.connect(
            buttons.button(QDialogButtonBox.Ok).setEnabled
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

    def _open_full(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(disclaimer_path())))


def ensure_disclaimer_accepted(parent=None) -> bool:
    """Return True only after the current disclaimer version is accepted."""
    if ConfigRepo.get(DISCLAIMER_CONFIG_KEY, "") == DISCLAIMER_VERSION:
        return True
    dialog = DisclaimerDialog(parent)
    if dialog.exec() != QDialog.Accepted:
        return False
    ConfigRepo.set(DISCLAIMER_CONFIG_KEY, DISCLAIMER_VERSION)
    emit_log("INFO", "legal", f"用户已接受免责声明版本 {DISCLAIMER_VERSION}")
    return True
