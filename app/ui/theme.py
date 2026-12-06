# -*- coding: utf-8 -*-
"""界面主题：低眩光深色工作台，突出层级与当前操作。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase

QSS = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 13px;
    outline: none;
}
QMainWindow, QDialog { background: #0f141b; }
QWidget { color: #dce5f0; }

QToolTip {
    background: #202b38; color: #e8eef7; border: 1px solid #3a4b60;
    border-radius: 6px; padding: 6px 8px;
}

QFrame#header {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #141c27, stop:0.55 #111923, stop:1 #0f151d);
    border: none;
    border-bottom: 1px solid #263342;
}
QLabel#brandMark {
    background: #5b8cff;
    color: white;
    border-radius: 10px;
    font-size: 16px;
    font-weight: 700;
    padding: 8px 11px;
}
QLabel#headerTitle { font-size: 19px; font-weight: 700; color: #f4f8ff; }
QLabel#headerSub { color: #8291a5; font-size: 12px; }
QLabel#headerVersion {
    background: #1d2a39;
    color: #8fb1ff;
    border: 1px solid #2e435b;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#progressCard {
    background: #17212d;
    border: 1px solid #2a394a;
    border-radius: 10px;
}
QLabel#progressLabel { color: #8d9bad; font-size: 11px; }
QLabel#progressValue { color: #eaf1fb; font-weight: 700; font-size: 18px; }

QFrame#sidePanel {
    background: #121922;
    border: none;
    border-right: 1px solid #253240;
}
QLabel#sideEyebrow {
    color: #617187;
    font-size: 10px;
    font-weight: 700;
}
QLabel#sideTitle { color: #e2eaf4; font-size: 15px; font-weight: 700; }
QLabel#sideHint { color: #8b98ab; font-size: 11px; }
QPushButton#addAccount {
    background: #23344a;
    border: 1px solid #334c68;
    border-radius: 8px;
    color: #b8ccff;
    font-size: 18px;
    font-weight: 500;
}
QPushButton#addAccount:hover { background: #2a405c; border-color: #4b6f95; }

QListWidget#accountList {
    background: transparent;
    border: none;
    padding: 4px;
}
QListWidget#accountList::item {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    color: #aeb9c8;
    padding: 11px 12px;
    margin: 3px 0;
}
QListWidget#accountList::item:selected {
    background: #1d2b3b;
    border-color: #304a67;
    color: #f0f5fc;
}
QListWidget#accountList::item:hover { background: #182330; color: #e5edf7; }

QTabWidget::pane { border: none; background: #0f141b; }
QTabWidget::tab-bar { left: 0; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent;
    color: #7f8da0;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 18px;
    margin-right: 6px;
    min-width: 54px;
}
QTabBar::tab:hover { color: #c8d4e3; background: #17212c; }
QTabBar::tab:selected {
    color: #f0f5fc;
    background: #213044;
    border-color: #31465f;
}
QLabel#pageTitle { font-size: 20px; font-weight: 700; color: #f1f6fd; }
QLabel#pageSubtitle { color: #7f8da0; font-size: 12px; }
QLabel#sectionLabel { color: #7e8da1; font-size: 11px; font-weight: 700; }

QFrame#sectionCard, QFrame#metricCard, QFrame#infoBanner {
    background: #151d27;
    border: 1px solid #263342;
    border-radius: 12px;
}
QLabel#cardTitle { color: #edf4fc; font-size: 15px; font-weight: 700; }
QLabel#cardSubtitle { color: #8a97a9; font-size: 11px; }
QFrame#settingRow {
    background: transparent;
    border: none;
    border-bottom: 1px solid #202c39;
}
QLabel#settingLabel { color: #d8e2ee; font-size: 13px; }
QLabel#settingDesc { color: #8b98ab; font-size: 11px; }
QLabel#infoBanner {
    background: #16232a;
    color: #9bb8c5;
    border: 1px solid #28404a;
    border-radius: 10px;
    padding: 11px 14px;
}
QLabel#daxueQrBox {
    background: #ffffff;
    color: #5b6573;
    border: 1px solid #31465f;
    border-radius: 12px;
    padding: 8px;
}

QTableWidget, QTreeWidget, QTableView {
    background: #131b24;
    alternate-background-color: #16202b;
    border: 1px solid #263342;
    border-radius: 10px;
    gridline-color: #24303d;
    /* 选中态：极简暗底，不用整块亮蓝（一点击就铺蓝块很廉价） */
    selection-background-color: #1c2a3a;
    selection-color: #eaf2ff;
}
/* 选中行：极简暗底 + 亮文字，不铺蓝块、不画竖条（QSS 竖条会按格重复） */
QTableWidget::item:selected, QTreeWidget::item:selected, QTableView::item:selected {
    background: #202b38;
    color: #eaf2ff;
}
QHeaderView::section {
    background: #18232f;
    color: #91a0b3;
    border: none;
    border-right: 1px solid #263342;
    border-bottom: 1px solid #263342;
    padding: 9px 10px;
    font-size: 11px;
    font-weight: 600;
}
QTableCornerButton::section { background: #18232f; border: none; }

QPushButton {
    background: #1b2531;
    border: 1px solid #304052;
    border-radius: 8px;
    padding: 7px 14px;
    color: #d7e1ed;
    min-height: 18px;
}
QPushButton:hover { background: #223142; border-color: #405670; color: #f1f6fc; }
QPushButton:pressed { background: #18222d; }
QPushButton:disabled { color: #566476; background: #161e27; border-color: #26313e; }
QPushButton#primary {
    background: #5b8cff;
    border-color: #5b8cff;
    color: white;
    font-weight: 700;
    padding-left: 18px;
    padding-right: 18px;
}
QPushButton#primary:hover { background: #74a0ff; border-color: #74a0ff; }
QPushButton#danger { background: #2e1d23; border-color: #54313c; color: #f294a1; }
QPushButton#danger:hover { background: #3b242b; border-color: #714250; }
QPushButton#ghost { background: transparent; border-color: #304052; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: #101821;
    border: 1px solid #2d3d4f;
    border-radius: 8px;
    padding: 7px 9px;
    color: #dce6f2;
    min-height: 20px;
    /* 文本选中降饱和，别用系统亮蓝 */
    selection-background-color: #2e4a6b;
    selection-color: #eef4fb;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: #3a4e65;
}
/* 聚焦边降饱和：细一点、不刺眼 */
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {
    border-color: #3f6088;
    background: #121c27;
}
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #17212d;
    border: 1px solid #33475e;
    border-radius: 8px;
    selection-background-color: #263b55;
    padding: 4px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 18px;
    background: transparent;
    border: none;
}

QCheckBox { spacing: 8px; color: #aebbcb; }
QCheckBox::indicator, QTreeWidget::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid #42546a;
    border-radius: 5px;
    background: #101821;
}
QCheckBox::indicator:hover, QTreeWidget::indicator:hover { border-color: #5b8cff; }
/* 勾选态：暗底 + 白勾，比整块亮蓝更克制耐看 */
QCheckBox::indicator:checked, QTreeWidget::indicator:checked {
    background: #101821;
    border-color: #5b8cff;
    background-image: url(__CHECK_IMG__);
    background-repeat: no-repeat;
    background-position: center;
}

/* 空状态提示：居中叠在空表/树上，给引导 */
QLabel#emptyHint {
    color: #67748a;
    font-size: 13px;
    background: transparent;
}

QProgressBar {
    background: #202c39;
    border: none;
    border-radius: 6px;
    min-height: 12px;
    max-height: 12px;
    text-align: center;
    color: #eef4fc;
    font-size: 10px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #5b8cff, stop:1 #4fd1c5);
    border-radius: 6px;
}

QStatusBar {
    background: #111821;
    border-top: 1px solid #253240;
    color: #8b98ab;
    min-height: 26px;
}
QStatusBar QLabel { color: #7f8da0; font-size: 11px; }

QGroupBox {
    border: 1px solid #263342;
    border-radius: 10px;
    margin-top: 14px;
    padding-top: 10px;
    font-weight: 700;
    color: #c5d1df;
}
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 5px; }

QTextEdit#logView {
    background: #0d141c;
    border: 1px solid #243140;
    border-radius: 10px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    padding: 6px;
    color: #aebccd;
}

QSplitter::handle { background: #253240; width: 1px; height: 1px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical {
    background: #34465b; border-radius: 5px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: #465c76; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal {
    background: #34465b; border-radius: 5px; min-width: 28px;
}
"""


