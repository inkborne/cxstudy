# -*- coding: utf-8 -*-
"""界面主题：统一由 ``tokens.py`` 的语义 token 生成 QSS（深色 / 浅色双主题）。

设计原则（清晰 / 克制 / 层次）：
- 层级靠「留白 + 明暗」而不是满屏边框；
- 语义色（表面 / 文字三级 / 边框 / 强调 / 状态），不再散落硬编码色值；
- 4pt 栅格、统一圆角与字号阶梯；深/浅两套 token 自动适配。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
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
    font-size: 12px;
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
QLabel#headerTitle { font-size: 20px; font-weight: 700; color: $text; }
QLabel#headerSub { color: $textSecondary; font-size: 12px; }
QLabel#statusVersion { color: $textTertiary; font-size: 12px; }
QFrame#progressCard {
    background: $surface;
    border: 1px solid $border;
    border-radius: 12px;
}
QLabel#progressLabel { color: $textSecondary; font-size: 12px; }
QLabel#progressValue { color: $text; font-weight: 700; font-size: 20px; }

/* ------------------------------------------------ 侧栏 */
QFrame#sidePanel {
    background: $chrome;
    border: none;
    border-right: 1px solid $divider;
}
QLabel#sideTitle { color: $text; font-size: 16px; font-weight: 700; }
QPushButton#addAccount {
    background: $accentSoft;
    border: 1px solid $accentBorder;
    border-radius: 9px;
    color: $accent;
    font-size: 12px;
    font-weight: 600;
    padding: 5px 12px;
    min-height: 20px;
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
QLabel#sectionLabel { color: $textTertiary; font-size: 12px; font-weight: 700; }

QFrame#sectionCard, QFrame#metricCard, QFrame#infoBanner {
    background: $surface;
    border: 1px solid $border;
    border-radius: 12px;
}
QLabel#cardTitle { color: $text; font-size: 16px; font-weight: 700; }
QLabel#cardSubtitle { color: $textSecondary; font-size: 12px; }
QFrame#settingRow {
    background: transparent;
    border: none;
    border-bottom: 1px solid $divider;
}
QLabel#settingLabel { color: $text; font-size: 12px; }
QLabel#settingDesc { color: $textSecondary; font-size: 12px; }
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
/* 行高留够：课程树的开关是 40×22 的图，默认行高 ~21 会把开关裁掉半个 */
QTreeWidget::item { padding: 4px 0px; }
QHeaderView::section {
    background: $tableHeaderBg;
    color: $textSecondary;
    border: none;
    border-right: 1px solid $divider;
    border-bottom: 1px solid $border;
    padding: 9px 10px;
    font-size: 12px;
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
/* 键盘焦点：全局 outline:none 之外必须给可见的焦点指示（qt-ui-design §1.3 / WCAG 2.2） */
QPushButton:focus { border-color: $accent; }
QPushButton#primary:focus { border-color: $accentText; }
QPushButton#danger:focus { border-color: $danger; }
QPushButton#ghost:focus { border-color: $accent; }
QTabBar::tab:focus { color: $text; border-color: $accentBorder; }
QTableWidget:focus, QTreeWidget:focus, QTableView:focus { border: 1px solid $accentBorder; }
QListWidget#accountList:focus { border: none; }
/* 开关类控件：焦点时文字转强调色（不碰开关图本身） */
QCheckBox:focus { color: $accent; }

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
/* 下拉列表弹层：容器本身透明无边框（anim.polish_combo_popup 负责），圆角由这一层画 */
QComboBox QAbstractItemView {
    background: $surface;
    border: 1px solid $borderStrong;
    border-radius: 10px;
    padding: 6px;
    outline: 0;
    color: $text;
    selection-background-color: $accentSoft;
    selection-color: $text;
}
QComboBox QAbstractItemView::item {
    padding: 7px 10px;
    min-height: 20px;
    border-radius: 6px;
    color: $text;
    background: transparent;
}
QComboBox QAbstractItemView::item:hover { background: $surfaceHover; color: $text; }
QComboBox QAbstractItemView::item:selected { background: $accentSoft; color: $text; }

/* 右键菜单 / 「更多 ▾」下拉 */
QMenu {
    background: $surface;
    border: 1px solid $borderStrong;
    border-radius: 10px;
    padding: 6px;
    color: $text;
}
QMenu::item {
    background: transparent;
    color: $text;
    padding: 7px 24px 7px 12px;
    margin: 1px 2px;
    border-radius: 6px;
}
QMenu::item:selected { background: $accentSoft; color: $text; }
QMenu::item:disabled { color: $textDisabled; }
QMenu::separator { height: 1px; background: $divider; margin: 5px 10px; }
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 18px;
    background: transparent;
    border: none;
}

/* 开关：QCheckBox / 树里的勾选 一律画成左右滑动的开关（取代 √ 方框）。
   图片由 _toggle_images() 按当前主题现画：未选=灰轨+左圆钮，选中=强调色轨+右圆钮；半选直接复用「未选」图（不加记号、不滑动）。 */
QCheckBox { spacing: 10px; color: $textSecondary; }
QCheckBox::indicator, QTreeWidget::indicator, QTreeView::indicator {
    width: 40px;
    height: 22px;
    border: none;
    background: transparent;
    image: url(__TOGGLE_OFF__);
}
QCheckBox::indicator:checked, QTreeWidget::indicator:checked, QTreeView::indicator:checked {
    image: url(__TOGGLE_ON__);
}
QCheckBox::indicator:indeterminate, QTreeWidget::indicator:indeterminate, QTreeView::indicator:indeterminate {
    image: url(__TOGGLE_HALF__);
}

/* 空状态提示：居中叠在空表/树上，给引导 */
QLabel#emptyHint {
    color: $textTertiary;
    font-size: 12px;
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
    font-size: 12px;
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
QStatusBar QLabel { color: $textSecondary; font-size: 12px; }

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

/* ------------------------------------------------ 内网查课 · 运营面板 */
QFrame#statTile {
    background: $surfaceAlt;
    border: 1px solid $border;
    border-radius: 10px;
}
QLabel#statTileLabel { color: $textSecondary; font-size: 12px; }
QLabel#statTileValue { color: $text; font-size: 24px; font-weight: 700; }
QLabel#statTileValueWarn { color: $warning; font-size: 24px; font-weight: 700; }
QLabel#statTileHint { color: $textTertiary; font-size: 11px; }
QLabel#svcPillOn {
    color: $success; background: $surfaceAlt; border: 1px solid $border;
    border-radius: 13px; padding: 5px 14px; font-weight: 600;
}
QLabel#svcPillOff {
    color: $textSecondary; background: $surfaceAlt; border: 1px solid $border;
    border-radius: 13px; padding: 5px 14px;
}
QFrame#endpointRow {
    background: $surfaceAlt; border: 1px solid $border; border-radius: 10px;
}
QLabel#endpointTag { color: $textSecondary; font-size: 11px; font-weight: 600; }
QLabel#endpointUrl { color: $text; font-size: 13px; font-weight: 600; }
QLabel#endpointUrlMuted { color: $textTertiary; font-size: 13px; }
QLabel#endpointHint { color: $textTertiary; font-size: 11px; }
QFrame#qrFrame {
    background: #FFFFFF; border: 1px solid $border; border-radius: 10px;
}
QLabel#qrCaption { color: $textTertiary; font-size: 11px; }
QPushButton#tokenEye {
    border: none; background: transparent; color: $textSecondary;
    padding: 4px 6px; min-height: 14px; font-size: 11px;
}
QPushButton#tokenEye:hover { color: $accent; background: transparent; }
QPushButton#rowAction {
    color: $accent; padding: 2px 10px; min-height: 14px; font-size: 11px; border-radius: 6px;
}
QPushButton#rowActionDanger {
    color: $danger; padding: 2px 10px; min-height: 14px; font-size: 11px; border-radius: 6px;
}
QLabel#dashHint { color: $textTertiary; font-size: 11px; }
QLabel#emptyHint { color: $textTertiary; font-size: 12px; padding: 14px 0px; }
QTabWidget#visitTabs::pane { border: none; background: transparent; top: 4px; }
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


_TOGGLE_IMG_PATHS: dict[str, dict[str, str]] = {}


def _toggle_images(theme: str) -> dict[str, str]:
    """按主题现画「左右拨动开关」图片（off / on 两张；half 复用 off），返回 QSS 引用的路径。

    - off：灰轨 + 左圆钮
    - on：强调色轨 + 右圆钮（白）
    - half（三态半选，如「全选」）：与 off 完全相同（灰轨、左钮、无记号），不会滑动
    QImage 绘制不依赖 QApplication（单测里也能跑）。
    """
    name = normalize_theme(theme)
    # 按屏幕缩放画到「设备像素」：125% 屏 → 50×28，而不是 40×22 再让 Qt 放大（那样边缘发虚）。
    dpr = 1.0
    try:
        from PySide6.QtGui import QGuiApplication

        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            dpr = float(scr.devicePixelRatio()) or 1.0
    except Exception:
        dpr = 1.0
    cache_key = f"{name}@{dpr:.2f}"
    cached = _TOGGLE_IMG_PATHS.get(cache_key)
    if cached:
        return cached
    import os
    import tempfile
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    tk = tokens_for(name)
    if name == "dark":
        off_track, off_knob = "#2B3442", "#AEB8C6"
    else:
        off_track, off_knob = "#CBD2DB", "#FFFFFF"
    on_track = tk["accent"]
    on_knob = "#FFFFFF"

    LW, LH = 40.0, 22.0                       # 逻辑尺寸（QSS 里的 width/height）
    W, H = int(round(LW * dpr)), int(round(LH * dpr))   # 实际像素
    margin = 3.0
    knob_d = LH - margin * 2
    radius = LH / 2.0

    out: dict[str, str] = {}
    tmp = tempfile.gettempdir()
    # 只画两张图：关（灰轨左钮）/ 开（强调色轨右钮）。
    # 三态「半选」不单独画图 —— 直接复用「关」的图：灰轨、钮在左、不亮、没有任何多余记号，
    # 圆钮也不会滑动；「全选」只有真的全部勾上才显示成「开」。
    for state, track, knob, knob_x, track_alpha in (
            ("off", off_track, off_knob, margin, 255),
            ("on", on_track, on_knob, LW - margin - knob_d, 255),
    ):
        img = QImage(W, H, QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(W / LW, H / LH)               # 之后都用逻辑坐标画
        p.setPen(Qt.NoPen)
        col = QColor(track)
        col.setAlpha(track_alpha)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 0, LW, LH), radius, radius)
        p.setBrush(QColor(knob))
        p.drawEllipse(QRectF(knob_x, margin, knob_d, knob_d))
        p.end()
        tag = cache_key.replace("@", "_").replace(".", "_")
        fpath = os.path.join(tmp, f"cxstudy_toggle_{tag}_{state}.png")
        img.save(fpath, "PNG")
        out[state] = fpath.replace("\\", "/")
    out["half"] = out["off"]   # 半选 == 关：不加短横线、不滑动、不亮
    _TOGGLE_IMG_PATHS[cache_key] = out
    return out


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


def build_qss(theme: str | None = None) -> str:
    """生成某主题的完整 QSS。"""
    name = normalize_theme(theme)
    ctx = tokens_for(name)
    ctx = {k: v for k, v in ctx.items() if isinstance(v, (str, int, float))}
    qss = Template(_QSS_TEMPLATE).substitute(ctx)
    imgs = _toggle_images(name)
    return (qss.replace("__TOGGLE_OFF__", imgs["off"])
               .replace("__TOGGLE_ON__", imgs["on"])
               .replace("__TOGGLE_HALF__", imgs["half"]))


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


def apply_theme(app, theme: str | None = None) -> str:
    """应用统一字体与 QSS（主题：dark / light）。返回实际生效的主题名。"""
    global _CURRENT
    name = normalize_theme(theme) if theme else _configured_theme()
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        path = Path("C:/Windows/Fonts") / filename
        if path.exists():
            try:
                QFontDatabase.addApplicationFont(str(path))
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
    app.setStyle("Fusion")
    base_font = QFont("Microsoft YaHei UI")
    base_font.setPixelSize(12)   # 12 逻辑 px → 125% 屏 15 设备 px（整数，不走 13.33px 的分数像素）
    app.setFont(base_font)
    app.setStyleSheet(build_qss(name))
    _CURRENT = name
    try:
        from .anim import install_menu_animation

        install_menu_animation(app)   # 右键菜单/下拉菜单淡入（幂等）
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    return name
