# -*- coding: utf-8 -*-
"""Regression tests for network retry, CSV safety and thread-local clients."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import requests

from app.ui.pages.history_page import HistoryPage


class _RaisingSession:
    def __init__(self, exc):
        self.exc = exc
        self.calls = 0

    def request(self, *_args, **_kwargs):
        self.calls += 1
        raise self.exc


def test_non_idempotent_post_does_not_retry_connection_reset(monkeypatch):
    from app.core.http import HttpClient

    client = HttpClient(retries=2, jitter=(0, 0))
    session = _RaisingSession(requests.ConnectionError("connection reset"))
    client.session = session
    monkeypatch.setattr(client, "_backoff", lambda _attempt: None)

    result = client.request("POST", "https://example.invalid/submit")

    assert result.ok is False
    assert session.calls == 1


def test_non_idempotent_post_retries_connect_timeout(monkeypatch):
    from app.core.http import HttpClient

    client = HttpClient(retries=2, jitter=(0, 0))
    session = _RaisingSession(requests.ConnectTimeout("connect timeout"))
    client.session = session
    monkeypatch.setattr(client, "_backoff", lambda _attempt: None)

    result = client.request("POST", "https://example.invalid/submit")

    assert result.ok is False
    assert session.calls == 3


def test_ai_http_session_is_thread_local():
    from app.engines import ai

    barrier = threading.Barrier(2)
    sessions: list[int] = []

    def worker() -> None:
        session = ai._http()
        barrier.wait(2)
        sessions.append(id(session))
        ai.close_thread_session()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert len(sessions) == 2
    assert len(set(sessions)) == 2


def test_log_csv_escapes_formula_prefixes():
    assert HistoryPage._csv_safe("=HYPERLINK(\"x\")").startswith("'=")
    assert HistoryPage._csv_safe("+SUM(1,2)").startswith("'+")
    assert HistoryPage._csv_safe("-2+3").startswith("'-")
    assert HistoryPage._csv_safe("@cmd").startswith("'@")
    assert HistoryPage._csv_safe("normal") == "normal"


def test_stale_pyinstaller_directories_are_removed(tmp_path, monkeypatch):
    from app import paths

    current = tmp_path / "_MEIcurrent"
    stale = tmp_path / "_MEIold"
    unrelated = tmp_path / "keep-me"
    for path in (current, stale, unrelated):
        path.mkdir()
    (current / paths.RUNTIME_MARKER).write_text(paths.APP_NAME, encoding="utf-8")
    (stale / paths.RUNTIME_MARKER).write_text(paths.APP_NAME, encoding="utf-8")
    old = time.time() - 8 * 24 * 3600
    stale.touch()
    import os

    os.utime(stale, (old, old))
    monkeypatch.setattr(paths, "FROZEN", True)
    monkeypatch.setattr(paths, "BUNDLE_ROOT", current)
    monkeypatch.setattr(paths, "APP_ROOT", tmp_path)

    assert paths.cleanup_stale_runtime_extracts() == 1
    assert current.exists()
    assert unrelated.exists()
    assert not stale.exists()


def test_full_disclaimer_resource_and_acceptance(tmp_path):
    from app import paths
    from app.core import db
    from app.core.repo import ConfigRepo
    from app.ui.disclaimer_dialog import (
        DISCLAIMER_CONFIG_KEY,
        DISCLAIMER_VERSION,
        ensure_disclaimer_accepted,
    )

    text = paths.resource("DISCLAIMER.md").read_text(encoding="utf-8")
    assert "学术诚信与教育合规" in text
    assert "责任限制" in text
    assert "English Notice" in text

    db.close_current()
    db.init_db(tmp_path / "disclaimer.db")
    ConfigRepo.set(DISCLAIMER_CONFIG_KEY, DISCLAIMER_VERSION)
    assert ensure_disclaimer_accepted() is True
    db.close_current()


def test_disclaimer_dialog_requires_explicit_checkbox():
    from PySide6.QtWidgets import QDialogButtonBox

    from app.ui.disclaimer_dialog import DisclaimerDialog

    dialog = DisclaimerDialog()
    ok_button = dialog._buttons.button(QDialogButtonBox.Ok)
    assert ok_button.isEnabled() is False
    dialog.accept_check.setChecked(True)
    assert ok_button.isEnabled() is True
    dialog.close()
