# -*- coding: utf-8 -*-
"""消息推送：Server酱（Server酱·Turbo，https://sct.ftqq.com/）。

用法：在 https://sct.ftqq.com/ 用微信扫码登录后复制专属 ``SendKey``（通常以 ``SCT`` 开头），
填到桌面端「配置 → 消息推送（Server酱）」并打开开关。程序会在以下事件发生时向
``https://sctapi.ftqq.com/<SendKey>.send`` POST ``title`` / ``desp``，由 Server酱推送到微信。

- 配置键（见 ``constants.DEFAULT_CONFIG``）：
  ``notify.enabled``（默认 "0" 关闭）、``notify.serverchan_key``、
  ``notify.event_run_done`` / ``notify.event_run_failed`` / ``notify.event_account_alert`` /
  ``notify.event_schedule`` / ``notify.event_security``（"1"/"0" 开关）。
- 发送在后台守护线程 + 队列中执行，不阻塞刷课主流程；同类消息 30 秒内去重。
- SendKey 与推送内容不会写入运行日志/异常文本（错误信息里的 key 会被替换为 ``***``）。

Server酱 Turbo 免费版每天 5 条（以官方为准）；响应 JSON ``code == 0`` 表示成功。
"""
from __future__ import annotations

import queue
import threading
import time
from urllib.parse import quote

import requests

from .repo import ConfigRepo

#: Server酱·Turbo 发送接口基址；测试时可替换为本地 HTTP 服务
SERVERCHAN_API_BASE = "https://sctapi.ftqq.com"
#: 同类消息去重窗口（秒）
DEDUPE_SECONDS = 30.0
#: 单次请求超时（秒）
REQUEST_TIMEOUT = 8.0

EVENT_CONFIG_KEYS = {
    "run_done": "notify.event_run_done",
    "run_failed": "notify.event_run_failed",
    "account_alert": "notify.event_account_alert",
    "schedule": "notify.event_schedule",
    "security": "notify.event_security",
}

EVENT_LABELS = {
    "run_done": "任务完成",
    "run_failed": "任务失败/异常",
    "account_alert": "账号异常（需重登/风控/人脸验证）",
    "schedule": "定时刷课",
    "security": "安全告警（IP 封禁等）",
}


def _truthy(value: object) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _scrub(text: object, secret: str) -> str:
    s = str(text or "")
    if secret:
        s = s.replace(secret, "***")
    return s[:300]


def send_serverchan(send_key: str, title: str, desp: str = "",
                    timeout: float = REQUEST_TIMEOUT, api_base: str | None = None) -> dict:
    """同步调用 Server酱发送一条消息；不抛异常，返回 {"ok", "status", "error"?, "data"?}。

    ``POST {api_base}/{send_key}.send``，表单字段 ``title``（最长 32 字）与 ``desp``（Markdown）。
    """
    key = str(send_key or "").strip()
    if not key:
        return {"ok": False, "status": 0, "error": "empty_key", "message": "未填写 Server酱 SendKey"}
    base = str(api_base or SERVERCHAN_API_BASE).rstrip("/")
    url = f"{base}/{quote(key, safe='')}.send"
    payload = {"title": str(title or "CxStudy 通知")[:32], "desp": str(desp or "")[:32000]}
    try:
        resp = requests.post(url, data=payload, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "error": f"network_error: {_scrub(exc, key)}"}
    try:
        data = resp.json()
        if not isinstance(data, dict):
            data = {"raw": data}
    except Exception:  # noqa: BLE001
        data = {"raw": (resp.text or "")[:300]}
    if resp.status_code != 200:
        msg = data.get("message") or data.get("info") or data.get("raw") or f"HTTP {resp.status_code}"
        return {"ok": False, "status": resp.status_code, "error": _scrub(msg, key)[:200], "data": data}
    code = data.get("code")
    if code in (0, "0"):
        return {"ok": True, "status": 200, "data": data.get("data") or {}}
    msg = data.get("message") or data.get("info") or data.get("error") or f"code={code}"
    return {"ok": False, "status": 200, "error": _scrub(msg, key)[:200], "data": data}


