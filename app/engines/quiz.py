# -*- coding: utf-8 -*-
"""测验自动答题：浏览器拿作业入口 → 字体解码 → AI 答题 → 提交。

流程（每一步都已用真实抓包验证过）
----------------------------------
1. 用 CDP 打开测验章节，从作业 iframe 的 src 里取
   ``workId`` / ``workAnswerId`` / ``enc``（这三个是 ``doHomeWorkNew`` 的通行证）
2. requests 拉 ``work/doHomeWorkNew``，解析出
   ``token(=enc_work)`` / ``totalQuestionNum`` / 每题的 ``qid`` + ``type`` + 选项
3. 页面文本是字体混淆的，用 ``fontdecode`` 还原成中文
4. 逐题问 AI（单选要字母、判断要 true/false、简答要文本）
5. POST ``work/addStudentWorkNewWeb`` 提交，读回分数

答案格式（实测）::

    单选 type=0   answer{id}=C
    多选 type=1   answer{id}=A,B       （未亲测，按常见形式）
    判断 type=3   answer{id}=false|true
    简答 type=4   answer{id}=<p>文本</p>
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import json
import random
import re
import subprocess
import tempfile
import time
from pathlib import Path

from ..core.bus import emit_log

MODULE = "quiz"

MON = "https://mooc1.chaoxing.com/mooc-ans"

TYPE_NAMES = {0: "单选题", 1: "多选题", 2: "填空题", 3: "判断题", 4: "简答题"}
TYPE_SOURCES = {
    0: "single", 1: "multi", 2: "fill", 3: "judge", 4: "essay",
}
SOURCE_LABELS = {
    "ai": "AI",
    "local": "本地题库",
    "online": "在线接口",
    "daxue": "大学搜题酱",
}
#: 题干标记 → 服务端 answertype。
#: ⚠️ 填空题在服务端是 **2**（不是 5）：实测页面里
#: `<input name="answertype406197383" value="2">`，且同一题还有
#: `tiankongsize406197383=5` 表示 5 个空。之前按「5」提交，
#: 服务端直接回「无效的提交，参数异常！」/「作业提交失败！」把整份作业废掉。
LABEL_TO_TYPE = {"单选题": 0, "多选题": 1, "填空题": 2, "判断题": 3, "简答题": 4}

#: 判断题答案的同义词表：AI/题库可能回「√/是/y」等任意真值写法，
#: 提交前统一归一成 true/false，映射不上宁可拒绝提交也不蒙。
_JUDGE_TRUE = {"true", "t", "yes", "y", "1", "对", "正确", "是", "√", "v", "a"}
_JUDGE_FALSE = {"false", "f", "no", "n", "0", "错", "错误", "否", "×", "x", "b"}


class QuizAborted(Exception):
    """用户点了「全部停止」，中断答题流程。"""


def _strip_tags(html: str) -> str:
    text = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&")
    text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    return re.sub(r"[ \t]+", " ", text).strip()


def split_fill_answer(ans: str, expect: int = 0) -> list[str] | None:
    """填空题答案拆分：返回每空文本；无答案返回 None。

    先按强语义分隔符（；;、换行）切，**不切千分位逗号**（“1,000”是一个空）；
    段数与页面 tiankongsize 不符时逐级放宽分隔符再切。仍不符则**自适应对齐到
    标称空数**（多的并进末空、少的补空），不再拒绝——空数与页面 tiankongsize
    不一致服务端会回「无效的提交，参数异常！」整卷作废，宁可个别空填不满也要
    对齐空数把卷交上去（此前一遇空数不符就返回 None，整道题提交失败）。
    """
    text = (ans or "").strip()
    if not text:
        return None
    if expect <= 0:
        # 空数未知：按弱切拆，拆不出来就整段一空
        parts = [x.strip() for x in re.split(r"[；;、\n]", text) if x.strip()]
        return parts or [text]
    if expect == 1:
        # 单空：整段就是一空，不再切（答案里含；, 也属于这一空）
        return [text]
    # 多空：依次尝试越来越宽的分隔符，命中 expect 就用
    for pattern in (r"[；;、\n]", r"[；;、,，\n]", r"[；;、,，\s\n]+"):
        parts = [x.strip() for x in re.split(pattern, text) if x.strip()]
        if len(parts) == expect:
            return parts
    # 空数仍不符：自适应对齐到 expect（保证提交成功，别触发「参数异常」）
    parts = [x.strip() for x in re.split(r"[；;、,，\n]", text) if x.strip()] or [text]
    if len(parts) > expect:
        parts = parts[:expect - 1] + [" ".join(parts[expect - 1:])]
    elif len(parts) < expect:
        parts = parts + [""] * (expect - len(parts))
    return parts


def map_choice_answer(q: dict, answer: str, multi: bool = False) -> str:
    """把字母或选项正文稳健映射为服务端要求的 A-H 字母。

    支持三类答案：纯字母（A / AC / A,C / A、B）、带前缀字母（A. /(A)/ 选项A /
    答案是A）、以及用选项正文匹配。**选项解析失败（choices 为空）时也认字母答案**，
    否则题库直接给的 "A" 会被判「无法映射」导致整卷拒交。
    """
    from ..core.textutil import normalize, strip_option_prefix

    raw = str(answer or "").strip()
    if not raw:
        return ""
    choices = q.get("options") or {}
    valid = {str(k).upper() for k in choices} or set("ABCDEFGH")

    compact = re.sub(r"[\s,，、/;；|]+", "", raw).upper()
    if compact and all(c in "ABCDEFGH" for c in compact):
        letters = sorted(set(compact))
        if choices:
            letters = [c for c in letters if c in valid]
        if multi:
            return "".join(letters)
        return letters[0] if len(letters) == 1 else ""
    match = re.match(
        r"^(?:正确|答案|选项|选|是|为|[\s（(【\[）)】\]、.．:：:])*([A-Ha-h])",
        raw)
    if match:
        letter = match.group(1).upper()
        if letter in valid or not choices:
            return letter

    target = normalize(raw)
    if not target:
        return ""
    exact: list[str] = []
    contains: list[str] = []
    for letter, body in sorted(choices.items()):
        body_text = normalize(body)
        body_stripped = normalize(strip_option_prefix(str(body)))
        if target in (body_text, body_stripped):
            exact.append(str(letter).upper())
        elif body_stripped and (target in body_stripped or body_stripped in target):
            contains.append(str(letter).upper())
    found = exact or contains
    if multi:
        return "".join(sorted(set(found)))
    if len(set(found)) == 1:
        return found[0]
    if found:
        # 单选多命中：取正文最长的那个（最具体），不再整卷拒绝
        return max(found, key=lambda L: len(normalize(str(choices.get(L, "")))))
    return ""


def allowed_missing(total: int, kind: str = "") -> int:
    """允许留空的题数。

    旧逻辑是「答案占比 <95% 整卷不交」：17 题答 16 题 = 94.1%，为了 1 道题
    把 16 道正确答案全部作废，非常不划算。改成**至少允许留空 1 题**（或 5%，
    取大者）；含上传/作图题的卷子放宽到「只要答出一题就交」。
    """
    if kind == "unsupported":
        return max(1, total)
    return max(1, int(total * 0.05))


class QuizSolver:
    def __init__(self, session, account_id: int | None = None, gate=None,
                 config: dict[str, str] | None = None):
        self.session = session
        self.account_id = account_id or getattr(session, "account_id", None)
        self.uid = getattr(session, "uid", "")
        self.config = dict(config or {})
        #: PauseGate —— 每到一个耗时步骤就查一次，让「全部停止」能立刻生效
        self.gate = gate

    def _cfg(self, key: str, default: str = "") -> str:
        if key in self.config:
            return str(self.config.get(key, default) or default)
        try:
            from ..core.repo import ConfigRepo

            return str(ConfigRepo.get(key, default) or default)
        except Exception:
            return default

    # ---------------------------------------------------------- 停止检查
    def _check_stop(self) -> None:
        """被叫停就抛 TaskAborted，让上层干净地收尾。"""
        if self.gate is not None and not self.gate.wait():
            raise QuizAborted("用户停止")

    def _nap(self, seconds: float) -> None:
        """分段睡眠，期间随时响应「全部停止」。

        答题链路里最长的等待是开浏览器 + 等页面加载（十几秒），
        直接 time.sleep 的话点停止要干等半分钟才有反应。
        """
        end = time.time() + seconds
        while True:
            self._check_stop()
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(1.5, left))

    # ---------------------------------------------------------- 入口
    def solve(self, course: dict, task: dict) -> dict:
        """返回 {'ok':bool, 'skipped':bool, 'detail':str}"""
        self._check_stop()
        entry = self._entry_from_browser(course, task)
        if not entry:
            return {"ok": False, "detail": "拿不到作业入口（workId/enc）"}
        if not str(entry.get("workId") or "").strip():
            # 有 entry 但缺 workId：后面 entry["workId"] 直接 KeyError，
            # 白跑一次浏览器启动后还要靠上层兜底转接口模式。
            return {"ok": False, "detail": "作业入口缺少 workId，转接口模式"}

        # 重定向到「查看已批阅题目」页 = 这份作业早就交过并被批阅了，
        # 直接记完成，别再去提交（服务端会回「已批阅，不允许重复提交」）。
        if entry.get("reviewed"):
            return {"ok": True, "detail": "作业已批阅，视为完成"}

        self._check_stop()
        emit_log("INFO", MODULE,
                 f"作业入口：workId={entry['workId']} answerId={entry.get('workAnswerId')}",
                 self.account_id)

        page = self._fetch_work_page(course, task, entry)
        if not page:
            return {"ok": False, "detail": "作业页拉取失败"}
        if page.startswith("HTTP_ERROR_"):
            # 403/404：作业未发布或已截止，直接跳过，别转接口模式白等
            return {"ok": False, "skipped": True,
                    "detail": f"作业不可访问（{page.split('_')[-1]}）"}

        # 已经交过的作业别再交一次（学习通不允许重复提交，硬交会报错或被记异常）
        state = self._submitted_state(page)
        if state:
            emit_log("INFO", MODULE, f"作业已提交过（{state}），跳过", self.account_id)
            return {"ok": False, "skipped": True, "detail": f"已提交：{state}"}

        # 含作图/上传类题目时**不再整卷放弃**：能文字作答的题目照常作答并提交，
        # 那几道必须上传文件/画图的留空。用户要求：只要提交能接受文字描述，
        # 就把文字描述交上去，别因为个别题型让整份作业一道不交。
        kind = self._work_kind(page)
        if kind == "unsupported":
            emit_log("WARN", MODULE,
                     f"「{task.get('title', '')}」含需上传/作图的题，跳过那几题，其余照常作答并提交",
                     self.account_id)

        self._check_stop()
        from .fontdecode import build_map, extract_font

        mapping = build_map(extract_font(page), account_id=self.account_id)
        questions = self._parse_questions(page, mapping)
        if not questions:
            # 教师还没出题（在线测试页显示「教师未创建完成该测验」）：页面本来就没题，
            # 不是解析 bug——明确标记，别当故障反复排查。
            if "未创建完成" in (page or "") or "教师未创建" in (page or ""):
                emit_log("INFO", MODULE,
                         f"测验未创建完成（教师还没出题），暂无可作答内容："
                         f"{str(task.get('title'))[:26]}", self.account_id)
                return {"ok": False, "skipped": True,
                        "detail": "测验未创建完成（教师还没出题）"}
            # 解析到 0 题：看 question / qtid 处的原始结构，判断题目是静态 HTML
            # 还是 JS 动态渲染（在线测试/考试页常是 JS 生成，静态解析读不到）。
            pg = page or ""

            def _ctx(needle: str) -> str:
                i = pg.lower().find(needle.lower())
                return repr(pg[max(0, i - 50):i + 170]) if i >= 0 else "（无）"

            emit_log("WARN", MODULE,
                     f"没解析到题目：{len(pg)} 字节；question处={_ctx('question')}；"
                     f"qtid处={_ctx('qtid')}", self.account_id)
            return {"ok": False, "skipped": True, "detail": "没解析到题目"}
        expected = self._expected_question_count(page)
        if expected and len(questions) < expected:
            emit_log(
                "ERROR", MODULE,
                f"题目完整性校验失败：页面标称 {expected} 题，只解析到 "
                f"{len(questions)} 题，拒绝提交漏题答卷",
                self.account_id,
            )
            return {
                "ok": False,
                "detail": f"漏题保护：解析 {len(questions)}/{expected} 题，未提交",
            }
        emit_log("INFO", MODULE, f"解析到 {len(questions)} 道题："
                 + ", ".join(TYPE_NAMES.get(q["type"], str(q["type"])) for q in questions),
                 self.account_id)

        order = self._answer_order(self.config)
        if not order:
            return {"ok": False, "skipped": True,
                    "detail": "未启用任何答题来源"}
        emit_log(
            "INFO", MODULE,
            "答题来源：" + " → ".join(SOURCE_LABELS.get(x, x) for x in order),
            self.account_id,
        )

        self._check_stop()
        # AI 纠错是独立开关，默认关闭；开启后即使不参与答题来源也会在作答前
        # 额外调用一次 AI 还原字体混淆的形近错字（未配置 API Key 时自动跳过）。
        if self._ai_correct_enabled():
            questions = self._restore_text(questions)

        self._check_stop()
        answers = self._solve_by_sources(questions, order)
        if not answers:
            return {"ok": False, "detail": "所选答题来源未给出答案"}
        missing = [q for q in questions
                   if not str(answers.get(q["qid"]) or "").strip()]
        if missing:
            answered = len(questions) - len(missing)
            # 留空容忍度见 allowed_missing()：至少允许 1 题，
            # 别再为了 1 道题把整卷正确答案全部作废。
            allowed = allowed_missing(len(questions), kind)
            if answered <= 0 or len(missing) > allowed:
                return {
                    "ok": False,
                    "detail": (
                        f"所选答题来源只给出 {answered}/{len(questions)} 道答案"
                        f"（缺口 {len(missing)} 题 > 允许 {allowed} 题），未提交"
                    ),
                }
            emit_log("WARN", MODULE,
                     f"答案不全（{answered}/{len(questions)}，缺 {len(missing)} 题，"
                     f"允许 {allowed} 题）→ 留空照常提交；"
                     f"缺答案：{' | '.join(str(q.get('stem') or '')[:24] for q in missing[:3])}",
                     self.account_id)

        self._check_stop()
        return self._submit(course, task, entry, page, questions, answers)

    @staticmethod
    def _answer_order(config: dict[str, str] | None = None) -> list[str]:
        from ..core.repo import ConfigRepo
        from .answer import answer_source_order

        return answer_source_order(
            dict(config) if config is not None else ConfigRepo.load_all())

    @staticmethod
    def _accept_answer(q: dict, ans: str) -> str:
        """把来源答案规范化成**可直接提交**的形式；不可用返回 ""。

        ⚠️ 单选/多选的答案必须在**本题选项**上映射得出来才算数。以前不校验，
        题库命中一条格式不匹配的记录（例如简答的长文本、填空的 `A # B`）后，
        答案被原样收下，提交时整卷报「答案无法映射到选项」而拒交——
        用户看到的就是「本地题库作答 4 题，然后整卷不交」。
        """
        text = str(ans or "").strip()
        if not text:
            return ""
        qtype = int(q.get("type") or 0)
        if qtype == 1:
            return map_choice_answer(q, text, multi=True)
        if qtype == 0:
            return map_choice_answer(q, text, multi=False)
        if qtype == 3:
            low = text.lower()
            if low in _JUDGE_TRUE:
                return "true"
            if low in _JUDGE_FALSE:
                return "false"
            return ""
        return text

    def _solve_by_sources(self, questions: list[dict],
                          order: list[str]) -> dict[str, str]:
        from ..core.textutil import normalize_answer
        from .answer import AnswerEngine

        answers: dict[str, str] = {}
        pending = list(questions)
        engine = AnswerEngine(self.config, self.session)
        try:
            for mode in order:
                if not pending:
                    break
                if mode == "ai":
                    got = {}
                    for q, ans in (self._solve_with_ai(pending) or {}).items():
                        # AI 也会答出「选项正文/多余标点」，同样先过映射校验
                        target = next((x for x in pending if x["qid"] == q), None)
                        if target is None:
                            continue
                        ok = self._accept_answer(target, ans)
                        if ok:
                            got[q] = ok
                    answers.update(got)
                elif mode == "local":
                    got = {}
                    for q in pending:
                        options = [
                            body for _letter, body in sorted(q.get("options", {}).items())
                        ]
                        hit = engine.solve_local(
                            q["stem"], options, TYPE_SOURCES.get(q["type"], ""))
                        if hit:
                            ans = normalize_answer(hit.answer, options)
                            ans = self._accept_answer(q, ans)
                            if ans:
                                got[q["qid"]] = ans
                    answers.update(got)
                elif mode == "online":
                    # 填空题(2)/简答题(4) 默认也交给在线搜题优先作答：
                    # 主观题没有唯一标准答案，在线未命中时继续走 AI。
                    # 如只想跳过某一类，可在 answer.online_skip_types 填入 2/4。
                    raw_skip = self._cfg("answer.online_skip_types")
                    skip_types = {
                        int(x) for x in raw_skip.replace("，", ",").split(",")
                        if x.strip().lstrip("-").isdigit()
                    }
                    got = {}
                    for q in pending:
                        if int(q.get("type") or 0) in skip_types:
                            continue
                        options = [
                            body for _letter, body in sorted(q.get("options", {}).items())
                        ]
                        hit = engine.solve_online(
                            q["stem"], options,
                            TYPE_SOURCES.get(q["type"], ""))
                        if hit:
                            ans = normalize_answer(hit.answer, options)
                            ans = self._accept_answer(q, ans)
                            if ans:
                                got[q["qid"]] = ans
                    answers.update(got)
                elif mode == "daxue":
                    # 大学搜题酱是独立来源：通用在线接口没答出来的题，
                    # 在这里再试一遍（带登录 cookie，命中率高得多）。
                    got = {}
                    for q in pending:
                        options = [
                            body for _letter, body in sorted(q.get("options", {}).items())
                        ]
                        hit = engine.solve_daxue(
                            q["stem"], options, TYPE_SOURCES.get(q["type"], ""))
                        if hit:
                            ans = normalize_answer(hit.answer, options)
                            ans = self._accept_answer(q, ans)
                            if ans:
                                got[q["qid"]] = ans
                    answers.update(got)
                else:
                    continue
                if got:
                    emit_log(
                        "INFO", MODULE,
                        f"{SOURCE_LABELS.get(mode, mode)} 作答 {len(got)} 题",
                        self.account_id,
                    )
                else:
                    # 来源给 0 题时必须留痕：以前什么都不打，日志里看起来像
                    # 「本地 16 题 → 直接整卷不交」，完全看不出在线接口没答出来。
                    emit_log(
                        "INFO", MODULE,
                        f"{SOURCE_LABELS.get(mode, mode)} 未给出新答案"
                        f"（仍有 {len(pending)} 题待答）",
                        self.account_id,
                    )
                pending = [q for q in questions if q["qid"] not in answers]
        finally:
            engine.close()
        return answers

    # ---------------------------------------------------------- 状态判断
    @staticmethod
    def _submitted_state(html: str) -> str:
        """作业页里判断是否已交卷，返回描述（空串表示没交过）。"""
        # <input id="stuStatus" value="3">  /  stuStatus = "3"
        for pat in (r'stuStatus["\'][^>]*value=["\'](\d+)',
                    r'stuStatus\s*[=:]\s*["\']?(\d+)'):
            m = re.search(pat, html)
            if m and m.group(1) not in ("0", "1", "2"):
                return f"stuStatus={m.group(1)}"
        m = re.search(r"name=[\"']submit[\"'][^>]*value=[\"']true[\"']", html, re.I)
        if m:
            return "submit=true"
        if re.search(r"isFiled\s*[=:]\s*[\"']?1", html):
            return "isFiled=1"
        # ⚠️ 只在**去掉 <script>/<style> 的正文**里找文案。doHomeWorkNew 的
        # 原始 HTML 含内联 JS 模板（alert("提交成功") 之类），在原始 HTML 上做
        # 包含匹配会把没交卷的作业误判成“已提交”，再被 FINAL_SKIP 永久固化。
        text = re.sub(r"<script\b[^>]*>.*?</script>", " ", html,
                      flags=re.I | re.S)
        text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
        if re.search(r"已提交|已交卷|提交成功", text) and "未提交" not in text:
            return "页面提示已提交"
        return ""

    @staticmethod
    def _work_kind(html: str) -> str:
        """识别作业里有没有真的无法作答的题型（上传附件 / 作图 / 录音）。

        ⚠️ 不要把 qtype 6/7 算进来：学习通里 6=论述、7=计算，本模块的
        ``QTYPE_NAMES`` 自己就把它们当 essay 处理。以前这里匹配 6|7，
        导致整份只含论述/计算题的作业被判「含不支持作答的题型」直接跳过，
        用户看到的就是「作业答不了」。
        """
        if re.search(r"name=[\"']fileUpload|type=[\"']file[\"']|上传附件|录音题", html):
            return "unsupported"
        if re.search(r"作图题|画图题|qtype=[\"']?9\b", html):
            return "unsupported"
        return "normal"

    # ---------------------------------------------------------- 浏览器取入口
    def _entry_from_browser(self, course: dict, task: dict) -> dict:
        from ..browser.cdp_runner import (
            CDP,
            browser_launch_args,
            browser_launch_candidates,
            browser_path,
            release_port,
            terminate_process_tree,
        )

        kid = str(task.get("knowledge_id") or "")
        enc = self.session.api.get_chapter_enc(
            course["course_id"], course["clazz_id"], kid)
        url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
               f"chapterId={kid}&courseId={course['course_id']}"
               f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
               f"&enc={enc}&mooc2=1")
        # 端口必须真实空闲：固定区间随机数会与残留/并发的浏览器实例撞车，
        # attach 连到别人的浏览器就会把本账号 Cookie 灌进去（串号）。
        # 优先用 cdp_runner 的进程内端口注册表（避免与视频浏览器撞车），
        # 拿不到时退回 socket 实测空闲端口。
        cdp = None
        port = 0
        prof = ""
        proc = None
        last_err = ""
        # 浏览器启动/CDP attach 失败是**基础设施**问题，不是「这道题答不了」。
        # 旧代码只试一次，失败就抛给上层 → 上层转接口模式 → 接口没题目 → 整卷
        # 算「跳过」。用户日志里连续 13 条「没有可用的 CDP 页面目标」，就是这么来的。
        # 现在换新端口/新 profile 重试一次，并把退出码写进日志便于定位。
        # 候选浏览器：随包 Chromium 优先，起不来（杀软拦 / 只绑 IPv6 / 超时）时第二次
        # 换系统 Edge 兜底——否则整台机器所有测验都会连环跳过。
        try:
            _candidates = browser_launch_candidates()
        except Exception:
            _candidates = [browser_path()]
        for attempt in (1, 2):
            _exe = _candidates[min(attempt - 1, len(_candidates) - 1)]
            # 端口必须真实空闲：固定区间随机数会与残留/并发的浏览器实例撞车，
            # attach 连到别人的浏览器就会把本账号 Cookie 灌进去（串号）。
            # 优先用 cdp_runner 的进程内端口注册表（避免与视频浏览器撞车），
            # 拿不到时退回 socket 实测空闲端口。
            try:
                from ..browser.cdp_runner import pick_free_port

                port = pick_free_port()
            except Exception:
                import socket

                with socket.socket() as _s:
                    _s.bind(("127.0.0.1", 0))
                    port = _s.getsockname()[1]
            # profile 建在程序的 temp 目录里（启动时清空），用完就删；
            # 用 tempfile.mkdtemp 会落在系统 TEMP——打包后那就是 exe 同级目录，
            # 几十个 cxquiz_* 会堆在 dist 里。
            prof = ""
            try:
                from .. import paths as _paths
                import uuid

                _paths.TEMP_DIR.mkdir(parents=True, exist_ok=True)
                d = _paths.TEMP_DIR / f"cxquiz_{uuid.uuid4().hex[:8]}"
                d.mkdir(parents=True, exist_ok=True)
                prof = str(d)
            except Exception:
                prof = tempfile.mkdtemp(prefix="cxquiz_")
            kwargs = {}
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                kwargs["creationflags"] = 0x08000000
            try:
                proc = subprocess.Popen(
                    browser_launch_args(_exe, port, prof),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, **kwargs)
            except Exception as exc:
                emit_log("ERROR", MODULE, f"测验浏览器启动失败：{exc}", self.account_id)
                self._cleanup_quiz_browser(None, port, prof)
                return {}
            try:
                self._check_stop()
                cdp = CDP(port)
                cdp.attach(timeout=40)
                break
            except QuizAborted:
                self._cleanup_quiz_browser(proc, port, prof)
                raise
            except Exception as exc:
                exit_code = proc.poll()
                _diag = getattr(locals().get("cdp"), "last_diag", "")
                last_err = (f"{exc}（端口 {port}，浏览器 exit={exit_code}，"
                            f"候选={_exe.rsplit(chr(92), 1)[-1]}，"
                            f"探测：{_diag or '无'}）")
                emit_log("WARN", MODULE,
                         f"测验浏览器连接失败（第 {attempt}/2 次）：{last_err}",
                         self.account_id)
                self._cleanup_quiz_browser(proc, port, prof)
                cdp = None
                proc = None
                continue
        if cdp is None:
            emit_log("ERROR", MODULE,
                     f"测验浏览器连续 2 次连不上，本题放弃（下轮重试）：{last_err}",
                     self.account_id)
            return {}
        try:
            self._nap(3)
            for k, v in (self.session.cookies() or {}).items():
                try:
                    cdp.call("Network.setCookie", name=str(k), value=str(v),
                             domain=".chaoxing.com", path="/")
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True); continue
            self._check_stop()
            cdp.call("Page.navigate", url=url)
            self._nap(16)
            self._check_stop()
            # ⚠️ 多卡片章节必须先切到「作业所在的那张卡」。
            # 新版课程把同一知识点拆成多张卡（num=0 视频 / num=1 作业 …），
            # studentstudy 默认只加载 num=0，页面上根本没有作业 iframe，
            # 于是「work iframe not found」→ 转接口 → 接口无数据 → 整题算跳过。
            # 实测幸福心理学 33 个测验全栽在这里。
            cardid = str((task.get("extra") or {}).get("cardid") or "")
            if cardid:
                _pick = r"""
