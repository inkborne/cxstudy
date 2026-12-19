# -*- coding: utf-8 -*-
"""界面主题：统一由 ``tokens.py`` 的语义 token 生成 QSS（深色 / 浅色双主题）。

设计语言参考 Apple HIG 三原则（Clarity / Deference / Depth）：
- 层级靠「留白 + 明暗」而不是满屏边框；
- 语义色（表面 / 文字三级 / 边框 / 强调 / 状态），不再散落硬编码色值；
- 4pt 栅格、统一圆角与字号阶梯；深/浅两套 token 自动适配。
"""

from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtGui import QFont, QFontDatabase

from .tokens import (DEFAULT_THEME, LEVEL_ROLE, PALETTES, STATUS_ROLE, THEMES,
                     tokens_for)

# 当前主题（apply_theme 时更新；页面里取色用 theme.color()/status_color()）
_CURRENT = DEFAULT_THEME

# ------------------------------------------------------------------ QSS 模板
# 占位符 $xxx 由 tokens.py 的语义 token 填入（string.Template，避免 QSS 花括号转义）。
_QSS_TEMPLATE = r"""
* {
    font-family: "Microsoft YaHei UI", "Segoe UI Variable Text", "Segoe UI", sans-serif;
    font-size: 13px;
    outline: none;
}
QMainWindow, QDialog { background: $bg; }
QWidget { color: $text; }

QToolTip {
    background: $surface; color: $text; border: 1px solid $borderStrong;
    border-radius: 6px; padding: 6px 9px; font-size: 12px;
}

/* ------------------------------------------------ 顶栏 */
QFrame#header {
    background: $chrome;
    border: none;
    border-bottom: 1px solid $divider;
}
QLabel#brandMark {
    background: $markBg;
    color: $markText;
    border-radius: 10px;
    font-size: 16px;
    font-weight: 700;
    padding: 8px 11px;
}
QLabel#headerTitle { font-size: 19px; font-weight: 700; color: $text; }
QLabel#headerSub { color: $textSecondary; font-size: 12px; }
QLabel#headerVersion {
    background: $accentSoft;
    color: $accent;
    border: 1px solid $accentBorder;
    border-radius: 8px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 600;
}
QFrame#progressCard {
    background: $surface;
    border: 1px solid $border;
    border-radius: 12px;
}
QLabel#progressLabel { color: $textSecondary; font-size: 11px; }
QLabel#progressValue { color: $text; font-weight: 700; font-size: 18px; }

/* ------------------------------------------------ 侧栏 */
QFrame#sidePanel {
    background: $chrome;
    border: none;
    border-right: 1px solid $divider;
}
QLabel#sideEyebrow {
    color: $textTertiary;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}
QLabel#sideTitle { color: $text; font-size: 15px; font-weight: 700; }
QLabel#sideHint { color: $textTertiary; font-size: 11px; }
QPushButton#addAccount {
    background: $accentSoft;
    border: 1px solid $accentBorder;
    border-radius: 9px;
    color: $accent;
    font-size: 18px;
    font-weight: 500;
}
QPushButton#addAccount:hover { background: $accent; border-color: $accent; color: $accentText; }

QListWidget#accountList { background: transparent; border: none; outline: none; }
QListWidget#accountList::item {
    border-radius: 10px;
    border: 1px solid transparent;
    padding: 0px;
    margin: 2px 0px;
    color: $text;
}
QListWidget#accountList::item:selected {
    background: $accentSoft;
    border: 1px solid $accentBorder;
    color: $text;
}
QListWidget#accountList::item:hover { background: $surfaceHover; }

/* ------------------------------------------------ 页签 */
QTabWidget::pane { border: none; background: $bg; }
QTabWidget::tab-bar { left: 0; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent;
    color: $textSecondary;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 16px;
    margin-right: 4px;
    min-width: 54px;
}
QTabBar::tab:hover { color: $text; background: $surfaceHover; }
QTabBar::tab:selected {
    color: $accent;
    background: $accentSoft;
    border-color: $accentBorder;
    font-weight: 600;
}

/* ------------------------------------------------ 标题 / 卡片 */
QLabel#pageTitle { font-size: 20px; font-weight: 700; color: $text; }
QLabel#pageSubtitle { color: $textSecondary; font-size: 12px; }
QLabel#sectionLabel { color: $textTertiary; font-size: 11px; font-weight: 700; }

QFrame#sectionCard, QFrame#metricCard, QFrame#infoBanner {
    background: $surface;
    border: 1px solid $border;
    border-radius: 12px;
}
QLabel#cardTitle { color: $text; font-size: 15px; font-weight: 700; }
QLabel#cardSubtitle { color: $textSecondary; font-size: 11px; }
QFrame#settingRow {
    background: transparent;
    border: none;
    border-bottom: 1px solid $divider;
}
QLabel#settingLabel { color: $text; font-size: 13px; }
QLabel#settingDesc { color: $textSecondary; font-size: 11px; }
QLabel#infoBanner {
    background: $accentSoft;
    color: $text;
    border: 1px solid $accentBorder;
    border-radius: 10px;
    padding: 11px 14px;
}
QLabel#daxueQrBox {
    background: #ffffff;
    color: #5b6573;
    border: 1px solid $borderStrong;
    border-radius: 12px;
    padding: 8px;
}

/* ------------------------------------------------ 表格 / 树 */
QTableWidget, QTreeWidget, QTableView {
    background: $surface;
    alternate-background-color: $surfaceAlt;
    border: 1px solid $border;
    border-radius: 10px;
    gridline-color: $divider;
    selection-background-color: $selectionBg;
    selection-color: $selectionText;
}
QTableWidget::item:selected, QTreeWidget::item:selected, QTableView::item:selected {
    background: $selectionBg;
    color: $selectionText;
}
QHeaderView::section {
    background: $tableHeaderBg;
    color: $textSecondary;
    border: none;
    border-right: 1px solid $divider;
    border-bottom: 1px solid $border;
    padding: 9px 10px;
    font-size: 11px;
    font-weight: 600;
}
QTableCornerButton::section { background: $tableHeaderBg; border: none; }

/* ------------------------------------------------ 按钮 */
QPushButton {
    background: $surface;
    border: 1px solid $borderStrong;
    border-radius: 8px;
    padding: 7px 14px;
    color: $text;
    min-height: 18px;
}
QPushButton:hover { background: $surfaceHover; border-color: $accentBorder; color: $text; }
QPushButton:pressed { background: $surfaceActive; }
QPushButton:disabled {
    color: $textDisabled; background: $surfaceAlt; border-color: $border;
}
QPushButton#primary {
    background: $accent;
    border-color: $accent;
    color: $accentText;
    font-weight: 700;
    padding-left: 18px;
    padding-right: 18px;
}
QPushButton#primary:hover { background: $accentHover; border-color: $accentHover; }
QPushButton#primary:pressed { background: $accentPressed; }
QPushButton#primary:disabled { background: $surfaceAlt; border-color: $border; color: $textDisabled; }
QPushButton#danger { background: $dangerSoft; border-color: $dangerBorder; color: $danger; }
QPushButton#danger:hover { background: $dangerSoft; border-color: $danger; }
QPushButton#ghost { background: transparent; border-color: $borderStrong; }

/* ------------------------------------------------ 输入 */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: $fieldBg;
    border: 1px solid $fieldBorder;
    border-radius: 8px;
    padding: 7px 9px;
    color: $text;
    min-height: 20px;
    selection-background-color: $selectionBg;
    selection-color: $selectionText;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: $borderStrong;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {
    border-color: $accent;
    background: $fieldBg;
}
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: $surface;
    border: 1px solid $borderStrong;
    border-radius: 8px;
    selection-background-color: $accentSoft;
    selection-color: $text;
    padding: 4px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 18px;
    background: transparent;
    border: none;
}

QCheckBox { spacing: 8px; color: $textSecondary; }
QCheckBox::indicator, QTreeWidget::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid $borderStrong;
    border-radius: 5px;
    background: $fieldBg;
}
QCheckBox::indicator:hover, QTreeWidget::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked, QTreeWidget::indicator:checked {
    background: $checkBg;
    border-color: $accent;
    background-image: url(__CHECK_IMG__);
    background-repeat: no-repeat;
    background-position: center;
}

/* 空状态提示：居中叠在空表/树上，给引导 */
QLabel#emptyHint {
    color: $textTertiary;
    font-size: 13px;
    background: transparent;
}

/* ------------------------------------------------ 进度 */
QProgressBar {
    background: $track;
    border: none;
    border-radius: 6px;
    min-height: 10px;
    max-height: 10px;
    text-align: center;
    color: $text;
    font-size: 10px;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 $accent, stop:1 $accent2);
    border-radius: 6px;
}

QStatusBar {
    background: $chrome;
    border-top: 1px solid $divider;
    color: $textSecondary;
    min-height: 26px;
}
QStatusBar QLabel { color: $textSecondary; font-size: 11px; }

QGroupBox {
    border: 1px solid $border;
    border-radius: 10px;
    margin-top: 14px;
    padding-top: 10px;
    font-weight: 700;
    color: $text;
}
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 5px; }

QTextEdit#logView {
    background: $fieldBg;
    border: 1px solid $border;
    border-radius: 10px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    padding: 6px;
    color: $textSecondary;
}

QSplitter::handle { background: $divider; width: 1px; height: 1px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical {
    background: $scroll; border-radius: 5px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: $scrollHover; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal {
    background: $scroll; border-radius: 5px; min-width: 28px;
}
QScrollBar::handle:horizontal:hover { background: $scrollHover; }
"""

