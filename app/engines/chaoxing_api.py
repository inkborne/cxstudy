# -*- coding: utf-8 -*-
"""学习通接口封装（API 优先模式的核心）。

设计原则
- 一个类只管「HTTP 与学习通报文」，不做业务决策，不含时间/循环逻辑；
- 所有 URL 来自 ``constants.API``，改版只需改常量；
- 每个方法返回 **归一化 dict / list**，业务层不再解析学习通的脏 HTML。

⚠️ 校准点（升级时优先检查这里）
- ``course_list`` 报文里 channelList[*].content.course.data 的嵌套层级；
- ``chapter_tree`` 用的是 HTML 页面，正则依赖 ``id="cur<knowledgeid>"`` 与
  ``chapterId=<chapterId>`` 这两处标记；
- ``media_log`` 的 ``enc`` 是 md5 串（见 ``build_enc``），字段顺序错一位就上报无效；
- ``work_questions`` 的 workId / answerwqbid 与 ``work_submit`` 必须同源。
"""

from __future__ import annotations

import json
import re
import time
import uuid
from html import unescape
from typing import Any, Iterable

from ..constants import API, MOOC_HOME, MOOC1, MOOC2_ANS, TaskType
from ..core.http import ApiResult, HttpClient




def _dig(obj: Any, *path: str, default: Any = None) -> Any:
    cur = obj
    for key in path:
        if isinstance(cur, dict):
            cur = cur.get(key, default)
        elif isinstance(cur, list) and key.isdigit() and int(key) < len(cur):
            cur = cur[int(key)]
        else:
            return default
    return cur


def _as_int(v: Any, default: int = 0) -> int:
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _as_bool(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y")


def _guess_type(name: str, hint: str = "") -> TaskType:
    """从附件名/模块名猜任务类型（字段缺失时的兜底）。"""
    text = f"{name} {hint}".lower()
    if "视频" in text or "video" in text:
        return TaskType.VIDEO
    if "音频" in text or "audio" in text:
        return TaskType.AUDIO
    if "测验" in text or "作业" in text or "work" in text:
        return TaskType.QUIZ
    if "课件" in text or "ppt" in text:
        return TaskType.PPT
    if "文档" in text or "doc" in text or "pdf" in text:
        return TaskType.DOCUMENT
    if "签到" in text or "sign" in text:
        return TaskType.SIGNIN
    return TaskType.UNKNOWN


def _extract_balanced(text: str, start: int) -> str:
    """从 ``text[start]``（必须是 ``{``）开始做括号平衡，返回完整的 JSON 对象串。"""
    depth = 0
    i = start
    in_str = False
    esc = False
    while i < len(text):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i + 1]
        i += 1
    return ""


def _looks_like_login(final_url: str, html: str) -> bool:
    """被抓到的页面是不是登录页（= 会话/凭证过期，不是「课程没内容」）。

    章节树一直有这条判定，但卡片接口没有：会话被踢回登录页时，
    `knowledge/cards` 只回一个空壳，`get_cards` 便以「0 个任务点」收场，
    课程同步出来就是「章节 14 章、刷新任务点 0、服务端进度 0/0」——
    用户看到的「无法同步」，其实是要重新登录。
    """
    url = str(final_url or "")
    text = str(html or "")
    if "passport2.chaoxing.com/login" in url:
        return True
    if "用户登录" in text and "mArg" not in text:
        return True
    return False