(function(){
  const cardid = %CARDID%;
  const lis = Array.from(document.querySelectorAll('#prev_tab .prev_ul li'));
  if (!lis.length) return JSON.stringify({ok:true, mode:'single', tabs:0});
  const li = lis.find(x => String(x.getAttribute('cardid') || '') === cardid);
  if (!li) return JSON.stringify({ok:false, mode:'multi', tabs:lis.length,
      cardid:cardid, have:lis.map(x => String(x.getAttribute('cardid') || ''))});
  const active = li.classList.contains('active');
  if (!active) { try { li.click(); } catch (e) {} }
  return JSON.stringify({ok:true, mode:'multi', tabs:lis.length,
      active:active, text:String(li.innerText || '').replace(/\s+/g,' ').trim().slice(0,30)});
})()
""".replace("%CARDID%", json.dumps(cardid))
                try:
                    picked = json.loads(cdp.evaluate(_pick) or "{}")
                except Exception:
                    picked = {}
                if picked.get("ok") and picked.get("tabs") and not picked.get("active"):
                    emit_log("INFO", MODULE,
                             f"已切换到任务卡 {picked.get('text') or cardid[:12]}"
                             f"（共 {picked.get('tabs')} 张）", self.account_id)
                    self._nap(6)          # 等目标卡片的 iframe 加载
                elif picked and not picked.get("ok"):
                    emit_log("WARN", MODULE,
                             f"没找到 cardid={cardid[:12]} 对应的任务卡，"
                             f"页面卡片={str(picked.get('have'))[:120]}", self.account_id)
                elif picked.get("tabs"):
                    emit_log("DEBUG", MODULE,
                             f"已在目标任务卡：{picked.get('text') or cardid[:12]}",
                             self.account_id)
            # 按 jobid 精确匹配目标作业的 iframe。
            # ⚠️ 一个章节可能有多个作业（2.2 就是「任务1.2」+「2.2测试更新」两个），
            # 而 cards 页面里作业初始只是 .ans-module 卡片，点开才创建 api/work iframe。
            # 只取「第一个含 api/work 的 iframe」会永远拿到同一个（用户报的
            # 「2.2 有两个答题只答第一个」就是这个原因）。所以先点目标卡片。
            ex0 = task.get("extra") or {}
            want_job = str(ex0.get("workid") or "")
            _click = r"""