_CHECK_IMG_PATH = ""


def _check_image_path() -> str:
    """画一个对勾，存为临时 PNG，返回 QSS 可引用的路径。

    Qt QSS 对 data: URI 图片支持不稳（不渲染），落盘成文件用 url() 引用最可靠。
    """
    global _CHECK_IMG_PATH
    if _CHECK_IMG_PATH:
        return _CHECK_IMG_PATH
    import os
    import tempfile
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainter, QPainterPath, QPen, QColor, QPixmap

    pm = QPixmap(32, 32)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#FFFFFF"), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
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
    _CHECK_IMG_PATH = fpath.replace("\\", "/")
    return _CHECK_IMG_PATH


# ------------------------------------------------------------------ token 取用
def current_theme() -> str:
    """当前生效的主题（dark / light）。"""
    return _CURRENT


def normalize_theme(theme: str | None) -> str:
    name = str(theme or "").strip().lower()
    return name if name in THEMES else DEFAULT_THEME


def tokens(theme: str | None = None) -> dict:
    """某主题的语义色 + 尺度；默认取当前主题。"""
    return tokens_for(normalize_theme(theme or _CURRENT))


def color(key: str, theme: str | None = None) -> str:
    """按语义角色取色（页面里画 QColor / 富文本时用，主题切换后自动跟随）。"""
    t = tokens(theme)
    return str(t.get(key) or t["text"])


