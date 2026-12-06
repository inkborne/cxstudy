# -*- coding: utf-8 -*-
"""登录窗从 Cookie / JWT / 页面状态恢复 UID。"""

import base64
import hashlib
import json

from PySide6.QtCore import QUrl

from app.browser.login_dialog import LoginDialog, parse_page_login_state, uid_from_cookies
from app.engines.daxue import DaxueQrLogin, poll_daxue_qr_login, sign_daxue_payload


def _jwt(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode().rstrip("=")
    return f"header.{raw}.signature"


def test_uid_from_plain_cookie():
    assert uid_from_cookies({"_uid": "100000001"}) == "100000001"


def test_uid_from_auth_token_jwt():
    assert uid_from_cookies({
        "p_auth_token": _jwt({"uid": "100000001", "exp": 1}),
    }) == "100000001"


def test_uid_from_dsstash_cookie():
    assert uid_from_cookies({
        "DSSTASH_LOG": "C_38-UN_1891-US_100000001-T_1793889135974",
    }) == "100000001"


def test_page_state_reads_storage_and_visible_cookies():
    state = parse_page_login_state(json.dumps({
        "storage": {"user": "文生"},
        "cookies": {"UID": "100000001"},
        "globals": {"userId": "100000001"},
    }))
    assert state["storage"]["user"] == "文生"
    assert state["cookies"]["UID"] == "100000001"
    assert state["globals"]["userId"] == "100000001"


def test_invalid_page_state_does_not_throw():
    state = parse_page_login_state("not-json")
    assert state["storage"]["_raw"] == "not-json"
    assert state["cookies"] == {}


def test_course_url_never_auto_submits_without_user_action():
    class Tip:
        def __init__(self):
            self.text = ""

        def setText(self, text):
            self.text = text

    class Dialog:
        _captured = False
        _pending_extract = False

        def __init__(self):
            self.tip = Tip()

        @staticmethod
        def _extract_and_finish():
            raise AssertionError("URL must not auto-submit")

    dialog = Dialog()

    LoginDialog._on_url(
        dialog, QUrl("https://i.mooc.chaoxing.com/space/index"))
    assert "点击" in dialog.tip.text


def test_daxue_qr_payload_signature():
    payload = sign_daxue_payload({
        "reqFrom": "browser",
        "appId": "collegepcpi",
        "uuid": "abc+/=",
    }, ftime="1700000000")
    raw = "collegepcpi1700000000browserabc+/=MI#!01LVXHG2de!A"
    assert payload["ftime"] == "1700000000"
    assert payload["fkey"] == hashlib.md5(raw.encode("utf-8")).hexdigest()


def test_daxue_qr_poll_returns_login_cookie():
    class Reply:
        status_code = 200

        @staticmethod
        def json():
            return {"errNo": 0, "data": {"dxuss": "token-value"}}

    class Session:
        cookies = []

        def post(self, *_args, **_kwargs):
            return Reply()

    login = DaxueQrLogin(
        session=Session(), uuid="uuid", qr_url="https://example.invalid/qr")
    assert poll_daxue_qr_login(login) == {
        "state": "success",
        "cookies": {"DXUSS": "token-value"},
    }


def test_daxue_qr_poll_reports_waiting():
    class Reply:
        status_code = 200

        @staticmethod
        def json():
            return {"errNo": 860019, "errstr": "二维码还未绑定"}

    class Session:
        cookies = []

        def post(self, *_args, **_kwargs):
            return Reply()

    login = DaxueQrLogin(
        session=Session(), uuid="uuid", qr_url="https://example.invalid/qr")
    assert poll_daxue_qr_login(login) == {"state": "waiting"}
