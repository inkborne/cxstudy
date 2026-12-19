# -*- coding: utf-8 -*-
"""切页过渡动画：淡入一次，结束后撤掉 QGraphicsOpacityEffect（不留离屏合成）。"""

from __future__ import annotations


def test_fade_in_page_runs_and_cleans_up(qt_app):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QWidget

    from app.ui.anim import fade_in_page

    w = QWidget()
    w.resize(200, 100)
    w.show()
    QTest.qWait(30)
    try:
        fade_in_page(w, duration=60)
        assert w.graphicsEffect() is not None
        assert getattr(w, "_page_fade_anim", None) is not None
        QTest.qWait(250)
        assert w.graphicsEffect() is None
        assert getattr(w, "_page_fade_anim", None) is None
    finally:
        w.close()


def test_fade_in_page_skips_hidden_widget(qt_app):
    from PySide6.QtWidgets import QWidget

    from app.ui.anim import fade_in_page

    w = QWidget()          # 未 show
    fade_in_page(w)
    assert w.graphicsEffect() is None


def test_tab_widgets_wire_transition():
    import inspect

    from app.ui import add_account_dialog, main_window
    from app.ui.pages import bank_page

    for mod, cls in ((main_window, main_window.MainWindow),
                     (bank_page, bank_page.BankPage),
                     (add_account_dialog, add_account_dialog.AddAccountDialog)):
        src = inspect.getsource(cls)
        assert "fade_in_page" in src, cls
        assert "currentChanged.connect" in src, cls