def status_color(state: str, theme: str | None = None) -> str:
    """任务/课程状态 → 语义色。"""
    role = STATUS_ROLE.get(str(state or "").lower(), "textSecondary")
    return color(role, theme)


def level_color(level: str, theme: str | None = None) -> str:
    """日志级别 → 语义色。"""
    role = LEVEL_ROLE.get(str(level or "").upper(), "textSecondary")
    return color(role, theme)


def theme_label(theme: str | None = None) -> str:
    from .tokens import THEME_LABELS
    return THEME_LABELS.get(normalize_theme(theme or _CURRENT), "深色")


# 液态玻璃（ui.glass=1）：把不透明的色块换成半透明 rgba，让背后的 DWM Acrylic
# 动态磨砂透出来。参考桌宠项目 LiquidGlassTheme 的玻璃面板参数（深蓝 tint / 亮边）。
_GLASS_OVERRIDES = {
    "dark": {
        "bg": "rgba(14,17,22,120)", "chrome": "rgba(18,22,28,110)",
        "surface": "rgba(26,32,40,140)", "surfaceAlt": "rgba(26,32,40,80)",
        "surfaceHover": "rgba(48,60,76,150)", "surfaceActive": "rgba(56,70,88,160)",
        "border": "rgba(255,255,255,28)", "borderStrong": "rgba(255,255,255,52)",
        "divider": "rgba(255,255,255,16)",
        "fieldBg": "rgba(12,16,21,120)", "fieldBorder": "rgba(255,255,255,42)",
        "tableHeaderBg": "rgba(255,255,255,14)", "track": "rgba(255,255,255,30)",
        "selectionBg": "rgba(10,132,255,70)",
        "scroll": "rgba(255,255,255,40)", "scrollHover": "rgba(255,255,255,70)",
        "accentSoft": "rgba(10,132,255,60)", "accentBorder": "rgba(10,132,255,120)",
    },
    "light": {
        "bg": "rgba(242,243,245,130)", "chrome": "rgba(255,255,255,140)",
        "surface": "rgba(255,255,255,150)", "surfaceAlt": "rgba(247,248,250,110)",
        "surfaceHover": "rgba(255,255,255,200)", "surfaceActive": "rgba(240,244,248,210)",
        "border": "rgba(0,0,0,24)", "borderStrong": "rgba(0,0,0,46)",
        "divider": "rgba(0,0,0,16)",
        "fieldBg": "rgba(255,255,255,160)", "fieldBorder": "rgba(0,0,0,42)",
        "tableHeaderBg": "rgba(255,255,255,110)", "track": "rgba(0,0,0,20)",
        "selectionBg": "rgba(0,122,255,50)",
        "scroll": "rgba(0,0,0,45)", "scrollHover": "rgba(0,0,0,75)",
        "accentSoft": "rgba(0,122,255,40)", "accentBorder": "rgba(0,122,255,90)",
    },
}


