# -*- coding: utf-8 -*-
"""Shared pytest setup for Qt-backed tests."""

from __future__ import annotations

import gc
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def qt_app():
    """Keep one QApplication alive for the whole test session.

    Several tests call QApplication.instance(); the object must outlive every
    individual test and all posted events must be drained before Qt unloads.
    """
    from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app

    try:
        from app.ui import workers

        workers.shutdown(3000)
    except Exception:
        pass

    try:
        from app.browser.page_runner import PageRunnerService

        service = PageRunnerService._instance
        if service is not None:
            service.shutdown()
            service.deleteLater()
            PageRunnerService._instance = None
    except Exception:
        pass

    try:
        from app.browser.cdp_runner import close_all

        close_all()
    except Exception:
        pass

    QThreadPool.globalInstance().waitForDone(5000)
    app.closeAllWindows()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    app.processEvents()
    app.quit()
    app.processEvents()
    gc.collect()


@pytest.fixture(autouse=True)
def _drain_qt_objects(qt_app):
    """Destroy widgets and posted events after every test."""
    from PySide6.QtCore import QCoreApplication, QEvent

    yield
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qt_app.processEvents()
    for widget in list(qt_app.topLevelWidgets()):
        try:
            widget.close()
            widget.deleteLater()
        except RuntimeError:
            pass
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    qt_app.processEvents()
    gc.collect()
