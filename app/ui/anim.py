# -*- coding: utf-8 -*-
"""交互微过渡动画：按钮悬停/按下、右键菜单（QMenu）弹出。

- ``MotionButton``：QPushButton 子类。鼠标进入 / 离开时用 ``QVariantAnimation`` 在
  QSS 样式之上叠一层可动画的高光（paintEvent 里在 super().paintEvent 之后画），
  取代 QSS ``:hover`` 的瞬间跳变。
- ``install_menu_animation(app)``：给所有 ``QMenu``（右键菜单、「更多 ▾」下拉）弹出
  加一个 150ms 的淡入（``QGraphicsOpacityEffect.opacity`` 0→1）；并把 QComboBox 弹出容器做透明圆角处理。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPropertyAnimation,
    QRectF,
    QVariantAnimation,
    Qt,
)
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
)

HOVER_MS = 160
MENU_MS = 150
# 高光强度（叠在 QSS 已绘制的按钮上）：深色主题用白，浅色主题用黑，避免白上叠白看不见
_GLOW_DARK = (255, 255, 255, 0.10)
_GLOW_LIGHT = (0, 0, 0, 0.06)


def motion_enabled() -> bool:
    """是否开启动效（配置 ``ui.motion``，默认开）。关掉 = 减弱动效：全部即时切换、不做动画。"""
    try:
        from ..core.repo import ConfigRepo

        return str(ConfigRepo.get("ui.motion", "1")).strip() != "0"
    except Exception:
        return True


def _glow_color(button=None) -> QColor:
    """悬停高光颜色：按按钮类型/主题选，保证在各自底色上真的看得见。

    之前统一用 10% 白（深色）/ 6% 黑（浅色），叠在深色底和蓝色主按钮上几乎看不出变化 → 像没有动画。
    """
    try:
        from . import theme as _t

        light = _t.current_theme() == "light"
        name = button.objectName() if button is not None else ""
        if name == "primary":
            c = QColor(255, 255, 255)
            c.setAlphaF(0.30 if light else 0.24)
            return c
        if name == "danger":
            c = QColor(_t.color("danger"))
            c.setAlphaF(0.16 if light else 0.18)
            return c
        if light:
            c = QColor(0, 0, 0)
            c.setAlphaF(0.10)
            return c
        c = QColor(_t.color("accent"))
        c.setAlphaF(0.20)
        return c
    except Exception:
        c = QColor(255, 255, 255)
        c.setAlphaF(0.12)
        return c


class MotionButton(QPushButton):
    """QPushButton + 悬停过渡（高光淡入淡出）。接口与 QPushButton 完全一致。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._glow = 0.0
        self._glow_anim: QVariantAnimation | None = None

    def _animate_glow(self, target: float, duration: int = HOVER_MS) -> None:
        if not motion_enabled():
            # 减弱动效：直接跳到终态，不做过渡动画（并把还在跑的旧动画停掉）
            old = self._glow_anim
            if old is not None:
                try:
                    old.stop()
                    old.deleteLater()
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)
                self._glow_anim = None
            self._glow = float(target)
            self.update()
            return
        old = self._glow_anim
        if old is not None:
            try:
                old.stop()
                old.deleteLater()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.setStartValue(float(self._glow))
        anim.setEndValue(float(target))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(self._on_glow)
        self._glow_anim = anim
        anim.start()

    def _on_glow(self, value) -> None:
        try:
            self._glow = float(value)
        except Exception:
            self._glow = 0.0
        self.update()

    def enterEvent(self, event):  # noqa: N802
        self._animate_glow(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._animate_glow(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        g = getattr(self, "_glow", 0.0)
        if g > 0.002 and self.isEnabled():
            col = _glow_color(self)
            col.setAlphaF(col.alphaF() * min(1.0, g))
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 8.0, 8.0)
            p.end()


class CenteredComboBox(QComboBox):
    """QComboBox 的当前项文字居中。

    QComboBox 没有 setAlignment，QSS 的 text-align 对它也不生效（实测 before/after 截图完全一样），
    所以自己画：把 currentText 清空后让样式只画框/背景/下拉箭头，再用 QPainter 在整框几何中心画文字。
    宽度被拉伸/收窄时每次重绘都按当前宽度重新居中；文字过长按可用宽度省略。
    """

    def sizeHint(self):  # noqa: N802
        """默认 sizeHint 没按样式表字体算够宽度时（如「普通用户」被压成「普通用…」）补足。"""
        s = super().sizeHint()
        try:
            fm = self.fontMetrics()
            w = max((fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
            s.setWidth(max(s.width(), w + 24 + 18 + 16))
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        return s

    def paintEvent(self, event):  # noqa: N802
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter

        painter = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        text = opt.currentText
        opt.currentText = ""          # 样式只画背景/边框/箭头，不画文字
        painter.drawComplexControl(QStyle.CC_ComboBox, opt)
        if text:
            try:
                from . import theme as _t

                col = QColor(_t.color("text" if self.isEnabled() else "textDisabled"))
            except Exception:
                col = self.palette().color(self.foregroundRole())
            fm = self.fontMetrics()
            # 右侧 24px 是下拉箭头区，左右内边距 QSS 为 9px：可用宽度 = 宽 - 24 - 18 - 4（之前多减了 34px，窄框文字被压成只剩「…」）
            avail = max(0, self.width() - 24 - 22)
            shown = fm.elidedText(text, Qt.ElideRight, avail) if avail > 0 else ""
            if shown:
                painter.setPen(col)
                painter.drawText(self.rect(), Qt.AlignCenter, shown)
        painter.end()


class StyledMenu(QMenu):
    """圆角菜单：QSS 给 QMenu 画了圆角/边框，但弹出窗口默认是方底不透明 → 四角露出直角底色。
    这里给菜单窗口开透明背景 + 去边框/阴影，圆角才真的圆。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowFlags(
            self.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)


class _CenteredItemDelegate(QStyledItemDelegate):
    """下拉列表条目：默认绘制（背景/选中圆角）之后，把文字画在条目正中。

    QSS 的 ::item 不支持 text-align → 默认文字靠左。这里让默认绘制不画文字（opt.text 清空），
    再用 QPainter 以条目矩形中心对齐重画。
    """

    def paint(self, painter, option, index):  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)
        if text:
            try:
                from . import theme as _t

                col = QColor(_t.color("text"))
            except Exception:
                col = opt.palette.color(QPalette.Text)
            painter.save()
            painter.setPen(col)
            painter.drawText(opt.rect, Qt.AlignCenter, text)
            painter.restore()


def polish_combo_popup(combo) -> None:
    """QComboBox 下拉列表的弹出容器（QComboBoxPrivateContainer）默认是方底不透明，
    会把 QSS 的圆角盖成「方框套圆角」。改成透明 + 无边框（幂等）。"""
    try:
        view = combo.view()
        if view is None:
            return
        container = view.window()
        if container is None or container is combo or getattr(container, "_cx_polished", False):
            return
        container._cx_polished = True
        container.setAttribute(Qt.WA_TranslucentBackground, True)
        container.setWindowFlags(
            Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        container.setObjectName("comboPopup")
        # 只改容器自己：用 #id 限定，别级联到里面的 QAbstractItemView（它走全局 QSS）
        container.setStyleSheet("#comboPopup { background: transparent; border: none; }")
        try:
            from PySide6.QtWidgets import QFrame

            container.setFrameShape(QFrame.NoFrame)   # 容器自带的 QFrame 边线也去掉（否则圆角外再套一圈框）
            container.setAutoFillBackground(False)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        # QComboBox 默认用老式 QComboBoxDelegate（QItemDelegate）：画选中项时直接用调色板
        # Highlight，忽略 QSS 的 ::item:selected / border-radius → 高亮是一条方角色块。
        # 换成 QStyledItemDelegate（并自绘居中文字）后 ::item 规则才生效（圆角高亮 + accentSoft 底色）。
        if not isinstance(view.itemDelegate(), _CenteredItemDelegate):
            view.setItemDelegate(_CenteredItemDelegate(view))
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)


class _MenuFade(QObject):
    """应用级事件过滤器：QMenu 每次 Show 时淡入 + QComboBox 的弹出容器做圆角处理。

    菜单淡入用 QGraphicsOpacityEffect 动 opacity（不再用 windowOpacity：在 Windows 的分层/
    透明弹出窗上 setWindowOpacity 不生效，之前「界面动效」看不到效果就是这个原因）。
    """

    def eventFilter(self, obj, event):  # noqa: N802
        try:
            if event.type() == QEvent.Show and isinstance(obj, QMenu):
                self._fade_menu(obj)
            elif event.type() == QEvent.Show and isinstance(obj, QComboBox):
                polish_combo_popup(obj)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        return False

    @staticmethod
    def _fade_menu(menu) -> None:
        if not motion_enabled():
            menu.setWindowOpacity(1.0)
            try:
                menu.setGraphicsEffect(None)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            return
        from PySide6.QtWidgets import QGraphicsOpacityEffect

        eff = QGraphicsOpacityEffect(menu)
        eff.setOpacity(0.0)
        menu.setGraphicsEffect(eff)
        anim = QPropertyAnimation(eff, b"opacity", menu)
        anim.setDuration(MENU_MS)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)

        def _done(menu=menu, a=anim):
            if getattr(menu, "_menu_fade_anim", None) is a:
                try:
                    menu.setGraphicsEffect(None)   # 动画结束撤掉特效，菜单恢复正常绘制
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)

        anim.finished.connect(_done)
        menu._menu_fade_anim = anim
        anim.start()


def install_menu_animation(app) -> None:
    """给 app 装菜单淡入（幂等，可重复调用）。"""
    if getattr(app, "_menu_fade_filter", None) is not None:
        return
    filt = _MenuFade(app)
    app.installEventFilter(filt)
    app._menu_fade_filter = filt
