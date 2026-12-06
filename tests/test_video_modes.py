# -*- coding: utf-8 -*-
"""视频 HTTP 秒刷与页面倍速播放的独立开关。"""

import pytest

from app.browser.cdp_runner import (
    CdpPlaybackRunner,
    browser_launch_args,
    browser_path,
    bundled_browser_path,
    clear_course_1x_cache,
    course_forced_1x,
    force_course_1x,
    is_headless_shell,
)
from app.browser.mixed import _page_speed_mode, _speed_fallback_page, _speed_mode
from app.engines.media_report import MediaReporter, NotPassed, RiskBlocked


class Session:
    uid = "100"
    account_id = 1


def test_http_failure_falls_back_by_default():
    from app.constants import DEFAULT_CONFIG

    assert DEFAULT_CONFIG["study.speed_fallback_page"] == "1"


def _patch_config(monkeypatch, values):
    from app.core.repo import ConfigRepo

    monkeypatch.setattr(
        ConfigRepo, "get",
        staticmethod(lambda key, default="": values.get(key, default)),
    )


def test_video_modes_have_independent_toggles(monkeypatch):
    _patch_config(monkeypatch, {
        "study.speed_mode": "1",
        "study.page_speed_mode": "0",
        "study.speed_fallback_page": "0",
        "study.video_speed": "2",
    })
    assert _speed_mode() is True
    assert _page_speed_mode() is False
    assert _speed_fallback_page() is False
    runner = CdpPlaybackRunner(Session(), port=9591)
    try:
        assert runner._speed() == 1.0
    finally:
        runner.close()


def test_bundled_browser_always_runs_without_window():
    args = browser_launch_args("chrome-headless-shell.exe", 9600, "profile")
    assert "--headless=new" in args
    assert "--window-position=40,40" not in args
    assert "--disable-background-media-suspend" in args
    assert "--autoplay-policy=no-user-gesture-required" in args

def test_bundled_headless_runtime_is_preferred():
    bundled = bundled_browser_path()
    if not bundled:
        pytest.skip("本地开发目录未放置随包 Chromium，构建发行版时必须包含")
    assert browser_path() == bundled
    assert is_headless_shell(bundled)


def test_missing_bundled_runtime_never_falls_back_to_system_browser(monkeypatch):
    from app.browser import cdp_runner

    monkeypatch.setattr(cdp_runner, "EDGE_CANDIDATES", [])
    with pytest.raises(RuntimeError, match="发行包缺少随包 Chromium"):
        cdp_runner.browser_path()


def test_course_level_1x_lock_applies_to_later_videos():
    course = {"id": 73}
    clear_course_1x_cache()
    try:
        assert course_forced_1x(course) is False
        assert force_course_1x(course) is True
        assert course_forced_1x(course) is True
        assert force_course_1x(course) is False
        assert course_forced_1x({"course_id": "221600556", "clazz_id": "153649673"}) is False
    finally:
        clear_course_1x_cache()


def test_http_failure_only_falls_back_when_enabled(monkeypatch):
    from app.browser import mixed
    from app.engines import media_report

    values = {
        "study.speed_mode": "1",
        "study.speed_fallback_page": "1",
        "study.page_speed_mode": "1",
        "study.video_speed": "2",
        "browser.use_builtin": "0",
    }
    _patch_config(monkeypatch, values)
    page_calls = []

    def page_executor(_session, gate=None):
        del gate
        return lambda _course, _task: page_calls.append("page") or True

    monkeypatch.setattr("app.browser.cdp_runner.cdp_executor_factory", page_executor)

    def not_passed(_self, _course, _task, on_progress=None,
                   force_refresh=False):
        del on_progress, force_refresh
        raise NotPassed("isPassed=false")

    monkeypatch.setattr(media_report.MediaReporter, "report_task", not_passed)
    executor = mixed.mixed_executor_factory(Session())
    task = {"task_type": "video", "status": "pending", "title": "视频"}
    course = {"id": 1}

    assert executor(course, task) is True
    assert page_calls == ["page"]
    assert "_page_seek_tail" not in task
    assert "_page_tail_tried" not in task

    values["study.speed_fallback_page"] = "0"
    task.pop("_speed_skip_reason", None)
    assert executor(course, task) is False
    assert page_calls == ["page"]
    assert task["_speed_skip_reason"] == "isPassed=false"


class _Reply:
    def __init__(self, passed: bool):
        self.status = 200
        self.ok = True
        self.url = ""
        self.text = (
            '{"isPassed":true,"videoTimeLimit":false,"hasJobLimit":false}'
            if passed else
            '{"isPassed":false,"videoTimeLimit":false,"hasJobLimit":false}'
        )


class _Client:
    def __init__(self, passed_on: set[int]):
        self.calls = 0
        self.passed_on = passed_on

    def get(self, *_args, **_kwargs):
        self.calls += 1
        return _Reply(self.calls in self.passed_on)


class _Api:
    def __init__(self):
        self.client = _Client(set())
        self.card_calls = 0

    def get_video_meta(self, *_args, **_kwargs):
        return {"duration": 120, "dtoken": "token"}

    def get_cards(self, *_args, **_kwargs):
        self.card_calls += 1
        return {
            "tasks": [{
                "job_id": "job-1",
                "extra": {
                    "otherinfo": "nodeId_k-cpi_c-rt_d-ds_0-ff_1",
                    "attDurationEnc": "att",
                    "videoFaceCaptureEnc": "face",
                },
            }]
        }


