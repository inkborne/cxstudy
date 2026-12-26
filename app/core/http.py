# -*- coding: utf-8 -*-
"""HTTP 基础封装。

- 统一 UA / 请求头，Cookie 自动携带（requests.Session）；
- 网络异常自动重试，指数退避 + 抖动，避免固定节奏被识别；
- 每次请求返回结构化的 ``ApiResult``，业务层不接触 requests 异常。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import random
import time
from typing import Any

import requests

from ..constants import DEFAULT_HEADERS, DESKTOP_UA


class ApiResult:
    """统一响应对象。"""

    __slots__ = ("ok", "status", "text", "json", "url", "error", "elapsed")

    def __init__(self, ok: bool, status: int = 0, text: str = "", data: Any = None,
                 url: str = "", error: str = "", elapsed: float = 0.0):
        self.ok = ok
        self.status = status
        self.text = text
        self.json = data
        self.url = url
        self.error = error
        self.elapsed = elapsed

    def __repr__(self) -> str:
        return f"<ApiResult ok={self.ok} status={self.status} url={self.url} err={self.error!r}>"

    def __bool__(self) -> bool:
        return self.ok


class HttpClient:
    """带 Cookie 会话的请求器。每个账号持有一个实例，天然隔离。"""

    def __init__(
        self,
        cookies: dict[str, str] | None = None,
        ua: str = DESKTOP_UA,
        timeout: float = 15.0,
        retries: int = 3,
        jitter: tuple[float, float] = (0.35, 1.1),
        verbose: bool = False,
    ):
        self.session = requests.Session()
        # ⚠️ 不要读系统代理：用户开着 Reqable / Charles / Fiddler 抓包时，
        # Windows 系统代理会指向它们，Python 走那个代理会因自签证书报
        # SSLCertVerificationError，表现为「所有请求都失败、进度全是 -1」。
        # 直连即可，抓包交给浏览器那侧。
        self.session.trust_env = False
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.jitter = jitter
        self.verbose = verbose
        headers = dict(DEFAULT_HEADERS)
        headers["User-Agent"] = ua
        self.session.headers.update(headers)
        if cookies:
            self.set_cookies(cookies, clear=True)

    # ---------------------------------------------------------- Cookie
    def set_cookies(self, cookies: dict[str, str], clear: bool = False) -> None:
        """写入 Cookie；``clear=True`` 时先清空旧 Cookie，保证内存态与调用方快照一致。"""
        if clear:
            self.session.cookies.clear()
        for k, v in (cookies or {}).items():
            if v is None:
                continue
            try:
                self.session.cookies.set(k, str(v))
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True); continue

    def cookies_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in self.session.cookies:
            out[c.name] = c.value
        return out

    def has_cookie(self, name: str) -> bool:
        return name in self.cookies_dict()

    def update_ua(self, ua: str) -> None:
        self.session.headers["User-Agent"] = ua

    def set_headers(self, headers: dict[str, str]) -> None:
        self.session.headers.update(headers)

    # ---------------------------------------------------------- 请求
    def _sleep_jitter(self) -> None:
        if self.jitter and self.jitter[1] > 0:
            time.sleep(random.uniform(*self.jitter))

    def request(self, method: str, url: str, *, params: dict | None = None,
                data: Any = None, json_body: Any = None, files: Any = None,
                headers: dict | None = None,
                allow_redirects: bool = True, decode: str | None = None) -> ApiResult:
        method = method.upper()
        idempotent = method in ("GET", "HEAD", "OPTIONS")
        last_err = ""
        for attempt in range(self.retries + 1):
            started = time.time()
            try:
                resp = self.session.request(
                    method, url, params=params, data=data, json=json_body, files=files,
                    headers=headers, timeout=self.timeout, allow_redirects=allow_redirects,
                )
                if decode:
                    resp.encoding = decode
                payload = None
                ctype = resp.headers.get("Content-Type", "")
                if "json" in ctype or resp.text.strip().startswith(("{", "[")):
                    try:
                        payload = resp.json()
                    except ValueError:
                        payload = None
                result = ApiResult(
                    ok=resp.status_code < 400, status=resp.status_code, text=resp.text,
                    data=payload, url=str(resp.url), elapsed=time.time() - started,
                )
                # 只有幂等方法才可以在「收到响应」后换一次重试。
                # 429/5xx 意味着服务端可能已经处理过请求，对 POST 等非幂等
                # 方法重试会造成 work_submit 等接口重复提交。
                if (resp.status_code in (429, 500, 502, 503)
                        and idempotent and attempt < self.retries):
                    last_err = f"HTTP {resp.status_code}"
                    self._backoff(attempt)
                    continue
                if self.verbose:
                    print(f"[http] {method} {url} -> {resp.status_code} ({result.elapsed:.2f}s)")
                return result
            except requests.RequestException as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                # 幂等方法随便重试；POST 等非幂等方法只在「连接都没建立」
                # （ConnectionError/ConnectTimeout）时重试——「请求已发出、读响应
                # 超时」的重试会造成 work_submit 等接口重复提交
                # A ConnectionError can also mean the peer reset the socket
                # after receiving a POST. Retrying that case may duplicate a
                # quiz submission; only ConnectTimeout is known to fail before
                # the request is delivered.
                retryable = idempotent or isinstance(exc, requests.ConnectTimeout)
                # 不可重试时必须跳出循环：以前这里只跳过退避睡眠、循环照跑，
                # 「不可重试」实际变成了「不睡了但照样重试」。
                if not (retryable and attempt < self.retries):
                    break
                self._backoff(attempt)
        return ApiResult(ok=False, url=url, error=last_err or "request failed")

    def _backoff(self, attempt: int) -> None:
        time.sleep(min(8.0, (2 ** attempt) * 0.6) + random.uniform(0.2, 0.8))

    def get(self, url: str, **kw) -> ApiResult:
        self._sleep_jitter()
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> ApiResult:
        self._sleep_jitter()
        return self.request("POST", url, **kw)

    def close(self) -> None:
        try:
            self.session.close()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
