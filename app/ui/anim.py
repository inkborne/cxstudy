# -*- coding: utf-8 -*-
"""交互微过渡动画：按钮悬停/按下、右键菜单（QMenu）弹出。

- ``MotionButton``：QPushButton 子类。鼠标进入 / 离开时用 ``QVariantAnimation`` 在
  QSS 样式之上叠一层可动画的高光（paintEvent 里在 super().paintEvent 之后画），
  取代 QSS ``:hover`` 的瞬间跳变。
- ``install_menu_animation(app)``：给所有 ``QMenu``（右键菜单、「更多 ▾」下拉）弹出
  加一个 120ms 的淡入（``windowOpacity`` 0→1）。
"""

from __future__ import annotations

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPropertyAnimation,
    QRectF,
    QVariantAnimation,
    Qt,
)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QMenu, QPushButton

HOVER_MS = 140
MENU_MS = 120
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


def _glow_color() -> QColor:
    try:
        from . import theme as _t

        r, g, b, a = _GLOW_LIGHT if _t.current_theme() == "light" else _GLOW_DARK
    except Exception:
        r, g, b, a = _GLOW_DARK
    c = QColor(r, g, b)
    c.setAlphaF(a)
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
                    pass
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
                pass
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
            col = _glow_color()
            col.setAlphaF(col.alphaF() * min(1.0, g))
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 8.0, 8.0)
            p.end()


class StyledMenu(QMenu):
    """圆角菜单：QSS 给 QMenu 画了圆角/边框，但弹出窗口默认是方底不透明 → 四角露出直角底色。
    这里给菜单窗口开透明背景 + 去边框/阴影，圆角才真的圆。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowFlags(
            self.windowFlags() | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)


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
            pass
        # QComboBox 默认用老式 QComboBoxDelegate（QItemDelegate）：画选中项时直接用调色板
        # Highlight，忽略 QSS 的 ::item:selected / border-radius → 高亮是一条方角色块。
        # 换成 QStyledItemDelegate 后 ::item 规则才生效（圆角高亮 + accentSoft 底色）。
        from PySide6.QtWidgets import QStyledItemDelegate

        if not isinstance(view.itemDelegate(), QStyledItemDelegate):
            view.setItemDelegate(QStyledItemDelegate(view))
    except Exception:
        pass


class _MenuFade(QObject):
    """应用级事件过滤器：QMenu 每次 Show 时把 windowOpacity 从 0 动画到 1。"""

    def eventFilter(self, obj, event):  # noqa: N802
        try:
            if event.type() == QEvent.Show and isinstance(obj, QMenu):
                if not motion_enabled():
                    obj.setWindowOpacity(1.0)
                    return False
                obj.setWindowOpacity(0.0)
                anim = QPropertyAnimation(obj, b"windowOpacity", obj)
                anim.setDuration(MENU_MS)
                anim.setStartValue(0.0)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.OutCubic)
                anim.start()
                obj._menu_fade_anim = anim
            elif event.type() == QEvent.Show and isinstance(obj, QComboBox):
                polish_combo_popup(obj)
        except Exception:
            pass
        return False


def install_menu_animation(app) -> None:
    """给 app 装菜单淡入（幂等，可重复调用）。"""
    if getattr(app, "_menu_fade_filter", None) is not None:
        return
    filt = _MenuFade(app)
    app.installEventFilter(filt)
    app._menu_fade_filter = filt
