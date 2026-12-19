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
from PySide6.QtWidgets import QMenu, QPushButton

HOVER_MS = 140
MENU_MS = 120
# 高光强度（叠在 QSS 已绘制的按钮上）：深色主题用白，浅色主题用黑，避免白上叠白看不见
_GLOW_DARK = (255, 255, 255, 0.10)
_GLOW_LIGHT = (0, 0, 0, 0.06)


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


class _MenuFade(QObject):
    """应用级事件过滤器：QMenu 每次 Show 时把 windowOpacity 从 0 动画到 1。"""

    def eventFilter(self, obj, event):  # noqa: N802
        try:
            if event.type() == QEvent.Show and isinstance(obj, QMenu):
                obj.setWindowOpacity(0.0)
                anim = QPropertyAnimation(obj, b"windowOpacity", obj)
                anim.setDuration(MENU_MS)
                anim.setStartValue(0.0)
                anim.setEndValue(1.0)
                anim.setEasingCurve(QEasingCurve.OutCubic)
                anim.start()
                obj._menu_fade_anim = anim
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