class _Session:
    uid = "100"
    account_id = 1

    def __init__(self, passed_on: set[int]):
        self.api = _Api()
        self.api.client = _Client(passed_on)
        self.client = self.api.client


def _media_task():
    return {
        "id": 1,
        "job_id": "job-1",
        "object_id": "object-1",
        "knowledge_id": "k",
        "title": "视频",
        "task_type": "video",
        "duration": 120,
        "extra": {"dtoken": "token", "cpi": "c"},
    }


def test_heartbeat_fallback_is_opt_in(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)
    session = _Session(set())
    reporter = MediaReporter(session)
    reporter.config = {
        "speed.single_packet": "1",
        "speed.heartbeat_fallback": "0",
    }

    with pytest.raises(NotPassed):
        reporter.report_task(
            {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
            _media_task(),
        )
    assert session.client.calls == 1


def test_heartbeat_fallback_stops_when_final_packet_passes(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)
    session = _Session({15})
    reporter = MediaReporter(session)
    reporter.config = {
        "speed.single_packet": "1",
        "speed.heartbeat_fallback": "1",
    }

    assert reporter.report_task(
        {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
        _media_task(),
    ) is True
    assert session.client.calls == 15


def test_generic_403_is_not_treated_as_account_captcha(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)

    class Reply(_Reply):
        def __init__(self):
            pass

        status = 403
        ok = False
        url = ""
        text = "<!doctype html><html>gateway rejected</html>"

    class Client(_Client):
        def get(self, *_args, **_kwargs):
            self.calls += 1
            return Reply()

    session = _Session(set())
    session.client = Client(set())
    session.api.client = session.client
    reporter = MediaReporter(session)
    reporter.config = {
        "speed.single_packet": "1",
        "speed.heartbeat_fallback": "0",
    }

    with pytest.raises(NotPassed) as caught:
        reporter.report_task(
            {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
            _media_task(),
        )
    assert caught.value.status == 403


def test_http_403_refreshes_once_then_falls_back_to_page(monkeypatch):
    from app.browser import mixed
    from app.engines import media_report

    _patch_config(monkeypatch, {
        "study.speed_mode": "1",
        "study.speed_fallback_page": "1",
        "browser.use_builtin": "0",
    })
    report_calls = []
    page_calls = []

    def report_403(_self, _course, _task, on_progress=None,
                   force_refresh=False):
        del on_progress
        report_calls.append(force_refresh)
        raise NotPassed("gateway rejected", status=403)

    def page_executor(_session, gate=None):
        del gate
        return lambda _course, _task: page_calls.append("page") or True

    monkeypatch.setattr(media_report.MediaReporter, "report_task", report_403)
    monkeypatch.setattr("app.browser.cdp_runner.cdp_executor_factory", page_executor)

    executor = mixed.mixed_executor_factory(Session())
    task = {"task_type": "video", "status": "pending", "title": "受限视频"}
    assert executor({"id": 1}, task) is True
    assert report_calls == [False, True]
    assert page_calls == ["page"]
    assert "_speed_gateway_error" not in task


def test_force_refresh_rereads_cards_signature(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)
    session = _Session({1})
    reporter = MediaReporter(session)
    reporter.config = {
        "speed.single_packet": "1",
        "speed.heartbeat_fallback": "0",
    }
    task = _media_task()
    task["extra"].update({
        "otherinfo": "cached-signature",
        "attDurationEnc": "cached-att",
    })

    assert reporter.report_task(
        {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
        task,
        force_refresh=True,
    ) is True
    assert session.api.card_calls == 1


def test_explicit_antispider_still_raises_risk_block(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)

    class Reply(_Reply):
        def __init__(self):
            pass

        status = 403
        ok = False
        url = "https://mooc1.chaoxing.com/antispiderShowVerify.ac"
        text = "请输入验证码"

    class Client(_Client):
        def get(self, *_args, **_kwargs):
            self.calls += 1
            return Reply()

    session = _Session(set())
    session.client = Client(set())
    session.api.client = session.client
    reporter = MediaReporter(session)
    reporter.config = {
        "speed.single_packet": "1",
        "speed.heartbeat_fallback": "0",
    }

    with pytest.raises(RiskBlocked):
        reporter.report_task(
            {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
            _media_task(),
        )


def test_saturated_pending_video_skips_duplicate_probe(monkeypatch):
    from app.engines import media_report

    monkeypatch.setattr(media_report.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(media_report.random, "uniform", lambda a, _b: a)

    class Api(_Api):
        def get_cards(self, *_args, **_kwargs):
            data = super().get_cards(*_args, **_kwargs)
            data["tasks"][0].update({
                "play_ms": 120000,
                "has_job": True,
                "filed": False,
            })
            return data

    session = _Session(set())
    session.api = Api()
    session.client = session.api.client
    reporter = MediaReporter(session)
    reporter.config = {"speed.single_packet": "1"}

    with pytest.raises(NotPassed, match="直接完成包未被接受"):
        reporter.report_task(
            {"id": 76, "course_id": "c1", "clazz_id": "cl", "cpi": "c"},
            _media_task(),
        )
    assert session.client.calls == 0