class NotificationService:
    """消息推送服务（默认全局单例 ``notifier``）。

    ``notify()`` 非阻塞入队；``notify_sync()`` 供测试/后台任务直接调用；``send_test_sync()``
    用于配置页「发送测试推送」（绕过总开关与事件开关）。
    """

    def __init__(self, api_base: str | None = None, dedupe_seconds: float = DEDUPE_SECONDS):
        self._api_base = api_base
        self._dedupe_seconds = float(dedupe_seconds)
        self._lock = threading.Lock()
        self._dedupe: dict[tuple[str, str], float] = {}
        self._queue: queue.Queue | None = None
        self._worker: threading.Thread | None = None

    # ---------------------------------------------------------- 配置/判定
    def event_enabled(self, event: str, cfg: dict | None = None) -> bool:
        cfg = cfg if cfg is not None else ConfigRepo.load_all()
        key = EVENT_CONFIG_KEYS.get(event)
        if key is None:
            return False
        return _truthy(cfg.get(key, "0"))

    def _gate(self, event: str, title: str, cfg: dict, desp: str = "") -> dict | None:
        """检查是否允许发送；返回 None 表示放行，否则返回 skipped 结果。"""
        if not _truthy(cfg.get("notify.enabled", "0")):
            return {"ok": False, "skipped": True, "reason": "disabled", "error": "notify_disabled"}
        key = str(cfg.get("notify.serverchan_key", "") or "").strip()
        if not key:
            return {"ok": False, "skipped": True, "reason": "no_key", "error": "empty_key"}
        if not self.event_enabled(event, cfg):
            return {"ok": False, "skipped": True, "reason": "event_disabled", "error": "event_disabled"}
        now = time.time()
        dk = (event, str(title)[:80])
        with self._lock:
            last = self._dedupe.get(dk, 0.0)
            if self._dedupe_seconds > 0 and now - last < self._dedupe_seconds:
                return {"ok": False, "skipped": True, "reason": "deduped", "error": "deduped"}
            if len(self._dedupe) > 1000:
                cutoff = now - max(self._dedupe_seconds, 60.0)
                for k in [k for k, v in self._dedupe.items() if v < cutoff]:
                    self._dedupe.pop(k, None)
        return None

    def reset_for_tests(self) -> None:
        with self._lock:
            self._dedupe.clear()

    # ---------------------------------------------------------- 发送
    def _deliver(self, cfg: dict, title: str, desp: str, dedupe_key=None) -> dict:
        key = str(cfg.get("notify.serverchan_key", "") or "").strip()
        res = send_serverchan(key, title, desp, api_base=self._api_base)
        if dedupe_key is not None and res.get("ok"):
            with self._lock:
                self._dedupe[dedupe_key] = time.time()
        # 运行日志只记标题与结果，不记 SendKey
        from .bus import emit_log  # noqa: PLC0415

        if res.get("ok"):
            emit_log("INFO", "notify", f"Server酱推送成功：{str(title)[:60]}")
        else:
            emit_log("WARN", "notify", f"Server酱推送失败：{_scrub(res.get('error') or '未知错误', key)}")
        return res

    def notify_sync(self, event: str, title: str, desp: str = "", *, force: bool = False) -> dict:
        cfg = ConfigRepo.load_all()
        dk = None
        if not force:
            gate = self._gate(event, title, cfg, desp)
            if gate is not None:
                return gate
            dk = (event, str(title)[:80])
        return self._deliver(cfg, title, desp, dk)

    def _ensure_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._queue = queue.Queue()
        self._worker = threading.Thread(target=self._worker_loop, daemon=True, name="cx-notify")
        self._worker.start()

    def _worker_loop(self) -> None:
        q = self._queue
        if q is None:
            return
        while True:
            item = q.get()
            try:
                event, title, desp, cfg, dk = item
                self._deliver(cfg, title, desp, dk)
            except Exception:  # noqa: BLE001
                pass
            finally:
                q.task_done()

    def notify(self, event: str, title: str, desp: str = "") -> dict:
        """非阻塞推送：通过配置/事件筛选后入队由后台线程发送。"""
        try:
            cfg = ConfigRepo.load_all()
            gate = self._gate(event, title, cfg, desp)
            if gate is not None:
                return gate
            dk = (event, str(title)[:80])
            with self._lock:
                self._ensure_worker()
                assert self._queue is not None
                self._queue.put((event, title, desp, cfg, dk))
            return {"ok": True, "queued": True}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"enqueue_failed: {type(exc).__name__}"}

    def send_test_sync(self, send_key: str | None = None) -> dict:
        """配置页「发送测试推送」：强制发送（不看总开关/事件开关/去重），但必须有 SendKey。"""
        key = str(send_key or "").strip() or str(ConfigRepo.get("notify.serverchan_key", "") or "").strip()
        if not key:
            return {"ok": False, "status": 0, "error": "empty_key", "message": "未填写 Server酱 SendKey"}
        title = "CxStudy 测试推送"
        desp = ("这是一条来自 **CxStudy** 的测试消息。\n\n"
                "- 收到它说明 Server酱 SendKey 配置正确；\n"
                "- 之后刷课完成、任务失败/异常、账号异常、定时刷课等事件会按勾选推送到这里。\n"
                f"- 发送时间：{time.strftime('%Y-%m-%d %H:%M:%S')}")
        res = send_serverchan(key, title, desp, api_base=self._api_base)
        from .bus import emit_log  # noqa: PLC0415

        if res.get("ok"):
            emit_log("INFO", "notify", "Server酱测试推送成功")
        else:
            emit_log("WARN", "notify", f"Server酱测试推送失败：{_scrub(res.get('error') or '未知错误', key)}")
        return res


#: 全局单例（主窗口/设置页/Web 服务共用）
notifier = NotificationService()


def notify_event(event: str, title: str, desp: str = "") -> dict:
    """便捷入口：按当前配置异步推送一条事件消息；任何异常都不影响主流程。"""
    try:
        return notifier.notify(event, title, desp)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"notify_failed: {type(exc).__name__}"}