def glass_enabled() -> bool:
    """液态玻璃是否开启（配置 ui.glass，默认关）。"""
    try:
        from ..core.repo import ConfigRepo
        return str(ConfigRepo.get("ui.glass", "0")).strip() == "1"
    except Exception:
        return False


def build_qss(theme: str | None = None, glass: bool = False) -> str:
    """生成某主题的完整 QSS。``glass=True`` 时用半透明色块（配合 DWM Acrylic）。"""
    name = normalize_theme(theme)
    ctx = tokens_for(name)
    ctx = {k: v for k, v in ctx.items() if isinstance(v, (str, int, float))}
    if glass:
        ctx.update(_GLASS_OVERRIDES.get(name, {}))
    # 勾选态：深色=暗底亮勾；浅色=强调色实心 + 白勾
    ctx["checkBg"] = ctx["accent"] if name == "light" else ctx["fieldBg"]
    ctx["checkBorder"] = ctx["accent"]
    qss = Template(_QSS_TEMPLATE).substitute(ctx)
    return qss.replace("__CHECK_IMG__", _check_image_path())


def _configured_theme() -> str:
    try:
        from ..core.repo import ConfigRepo
        return normalize_theme(ConfigRepo.get("ui.theme", DEFAULT_THEME))
    except Exception:
        return DEFAULT_THEME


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


def apply_theme(app, theme: str | None = None, glass: bool | None = None) -> str:
    """应用统一字体与 QSS（主题：dark / light；glass：液态玻璃）。返回生效主题名。"""
    global _CURRENT
    name = normalize_theme(theme) if theme else _configured_theme()
    glass_on = glass_enabled() if glass is None else bool(glass)
    if glass_on and not _glass_available():
        glass_on = False
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        path = Path("C:/Windows/Fonts") / filename
        if path.exists():
            try:
                QFontDatabase.addApplicationFont(str(path))
            except Exception:
                pass
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(build_qss(name, glass=glass_on))
    _CURRENT = name
    # 让主窗口按需开/关 DWM Acrylic（液态玻璃）
    try:
        for w in app.topLevelWidgets():
            fn = getattr(w, "apply_glass", None)
            if callable(fn):
                fn(glass_on, name)
    except Exception:
        pass
    return name


def _glass_available() -> bool:
    try:
        from . import glass as _glass
        return bool(_glass.available())
    except Exception:
        return False
    _CURRENT = name
    return name
