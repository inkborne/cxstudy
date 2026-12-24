# -*- coding: utf-8 -*-
"""DeepSeek 调用封装（答题用）。"""

from __future__ import annotations

import json
import threading
import time

import requests

from ..core.bus import emit_log

MODULE = "ai"
API = "https://api.deepseek.com/chat/completions"


#: requests.Session is not thread-safe. The scheduler may answer for several
#: accounts concurrently, so each worker thread owns one connection pool.
_http_local = threading.local()


def _http() -> requests.Session:
    session = getattr(_http_local, "session", None)
    if session is None:
        s = requests.Session()
        # 同 HttpClient：不读系统代理，否则开着 Reqable/Fiddler 时会因 MITM 证书失败
        s.trust_env = False
        _http_local.session = s
    return _http_local.session


def close_thread_session() -> None:
    """Close the current worker thread's AI connection pool."""
    session = getattr(_http_local, "session", None)
    if session is not None:
        try:
            session.close()
        finally:
            _http_local.session = None


def ask(prompt: str, api_key: str, *, model: str = "deepseek-flash",
        timeout: int = 60, retries: int = 2,
        account_id: int | None = None) -> str:
    """问一次，返回纯文本答案；失败返回空串。"""
    if not api_key:
        emit_log("WARN", MODULE, "没有配置 AI key", account_id)
        return ""

    payload = {
        "model": model,
        "messages": [
            {"role": "system",
             "content": "你是课程测验答题助手。只输出答案本身，不解释、不加标点说明。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.05,
        # 简答题一次要给 5~10 条答案，300 token 会被截断导致 JSON 不完整
        "max_tokens": 2000,
    }
    headers = {"Authorization": f"Bearer {api_key}",
               "Content-Type": "application/json"}

    # 同 HttpClient：不读系统代理，否则开着 Reqable/Fiddler 时会因 MITM 证书失败
    http = _http()

    for attempt in range(retries + 1):
        try:
            r = http.post(API, headers=headers, json=payload, timeout=timeout)
            if r.status_code == 200:
                try:
                    data = r.json()
                    return (data["choices"][0]["message"]["content"] or "").strip()
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    # 结构不符不是瞬时错误，重试也一样；WARN 记录便于排查
                    # （以前被吞成 DEBUG 且白重试 2 次）。
                    emit_log("WARN", MODULE,
                             f"AI 回包结构异常：{str(exc)[:60]} "
                             f"body={(r.text or '')[:80]}", account_id)
                    return ""
            if r.status_code in (429, 500, 502, 503):
                if attempt < retries:
                    time.sleep(2 + attempt * 2)
                    continue
                return ""
            emit_log("WARN", MODULE, f"AI 返回 {r.status_code}: {(r.text or '')[:80]}",
                     account_id)
            return ""
        except Exception as exc:
            emit_log("WARN", MODULE, f"AI 调用异常（第 {attempt + 1} 次）：{str(exc)[:60]}",
                     account_id)
            time.sleep(1.5)
    return ""


def ask_json(prompt: str, api_key: str, **kw) -> dict:
    """要 JSON 结果时用。"""
    text = ask(prompt + "\n\n只输出 JSON，不要代码块标记。", api_key, **kw)
    if not text:
        return {}
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except ValueError:
        # 退一步：截取第一个 { 或 [ 到最后一个 } 或 ]
        for left, right in (("{", "}"), ("[", "]")):
            i, j = text.find(left), text.rfind(right)
            if 0 <= i < j:
                try:
                    return json.loads(text[i:j + 1])
                except ValueError:
                    continue
    return {}