(function(){
  const wantJob = %WANTJOB%;
  if (!wantJob) return 'no jobid';
  let hit = '';
  function tryClick(doc, depth) {
    if (depth > 5 || hit) return;
    // 作业是 <iframe class="ans-module ans-work-module" module="work"
    //              data='{"workid":"...","title":"..."}'>，src 为空（懒加载）。
    // 必须滚到可见位置再点一下，它才会去请求 api/work。
    let frames = [];
    // 2026-11 作业卡片的 class/module 可能为空，只能靠 data.workid
    // 或已加载 iframe 的 src/jobid 精确识别。
    try { frames = doc.querySelectorAll('iframe'); } catch (e) { frames = []; }
    for (const f of frames) {
      const d = f.getAttribute('data') || '';
      const src = f.getAttribute('src') || '';
      let live = '';
      try { live = f.contentWindow.location.href || ''; } catch (e) {}
      const both = d + ' ' + src + ' ' + live;
      if (both.indexOf(wantJob) < 0) continue;
      try { f.scrollIntoView({block: 'center'}); } catch (e) {}
      if (src.indexOf('api/work') >= 0 || live.indexOf('doHomeWorkNew') >= 0) {
        hit = 'already: ' + (d.slice(0, 80) || src.slice(0, 80));
        return;
      }
      try {
        const r = f.getBoundingClientRect();
        const ev = new MouseEvent('click', {bubbles: true, cancelable: true,
                                            clientX: r.left + r.width/2,
                                            clientY: r.top + r.height/2});
        f.dispatchEvent(ev);
        if (f.parentElement) f.parentElement.dispatchEvent(ev);
      } catch (e) {}
      let title = '';
      try { title = JSON.parse(d).title || ''; } catch (e) {}
      hit = 'clicked: ' + (title || d.slice(0, 40));
      return;
    }
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        tryClick(d, depth + 1);
        if (hit) return;
      }
    } catch (e) {}
  }
  tryClick(document, 0);
  let count = 0;
  function countFrames(doc, depth) {
    if (!doc || depth > 5) return;
    try { count += doc.querySelectorAll('iframe').length; } catch (e) {}
    try {
      doc.querySelectorAll('iframe').forEach(f => {
        let d = null; try { d = f.contentDocument; } catch (e) {}
        if (d) countFrames(d, depth + 1);
      });
    } catch (e) {}
  }
  countFrames(document, 0);
  return hit || ('work iframe not found (' + count + ' iframes)');
})()
""".replace("%WANTJOB%", json.dumps(want_job))
            clicked = str(cdp.evaluate(_click) or "")
            emit_log("INFO", MODULE, f"作业卡片：{clicked[:80]}", self.account_id)
            if clicked.startswith("clicked"):
                self._nap(8)   # 等 iframe 加载 api/work
            _js = r"""
