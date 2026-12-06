# -*- coding: utf-8 -*-
"""大学搜题酱内置扫码登录、登录态校验与 Cookie 工具。"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from urllib.parse import urlencode

import requests

API_USERINFO = "https://www.daxuesoutijiang.com/dxapp/pc/userinfo"
LOGIN_PAGE = "https://www.daxuesoutijiang.com/pc/login?from=extension"
QR_UUID_API = "https://www.daxuesoutijiang.com/session/pc/qrlogingenid"
QR_LOGIN_API = "https://www.daxuesoutijiang.com/session/pc/qrlogin"
QR_PAGE = "https://www.daxuesoutijiang.com/dx-h5/appdownload.html"
DOMAIN = ".daxuesoutijiang.com"
_SIGN_SECRET = "MI#!01LVXHG2de!A"
_BASE_PAYLOAD = {"reqFrom": "browser", "appId": "collegepcpi"}


@dataclass
class DaxueQrLogin:
    """一次扫码登录会话。Session 只应由创建它的登录窗口按顺序使用。"""

    session: requests.Session
    uuid: str
    qr_url: str

    def close(self) -> None:
        self.session.close()


def _new_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer": LOGIN_PAGE,
        "Origin": "https://www.daxuesoutijiang.com",
    })
    return session


def sign_daxue_payload(values: dict, ftime: str | None = None) -> dict:
    """按官网前端规则生成请求签名；ftime 参数仅用于确定性测试。"""
    payload = {str(k): str(v) for k, v in values.items()}
    payload["ftime"] = str(ftime or int(time.time()))
    raw = "".join(payload[key] for key in sorted(payload)) + _SIGN_SECRET
    payload["fkey"] = hashlib.md5(raw.encode("utf-8")).hexdigest()
    return payload


def _response_json(response: requests.Response) -> dict:
    if response.status_code >= 400:
        return {"errNo": -1, "errstr": f"HTTP {response.status_code}"}
    try:
        payload = response.json()
    except ValueError:
        return {"errNo": -1, "errstr": "invalid_json"}
    return payload if isinstance(payload, dict) else {
        "errNo": -1, "errstr": "invalid_response"}


def create_daxue_qr_login(timeout: float = 20.0) -> dict:
    """申请官方扫码 UUID，并返回可供 App 扫描的二维码地址。"""
    session = _new_session()
    try:
        page = session.get(LOGIN_PAGE, timeout=timeout)
        if page.status_code >= 400:
            session.close()
            return {
                "ok": False,
                "reason": f"登录页 HTTP {page.status_code}",
            }
        response = session.post(
            QR_UUID_API,
            data=sign_daxue_payload(_BASE_PAYLOAD),
            timeout=timeout,
        )
        payload = _response_json(response)
        if _safe_err_no(payload) != 0:
            session.close()
            return {
                "ok": False,
                "reason": str(payload.get("errstr") or payload.get("errNo")),
            }
        data = payload.get("data") or {}
        uuid = str(data.get("uuid") or "").strip()
        if not uuid:
            session.close()
            return {"ok": False, "reason": "官方接口未返回扫码 UUID"}
        qr_url = f"{QR_PAGE}?{urlencode({'uuid': uuid, 'type': '1'})}"
        return {
            "ok": True,
            "login": DaxueQrLogin(session=session, uuid=uuid, qr_url=qr_url),
        }
    except Exception as exc:
        session.close()
        return {"ok": False, "reason": str(exc)}


def _safe_err_no(payload: dict) -> int:
    """errNo 转 int；服务端返回非数字时不能炸掉调用方（扫码轮询是 UI 定时器回调）。"""
    try:
        return int(payload.get("errNo") or 0)
    except (TypeError, ValueError):
        return -1


def poll_daxue_qr_login(login: DaxueQrLogin, timeout: float = 15.0) -> dict:
    """查询一次扫码状态。waiting 时由界面定时器继续轮询。"""
    try:
        response = login.session.post(
            QR_LOGIN_API,
            data=sign_daxue_payload({**_BASE_PAYLOAD, "uuid": login.uuid}),
            timeout=timeout,
        )
        payload = _response_json(response)
    except Exception as exc:
        return {"state": "error", "reason": str(exc)}

    err_no = _safe_err_no(payload)
    if err_no == 860019:
        return {"state": "waiting"}
    if err_no == 860018:
        return {"state": "expired", "reason": "二维码已失效，请刷新"}
    if err_no != 0:
        return {
            "state": "error",
            "reason": str(payload.get("errstr") or err_no),
        }

    data = payload.get("data") or {}
    dxuss = str(data.get("dxuss") or "").strip() if isinstance(data, dict) else ""
    if not dxuss:
        for cookie in login.session.cookies:
            if str(cookie.name).upper() == "DXUSS":
                dxuss = str(cookie.value or "").strip()
                break
    if not dxuss:
        return {"state": "error", "reason": "扫码成功但未返回登录凭据"}
    return {"state": "success", "cookies": {"DXUSS": dxuss}}


def verify_daxue_cookies(cookies: dict, timeout: float = 20.0) -> dict:
    """校验大学搜题酱 Cookie，返回 {ok, uid, name, reason}。"""
    if not cookies:
        return {"ok": False, "reason": "missing_cookies"}
    session = _new_session()
    try:
        for name, value in cookies.items():
            session.cookies.set(str(name), str(value), domain=DOMAIN, path="/")
        res = session.post(API_USERINFO, timeout=timeout)
        if res.status_code >= 400:
            return {"ok": False, "reason": f"HTTP {res.status_code}"}
        try:
            payload = res.json()
        except ValueError:
            return {"ok": False, "reason": "invalid_json"}
        if _safe_err_no(payload) != 0:
            return {
                "ok": False,
                "reason": str(payload.get("errstr") or payload.get("errNo")),
            }
        data = payload.get("data") or {}
        uid = str(data.get("uid") or data.get("userId") or data.get("id") or "")
        name = str(
            data.get("nickName") or data.get("nickname")
            or data.get("userName") or data.get("name") or ""
        )
        return {"ok": bool(uid or name), "uid": uid, "name": name}
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}
    finally:
        session.close()
