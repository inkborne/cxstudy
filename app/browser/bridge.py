# -*- coding: utf-8 -*-
"""JS ↔ Python 通信桥。

设计上有两条通道：
1. ``QWebChannel``：页面里 ``window.__cxBridge``，实时推送播放进度/题目/完成事件；
2. ``runJavaScript`` 轮询：定时取 ``window.__cxState``。

⚠️ 当前**只有轮询通道真正生效**：学习通页面会拦截
``qrc:///qtwebchannel/qwebchannel.js``，``bridge_source()`` 因此返回空串、
``window.__cxBridge`` 不会被创建（见 bridge_source 文档）。
BridgeObject 的槽保留给将来能注入 transport 的场景，现状是死代码。

Python 侧暴露给页面调用的方法一律是**幂等、无副作用**的记录型接口，
真正的业务判断留在 Python，避免脚本成为第二套逻辑。
"""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QObject, Signal, Slot


class BridgeObject(QObject):
    """注册进 QWebChannel 的对象，页面通过 ``bridge.xxx(...)`` 调用。"""

    progress = Signal(dict)
    finished = Signal(dict)
    #: 供将来页面答题链路使用（当前无人连接，只发不收）
    question = Signal(dict)
    log = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # 应答缓存：页面 answer() 同步取走最近一次缓存的应答
        self._answer: dict = {}
        self._last_question: dict = {}

    # ---------------------------------------------------------- 页面 → Python
    @Slot(str)
    def onLog(self, message: str) -> None:  # noqa: N802 (JS 端命名)
        self.log.emit(str(message)[:2000])

    @Slot(str)
    def onProgress(self, payload: str) -> None:  # noqa: N802
        data = _loads(payload)
        if data:
            self.progress.emit(data)

    @Slot(str)
    def onFinished(self, payload: str) -> None:  # noqa: N802
        data = _loads(payload)
        if data:
            self.finished.emit(data)

    @Slot(str)
    def onQuestion(self, payload: str) -> None:  # noqa: N802
        data = _loads(payload)
        if data:
            self._last_question = data
            self.question.emit(data)

    # ---------------------------------------------------------- Python → 页面
    @Slot(result=str)
    def settings(self) -> str:
        """页面启动时拉一次运行参数。"""
        from ..core.repo import ConfigRepo
        from ..engines.answer import answer_source_order

        cfg = ConfigRepo.load_all()
        sources = answer_source_order(cfg)
        return json.dumps({
            "video_interval": cfg.get("study.video_interval", "30"),
            "jitter": cfg.get("study.jitter_ratio", "0.2"),
            "answer_mode": ",".join(sources),
            "answer_sources": sources,
            "auto_submit": cfg.get("answer.auto_submit", "1"),
        }, ensure_ascii=False)

    def set_answer(self, answer: str, source: str = "") -> None:
        """外部答题引擎把应答写入缓存，供页面 answer() 同步取走。"""
        self._answer = {"answer": answer or "", "source": source or ""}

    @Slot(result=str)
    def answer(self) -> str:
        """页面遇到题目时同步索取应答：返回缓存的应答（由 set_answer 写入）。

        ⚠️ 这里**不走**三级引擎：答题链路尚未接到页面端，无缓存时返回空串，
        由页面自行跳过；接入后由外部调 set_answer 供这里取走。
        """
        cached, self._answer = self._answer, {}
        return json.dumps({"answer": str(cached.get("answer") or ""),
                           "source": str(cached.get("source") or "")},
                          ensure_ascii=False)


def _loads(text: Any) -> dict:
    if isinstance(text, dict):
        return text
    try:
        data = json.loads(text or "{}")
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def bridge_source(qwebchannel_js: str | None = None) -> str:
    """返回注入页面的桥接引导脚本。

    注意：学习通页面会拦 ``qrc:///qtwebchannel/qwebchannel.js``
    （Chromium 报 ``Not allowed to load local resource``），所以这里**不再尝试加载它**。
    真正的状态回传走 ``window.__cxState`` 轮询（见 page_runner._poll_state），
    已验证可用；WebChannel 只在我们能注入 transport 的场景下才有意义。
    """
    return qwebchannel_js or ""