(function(){
  const wantJob = %WANTJOB%;
  let first = '';     // 兜底
  let exact = '';     // 精确匹配目标作业
  // 关键：iframe 加载完 api/work 后会被 302 到 doHomeWorkNew，
  // 真实 workId / workAnswerId / enc / ktoken 在 **重定向后** 的地址里。
  // 只看 getAttribute('src') 拿到的是原始的 api/work?workId=jobid 形式，
  // 用它去请求 doHomeWorkNew 会 403（用户手点却能进，就是这么来的）。
  function realUrl(f, rawSrc) {
    let live = '';
    try { live = f.contentWindow.location.href || ''; } catch (e) { live = ''; }
    return live && live.indexOf('http') === 0 ? live : rawSrc;
  }
  function scan(doc, depth) {
    if (depth > 4) return;
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) { return; }
    for (const f of frames) {
      const raw = f.getAttribute('src') || '';
      const live = realUrl(f, raw);
      const both = raw + ' ' + live;
      const isWork = both.indexOf('api/work') >= 0 || both.indexOf('doHomeWorkNew') >= 0;
      if (isWork) {
        if (!first) first = live;
        if (wantJob && both.indexOf(wantJob) >= 0) { exact = live; return; }
      }
      try { const d = f.contentDocument; if (d) scan(d, depth + 1); } catch (e) {}
      if (exact) return;
    }
  }
  scan(document, 0);
  return exact || (wantJob ? '' : first);
})()
""".replace("%WANTJOB%", json.dumps(want_job))
            src = ""
            for _ in range(6):
                src = str(cdp.evaluate(_js) or "")
                if src:
                    break
                self._nap(2)
            if not src:
                emit_log("WARN", MODULE,
                         f"未找到与 jobid={want_job[:16]}… 精确匹配的作业 iframe",
                         self.account_id)
                return {}
            # 跟随 302，从最终 URL 里取真实的 workId / workAnswerId / enc
            if src.startswith("/"):
                src = "https://mooc1.chaoxing.com" + src
            final = src
            try:
                r = self.session.client.get(
                    src, headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
                final = getattr(r, "url", "") or src
                if not final or final == src:
                    # 有些情况是前端跳转，正文里带 Location
                    m = re.search(r'(doHomeWorkNew\?[^"\'\s]+)', r.text or "")
                    if m:
                        final = "https://mooc1.chaoxing.com/mooc-ans/work/" + m.group(1)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            out: dict[str, str] = {}
            # 记下浏览器实际打开的 URL（含重定向后）：在线测试类作业自拼参数
            # 容易缺 enc/cpi 等导致服务端回 909B 空页，_fetch_work_page 直取它更稳。
            out["_url"] = final or src
            for key in ("workId", "workAnswerId", "enc", "oldWorkId"):
                # re.I：有些作业（在线测试/考试）URL 参数大小写不同（workid/workId），
                # 大小写敏感会漏提取 → 误报「作业入口缺少 workId」。
                m = re.search(rf"[?&]{key}=([^&\"'\s]+)", final, re.I)
                if m:
                    out[key] = m.group(1)
            # 重定向到 selectWorkQuestionYiPiYue = 已批阅，只能看不能答。
            # 这种作业其实是**完成状态**（用户手动做过），标出来让上层记 done。
            if "selectWorkQuestionYiPiYue" in final:
                out["reviewed"] = "1"
                emit_log("INFO", MODULE,
                         f"作业已批阅（重定向到查看页）：{str(task.get('title'))[:26]}",
                         self.account_id)
            if "workId" not in out:
                # 退回用 iframe 原始参数
                for key in ("workId", "workAnswerId", "enc", "oldWorkId"):
                    m = re.search(rf"[?&]{key}=([^&\"'\s]+)", src, re.I)
                    if m:
                        out[key] = m.group(1)
            # 「在线测试/考试」类作业 URL 只带 oldWorkId、不带数字 workId
            # （doHomeWorkNew?...&oldWorkId=xxx）。这种情况用 oldWorkId 兜底当
            # workId，并把 oldWorkId 记进 entry 让 _fetch/_submit 用它（不是 jobid）。
            if not str(out.get("workId") or "").strip() and str(out.get("oldWorkId") or "").strip():
                out["workId"] = out["oldWorkId"]
                out["workId_from_old"] = "1"
            if not str(out.get("workId") or "").strip():
                # 提取不到 workId：记下 URL 便于定位这类作业的真实地址格式
                emit_log("WARN", MODULE,
                         f"作业入口 workId 提取失败：final={final[:140]} | src={src[:140]}",
                         self.account_id)
            return out
        finally:
            if cdp is not None:
                try:
                    cdp.close()
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)
            self._cleanup_quiz_browser(proc, port, prof)

    @staticmethod
    def _cleanup_quiz_browser(proc, port: int, prof: str) -> None:
        """杀掉测验浏览器、释放端口、删掉临时 profile（全部容忍失败）。"""
        from ..browser.cdp_runner import release_port, terminate_process_tree

        if proc is not None:
            try:
                terminate_process_tree(proc)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        if port:
            try:
                release_port(port)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        if prof:
            try:
                import shutil

                shutil.rmtree(prof, ignore_errors=True)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    # ---------------------------------------------------------- 拉作业页
    def _fetch_work_page(self, course: dict, task: dict, entry: dict) -> str:
        ex = task.get("extra") or {}
        if isinstance(ex, str):
            try:
                ex = json.loads(ex)
            except ValueError:
                ex = {}
        # 在线测试/考试类作业（workId 来自 oldWorkId 兜底）：直接取浏览器实际打开的
        # URL 拉页，保证与浏览器一致（自拼参数缺 enc/cpi 等时服务端回 909B 空页）。
        if entry.get("workId_from_old") and entry.get("_url"):
            try:
                r = self.session.client.get(
                    entry["_url"],
                    headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
                text = r.text or ""
                emit_log("DEBUG", MODULE,
                         f"作业页(直取URL) {r.status} {len(text)} 字节", self.account_id)
                return text if r.status == 200 and len(text) > 1000 else ""
            except Exception as exc:
                emit_log("WARN", MODULE, f"拉作业页(直取URL)异常：{str(exc)[:60]}",
                         self.account_id)
                return ""
        params = {
            "courseId": course["course_id"],
            "workAnswerId": entry.get("workAnswerId", ""),
            "api": "1", "knowledgeid": task.get("knowledge_id"),
            "classId": course["clazz_id"],
            # 优先用作业入口 URL 里的 oldWorkId（在线测试类作业的 work 引用），
            # 否则退回任务 extra 的 jobid。
            "oldWorkId": entry.get("oldWorkId") or ex.get("workid") or "",
            "jobid": f"work-{ex.get('workid') or ''}",
            "type": "", "isphone": "false", "submit": "false",
            "enc": entry.get("enc", ""), "cpi": ex.get("cpi") or "",
            "mooc2": "1", "skipHeader": "true",
            "originJobId": f"work-{ex.get('workid') or ''}",
            "fromType": "", "wMicroNodeId": "0",
        }
        # 在线测试/考试类作业：URL 只带 oldWorkId、无数字 workId。这时**不能硬塞
        # workId**（塞了 hash 服务端会因 workId 非法返回空页 909B），靠 oldWorkId 定位。
        if not entry.get("workId_from_old"):
            params["workId"] = entry["workId"]
        try:
            r = self.session.client.get(
                f"{MON}/work/doHomeWorkNew", params=params,
                headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
        except Exception as exc:
            emit_log("WARN", MODULE, f"拉作业页异常：{str(exc)[:60]}", self.account_id)
            return ""
        text = r.text or ""
        if r.status in (403, 404):
            # 403 有两种可能，必须分开处理：
            #   ① 真的没发布/已截止 —— 谁都打不开
            #   ② **已经交过卷** —— 学习通不允许再编辑，submit=false 就回 403，
            #      但用 submit=true 能打开「我的作答」详情页（页面会带 stuStatus）
            # 之前一律当「不可访问」跳过，结果用户明明考了 100 分的作业
            # （2.2测试更新）被记成 skipped，章节清单显示 ✗。
            params["submit"] = "true"
            try:
                r2 = self.session.client.get(
                    f"{MON}/work/doHomeWorkNew", params=params,
                    headers={"Referer": "https://mooc1.chaoxing.com/ananas/modules/work/index.html"})
            except Exception:
                r2 = None
            if r2 is not None and r2.status == 200 and len(r2.text or "") > 1000:
                emit_log("INFO", MODULE,
                         f"作业已交卷（submit=true 能看详情）："
                         f"{str(task.get('title'))[:28]}", self.account_id)
                return r2.text
            emit_log("INFO", MODULE,
                     f"作业不可访问（HTTP {r.status}，通常是未发布或已截止）："
                     f"{str(task.get('title'))[:28]}", self.account_id)
            return "HTTP_ERROR_403" if r.status == 403 else "HTTP_ERROR_404"
        emit_log("DEBUG", MODULE, f"作业页 {r.status} {len(text)} 字节", self.account_id)
        if r.status == 200 and len(text) > 1000:
            return text
        # 页太小：记正文片段便于定位（在线测试/考试类可能回错误页/登录页）
        if text:
            emit_log("WARN", MODULE,
                     f"作业页内容异常（{len(text)} 字节）：{text[:200]}", self.account_id)
        return ""

    # ---------------------------------------------------------- 解析题目
    @staticmethod
    def _expected_question_count(html: str) -> int:
        """汇总所有题型标题里的“共 N 题”，用于提交前漏题检查。"""
        counts = []
        for block in re.findall(
                r'<h3[^>]*class=["\'][^"\']*newTestType[^"\']*["\'][^>]*>'
                r'(.*?)</h3>', html or "", re.S | re.I):
            m = re.search(r"共\s*(\d+)\s*题", block)
            if m:
                counts.append(int(m.group(1)))
        return sum(counts)

    def _parse_questions(self, html: str, mapping: dict) -> list[dict]:
        from .fontdecode import decode

        questions: list[dict] = []
        # 每道题一个带 id="question{N}" 的容器。按题目 id 切分（而非 class），
        # 兼容「在线测试/考试」页不同的 class 名/属性顺序；id 分隔符 _/- 也兼容。
        for block in re.split(r'(?=<[^>]*\bid="question[-_]?\d+")', html):
            m_q = re.search(r'id="question[-_]?(\d+)"', block)
            if not m_q:
                continue
            qid = m_q.group(1)

            m_type = re.search(r'qtype="(\d+)"', block)
            qtype_attr = int(m_type.group(1)) if m_type else None
            qtype = qtype_attr if qtype_attr is not None else 0
            # 题干：font-cxsecret fontLabel 那个 div
            stem = ""
            m_stem = re.search(
                r'class="[^"]*font-cxsecret[^"]*fontLabel[^"]*"[^>]*>(.*?)</div>\s*</div>',
                block, re.S)
            if not m_stem:
                m_stem = re.search(r'class="[^"]*fontLabel[^"]*"[^>]*>(.*?)</div>', block, re.S)
            if m_stem:
                stem = _strip_tags(m_stem.group(1))
            # 剥题号必须要求编号分隔符（. 、 ) 等）：否则「2的倒数是多少」
            # 会被削成「的倒数是多少」，整条答题链路被喂坏文本。
            stem = re.sub(r"^\s*\d+\s*[\.\、,，:：)）]\s*", "",
                          decode(stem, mapping)).strip()

            # 题型判定优先级：
            #   ① li 上的 qtype 属性最可信（前端提交时用的就是它，决定服务端怎么解析答案）
            #   ② 其次看题干里的【XX题】
            # 教训：有的题题干写【单选题】但 li 是 qtype="1"（多选），
            # 按题干判断会让 AI 只给一个字母，服务端判答案非法 → 整份作业提交失败。
            label = re.search(r"【\s*(单选题|多选题|判断题|简答题|填空题|其他题)\s*】", stem)
            if label:
                qtype = LABEL_TO_TYPE.get(label.group(1), qtype)
                stem = stem.replace(label.group(0), "", 1).strip()
                # li 有明确 qtype 且与题干冲突时，以 li 为准
                if qtype_attr in (0, 1) and qtype in (0, 1) and qtype_attr != qtype:
                    qtype = qtype_attr
            # 页面里写明了 answertype 就用它（最可靠，服务端提交就认这个）
            m_at = re.search(rf'name="answertype{qid}"[^>]*value="(\d+)"', block)
            if m_at:
                qtype = int(m_at.group(1))

            # 填空题空数：页面 JS 里有 `tiankongsize{qid}=5` 这类声明（docstring
            # 前文的踩坑记录）。提交的 $$ 段数必须和它一致，否则服务端回
            # 「无效的提交，参数异常！」整卷作废。全代码此前无人解析它。
            blank_count = 0
            m_bc = re.search(rf"tiankongsize{qid}\s*=\s*(\d+)", block) or \
                re.search(rf"tiankongsize{qid}[^0-9]*(\d+)", block)
            if m_bc:
                blank_count = int(m_bc.group(1))

            # 选项：li 的 aria-label 形如「A 创新就…选择」
            options: dict[str, str] = {}
            for m in re.finditer(
                    r'<li[^>]*qtype="\d+"[^>]*aria-label=["\']([^"\']+)["\']', block):
                raw = m.group(1).strip()
                if len(raw) < 2:
                    continue
                letter = raw[0].strip().upper()
                body = raw[1:].strip()
                if body.endswith("选择"):
                    body = body[:-2].strip()
                if letter.isalpha():
                    options[letter] = decode(body, mapping)
            # 兜底：跨度 num_option 只给字母，正文在后面的 <a>
            if not options:
                for m in re.finditer(
                        r'<span class="num_option[^"]*"[^>]*data="([A-Z])"[^>]*>\s*[A-Z]\s*</span>'
                        r'(.*?)</li>', block, re.S):
                    options[m.group(1)] = decode(_strip_tags(m.group(2)), mapping)

            questions.append({"qid": qid, "type": qtype, "stem": stem,
                              "options": options, "blank_count": blank_count})
        return questions

    # ---------------------------------------------------------- AI 纠错
    def _ai_correct_enabled(self) -> bool:
        """是否开启 AI 纠错；默认关闭，只有显式配置为真值才调用。"""
        return str(self._cfg("answer.ai_correct", "0") or "").strip().lower() in (
            "1", "true", "yes", "on")

    def _restore_text(self, questions: list[dict]) -> list[dict]:
        """让 AI 按语义还原被形近字污染的文字。

        字体混淆解码（fontdecode）能拿到 70% 左右的字，剩下的「呈/是」「款/数」
        「邓/知」这类形近字在像素层面根本分不开。但它们在句子里一眼就能认出，
        所以把整段文字交给 AI 还原一遍，比继续抠像素有效得多。
        """
        from .ai import ask, ask_json

        key = self._cfg("answer.ai_key")
        if not key:
            return questions

        lines = []
        for i, q in enumerate(questions, 1):
            lines.append(f'{{"no":{i},"stem":{q["stem"]!r},'
                         f'"options":{ {k: v for k, v in q["options"].items()} !r}}}')
        prompt = (
            "下面是从网页抓取的测验题目。原网页用了字体混淆，部分汉字被替换成了"
            "形近或形似的字（例如「肉」实际是「的」，「帚」是「是」，「邓」是「知」，"
            "「款」是「数」，「亭」是「哪」，「卿」是「哪」）。\n"
            "请根据上下文把每道题的题干和选项还原成通顺正确的中文，"
            "不要改变题型和选项字母。\n"
            "输出 JSON 数组，每项形如 "
            '{"no":1,"stem":"还原后的题干","options":{"A":"还原后的A","B":"..."}}。\n\n'
            + "\n".join(lines)
        )
        model = self._cfg("answer.ai_model", "deepseek-flash")
        data = ask_json(prompt, key, timeout=90, account_id=self.account_id, model=model)
        items = data if isinstance(data, list) else []
        if not items:
            emit_log("DEBUG", MODULE, "AI 纠错没返回，沿用原文本", self.account_id)
            return questions

        fixed = {q["qid"]: dict(q) for q in questions}
        changed = 0
        for item in items:
            try:
                no = int(item.get("no"))
            except (TypeError, ValueError):
                continue
            if not (1 <= no <= len(questions)):
                continue
            q = questions[no - 1]
            stem = (item.get("stem") or "").strip()
            if stem and stem != q["stem"]:
                fixed[q["qid"]]["stem"] = stem
                changed += 1
            opts = item.get("options") or {}
            if isinstance(opts, dict):
                new_opts = dict(q["options"])
                for letter, body in opts.items():
                    if str(letter).upper() in new_opts and body:
                        new_opts[str(letter).upper()] = str(body).strip()
                fixed[q["qid"]]["options"] = new_opts
        emit_log("INFO", MODULE, f"AI 纠错：{changed}/{len(questions)} 道题文本已还原",
                 self.account_id)
        return [fixed[q["qid"]] for q in questions]

    # ---------------------------------------------------------- AI 答题
    def _solve_with_ai(self, questions: list[dict]) -> dict:
        from .ai import ask, ask_json

        key = self._cfg("answer.ai_key")
        if not key:
            emit_log("WARN", MODULE, "配置里没有 AI key（answer.ai_key）", self.account_id)
            return {}

        model = self._cfg("answer.ai_model", "deepseek-flash")
        answers: dict[str, str] = {}

        def solve_batch(batch: list[dict]) -> None:
            lines = []
            for i, q in enumerate(batch, 1):
                tname = TYPE_NAMES.get(q["type"], "题目")
                lines.append(f"{i}. [{tname}] {q['stem']}")
                for letter, body in sorted(q["options"].items()):
                    lines.append(f"   {letter}. {body}")
            prompt = (
                "下面是课程测验的题目（文本可能有形近错字，请容错理解）。\n"
                "请逐题给出答案，输出 JSON 数组，每项形如 "
                '{"no":1,"answer":"C"}。规则：\n'
                "- 单选题 answer 只填一个字母，如 \"C\"\n"
                "- 多选题 answer 填字母用逗号连接，如 \"A,C\"\n"
                "- 判断题 answer 只填 true 或 false\n"
                "- 简答题 answer 填 20~80 字的中文答案\n\n"
                + "\n".join(lines)
            )
            data = ask_json(prompt, key, account_id=self.account_id, model=model)
            items = data if isinstance(data, list) else (
                data.get("answers") or [] if isinstance(data, dict) else [])
            for item in items:
                try:
                    no = int(item.get("no"))
                    ans = str(item.get("answer", "")).strip()
                except (TypeError, ValueError, AttributeError):
                    continue
                if not (1 <= no <= len(batch)):
                    continue
                q = batch[no - 1]
                if q.get("type") == 3:
                    low = ans.lower()
                    ans = ("true" if low in _JUDGE_TRUE
                           else "false" if low in _JUDGE_FALSE else "")
                if ans:
                    answers[q["qid"]] = ans

        def solve_single(q: dict) -> None:
            tname = TYPE_NAMES.get(q["type"], "题目")
            lines = [f"[{tname}] {q['stem']}"]
            for letter, body in sorted(q["options"].items()):
                lines.append(f"{letter}. {body}")
            if q["type"] in (0, 1):
                rule = "只输出一个正确选项字母；多选题可输出多个字母，如 AC"
            elif q["type"] == 3:
                rule = "只输出 true 或 false"
            else:
                rule = "只输出答案内容，不要解释"
            raw = ask("\n".join(lines) + "\n" + rule, key,
                      account_id=self.account_id, model=model)
            upper = raw.upper()
            if q["type"] == 0:
                m = re.search(r"[A-H]", upper)
                ans = m.group(0) if m else ""
            elif q["type"] == 1:
                ans = "".join(sorted(set(re.findall(r"[A-H]", upper))))
            elif q["type"] == 3:
                low = raw.strip().lower()
                ans = "true" if low in _JUDGE_TRUE else (
                    "false" if low in _JUDGE_FALSE else "")
            else:
                ans = raw.strip()
            if ans:
                answers[q["qid"]] = ans

        # 一次输出 20+ 道题会被 2000 token 上限截断，导致整个 JSON 无法解析。
        # 小批调用后再逐个补漏，既降低截断概率，也能定位真正答不出的题。
        batch_size = 6
        for start in range(0, len(questions), batch_size):
            batch = questions[start:start + batch_size]
            emit_log("DEBUG", MODULE,
                     f"AI 批次 {start // batch_size + 1}/"
                     f"{(len(questions) + batch_size - 1) // batch_size}"
                     f"（{len(batch)} 题）", self.account_id)
            solve_batch(batch)
            missing = [q for q in batch if q["qid"] not in answers]
            for q in missing:
                solve_batch([q])
            for q in [x for x in batch if x["qid"] not in answers]:
                solve_single(q)

        emit_log("INFO", MODULE, f"AI 给出 {len(answers)}/{len(questions)} 道答案",
                 self.account_id)

        # ⭐ 把 AI 的答案回写本地题库（source="ai"）。
        # 以前这里什么都不存，于是同一批题每考一次就全额付一次费。
        # 存进 bank 后下次同题会被 local 来源命中（answer.mode 默认
        # local,online,ai），AI 只在真正没见过的题上花钱。回写失败只记 WARN，
        # 不影响本次答卷。
        try:
            from ..core.repo import BankRepo
            from ..core.textutil import normalize

            saved = 0
            for q in questions:
                ans = str(answers.get(q["qid"]) or "").strip()
                if not ans:
                    continue
                stem = str(q.get("stem") or "")
                clean = normalize(stem)
                if not clean:
                    continue
                opts = [body for _letter, body
                        in sorted((q.get("options") or {}).items())]
                BankRepo.add(
                    qtype=TYPE_SOURCES.get(q["type"], "single"),
                    stem_raw=stem,
                    stem_clean=clean,
                    options=opts,
                    answer=ans,
                    source="ai",
                )
                saved += 1
            if saved:
                emit_log("INFO", MODULE,
                         f"AI 答案已存入本地题库 {saved} 条（下次同题免费）",
                         self.account_id)
        except Exception as exc:
            emit_log("WARN", MODULE, f"AI 答案回写题库失败：{str(exc)[:80]}",
                     self.account_id)

        return answers

    # ---------------------------------------------------------- 提交
    def _submit(self, course, task, entry, page, questions, answers) -> dict:
        ex = task.get("extra") or {}
        if isinstance(ex, str):
            try:
                ex = json.loads(ex)
            except ValueError:
                ex = {}

        def field(name: str, default: str = "") -> str:
            m = re.search(rf'name=["\']{name}["\'][^>]*value=["\']([^"\']*)["\']', page)
            return m.group(1) if m else default

        def choice_answer(q: dict, answer: str, multi: bool = False) -> str:
            # 复用模块级实现（便于单测）；选项解析失败时也认字母答案
            return map_choice_answer(q, answer, multi)

        # 与 _work_kind 的「不支持作答」判定保持一致：qtype 6/7/9（作图/上传/
        # 录音）不按主观题提交，整卷跳过，防止把垃圾答案交上去。
        # 6/7 是论述/计算题，按主观题提交；只有 9（作图/上传/录音）整卷跳过。
        bad_types = [q for q in questions if q.get("type") == 9]
        if bad_types:
            return {"ok": False, "skipped": True,
                    "detail": "含不支持作答的题型（作图/上传/录音），未提交"}

        token = field("enc_work") or field("token")
        total_q = field("totalQuestionNum")
        full_score = field("fullScore", "100.0")
        answer_id = field("workAnswerId") or field("answerId") or entry.get("workAnswerId", "")
        random_options = field("randomOptions", "false")
        work_times_enc = field("workTimesEnc")
        input_code = field("inputCode")
        if not token or not total_q:
            return {"ok": False, "detail": "作业页缺 token/totalQuestionNum"}

        # 组装答案字段
        data: list[tuple[str, str]] = [
            ("pyFlag", ""),
            ("courseId", course["course_id"]),
            ("classId", course["clazz_id"]),
            ("api", "1"),
            ("workAnswerId", answer_id),
            ("answerId", answer_id),
            ("totalQuestionNum", total_q),
            ("fullScore", full_score),
            ("knowledgeid", str(task.get("knowledge_id") or "")),
            ("oldSchoolId", ""),
            ("oldWorkId", entry.get("oldWorkId") or ex.get("workid") or ""),
            ("jobid", f"work-{ex.get('workid') or ''}"),
            ("workRelationId", entry["workId"]),
            ("enc", ""),
            ("enc_work", token),
            ("userId", self.uid),
            ("cpi", ex.get("cpi") or ""),
            ("workTimesEnc", work_times_enc),
            ("randomOptions", random_options),
            ("isAccessibleCustomFid", "0"),
            ("inputCode", input_code),
        ]
        unmapped: list[str] = []
        for q in questions:
            qid = q["qid"]
            ans = answers.get(qid, "")
            if not ans:
                # 缺答案的题留空提交（0 分也比整卷放弃 + 章节卡住划算）。
                # 留空不进 unmapped——不再因缺答案整卷拒绝，只留真正的
                # 映射失败（填空空数不符/判断映射不上/选项映射不上）在 unmapped。
                blank = ""
                if q["type"] == 2:
                    expect = int(q.get("blank_count") or 0)
                    blank = "$$".join([""] * max(1, expect))
                elif q["type"] in (4, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19):
                    blank = "<p></p>"
                data.append((f"answer{qid}", blank))
                data.append((f"answertype{qid}", str(q["type"])))
                continue
            if q["type"] == 2:
                # 填空题：每空一个富文本编辑器，填入内容按 $$ 连起来提交。
                # 空数必须与页面 tiankongsize{qid} 一致，否则服务端
                # 「无效的提交，参数异常！」整卷作废（见 docstring 踩坑记录）。
                expect = int(q.get("blank_count") or 0)
                parts = split_fill_answer(ans, expect)
                if parts is None:
                    unmapped.append(f"{qid}(填空空数不符,标称{expect})")
                    continue
                ans = "$$".join(parts) if parts else ans.strip()
                emit_log("DEBUG", MODULE,
                         f"填空题 qid={qid}（type=2）-> {ans[:60]!r}", self.account_id)
            elif q["type"] in (4, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19):
                # 简答/其它/编程/论述/阅读理解等主观题：都用富文本 <p> 包裹。
                # type=8 实测是「编程题」（页面写【其它】编写一段程序），
                # 之前没有分支会落到「单选」的字母提取逻辑上 → 答案变成 "A"，
                # 或者被当成空答案跳过，导致「3 道题只交了 1 道」。
                # （type=9 与 _work_kind 统一为不支持，已在上方整卷跳过。）
                ans = f"<p>{ans}</p>"
            elif q["type"] == 3:
                low = ans.strip().lower()
                if low in _JUDGE_TRUE:
                    ans = "true"
                elif low in _JUDGE_FALSE:
                    ans = "false"
                else:
                    unmapped.append(qid)
                    continue
            elif q["type"] == 1:
                # 多选：字母**直接拼接**，不加分隔符。
                # 依据页面 addMultipleChoice()：
                #   choiceContent = choiceContent + $(this).attr("data");
                #   $("#answer" + qid).val(choiceContent);
                # 也就是 "ABC"。之前用 "A,B" 会被服务端判格式非法 → 整份作业提交失败。
                letters = choice_answer(q, ans, multi=True)
                if not letters:
                    unmapped.append(qid)
                    continue
                ans = letters
            else:
                # 单选：只允许一个字母。AI 有时会把单选当多选答成 A,B,C，
                # 服务端会判答案非法直接返回「作业提交失败！」，整份作业全废。
                # ⚠️ 映射不上时**不再盲填 A**（旧逻辑 or "A" 会把字体解码污染的
                # 答案蒙成 A 提交并记完成），按漏题处理拒绝本次提交。
                mapped = choice_answer(q, ans, multi=False)
                if not mapped:
                    unmapped.append(qid)
                    continue
                ans = mapped
            data.append((f"answer{qid}", ans))
            data.append((f"answertype{qid}", str(q["type"])))
        if unmapped:
            return {"ok": False,
                    "detail": f"答案无法映射到选项（qid {','.join(unmapped[:6])}），"
                              "未提交，等下次重试"}
        data.append(("answerwqbid", "".join(f"{q['qid']}," for q in questions)))

        qs = {
            "_classId": course["clazz_id"],
            "courseid": course["course_id"],
            "token": token,
            "totalQuestionNum": total_q,
            "workid": entry["workId"],
            "cpi": ex.get("cpi") or "",
            "jobid": f"work-{ex.get('workid') or ''}",
            "knowledgeid": str(task.get("knowledge_id") or ""),
            "testmooc2": "1",
            "originJobId": f"work-{ex.get('workid') or ''}",
            "wMicroNodeId": "0", "ua": "pc", "formType": "post", "saveStatus": "1",
            # 无验证码时页面 getEnc() 返回空值；随机伪造 pos 会被服务端
            # 判为无效参数（实测 code-2）。
            "pos": "",
            "version": "1",
        }
        url = f"{MON}/work/addStudentWorkNewWeb"
        try:
            r = self.session.client.post(
                url, params=qs, data=data,
                headers={
                    "Referer": f"{MON}/work/doHomeWorkNew",
                    "X-Requested-With": "XMLHttpRequest",
                    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                })
        except Exception as exc:
            return {"ok": False, "detail": f"提交异常：{str(exc)[:70]}"}

        text = (r.text or "").strip()
        emit_log("INFO", MODULE, f"提交返回 {r.status}: {text[:200]}", self.account_id)
        score = ""
        try:
            js = json.loads(text)
        except ValueError:
            js = None
        if isinstance(js, dict):
            score = str(js.get("score") or js.get("totalScore") or "")

        # 「已批阅，不允许重复提交」= 这份作业之前已经交过并被老师批阅了
        # （用户手动作答过）。这不是失败，也不是跳过——它就是**完成状态**，
        # 返回 ok=True 让上层把任务标成 done（否则章节清单会一直显示 ✗）。
        # ⚠️ 否定语境优先：「提交失败/不允许提交/尚未提交」里也含「提交」
        # 字样，子串匹配必须先排除否定文案，否则失败被当成已交卷。
        negative = ("失败", "不允许提交", "尚未提交", "未提交", "异常", "错误")
        if not any(neg in text for neg in negative):
            for hint in ("不允许重复提交", "已批阅", "已经提交", "已提交"):
                if hint in text:
                    emit_log("INFO", MODULE,
                             f"作业已交卷并被批阅，视为已完成：{hint}", self.account_id)
                    return {"ok": True, "score": score,
                            "detail": f"已批阅（{hint}），无需重复提交"}

        # 成功判定优先看结构化字段：{"success":false} 这类失败回包含 "success"
        # 子串，旧的子串匹配会误判成功（靠 _confirm_remote_settled 兜底不应是常态）。
        ok = False
        if isinstance(js, dict):
            for key in ("success", "result", "status"):
                if key in js:
                    ok = str(js[key]).lower() in ("true", "1", "success")
                    break
            else:
                # 没有任何已知字段但 HTTP 200 且带回分数，按成功处理
                ok = bool(score)
        else:
            # 非 JSON 页只认明确的成功字样，且必须不在否定语境里；
            # 旧判定 `"true" in text.lower()` 会在任意含 true 的脚本页误判。
            low = text.lower()
            ok = (r.status == 200
                  and not any(neg in text for neg in negative)
                  and ("success" in low or re.search(r"\btrue\b", low) is not None))
        return {"ok": ok and r.status == 200, "score": score, "detail": text[:300]}