class ChaoxingAPI:
    """学习通接口集合。一个实例绑定一个账号的 HttpClient。"""

    def __init__(self, client: HttpClient):
        self.client = client
        self._dtoken_cache: dict[str, str] = {}

    # ============================================================== 会话
    def user_id(self) -> str:
        return self.client.cookies_dict().get("_uid", "")

    def fid(self) -> str:
        return self.client.cookies_dict().get("fid", "")

    def check_session(self) -> dict:
        """校验 Cookie 是否仍有效。返回 {ok, uid, name, raw}。

        同时验「个人空间首页」和「章节数据接口」两个域名——它们的 cookie 可能不同步
        失效（首页能开、章节接口被跳登录）。只验首页会假阳性（用户实测：校验 5/5 有效，
        但同步全"暂无章节"其实是章节接口跳了登录页）。
        """
        uid = self.user_id()
        if not uid:
            return {"ok": False, "reason": "missing_uid"}
        name = ""
        for url, params in (
            (API["user_space"], None),
            (f"{MOOC2_ANS}/mooc2-ans/mycourse/stu", {"getinfo": "1", "fid": self.fid()}),
        ):
            try:
                res = self.client.get(url, params=params,
                                      headers={"Referer": f"{MOOC_HOME}/"})
            except Exception:
                return {"ok": False, "reason": "request_error"}
            if not getattr(res, "ok", False):
                # 网络失败/5xx 不是“在线”：旧逻辑只看 url 不含 login，会把
                # 两次请求都失败当成会话有效。
                return {"ok": False, "reason": "request_error",
                        "error": str(getattr(res, "error", "") or "")[:80]}
            if "passport2.chaoxing.com/login" in str(getattr(res, "url", "") or ""):
                return {"ok": False, "reason": "login_redirect",
                        "url": getattr(res, "url", "")}
            if not name:
                name = self._extract_user_name(res.text or "")
        return {"ok": True, "uid": uid, "fid": self.fid(), "name": name}

    @staticmethod
    def _extract_user_name(html: str) -> str:
        patterns = (
            r'<p[^>]*class="[^"]*personalName[^"]*"[^>]*title="([^"]{1,80})"',
            r'<p[^>]*class="[^"]*personalName[^"]*"[^>]*>([^<]{1,80})</p>',
            r'<p[^>]*class="[^"]*user-name[^"]*"[^>]*>([^<]{1,80})</p>',
            r'<h3[^>]*aria-label="账号：([^"]{1,80})"',
            r'<[^>]+class="[^"]*user-name[^"]*"[^>]*>([^<]{1,80})<',
        )
        for pattern in patterns:
            match = re.search(pattern, html or "", re.I)
            if match:
                name = unescape(re.sub(r"\s+", " ", match.group(1))).strip()
                if name and name not in ("登录", "退出"):
                    return name
        return ""

    # ============================================================== 课程
    def get_course_list(self, archived: bool = True) -> list[dict]:
        """拉课程列表。返回 [{course_id, clazz_id, cpi, name, teacher, status, raw}]。"""
        params = {"view": "json", "rss": "1", "fields": "id,courseid,clazzid,cpi,title"}
        res = self.client.get(API["course_list"], params=params)
        out: list[dict] = []
        if not res.ok:
            return out
        data = res.json
        if data is None:
            try:
                data = json.loads(res.text)
            except ValueError:
                return out
        channels = _dig(data, "channelList", default=[]) or []
        for ch in channels:
            course_raw = _dig(ch, "content", "course", "data", default=[]) or []
            clazz_id = str(ch.get("key") or _dig(ch, "content", "id", default=""))
            for c in course_raw if isinstance(course_raw, list) else []:
                course_id = str(c.get("courseid") or c.get("id") or "")
                if not course_id:
                    continue
                state = _course_state(ch)
                out.append({
                    "course_id": course_id,
                    "clazz_id": clazz_id or str(c.get("clazzid", "")),
                    "cpi": str(ch.get("cpi") or c.get("cpi") or ""),
                    "name": (c.get("name") or "").strip() or f"课程{course_id}",
                    "teacher": (c.get("teacherfactor") or "").strip(),
                    "status": state,
                    "raw": {"channel": ch.get("id") or ch.get("key"), "course": c},
                })
        if not out and archived:
            # 兜底：旧版接口
            res2 = self.client.get(f"{MOOC1}/visit/courselistdata", params={"courseType": "1"})
            if res2.ok:
                out.extend(self._parse_course_html(res2.text))
        return out

    def _parse_course_html(self, html: str) -> list[dict]:
        """旧版课程页兜底解析。"""
        out = []
        for m in re.finditer(
            r'href="[^"]*?(?:courseId|courseid)=(\d+)[^"]*?(?:clazzid|clazzId)=(\d+)[^"]*?"[^>]*>\s*([^<]{2,80})<',
            html or "",
        ):
            out.append({
                "course_id": m.group(1), "clazz_id": m.group(2), "cpi": "",
                "name": m.group(3).strip(), "teacher": "", "status": "running",
                "raw": {"source": "html"},
            })
        return out

    # ============================================================== 章节
    def get_chapter_tree(self, course_id: str, clazz_id: str, cpi: str = "",
                         person_id: str | None = None) -> list[dict]:
        """拉知识点（章节任务容器）列表。

        实测：``mooc1/mycourse/studentcourse`` 会被重定向到空间首页（无效），
        而 ``mooc2-ans/mooc2-ans/mycourse/studentcourse`` 返回服务端渲染的完整章节树。
        因此以 mooc2 为主，mooc1 仅作兜底。

        返回 ``[{chapter_id, knowledge_id, name, idx}]``——这里 chapter_id 就是
        knowledgeId，因为任务点（附件）是挂在知识点上的，章只是分组标题。
        """
        person_id = person_id or self.user_id()
        res = self.client.get(
            f"{MOOC2_ANS}/mooc2-ans/mycourse/studentcourse",
            params={"courseid": course_id, "clazzid": clazz_id, "personid": person_id},
        )
        has_item = 'class="chapter_item"' in (res.text or "")
        final_url = str(getattr(res, "url", "") or "")
        res_text = res.text or ""
        # 被重定向到登录页 = 会话/凭证过期，**不是「课程没内容」**。明确标出来，
        # 上层据此报「请重新登录」，别伪装成空课程（用户看到"暂无章节"会误以为归档）。
        if ("passport2.chaoxing.com/login" in final_url
                or ("用户登录" in res_text and not has_item)):
            self.last_chapter_debug = {"expired": True, "final_url": final_url[:140]}
            return []
        if res.ok and has_item:
            nodes = self.parse_chapter_html(res.text)
            if nodes:
                return nodes
        # 兜底：旧版 mooc1 页面（部分老课程只有这个）
        res2 = self.client.get(
            f"{MOOC1}/mycourse/studentcourse",
            params={"courseId": course_id, "clazzid": clazz_id,
                    "personId": person_id, "ut": "s"},
        )
        nodes2 = self.parse_chapter_html(res2.text or "") if res2.ok else []
        if nodes2:
            return nodes2
        # 两个都拿不到章节：存诊断信息，上层据此区分「真没内容」还是「拉取失败」
        self.last_chapter_debug = {
            "mooc2_status": getattr(res, "status", "?"),
            "mooc2_len": len(res.text or ""), "mooc2_has_item": has_item,
            "mooc1_status": getattr(res2, "status", "?"),
            "mooc1_len": len(res2.text or ""), "mooc1_nodes": len(nodes2),
            "explicit_empty": any(
                k in (res.text or "") + (res2.text or "")
                for k in ("暂无章节内容", "暂无章节", "还没有章节", "未发布章节")
            ),
        }
        return []

    def parse_chapter_html(self, html: str) -> list[dict]:
        """解析 mooc2 章节树。

        结构（实测）::

            <div class="chapter_unit">
              <div class="chapter_item">                      <- 章（无 id="cur"）
                <div class="catalog_name newCatalog_name">…第一章 …</div>
              </div>
              <div class="catalog_level"><ul><li>
                <div class="chapter_item" id="cur1066333194"
                     onclick="toOld('257160240','1066333194','132183955',0)" title="课件">
                  <div class="catalog_name newCatalog_name">…1.1 课件…</div>
              </li></ul></div>
            </div>

        所以按 ``<div class="chapter_item"`` 切片，带 ``id="cur<knowledgeId>"`` 的是
        真正能取任务点的知识点节点，不带的是章标题（只用于拼显示名）。
        """
        html = html or ""
        segments = re.split(r'<div class="chapter_item"', html)
        out: list[dict] = []
        group = ""
        for seg in segments[1:]:
            title = self._catalog_name(seg)
            match = re.search(r'id="cur(\d+)"', seg[:400])
            if not match:
                if title:
                    group = title
                continue
            knowledge_id = match.group(1)
            name = f"{group} · {title}" if group and title else (title or f"知识点{len(out) + 1}")
            out.append({
                "chapter_id": knowledge_id,
                "knowledge_id": knowledge_id,
                "name": name,
                "idx": len(out),
            })
        return out

    @staticmethod
    def _catalog_name(segment: str) -> str:
        match = re.search(r'class="catalog_name[^"]*"[^>]*>(.*?)</div>', segment, re.S)
        if not match:
            return ""
        text = re.sub(r"<[^>]+>", " ", match.group(1))
        return re.sub(r"\s+", " ", text).strip()

    # ============================================================== 任务点
    def get_cards(self, course_id: str, clazz_id: str, knowledge_id: str,
                  num: int = 0, cpi: str = "") -> dict:
        """拉知识点下的任务点。

        实测要点（2026 版学习通）：
        - ``knowledge/cards`` 返回 **HTML**，任务点 JSON 内嵌在 ``mArg = {…}`` 里；
        - 必须带 ``mooc2=1&isMicroCourse=false&editorPreview=0``，否则只返回空壳；
        - ``num`` 是**卡片序号（从 0 起）**，不是知识点序号；同一知识点若有多张卡片，
          需要依次 num=0/1/2… 直到拿不到 attachment。

        返回 ``{ok, tasks, defaults, userid, ...}``。
        """
        all_tasks: list[dict] = []
        defaults: dict = {}
        userid = ""
        last_error = ""
        self.last_cards_expired = False
        parsed_valid = False
        page_records: list[dict] = []
        # 从 num 指定的卡片序号开始逐张翻页，直到某张卡片没有任务点为止
        #（不再写死 range(0, 3) 的三张上限）。实测单知识点任务点可能分布在很多张
        # 卡片上，写死上限会漏抓、导致课程同步不完整甚至被误判「已完成」。
        card_num = num
        empty_streak = 0
        _guard = 0
        _seen_fingerprints: set[str] = set()
        _seen_cardids: set[str] = set()
        while True:
            _guard += 1
            if _guard > 50:   # 极端情况下防止无限翻页
                last_error = "分页超过 50 张上限，结果可能不完整"
                break
            params = {
                "clazzid": clazz_id, "courseid": course_id, "knowledgeid": knowledge_id,
                "num": card_num, "ut": "s", "cpi": cpi,
                "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
                "v": "2025-0424-1038-3",
                "_t": int(time.time() * 1000),
            }
            res = self.client.get(API["knowledge_cards"], params=params)
            if _looks_like_login(getattr(res, "url", ""), getattr(res, "text", "") or ""):
                # 会话过期：不能当「空章节」继续翻页，更不能让上层把它记成 0 个任务点。
                self.last_cards_expired = True
                last_error = "会话已过期（跳转登录页，请重新登录）"
                break
            if not res.ok:
                last_error = res.error or f"HTTP {res.status}"
                # 中途失败：已收集的部分保留，但必须标出“结果被截断”，
                # 否则上层以为抓全了，静默丢任务点。
                if all_tasks:
                    last_error = f"分页中途失败，已收集 {len(all_tasks)} 条：{last_error}"
                break
            data = res.json if isinstance(res.json, dict) else None
            if data is not None and not (
                    isinstance(data.get("attachments"), list)
                    or isinstance(data.get("defaults"), dict)):
                # HTTP 200 + 错误 JSON（{"result":false,…}）不是卡片页，
                # 不能当有效页让 ok=True、0 任务、无报错。
                data = None
            if data is None:
                data = self.extract_marg(res.text or "")
            if not data:
                # 越过最后一张卡后，服务端会返回 ``mArg = "";`` 的空壳模板。
                # 已拿到有效卡时这是正常终止页，不是解析失败/截断。
                if card_num > num and parsed_valid and re.search(
                    r"\bmArg\s*=\s*(?:\"\"|''|null)\s*;",
                    res.text or "",
                    re.IGNORECASE,
                ):
                    break
                last_error = "任务点数据解析失败（mArg 未找到）"
                # 兜底：部分院系/归档课程的 knowledge/cards 只回空壳页，
                # 但学生端章节页（studentstudy）正文里同样带 mArg。
                # 先只在起始卡片上试一次，避免翻页时反复打同一个页面。
                if card_num == num:
                    alt = self._cards_from_studentstudy(
                        course_id, clazz_id, knowledge_id, cpi)
                    if alt:
                        data = alt
                        last_error = ""
                        page_records.append({"num": card_num, "cardid": "studentstudy",
                                             "raw_count": len(alt.get("attachments") or [])})
                if not data:
                    break
            # 有些网关/接口对任意 num 都回同一张卡片：按响应指纹与 cardid 去重，
            # 发现重复立即停止，避免白打 50 次请求并把不完整结果当全量。
            try:
                _fp = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                _fp = repr(data)
            _cardid = str((data.get("defaults") or {}).get("cardid") or "")
            raw_attachments = data.get("attachments")
            if not isinstance(raw_attachments, list):
                raw_attachments = []
            if _fp in _seen_fingerprints or (_cardid and _cardid in _seen_cardids):
                # 最后一页之后的 num 通常持续返回同一张空卡。它是翻页终止信号，
                # 不是截断；只有重复的非空页才意味着网关/接口可能没有推进序号。
                if not raw_attachments:
                    break
                last_error = f"分页返回重复卡片（num={card_num}），结果可能不完整"
                break
            _seen_fingerprints.add(_fp)
            if _cardid:
                _seen_cardids.add(_cardid)
            parsed_valid = True
            page_defaults = data.get("defaults")
            if not isinstance(page_defaults, dict):
                page_defaults = {}
            page_records.append({
                "num": card_num,
                "cardid": str(page_defaults.get("cardid") or ""),
                "raw_count": len(raw_attachments),
            })
            parsed = self.parse_cards(data, course_id=course_id, clazz_id=clazz_id,
                                      knowledge_id=knowledge_id)
            defaults = parsed.get("defaults") or defaults
            userid = parsed.get("userid") or userid
            tasks = parsed.get("tasks") or []
            if not tasks:
                # 当前卡片无任务点：起始卡片（可能为空壳）直接跳下一张；
                # 中间允许一张空卡（实测存在 0 有/1 空/2 有的布局），
                # 连续两张没任务点才认为翻到末尾。
                if card_num == num:
                    card_num += 1
                    continue
                empty_streak += 1
                if empty_streak >= 2:
                    break
                card_num += 1
                continue
            empty_streak = 0
            for task in tasks:
                extra = task.setdefault("extra", {})
                extra["card_num"] = card_num
            all_tasks.extend(tasks)
            card_num += 1

        # 去重（同一 jobid 可能在多张卡片里重复出现）
        seen: set[str] = set()
        unique: list[dict] = []
        for task in all_tasks:
            if task["task_key"] in seen:
                continue
            seen.add(task["task_key"])
            unique.append(task)

        # 单页课程把多个附件放在同一个 cardid 下（num=1 直接为空）；
        # 多卡片课程每张顶部 card 都有不同 cardid。不能只看响应页数，
        # 否则个别接口重复返回同一张卡时会被误判成“多卡片”。
        nonempty = [p for p in page_records if p["raw_count"] > 0]
        ordered_cardids: list[str] = []
        for page in nonempty:
            cardid = page["cardid"]
            if cardid and cardid not in ordered_cardids:
                ordered_cardids.append(cardid)
        if ordered_cardids:
            card_count = len(ordered_cardids)
            card_index = {cardid: i for i, cardid in enumerate(ordered_cardids)}
        else:
            card_count = len(nonempty)
            card_index = {}
        layout = "multi" if card_count > 1 else "single"
        for task in unique:
            extra = task.setdefault("extra", {})
            cardid = str(extra.get("cardid") or "")
            extra["layout"] = layout
            extra["card_count"] = card_count
            if cardid and cardid in card_index:
                extra["card_num"] = card_index[cardid]
        return {
            "ok": bool(unique) or parsed_valid,
            "tasks": unique,
            "defaults": defaults,
            "userid": userid or self.user_id(),
            "course_id": course_id,
            "clazz_id": clazz_id,
            "knowledge_id": knowledge_id,
            "layout": layout,
            "card_count": card_count,
            "cards": ordered_cardids,
            # 分页中途失败时 tasks 有内容但不完整，truncated=True 让上层
            # 不要把“部分结果”当全量做删除/校对。
            "truncated": bool(last_error) and bool(unique),
            "error": last_error if (last_error and unique) else
                     ("" if unique or parsed_valid else last_error),
        }

    def _cards_from_studentstudy(self, course_id: str, clazz_id: str,
                                 knowledge_id: str, cpi: str) -> dict | None:
        """兜底：从学生端章节页（studentstudy）抠 mArg。

        `knowledge/cards` 对部分课程（院系定制页/归档课/未解锁章节）只回空壳，
        而浏览器打开章节页时正文里同样带完整的 mArg——同步时就照这个路子再取一次，
        避免整门课「章节 14 章、任务点 0 个」。
        """
        try:
            res = self.client.get(
                f"{MOOC1}/mycourse/studentstudy",
                params={
                    "chapterId": knowledge_id, "courseId": course_id,
                    "clazzid": clazz_id, "cpi": cpi, "mooc2": "1",
                },
            )
        except Exception:
            return None
        if not getattr(res, "ok", False):
            return None
        return self.extract_marg(getattr(res, "text", "") or "")

    @staticmethod
    def extract_marg(html: str) -> dict | None:
        """从 cards 页面里抠出 ``mArg = {…}``（第一个 JSON 形态的匹配）。"""
        match = re.search(r"mArg\s*=\s*\{", html or "")
        if not match:
            return None
        raw = _extract_balanced(html, match.end() - 1)
        if not raw:
            return None
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        return obj if isinstance(obj, dict) else None

    def get_chapter_enc(self, course_id: str, clazz_id: str, knowledge_id: str) -> str:
        """章节 enc —— ``studentstudy`` 不带它只会渲染空白壳页面（实测）。"""
        res = self.client.get(API["knowledge_cards"], params={
            "clazzid": clazz_id, "courseid": course_id, "knowledgeid": knowledge_id,
            "num": 0, "ut": "s", "cpi": "",
            "mooc2": "1", "isMicroCourse": "false", "editorPreview": "0",
        })
        match = re.search(r"var\s+_from\s*=\s*'([^']+)'", res.text or "")
        if not match:
            return ""
        return match.group(1).split("_")[-1].strip()

    def parse_cards(self, data: dict, course_id: str, clazz_id: str, knowledge_id: str) -> dict:
        tasks: list[dict] = []
        defaults = _dig(data, "defaults", default={}) or {}
        userid = str(defaults.get("userid") or self.user_id())
        for att in (_dig(data, "attachments", default=[]) or []):
            task = self._parse_attachment(att, defaults, course_id, clazz_id, knowledge_id, userid)
            if task:
                tasks.append(task)
        return {
            "ok": True,
            "tasks": tasks,
            "defaults": defaults,
            "userid": userid,
            "course_id": course_id,
            "clazz_id": clazz_id,
            "knowledge_id": knowledge_id,
        }

    def _parse_attachment(self, att: dict, defaults: dict, course_id: str,
                          clazz_id: str, knowledge_id: str, userid: str) -> dict | None:
        prop = att.get("property") or {}
        if isinstance(prop, str):
            try:
                prop = json.loads(prop)
            except ValueError:
                prop = {}
        module = str(prop.get("module") or "").lower()
        raw_type = str(att.get("type") or prop.get("type") or module or "").lower()
        book_name = str(prop.get("bookname") or "").strip()
        book_author = str(prop.get("author") or "").strip()
        book_title = " ".join(x for x in (book_name, book_author) if x)
        name = str(
            prop.get("name") or prop.get("title") or book_title
            or att.get("name") or ""
        )
        object_id = str(prop.get("objectid") or att.get("objectid") or "")
        job_id = str(att.get("jobid") or prop.get("jobid") or prop.get("_jobid") or "")
        if not object_id and not job_id:
            return None
        # insertimage 是章节顶部的富文本展示页。没有 job/jobid/jtoken 时
        # 服务端不会把它算成任务点，也不能用 finishJob 完成。把它纳入任务
        # 队列会造成 unknown 重试，并提前阻断同章节真正的视频/文档。
        if (module == "insertimage" and not job_id
                and att.get("job") is None and not att.get("jtoken")):
            return None
        # insertflash（旧 Flash 动画/展示页）没有真实 job 时只是展示内容，不是任务点
        if (module == "insertflash" and not job_id
                and att.get("job") is None and not att.get("jtoken")
                and att.get("has_job") is not True):
            return None

        type_map = {
            "video": TaskType.VIDEO, "audio": TaskType.AUDIO,
            "document": TaskType.DOCUMENT, "insertdoc": TaskType.DOCUMENT,
            "ppt": TaskType.PPT, "pdf": TaskType.DOCUMENT,
            "work": TaskType.QUIZ, "homework": TaskType.HOMEWORK,
            "read": TaskType.READ, "insertbook": TaskType.READ,
            "insertaudio": TaskType.AUDIO, "insertbbs": TaskType.DISCUSSION,
        }
        # 学习通 insertaudio 的 raw_type 仍是 "video"，必须优先按 module 纠正为 audio；
        # insertbbs 讨论单独归为 discussion，不再混进 unknown/其他。
        if module == "insertaudio":
            task_type = TaskType.AUDIO
        elif module == "insertbbs":
            task_type = TaskType.DISCUSSION
        else:
            task_type = type_map.get(raw_type) or type_map.get(module) or TaskType.UNKNOWN
            if task_type is TaskType.UNKNOWN:
                task_type = _guess_type(name, raw_type)

        duration = _as_int(prop.get("duration") or prop.get("videoDuration")
                           or att.get("duration") or att.get("ends"))
        extra = {
            "module": module,
            "raw_type": raw_type,
            "prop_type": str(prop.get("type") or ""),
            "property": prop,
            "otherinfo": att.get("otherInfo") or prop.get("otherinfo") or f"nodeId_{knowledge_id}",
            "jtoken": att.get("jtoken") or "",
            "enc": att.get("enc") or prop.get("enc") or "",
            "mid": att.get("mid") or prop.get("mid") or "",
            "aid": att.get("aid") or "",
            "clipid": str(prop.get("clipid") or ""),
            "userid": userid,
            "course_id": course_id,
            "clazz_id": clazz_id,
            # defaults 里的签名/上报参数（视频上报要用）
            "cardid": str(defaults.get("cardid") or ""),
            "cpi": str(defaults.get("cpi") or ""),
            "ktoken": defaults.get("ktoken") or "",
            "mt_enc": defaults.get("mtEnc") or "",
            "defenc": defaults.get("defenc") or "",
            "report_url": defaults.get("reportUrl") or "",
            "report_interval": _as_int(defaults.get("reportTimeInterval"), 60),
            "attDurationEnc": str(att.get("attDurationEnc") or ""),
            "videoFaceCaptureEnc": str(att.get("videoFaceCaptureEnc") or ""),
            "workid": str(prop.get("workid") or ""),
        }
        # 服务端完成标记：
        #   ① isPassed / isFiled / jobFinish 明确为 true；
        #   ② 旧卡片没有 job 字段时，playTime >= 90% 作为兼容判断。
        #
        # 2026-11-08 实测：不允许拖动进度条的受限视频，合成上报可以写满
        # playTime，但 isPassed=false 且 attachment.job 仍然存在，课程进度
        # 不增加。若此时仍把 playTime 当完成，会自动把任务误标为 done。
        # 因此只要 job 仍存在，播放时长本身就不能覆盖“未完成”状态。
        play_ms = 0
        try:
            play_ms = int(float(att.get("playTime") or 0))
        except (TypeError, ValueError):
            play_ms = 0
        att_dur = 0
        try:
            att_dur = int(float(att.get("attDuration") or duration or 0))
        except (TypeError, ValueError):
            att_dur = 0
        played_enough = att_dur > 0 and play_ms >= att_dur * 900
        # 2026 版章节卡片用 attachment.job 标记真正的“任务点”。
        # 文档附件没有该节点时，PDF 页面本身会返回 hasJobToFinish()=false、
        # checkJobFinish()=true；再调用 /job/document 只会得到
        # “考核点已经完成”的假成功，服务端并不会为它新增完成数。
        has_job = att.get("job") is not None
        extra["has_job"] = has_job
        # 测验/作业的完成**必须**有「交卷」证据（isFiled / jobFinish / submit）。
        # 不能套用通用的 isPassed：isPassed 在「章节任务点已完成」（PPT+视频都做完）
        # 时也会是 true，于是测验题一道没答就被判 done——用户看到的「假作答」。
        # 实测测验卡片常常一个完成字段都不带（prop={}），这种「无从判断」必须
        # 记成 None（未知），既不能当 False（已交的卷子会被反复重开），
        # 也不能当 True（那是假完成）。
        if task_type in (TaskType.QUIZ, TaskType.HOMEWORK):
            has_quiz_field = (
                any(k in att for k in ("isFiled", "jobFinish", "submit"))
                or any(k in prop for k in ("isFiled", "jobFinish", "submit"))
            )
            filed_quiz = (_as_bool(att.get("isFiled"))
                          or _as_bool(att.get("jobFinish"))
                          or _as_bool(att.get("submit"))
                          or _as_bool(prop.get("isFiled"))
                          or _as_bool(prop.get("jobFinish"))
                          or _as_bool(prop.get("submit")))
            explicit_done = filed_quiz
            extra["quiz_filed"] = filed_quiz if has_quiz_field else None
        else:
            explicit_done = (_as_bool(att.get("isPassed")) or
                             _as_bool(att.get("isFiled")) or
                             _as_bool(att.get("jobFinish")))

        return {
            "task_key": f"{job_id or object_id}_{raw_type or 'x'}",
            "task_type": task_type.value,
            "title": name or f"任务点{object_id or job_id}",
            "object_id": object_id,
            "job_id": job_id,
            "knowledge_id": knowledge_id,
            "enc": str(att.get("enc") or prop.get("enc") or ""),
            "duration": float(duration),
            "filed": explicit_done or (not has_job and played_enough),
            "has_job": has_job,
            "play_ms": play_ms,
            "extra": extra,
        }

    @staticmethod
    def task_completion(remote: dict | None) -> bool | None:
        """返回远端任务完成状态：True / False / None（无法判断）。

        ``parse_cards()`` 已把 ``isPassed``、``isFiled``、``jobFinish`` 和有效
        ``playTime`` 聚合成 ``filed``。业务层统一使用这个字段，避免不同页面
        各读一部分标记，导致真实完成的任务被误回滚。
        """
        if not isinstance(remote, dict):
            return None
        # 非任务点**文档**不需要完成上报。这里按“无需完成”处理，避免章节里
        # 还有视频/测验未完成时，把这类附件误判成未完成并无限重试。
        # ⚠️ 测验/作业绝不能进这个短路：它们的 attachment.job 节点缺失时会
        # 在读 filed 之前就返回 True，未作答的测验被静默判成“已交卷”，
        # _precheck 还会把它标 done，一道不答、章节永不完成。
        if (remote.get("task_type") in (
                TaskType.DOCUMENT.value, TaskType.PPT.value)
                and remote.get("has_job") is False):
            return True
        # 测验/作业：卡片没有任何交卷字段时「无从判断」→ None（未知）。
        # 返回 False 会让已交卷的卷子每轮被重开重交；返回 True 就是假完成。
        if remote.get("task_type") in (
                TaskType.QUIZ.value, TaskType.HOMEWORK.value):
            ex = remote.get("extra") or {}
            if "quiz_filed" in ex:
                qf = ex.get("quiz_filed")
                return None if qf is None else bool(qf)
            # 老结构卡片没有 quiz_filed 标记：退回旧语义（信 filed）
            if "filed" in remote:
                return bool(remote.get("filed"))
            return None
        # 视频/音频：卡片 has_job=True 说明该任务点服务端仍挂着未完成（即使 filed/播放进度看似 true），
        # 必须判未完成让 precheck 重新排队，否则会出现「本地 done、章节还差 1 个视频」。
        if remote.get("task_type") in (TaskType.VIDEO.value, TaskType.AUDIO.value):
            if remote.get("has_job") is True:
                return False
        if "filed" in remote:
            return bool(remote.get("filed"))
        prop = (remote.get("extra") or {}).get("property") or {}
        checked = False
        for key in ("isPassed", "isFiled", "jobFinish", "finished", "ispassed"):
            if key not in prop:
                continue
            checked = True
            if _as_bool(prop.get(key)):
                return True
        job = prop.get("job")
        if isinstance(job, dict) and "finished" in job:
            checked = True
            if _as_bool(job.get("finished")):
                return True
        return False if checked else None

    # ============================================================== 服务端进度
    def get_server_progress(self, course_id: str, clazz_id: str) -> dict:
        """从章节页读**服务端认可的**任务点完成数。

        页面里有权威文案（实测）::

            已完成任务点: <span style="color:#00B368">0</span>/111

        以及每个知识点的待完成数（``catalog_points_yi``）。
        这是唯一能证明「学习通到底认不认」的字段——本地把任务标成 done 不算数。
        """
        res = self.client.get(
            f"{MOOC2_ANS}/mooc2-ans/mycourse/studentcourse",
            params={"courseid": course_id, "clazzid": clazz_id,
                    "personid": self.user_id()},
        )
        html = res.text or ""
        done = total = -1
        match = re.search(
            r"已完成任务点[:：]?\s*<span[^>]*>\s*(\d+)\s*</span>\s*/\s*(\d+)", html)
        if match:
            done, total = int(match.group(1)), int(match.group(2))
        pending_by_kid: dict[str, int] = {}
        for m in re.finditer(
                r'id="cur(\d+)"(.{0,1600}?)catalog_points_yi">\s*(\d+)', html, re.S):
            pending_by_kid[m.group(1)] = int(m.group(3))
        # 2026-11 页面不再输出汇总数字和 catalog_points_yi。
        # 完成态改为知识点节点下方的 `.catalog_state.icon_yiwanc`。
        # 未完成的节点通常没有该状态标记，因此至少记录为 1，避免误判完成。
        node_count = 0
        completed_nodes = 0
        starts = list(re.finditer(r'<div class="chapter_item" id="cur(\d+)"', html))
        for i, start in enumerate(starts):
            node_count += 1
            kid = start.group(1)
            end = starts[i + 1].start() if i + 1 < len(starts) else len(html)
            segment = html[start.start():end]
            if "icon_yiwanc" in segment:
                completed_nodes += 1
                pending_by_kid[kid] = 0
            else:
                # 防御：catalog_points_yi 的语义（已完成数/待完成数）未经真实
                # 样张证实。图标扫描可用时以图标为准——无完成图标的节点至少
                # 记 1，即使 catalog_points_yi=0 也不判完成（防整章假完成）。
                current = pending_by_kid.get(kid)
                if not isinstance(current, int) or current <= 0:
                    pending_by_kid[kid] = 1
        # ⚠️ 「已完成任务点 X/Y」才是**任务点**口径，章节的 ✔/⭕ 只是章节级标记。
        # 实测：本课任务点为 0 时页面写 0/0，但章节仍可能带 icon_yiwanc（✔）。
        # 早先我用节点数覆盖 total，结果把「0 个任务点」的课报成 3/14、11/11，
        # 让用户以为还有东西没刷。所以这里**不再覆盖**任务点数字，只额外返回
        # 节点统计给界面参考。
        # 2026-11 起页面不再输出汇总「已完成任务点 X/Y」，只保留章节节点
        # 完成图标。此时用节点统计兜底（调用方仍可据此判断课程是否推进），
        # 但必须用 task_counts_known=False 告诉调用方：done/total 是节点数，
        # 不是任务点数，不能当作任务点总数写入课程进度。
        task_counts_known = bool(match)
        if total < 0 and node_count:
            done, total = completed_nodes, node_count
        return {
            "ok": total >= 0,
            "done": done,
            "total": total,
            "pending_by_kid": pending_by_kid,
            "node_done": completed_nodes,
            "node_total": node_count,
            "task_counts_known": task_counts_known,
            "counts_source": "summary" if task_counts_known else ("nodes" if node_count else "unknown"),
            "len": len(html),
        }

    # ============================================================== 视频元数据
    def get_video_meta(self, object_id: str, course_id: str = "", clazz_id: str = "") -> dict:
        """视频真实时长 / dtoken / 文件大小。

        实测 ``ananas/status/{objectid}?k={fid}&flag=normal`` 返回::

            {"duration": 134, "dtoken": "bf35…", "length": 14228715, ...}

        ⚠️ 必须带 ``Referer``（指向 cards 或 studentstudy），否则直接 403。
        `duration`（秒）是视频进度上报的必需参数，`dtoken` 是上报 URL 的末段。
        """
        if not object_id:
            return {}
        referer = (f"{MOOC1}/mooc-ans/knowledge/cards?clazzid={clazz_id}&courseid={course_id}"
                   if course_id else f"{MOOC1}/mycourse/studentstudy")
        res = self.client.get(f"{MOOC1}/ananas/status/{object_id}",
                              params={"k": self.fid(), "flag": "normal"},
                              headers={"Referer": referer})
        if not res.ok or not isinstance(res.json, dict):
            return {}
        data = res.json
        return {
            "duration": _as_int(data.get("duration")),
            "dtoken": str(data.get("dtoken") or ""),
            "length": _as_int(data.get("length")),
            "thumbnails_enc": str(data.get("thumbnailsEnc") or ""),
            "status": str(data.get("status") or ""),
        }

    # ============================================================== 视频上报
    def report_media(self, *, course_id: str, clazz_id: str, knowledge_id: str,
                     object_id: str, job_id: str, playing_time: float, duration: float,
                     dtoken: str = "", clipid: str = "0", other_info: str = "nodeId_",
                     isdrag: int = 3, userid: str | None = None,
                     cpi: str = "") -> ApiResult:
        """一次播放进度上报。

        ⚠️ URL 是 ``…/multimedia/log/a/{cpi}/{dtoken}``——第一段是 **cpi（课程点 id）**，
        不是 userid（写成 userid 会被网关 403）。cpi 来自 cards 的 defaults.cpi。
        `playing_time` / `duration` 单位为秒，内部转毫秒。
        """
        userid = userid or self.user_id()
        clipid = clipid or "0"
        ms = int(playing_time * 1000)
        dytime = str(int(time.time() * 1000))
        # 改用经真实抓包验证的 media_enc（与 media_report.py 一致）；
        # 旧 build_enc 公式未被验证、曾稳定 403。注意 media_enc 内部按秒转毫秒。
        from .media_report import media_enc
        enc = media_enc(clazz_id, userid, job_id, object_id, playing_time, duration)
        url = f"{API['media_log']}/{cpi or '0'}/{dtoken or '0'}"
        params = {
            "clazzId": clazz_id, "playingTime": ms, "duration": int(duration * 1000),
            "clipid": clipid, "Enc": enc, "objectId": object_id, "otherInfo": other_info,
            "courseid": course_id, "jobid": job_id, "userid": userid, "isdrag": isdrag,
            "view": "pc", "enc": enc, "rt": "0.9", "dtype": "Video", "dytime": dytime,
            "_t": int(time.time() * 1000),
        }
        # 没有 Referer 会被网关直接 403（实测）
        headers = {
            "Referer": (f"{MOOC1}/mycourse/studentstudy?chapterId={knowledge_id}"
                        f"&courseId={course_id}&clazzid={clazz_id}"),
            "X-Requested-With": "XMLHttpRequest",
        }
        return self.client.get(url, params=params, headers=headers)

    def report_doc_read(self, *, course_id: str, clazz_id: str, knowledge_id: str,
                        object_id: str, job_id: str, duration: float = 0,
                        jtoken: str = "", referer: str = "") -> ApiResult:
        """文档/课件类任务点标记完成。

        ⚠️ 文档**不能**用 multimedia/log（那是视频的），发了也不记账。
        真正的接口是 `/mooc-ans/job/document`，靠 attachment 里的 jtoken 签名：

            GET /mooc-ans/job/document?jobid=..&knowledgeid=..&courseid=..
                &clazzid=..&jtoken=<att.jtoken>&checkMicroTopic=true
                &courseEngineInfo=false&_dc=<ts>

        成功返回 {"msg":"考核点已经完成","status":true}。
        """
        url = f"{MOOC1}/mooc-ans/job/document"
        params = {
            "jobid": job_id,
            "knowledgeid": knowledge_id,
            "courseid": course_id,
            "clazzid": clazz_id,
            "jtoken": jtoken,
            "checkMicroTopic": "true",
            "microTopicId": "undefined",
            "courseEngineInfo": "false",
            "_dc": int(time.time() * 1000),
        }
        if not referer:
            referer = f"{MOOC1}/ananas/modules/pdf/index.html"
        return self.client.get(
            url, params=params,
            headers={"Referer": referer,
                     "X-Requested-With": "XMLHttpRequest"})

    def report_book_read(self, *, course_id: str, clazz_id: str,
                         knowledge_id: str, job_id: str, jtoken: str,
                         micro_topic_id: str = "") -> ApiResult:
        """电子书 insertbook 到达末页后的真实完成接口。"""
        url = f"{MOOC1}/mooc-ans/job/book"
        params = {
            "jobid": job_id,
            "knowledgeid": knowledge_id,
            "courseid": course_id,
            "clazzid": clazz_id,
            "jtoken": jtoken,
            "checkMicroTopic": "true",
            "microTopicId": micro_topic_id,
            "courseEngineInfo": "false",
            "_dc": int(time.time() * 1000),
        }
        referer = (
            f"{MOOC1}/mycourse/studentstudy?chapterId={knowledge_id}"
            f"&courseId={course_id}&clazzid={clazz_id}"
        )
        return self.client.get(
            url, params=params,
            headers={"Referer": referer,
                     "X-Requested-With": "XMLHttpRequest"})

    # ============================================================== 测验
    def get_work_questions(self, course_id: str, clazz_id: str, work_id: str,
                           knowledge_id: str = "", job_id: str = "") -> dict:
        """拉章节测验题目。返回 {ok, work_id, questions[], answerwqbid}。"""
        data = {
            "pyramidType": "0", "courseId": course_id, "classId": clazz_id,
            "workId": work_id, "knowledgeId": knowledge_id, "jobId": job_id,
            "userId": self.user_id(),
        }
        res = self.client.post(API["work_questions"], data=data)
        if not res.ok:
            return {"ok": False, "error": res.error or "work_empty", "questions": []}
        payload = res.json if isinstance(res.json, dict) else {}
        questions_raw = []
        for key in ("questions", "questionList", "data"):
            v = payload.get(key)
            if isinstance(v, list) and v:
                questions_raw = v
                break
            if isinstance(v, dict) and isinstance(v.get("questions"), list):
                questions_raw = v["questions"]
                break
        return {
            "ok": bool(questions_raw),
            "questions": [self._parse_question(q) for q in questions_raw
                          if isinstance(q, dict)],
            "answerwqbid": payload.get("answerwqbid") or payload.get("answerWqbid") or "",
            "raw": payload,
        }

    #: 服务端数字题型 → answer.py 认的语义名。_parse_question 以前直接把
    #: "0"/"1"/"3" 当 qtype 往下传，answer.py 按 "single/multi/judge" 匹配，
    #: 多选/判断在 API 兜底链路里一律被当成“单选题”问在线接口 → 答案格式错。
    QTYPE_NAMES = {
        "0": "single", "1": "multi", "2": "fill", "3": "judge", "4": "essay",
        "5": "fill", "6": "essay", "7": "essay", "8": "essay",
    }

    def _parse_question(self, q: dict) -> dict:
        qtype = str(q.get("type") or q.get("questiontype") or "single").lower()
        qtype = self.QTYPE_NAMES.get(qtype, qtype if qtype in
                                     ("single", "multi", "fill", "judge", "essay")
                                     else "single")
        options = []
        for opt in (q.get("options") or []):
            if isinstance(opt, dict):
                # name 可能只是字母标签（"A"），content 才是正文；标签进 options
                # 会让答案匹配全废。优先取长的那个。
                name = str(opt.get("name") or "")
                content = str(opt.get("content") or "")
                text = content if len(content) > len(name) else (name or content)
                options.append(text)
            else:
                options.append(str(opt))
        if not options and q.get("optionA"):
            # ⚠️ 不能过滤空项：中间某选项为空时列表压缩会让答案字母整体错位
            # （D 答案打到 C 选项）。按 A-H 定位，空位留空串。
            options = [str(q.get(f"option{c}") or "") for c in "ABCDEFGH"]
        return {
            "question_id": str(q.get("id") or q.get("questionid") or ""),
            "qtype": qtype,
            "stem": str(q.get("title") or q.get("name") or ""),
            "options": options,
            "raw": q,
        }

    def submit_work(self, *, course_id: str, clazz_id: str, work_id: str,
                    answers: Iterable[dict], answerwqbid: str = "", job_id: str = "",
                    knowledge_id: str = "") -> ApiResult:
        """整卷提交。answers: [{question_id, answer}]。"""
        data = {
            "courseId": course_id, "classId": clazz_id, "workId": work_id,
            "jobId": job_id, "knowledgeId": knowledge_id,
            "userId": self.user_id(), "answerwqbid": answerwqbid,
            "pyramidType": "0", "submitType": "1",
        }
        for i, ans in enumerate(answers):
            data[f"answer{i}"] = ans.get("answer", "")
            data[f"questionId{i}"] = ans.get("question_id", "")
        res = self.client.post(API["work_submit"], data=data)
        return res

    # ============================================================== 签到
    def get_active_list(self, course_id: str, clazz_id: str) -> list[dict]:
        res = self.client.get(f"{MOOC1}/mooc-ans/course/active", params={
            "courseId": course_id, "classId": clazz_id, "userId": self.user_id(),
        })
        return self._parse_active(res.text or "")

    def _parse_active(self, html: str) -> list[dict]:
        out = []
        for m in re.finditer(r"activePrimaryId[\"']?\s*[:=]\s*[\"']?(\d+)", html or ""):
            out.append({"active_id": m.group(1)})
        return out

    def sign_in(self, active_id: str, uid: str | None = None) -> ApiResult:
        return self.client.get(API["active_list"], params={
            "activeId": active_id, "uid": uid or self.user_id(),
            "name": "", "fid": self.fid(), "appType": "0", "clientip": "",
            "useragent": "", "latitude": "-1", "longitude": "-1",
        })


def _course_state(channel: dict) -> str:
    """running / finished / not_started。"""
    if _as_bool(channel.get("isFiled")):
        return "finished"
    if channel.get("isStart") is not None and not _as_bool(channel.get("isStart")):
        return "not_started"
    return "running"
