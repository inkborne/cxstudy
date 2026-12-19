# -*- coding: utf-8 -*-
"""切页过渡动画：新页面淡入（QGraphicsOpacityEffect + QPropertyAnimation）。

用法：QTabWidget.currentChanged 里调 ``fade_in_page(tabs.currentWidget())``。
动画结束立刻撤掉 effect —— 不长期挂着 QGraphicsEffect，避免后续绘制走离屏合成
（滚动/大量行时会变慢或发虚）。
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

DURATION_MS = 180


def fade_in_page(widget, duration: int = DURATION_MS) -> None:
    """给刚切换出来的页面做一次 0→1 的淡入。窗口不可见/控件为空时直接跳过。"""
    if widget is None:
        return
    try:
        if not widget.isVisible():
            return
    except Exception:
        return
    # 页面里有 WebEngine 这类原生子窗口时不做图形特效透明（离屏合成会黑屏/闪）
    try:
        for ch in widget.findChildren(QWidget):
            if "WebEngine" in type(ch).__name__:
                return
    except Exception:
        pass
    old = getattr(widget, "_page_fade_anim", None)
    if old is not None:
        try:
            old.stop()
        except Exception:
            pass
        widget._page_fade_anim = None

    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)

    anim = QPropertyAnimation(effect, b"opacity", widget)
    anim.setDuration(duration)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.OutCubic)

    def _finish() -> None:
        # 动画结束后撤掉 effect，恢复普通绘制
        if getattr(widget, "_page_fade_anim", None) is not anim:
            return
        widget._page_fade_anim = None
        try:
            widget.setGraphicsEffect(None)
        except Exception:
            pass

    anim.finished.connect(_finish)
    widget._page_fade_anim = anim
    anim.start()
