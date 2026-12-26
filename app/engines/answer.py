# -*- coding: utf-8 -*-
"""三级答题引擎：本地题库 → 在线搜题 → 页面脚本兜底。

每一级都返回统一的 ``AnswerHit``；调用方只需要 ``solve()``。
命中阈值、超时、优先级顺序全部来自配置表（answer.*）。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import json
import random
import re
import time
from http.cookies import SimpleCookie
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..constants import AnswerSource, DAXUE_SOUTCAN_SEARCHER, DEFAULT_ONLINE_SEARCHERS
from ..core.bus import EV_ANSWER, emit_log
from ..core.http import HttpClient
from ..core.repo import BankRepo, ConfigRepo, WrongRepo
from ..core.textutil import (
    letters_of,
    normalize,
    normalize_answer,
    resolve_option_letters,
    similarity,
    strip_option_prefix,
)

MODULE = "answer"


def answer_source_order(config: dict[str, str]) -> list[str]:
    """返回当前启用的答题来源（按回退顺序）。

    大学搜题酱（``daxue``）是**独立来源**：以前它被折叠进 ``online``，
    导致①日志只显示「在线接口」，看不出它有没有被调用；②通用在线接口
    没答出时，也不是一条看得见的降级路径。
    """
    truthy = lambda v: str(v).strip().lower() in ("1", "true", "yes", "on")  # noqa: E731
    switch_keys = {
        "local": "answer.use_local",
        "online": "answer.use_online",
        "daxue": "answer.use_daxuesoutijiang",
        "ai": "answer.use_ai",
    }
    if any(key in config for key in switch_keys.values()):
        enabled = {m: truthy(config.get(k, "0")) for m, k in switch_keys.items()}
        canonical = ("local", "online", "daxue", "ai")
        raw = str(config.get("answer.mode") or ",".join(canonical))
        order = [
            x.strip().lower() for x in raw.split(",")
            if x.strip().lower() in canonical
        ]
        order.extend(m for m in canonical if m not in order)
        return [m for m in order if enabled[m]]
    # 兼容没有开关字段的旧配置。
    raw = str(config.get("answer.mode") or "local,online,ai")
    order = [
        x.strip().lower() for x in raw.split(",")
        if x.strip().lower() in ("local", "online", "daxue", "ai")
    ]
    return order or ["local", "online", "ai"]


@dataclass
class AnswerHit:
    answer: str                       # 归一化答案：字母串 / 对错 / 填空原文
    source: str = AnswerSource.LOCAL.value
    score: float = 0.0
    qtype: str = "single"
    bank_id: int | None = None
    detail: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.answer)


class OnlineSearcher:
    """第三方搜题接口轮询器。"""

    def __init__(self, searchers: Sequence[dict] | None = None, timeout: float = 12.0,
                 cookies=None):
        source = DEFAULT_ONLINE_SEARCHERS if searchers is None else searchers
        enabled = [
            s for s in source
            if s.get("enabled", True)
        ]
        # 用户明确要求“大学搜题酱”始终优先；其余接口保持原有相对顺序。
        self.searchers = sorted(
            enabled,
            key=lambda s: 0
            if str(s.get("parser") or "").lower() == "daxuesoutijiang"
            else 1,
        )
        # 登录 Cookie 只允许发给大学搜题酱，不能污染 icodef/lyck6。
        # 多账号：cookies 可是单个 cookie dict（旧格式）或 list[dict]（多账号）。
        if isinstance(cookies, list):
            self.daxue_cookies_list = [dict(c) for c in cookies if isinstance(c, dict)]
        elif isinstance(cookies, dict):
            self.daxue_cookies_list = [dict(cookies)] if cookies else []
        else:
            self.daxue_cookies_list = []
        self.client = HttpClient(
            timeout=timeout, retries=1, jitter=(0.2, 0.6))
        self._unavailable: set[str] = set()

    def search(self, stem: str, options: Sequence[str] = (),
               qtype: str = "") -> AnswerHit | None:
        query = normalize(stem)[:200]
        if not query:
            return None
        for searcher in self.searchers:
            parser = str(searcher.get("parser") or "").lower()
            if parser and parser in self._unavailable:
                continue
            try:
                hit = self._query_one(searcher, stem, query, options, qtype)
            except Exception as exc:
                emit_log("WARN", MODULE, f"搜题接口 {searcher.get('name')} 异常: {exc}")
                continue
            if hit:
                return hit
        return None

    def _query_one(self, searcher: dict, stem: str, query: str,
                   options: Sequence[str], qtype: str = "") -> AnswerHit | None:
        parser = str(searcher.get("parser") or "generic").lower()
        url = searcher.get("url", "").replace("{q}", query)
        method = (searcher.get("method") or "GET").upper()

        if parser == "icodef":
            # cx.icodef.com：表单 POST question=<题干>，返回
            #   {"code":1,"data":"答案"}   命中
            #   {"code":-1,"data":"……(未搜索到答案)"}  未命中
            # ⚠️ code=-1 时 data 是一句搞笑提示，直接取 data 会把
            # 「李恒雅正在睡觉觉🛏(未搜索到答案)」当成答案提交上去。
            res = self.client.post(
                url, data={"question": stem},
                headers={"Content-Type": "application/x-www-form-urlencoded"})
            if not res.ok or not isinstance(res.json, dict):
                return None
            js = res.json
            if int(js.get("code") or 0) != 1:
                return None
            raw_answer = str(js.get("data") or "").strip()
            if "未搜索到答案" in raw_answer:
                return None
        elif parser == "daxuesoutijiang":
            # 大学搜题酱插件的文本解题入口。服务端接收 multipart，
            # 题目文本和选项直接提交；匿名请求可用，登录 Cookie 可提高额度。
            type_label = {
                "single": "单选题", "multi": "多选题", "multiple": "多选题",
                "fill": "填空题", "judge": "判断题", "essay": "简答题",
            }.get(str(qtype or "").lower(), "单选题")
            # 插件抓包里的 options 自带 A./B. 前缀；只传选项正文时，
            # 大学搜题酱可能返回“I/Q/主/2”等内容而不是 A/B/C/D。
            # 统一补齐字母前缀，让服务端返回可直接提交的选项字母。
            labeled_options = []
            for i, body in enumerate(options):
                text = str(body)
                letter = "ABCDEFGH"[i] if i < 8 else str(i + 1)
                if not re.match(rf"^\s*{letter}\s*[\.、\):：]", text, re.I):
                    text = f"{letter}.{text}"
                labeled_options.append(text)
            payload = {
                "appId": "collegepcpi",
                "vcname": "1.17.6",
                "os": "win",
                "sourceAppId": "",
                "vc": "",
                "picMD5": "",
                "historyResult": "",
                "questionText": stem,
                "questionId": "",
                "options": json.dumps(labeled_options, ensure_ascii=False),
                "questionType": type_label,
                "questionFrom": "cxHomeWork",
                "blankNum": "0",
                "llmType": "",
                "exciseUrl": "",
                "chapterName": "",
                "courseName": "",
                "courseId": "",
                "ceYanName": "",
                "questionTextHtml": "",
            }
            raw_answer = ""

            def _pick(js: dict) -> str:
                """从大学搜题酱响应里取答案（data.answer / data.option / historyResult）。"""
                data = js.get("data") or {}
                got = str(data.get("answer") or data.get("option") or "").strip()
                if got:
                    return got
                try:
                    history = json.loads(data.get("historyResult") or "[]")
                    if history and isinstance(history, list):
                        first = history[0] or {}
                        return str(first.get("fullAnswer") or first.get("option")
                                   or first.get("answer") or "").strip()
                except (TypeError, ValueError):
                    pass
                return ""

            accounts = self.daxue_cookies_list or [{}]
            dead = 0
            anon_ok = False
            if getattr(self, "_daxue_accounts_dead", False):
                # 本次运行已确认所有账号额度用尽：不再逐个重试。
                # 否则每道题都会把每个账号试一遍，日志刷成一屏 WARN，还拖慢答题。
                accounts = []
            for ci, cookie in enumerate(accounts, 1):
                res = self.client.post(
                    url,
                    data=payload,
                    files={"image": ("", b"", "image/jpeg")},
                    headers=self._daxue_headers(cookie),
                )
                if not res.ok or not isinstance(res.json, dict):
                    continue
                js = res.json
                err_no = int(js.get("errNo") or 0)
                if err_no == 4002:
                    emit_log("WARN", MODULE,
                             f"大学搜题酱账号 {ci} 今日 AI 解题次数已用完，自动切换下一个账号")
                    dead += 1
                    continue
                if err_no in (3, 303, 410004):
                    emit_log("WARN", MODULE,
                             f"大学搜题酱账号 {ci} 需重新登录，自动切换下一个账号")
                    dead += 1
                    continue
                if err_no != 0:
                    return None
                raw_answer = _pick(js)
                break   # 该账号可用（无论有无答案），不再往下切
            # 实测：登录账号额度用尽时**匿名仍然可用**（匿名返回 errNo=0 并给出答案）。
            # 以前所有账号耗尽就直接把接口标记不可用、本次运行不再请求，等于把唯一
            # 还能答题的来源停掉——于是整门课只能靠本地题库零星命中。
            if (not raw_answer and (dead >= len(accounts) or
                                   getattr(self, "_daxue_accounts_dead", False))
                    and self.daxue_cookies_list):
                if not getattr(self, "_daxue_accounts_dead", False):
                    self._daxue_accounts_dead = True
                    emit_log("WARN", MODULE,
                             "大学搜题酱账号额度已用尽，本次运行改走匿名请求（匿名额度较小）")
                try:
                    res = self.client.post(
                        url, data=payload,
                        files={"image": ("", b"", "image/jpeg")},
                        headers=self._daxue_headers({}),
                    )
                except Exception:
                    res = None
                if res is not None and res.ok and isinstance(res.json, dict):
                    js = res.json
                    if int(js.get("errNo") or 0) == 0:
                        # 匿名通道是通的：哪怕本题没答案也不能把接口标记不可用，
                        # 否则后面每一题都不再询问，白丢整个来源。
                        anon_ok = True
                        raw_answer = _pick(js)
            if not raw_answer:
                # 只有「账号全不可用 且 匿名也不通」才标记本次运行不再请求
                if (dead >= len(accounts) or
                        getattr(self, "_daxue_accounts_dead", False)) and not anon_ok:
                    if parser not in self._unavailable:
                        emit_log("WARN", MODULE,
                                 "大学搜题酱账号与匿名通道均无额度，本次运行不再请求该接口")
                    self._unavailable.add(parser)
                return None
            if (str(qtype or "").lower() == "judge"
                    and re.fullmatch(r"[A-H]", raw_answer.upper())
                    and options):
                idx = "ABCDEFGH".find(raw_answer.upper())
                if 0 <= idx < len(options):
                    raw_answer = str(options[idx])
        elif parser == "lyck6":
            # lyck6.cn：JSON POST {"question":...}，答案在 result.answers[0][0]。
            # 免费额度有限，命中 429 时直接放弃（不重试，避免加重限流）。
            res = self.client.post(url, json_body={"question": stem},
                                  headers={"Content-Type": "application/json"})
            if not res.ok or not isinstance(res.json, dict):
                return None
            js = res.json
            arr = ((js.get("result") or {}).get("answers") or [])
            raw_answer = ""
            if arr and isinstance(arr[0], list) and arr[0]:
                raw_answer = str(arr[0][0] or "").strip()
            elif arr and isinstance(arr[0], str):
                raw_answer = arr[0].strip()
            if not raw_answer:
                return None
        else:
            if method == "POST":
                res = self.client.post(url, data={"q": stem, "question": stem,
                                                  "options": json.dumps(
                                                      list(options), ensure_ascii=False)})
            else:
                res = self.client.get(url)
            if not res.ok:
                return None
            raw_answer = _extract_answer(res.json, res.text)
            if not raw_answer:
                return None

        answer = normalize_answer(raw_answer, list(options))
        if not answer:
            return None
        return AnswerHit(answer=answer, source=AnswerSource.ONLINE.value, score=0.5,
                         qtype="", detail={"searcher": searcher.get("name"),
                                           "raw": raw_answer})

    def _daxue_headers(self, cookie: dict | None = None) -> dict[str, str]:
        headers = {"User-Agent": "Mozilla/5.0"}
        if cookie is None:
            cookie = self.daxue_cookies_list[0] if self.daxue_cookies_list else {}
        if not cookie:
            return headers
        jar = SimpleCookie()
        for name, value in cookie.items():
            try:
                jar[str(name)] = str(value)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True); continue
        cookie_str = jar.output(header="", sep=";").strip()
        if cookie_str:
            headers["Cookie"] = cookie_str
        return headers

    def close(self) -> None:
        self.client.close()


def _extract_answer(payload: Any, text: str = "") -> str:
    """从五花八门的搜题回包里挖出答案字段。"""
    if isinstance(payload, dict):
        for key in ("answer", "rightAnswer", "correct", "result", "data"):
            if key in payload:
                val = payload[key]
                if isinstance(val, str) and val.strip():
                    return val.strip()
                got = _extract_answer(val)
                if got:
                    return got
        for val in payload.values():
            got = _extract_answer(val)
            if got:
                return got
    elif isinstance(payload, list):
        for item in payload:
            got = _extract_answer(item)
            if got:
                return got
    elif isinstance(payload, str):
        return payload.strip() if payload.strip() else ""
    if text:
        stripped = text.strip()
        if len(stripped) <= 60 and stripped and not stripped.startswith("<"):
            return stripped
    return ""


def _remap_bank_answer(record: dict, current_options: Sequence[str],
                       requested_qtype: str = "") -> str:
    """把题库中的旧答案映射到当前选项顺序。"""
    stored_type = str(record.get("qtype") or requested_qtype or "").lower()
    answer = str(record.get("answer") or "").strip()
    if not answer:
        return ""

    multi = stored_type in ("multi", "multiple", "多选", "多选题")
    choice = stored_type in (
        "single", "multi", "multiple", "单选", "多选", "单选题", "多选题")
    if requested_qtype and stored_type and requested_qtype != stored_type:
        # 单选/多选/判断/填空/简答的答案形态各不相同。例如只有 A/B 选项的
        # 单选题收到题库里的论述题答案，或选择题字母被套到判断题上，都会整卷
        # 拒收。题型不同直接拒绝命中，交给下一条来源。
        if not ({stored_type, requested_qtype} <= {"single", "multi"}):
            return ""
    if choice:
        old_options = [str(x) for x in (record.get("options") or [])]
        old_letters = resolve_option_letters(
            answer, old_options, multi=multi)
        if not old_letters or not current_options:
            return ""
        selected_texts = []
        for letter in old_letters:
            idx = "ABCDEFGH".find(letter)
            if 0 <= idx < len(old_options):
                selected_texts.append(old_options[idx])
        if not selected_texts:
            return ""
        mapped: list[str] = []
        for text in selected_texts:
            new_letters = resolve_option_letters(
                text, current_options, multi=False)
            if not new_letters:
                return ""
            mapped.extend(new_letters)
        letters = sorted(set(mapped))
        if multi:
            return "".join(letters)
        return letters[0] if len(letters) == 1 else ""

    if stored_type in ("judge", "判断", "判断题"):
        normalized = normalize_answer(answer, list(current_options))
        return normalized if normalized in ("对", "错", "true", "false") else ""
    return answer


def _canonical_online_answer(qtype: str, answer: str,
                             options: Sequence[str]) -> str:
    """只返回适合缓存的标准答案，避免把接口噪声写进题库。"""
    raw = str(answer or "").strip()
    if not raw:
        return ""
    qtype = str(qtype or "").lower()
    multi = qtype in ("multi", "multiple", "多选", "多选题")
    choice = qtype in (
        "single", "multi", "multiple", "单选", "多选", "单选题", "多选题")
    if choice:
        # 没有选项就无法证明字母含义，宁可不缓存。
        if not options:
            return ""
        return resolve_option_letters(raw, list(options), multi=multi)
    if qtype in ("judge", "判断", "判断题"):
        normalized = normalize_answer(raw, list(options))
        return normalized if normalized in ("对", "错") else ""
    # 主观题保留完整原文；单字符和纯标点通常是接口误解题型。
    if len(raw) < 2 or re.fullmatch(r"[\W_]+", raw):
        return ""
    return raw


class AnswerEngine:
    def __init__(self, config: dict[str, str] | None = None, session=None):
        self.config = config or ConfigRepo.load_all()
        self.session = session
        self.mode_order = answer_source_order(self.config)
        self.threshold = float(self.config.get("answer.bank_threshold", "0.86") or 0.86)
        self.min_delay = float(self.config.get("answer.min_delay", "3") or 3)
        self.max_delay = float(self.config.get("answer.max_delay", "10") or 10)
        self._online: OnlineSearcher | None = None
        self._daxue: OnlineSearcher | None = None
        self._searchers_built = False
        self._bank_cache: list[dict] | None = None
        self._online_saved = 0

    # ---------------------------------------------------------- 主入口
    def solve(self, stem: str, options: Sequence[str] = (), qtype: str = "",
              allow_page: bool = True) -> AnswerHit | None:
        if allow_page and "page" not in self.mode_order:
            self.mode_order.append("page")
        for mode in self.mode_order:
            hit = None
            if mode == "local":
                hit = self.solve_local(stem, options, qtype)
            elif mode == "online":
                hit = self.solve_online(stem, options, qtype)
            elif mode == "daxue":
                # ⚠️ 必须显式处理：来源链里现在有独立的 "daxue"，
                # 少了这个分支它会被静默跳过——接口兜底链就永远不试大学搜题酱了。
                hit = self.solve_daxue(stem, options, qtype)
            elif mode == "ai":
                # 以前这里没有 "ai" 分支：只开 use_ai 的用户在 API 兜底答题
                # 里永远“答案未命中”跳过，配置项形同虚设。
                hit = self.solve_ai(stem, options, qtype)
            elif mode == "page":
                hit = AnswerHit(answer="", source=AnswerSource.PAGE.value)
                hit.detail["need_page"] = True
            if hit and hit.answer:
                emit_log("INFO", MODULE, f"命中答案[{hit.source}] {hit.answer} "
                                         f"(评分 {hit.score:.2f})")
                from ..core.bus import bus

                bus.emit(EV_ANSWER, {"stem": stem, "answer": hit.answer,
                                     "source": hit.source, "score": hit.score})
                return hit
        return None

    # ---------------------------------------------------------- 一级：本地题库
    def solve_local(self, stem: str, options: Sequence[str] = (), qtype: str = "") -> AnswerHit | None:
        target = normalize(stem)
        if not target:
            return None
        records = self._bank()
        if not records:
            return None
        scored: list[tuple[float, dict]] = []
        for rec in records:
            score = similarity(target, rec["stem_clean"])
            if score >= self.threshold:
                scored.append((score, rec))
        # 同题干可能同时存了单选/多选/判断多条；按相似度从高到低找第一条
        # 能映射成当前题型答案的记录，不能因为最高分那条题型不匹配就放弃。
        scored.sort(key=lambda item: item[0], reverse=True)
        for score, rec in scored:
            mapped_answer = _remap_bank_answer(rec, options, qtype)
            if not mapped_answer:
                continue
            BankRepo.bump_hit(rec["id"])
            return AnswerHit(answer=mapped_answer, source=AnswerSource.LOCAL.value,
                             score=score, qtype=rec.get("qtype", qtype or "single"),
                             bank_id=rec["id"])
        return None

    def _bank(self) -> list[dict]:
        if self._bank_cache is None:
            self._bank_cache = BankRepo.all_records()
        return self._bank_cache

    # ---------------------------------------------------------- AI 作答
    def solve_ai(self, stem: str, options: Sequence[str] = (),
                 qtype: str = "") -> AnswerHit | None:
        """直接问 AI（answer.use_ai 开关）。选择题要求回字母，便于直接提交。"""
        from .ai import ask

        key = str(self.config.get("answer.ai_key", "") or "").strip()
        if not key or not stem.strip():
            return None
        type_label = {
            "single": "单选题（只答 1 个字母）", "multi": "多选题（答全部正确字母，如 ABC）",
            "judge": "判断题（答 对 或 错）", "fill": "填空题（每空答案用 ; 分隔）",
            "essay": "简答题", "multiple": "多选题（答全部正确字母，如 ABC）",
        }.get(str(qtype or "").lower(), "单选题（只答 1 个字母）")
        lines = [f"题型：{type_label}", f"题干：{stem.strip()}"]
        if options:
            lines.append("选项：" + "；".join(
                f"{'ABCDEFGH'[i]}.{o}" for i, o in enumerate(options) if i < 8))
        lines.append("只输出答案本身。")
        model = str(self.config.get("answer.ai_model", "deepseek-flash") or "deepseek-flash")
        ans = ask("\n".join(lines), key, timeout=45, account_id=None, model=model)
        if not ans:
            return None
        return AnswerHit(answer=normalize_answer(ans, list(options)),
                         source=AnswerSource.AI.value, qtype=qtype or "single")

    def invalidate_bank(self) -> None:
        self._bank_cache = None

    # ---------------------------------------------------------- 二级：在线搜题
    def _ensure_searchers(self) -> None:
        """按开关分别构建「通用在线接口」和「大学搜题酱」两个独立来源。

        以前两者混在一个 OnlineSearcher 里、且 `answer_source_order` 把大学搜题酱
        折叠进 "online"：日志只显示「在线接口」，既看不出它有没有被调用，
        通用接口没答出时也不是一条独立的降级路径。
        """
        if getattr(self, "_searchers_built", False):
            return
        self._searchers_built = True
        searchers = DEFAULT_ONLINE_SEARCHERS
        raw = self.config.get("answer.searchers", "")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    searchers = parsed
                else:
                    emit_log("WARN", MODULE, "在线搜题配置不是 JSON 数组，已忽略")
            except (TypeError, ValueError) as exc:
                emit_log("WARN", MODULE, f"在线搜题配置解析失败：{exc}")
        switch_keys = ("answer.use_online", "answer.use_daxuesoutijiang")
        has_switch_config = any(key in self.config for key in switch_keys)
        truthy = lambda key: str(self.config.get(key, "0")).strip().lower() in (  # noqa: E731
            "1", "true", "yes", "on")
        if has_switch_config:
            use_online = truthy("answer.use_online")
            use_daxue = truthy("answer.use_daxuesoutijiang")
        else:  # 兼容只有 answer.mode 的旧配置
            order = answer_source_order(self.config)
            use_online = "online" in order
            use_daxue = "daxue" in order
        timeout = float(self.config.get("answer.online_timeout", "12") or 12)

        # ① 通用在线接口（icodef / lyck6 …），不含大学搜题酱
        generic = [
            dict(s) for s in searchers
            if str(s.get("parser") or "").lower() != "daxuesoutijiang"
        ]
        self._online = OnlineSearcher(
            searchers=generic, timeout=timeout, cookies=[]) if (use_online and generic) else None

        # ② 大学搜题酱（独立来源，带登录 cookie）
        self._daxue = None
        if use_daxue:
            cookies: list[dict] = []
            raw_cookie = str(self.config.get("answer.daxuesoutijiang_cookie", "") or "")
            if raw_cookie.startswith("v1:"):
                try:
                    from ..core.crypto import box  # noqa: PLC0415

                    raw_cookie = box().decrypt(raw_cookie)
                except Exception as exc:  # noqa: BLE001
                    emit_log("WARN", MODULE,
                             f"大学搜题酱 cookie 解密失败（密钥变更，需重新登录）：{exc}")
                    raw_cookie = ""
            if raw_cookie:
                try:
                    parsed_cookie = json.loads(raw_cookie)
                    if isinstance(parsed_cookie, list):
                        cookies = [c for c in parsed_cookie if isinstance(c, dict)]
                    elif isinstance(parsed_cookie, dict) and parsed_cookie:
                        cookies = [parsed_cookie]
                except (TypeError, ValueError):
                    pass
            self._daxue = OnlineSearcher(
                searchers=[dict(DAXUE_SOUTCAN_SEARCHER)],
                timeout=timeout, cookies=cookies)

    def solve_online(self, stem: str, options: Sequence[str] = (),
                     qtype: str = "") -> AnswerHit | None:
        """通用在线接口（不含大学搜题酱）。"""
        self._ensure_searchers()
        if self._online is None:
            return None
        hit = self._online.search(stem, options, qtype)
        if hit and hit.answer:
            self._remember_online_answer(stem, options, qtype, hit)
        return hit

    def solve_daxue(self, stem: str, options: Sequence[str] = (),
                    qtype: str = "") -> AnswerHit | None:
        """大学搜题酱（独立来源：通用在线接口没答出时作为下一条降级路径）。"""
        self._ensure_searchers()
        if self._daxue is None:
            return None
        hit = self._daxue.search(stem, options, qtype)
        if hit and hit.answer:
            self._remember_online_answer(stem, options, qtype, hit)
        return hit

    def _remember_online_answer(self, stem: str, options: Sequence[str],
                                qtype: str, hit: AnswerHit) -> None:
        """在线命中的有效答案写入本地题库，失败不影响当前答题。"""
        try:
            from ..core.textutil import normalize

            clean = normalize(stem)
            answer = _canonical_online_answer(qtype, hit.answer, options)
            if not clean or not answer:
                return
            searcher = str((hit.detail or {}).get("searcher") or "")
            source = (
                "daxuesoutijiang"
                if "大学搜题酱" in searcher
                else "online"
            )
            BankRepo.add(
                qtype=qtype or "single",
                stem_raw=stem,
                stem_clean=clean,
                options=list(options),
                answer=answer,
                source=source,
            )
            self._online_saved += 1
            emit_log(
                "DEBUG", MODULE,
                f"{searcher or '在线接口'}答案已写入本地题库",
            )
        except Exception as exc:
            emit_log(
                "WARN", MODULE,
                f"在线答案回写题库失败：{str(exc)[:80]}",
            )

    # ---------------------------------------------------------- 节奏控制
    def human_delay(self, base: float | None = None) -> float:
        """每题随机延迟，模拟人工答题节奏。"""
        lo = base if base is not None else self.min_delay
        hi = max(lo + 0.5, self.max_delay)
        delay = random.uniform(lo, hi)
        time.sleep(delay)
        return delay

    # ---------------------------------------------------------- 错题
    def record_wrong(self, account_id: int | None, course_ref: int | None, stem: str,
                     options: Sequence[str], my_answer: str, right_answer: str,
                     source: str = "unknown") -> None:
        WrongRepo.add(account_id, course_ref, stem, options, my_answer, right_answer, source)

    def close(self) -> None:
        for name in ("_online", "_daxue"):
            searcher = getattr(self, name, None)
            if searcher:
                searcher.close()
                setattr(self, name, None)
        try:
            from .ai import close_thread_session

            close_thread_session()
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        if self._online_saved:
            emit_log(
                "INFO", MODULE,
                f"在线答案已存入本地题库 {self._online_saved} 条"
                "（下次同题优先命中本地题库）",
            )
            self._online_saved = 0


# ------------------------------------------------------------------ 答案 → 选项
def resolve_choice(stem: str, options: Sequence[str], qtype: str,
                   engine: AnswerEngine) -> dict:
    """给一道题拿最终作答结构：{answer, option_texts, source, needs_page}。"""
    hit = engine.solve(stem, options, qtype)
    if hit is None:
        return {"answer": "", "option_texts": [], "source": "", "needs_page": True}
    if hit.detail.get("need_page"):
        return {"answer": "", "option_texts": [], "source": AnswerSource.PAGE.value, "needs_page": True}
    answer = hit.answer
    texts: list[str] = []
    letters = letters_of(answer)
    if letters and options:
        for ch in letters:
            idx = "ABCDEFGH".find(ch)
            if 0 <= idx < len(options):
                texts.append(strip_option_prefix(options[idx]))
    return {
        "answer": answer,
        "option_texts": texts,
        "source": hit.source,
        "score": hit.score,
        "needs_page": False,
    }