def _check_image_path() -> str:
    """画一个白色对勾，存为临时 PNG，返回 QSS 可引用的路径。

    Qt QSS 对 data: URI 图片支持不稳（不渲染），落盘成文件用 url() 引用最可靠。
    """
    import os
    import tempfile
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor, QPixmap

    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#eaf2ff"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    path = QPainterPath()
    path.moveTo(8, 17)
    path.lineTo(13, 23)
    path.lineTo(24, 9)
    p.drawPath(path)
    p.end()
    fpath = os.path.join(tempfile.gettempdir(), "cxstudy_check.png")
    pm.save(fpath, "PNG")
    # QSS url() 用纯正斜杠绝对路径最稳（file:/// 方案在 Windows 下会解析崩）
    return fpath.replace("\\", "/")


def attach_empty_hint(view, text: str):
    """给表格/树加空状态引导：无数据时在视图中央显示提示文字。

    覆盖一层 QLabel（透明、不挡鼠标），随视图尺寸居中；行数变化后调用返回的
    刷新函数（或页面在填充后调用）显示/隐藏。
    """
    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QLabel

    label = QLabel(text, view.viewport())
    label.setObjectName("emptyHint")
    label.setAlignment(Qt.AlignCenter)
    label.setWordWrap(True)
    label.setAttribute(Qt.WA_TransparentForMouseEvents)

    def _reposition():
        label.setGeometry(view.viewport().rect())

    def _refresh():
        model = view.model()
        empty = model is None or model.rowCount() == 0
        label.setVisible(empty)
        _reposition()

    class _Filter(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() in (QEvent.Resize, QEvent.Show):
                _reposition()
            return False

    flt = _Filter(view)
    view.installEventFilter(flt)
    # 保留引用防止被 GC
    label._hint_filter = flt
    label.refresh = _refresh
    _refresh()
    return label


def apply_theme(app) -> None:
    """应用统一字体与 QSS。"""
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        path = Path("C:/Windows/Fonts") / filename
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(QSS.replace("__CHECK_IMG__", _check_image_path()))
