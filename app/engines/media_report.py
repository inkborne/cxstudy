# -*- coding: utf-8 -*-
"""秒刷：直接按学习通的签名规则发进度上报，不播视频。

签名从 ``videojs-ext.min.js`` 里还原出来的（混淆变量已对照）：

    enc = md5("[clazzId][userid][jobid][objectId][playingTime*1000][d_yHJ!$pdA~5][duration*1000][b1_b2]")

其中 ``d_yHJ!$pdA~5`` 是前端硬编码的盐，``b1_b2`` 是 ``0_{duration}``。
用 10 条真实抓包样本验证，**10/10 全部命中**。

注意：部分课时允许页面拖动，但服务端不认可 ``isdrag=4`` 的直接完成包。
此时服务端会把 ``playTime`` 写成 100%，持续返回 ``isPassed=false``，同时保留
``attachment.job``。这类课时必须交给真实播放器连续播放，不能只看页面是否能拖。

用法::

    from app.engines.media_report import MediaReporter
    r = MediaReporter(session)
    r.report_course_task(course, task)
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import time

from ..core.bus import emit_log

MODULE = "speed"

#: 前端硬编码的盐（来自 videojs-ext.min.js）
SALT = "d_yHJ!$pdA~5"

#: 每条包覆盖多少秒的观看时长（30 秒一条）
STEP = 30

#: 两条上报之间的间隔（秒）。包之间几乎不停——限流靠的是「总量控制」，
#: 不是单看间隔；把整段拆开慢慢发反而更容易被判定为异常节奏。
DELAY = (0.08, 0.22)

#: 一个视频的包全发完之后，停一次（1~3 秒），再进下一个任务。
#: 用户要求：「播放视频只停顿一次，1~3 秒左右」。
TAIL_PAUSE = (1.0, 3.0)

#: 两个**视频/任务**之间的停顿（秒）
VIDEO_GAP = (1.0, 3.0)


class RiskBlocked(Exception):
    """学习通判定操作异常（403/404/9100/验证码页），必须立刻停手。"""


class NotPassed(Exception):
    """HTTP 请求成功，但服务端没有把 isPassed 置真。

    常见原因是服务端不认可直接跳到末尾的完成包。调用方应停止继续发包；
    是否回退页面由独立开关 ``study.speed_fallback_page`` 决定。
    """

    def __init__(self, message: str = "", status: int = 0):
        super().__init__(message)
        self.status = int(status or 0)


def media_enc(clazz_id, userid, jobid, object_id, playing_time, duration) -> str:
    """按前端规则算 multimedia/log 的 enc。"""
    playing_ms = int(float(playing_time) * 1000)
    duration_ms = int(float(duration) * 1000)
    raw = (f"[{clazz_id}][{userid}][{jobid}][{object_id}]"
           f"[{playing_ms}][{SALT}][{duration_ms}][0_{int(float(duration))}]")
    return hashlib.md5(raw.encode()).hexdigest()


def att_duration_enc(duration) -> str:
    """attDurationEnc —— 同一公式只留时长（服务端不校验也照发）。"""
    ms = int(float(duration) * 1000)
    return hashlib.md5(f"[{ms}][{SALT}]".encode()).hexdigest()


class MediaReporter:
    """把一门课/一个任务点的进度用 HTTP 直接推上去。"""

    def __init__(self, session, config: dict[str, str] | None = None):
        self.session = session
        self.account_id = getattr(session, "account_id", None)
        self.uid = getattr(session, "uid", "")
        if config is not None:
            self.config = dict(config)
        else:
            try:
                from ..core.repo import ConfigRepo

                self.config = ConfigRepo.load_all()
            except Exception:
                self.config = {}

    # ---------------------------------------------------------- 单任务
    def report_task(self, course: dict, task: dict, on_progress=None,
                    force_refresh: bool = False) -> bool:
        api = self.session.api
        course_id = str(course.get("course_id") or "")
        clazz_id = str(course.get("clazz_id") or "")
        kid = str(task.get("knowledge_id") or "")
        object_id = str(task.get("object_id") or task.get("objectid") or "")

        try:
            meta = api.get_video_meta(object_id, course_id, clazz_id) or {}
        except Exception as exc:
            emit_log("WARN", MODULE, f"取视频元信息失败：{str(exc)[:80]}", self.account_id)
            meta = {}
        duration = float(meta.get("duration") or task.get("duration") or 0)
        dtoken = str(meta.get("dtoken") or "")
        # cards 里那份 dtoken 才是上报要用的（ananas/status 返回的往往对不上）
        _ex0 = task.get("extra") if isinstance(task.get("extra"), dict) else {}
        if _ex0.get("dtoken"):
            dtoken = str(_ex0["dtoken"])
        if duration <= 0 or not dtoken:
            emit_log("WARN", MODULE, "视频时长或 dtoken 缺失，跳过", self.account_id)
            return False

        # jobid 从 job_id 或 task_key（形如 "1513211717486276_video"）里取
        jobid = str(task.get("job_id") or "")
        if not jobid:
            jobid = str(task.get("task_key") or "").split("_")[0]

        extra = task.get("extra") or {}
        if isinstance(extra, str):
            try:
                extra = json.loads(extra)
            except (ValueError, TypeError):
                extra = {}
        if not isinstance(extra, dict):
            extra = {}
        # 签名材料三件套：otherInfo / attDurationEnc / videoFaceCaptureEnc。
        # videoFaceCaptureEnc 只在开了人脸抓拍的课程里有值，且每次播放会话
        # 都可能变化；otherInfo 里内嵌了 attachment 的 enc。
        #
        # ⚠️ 只有**本地缺必需字段**时才回读 cards。以前是无条件每次都读，
        # 于是每个视频变成 2 条请求（52 个视频多 52 条），对限流不利。
        # 签名齐备时直接用本地缓存，正常路径仍是 1 条请求。
        remote = None
        need_refresh = bool(
            force_refresh
            or not (extra.get("otherinfo") and extra.get("attDurationEnc"))
        )
        if need_refresh:
            try:
                cards = api.get_cards(
                    course_id, clazz_id, kid, num=0,
                    cpi=str(course.get("cpi") or ""))
                remote = next((
                    x for x in (cards.get("tasks") or [])
                    if str(x.get("job_id") or "") == str(task.get("job_id") or "")
                ), None)
                fresh = (remote or {}).get("extra") or {}
                for key in ("dtoken", "otherinfo", "attDurationEnc",
                            "videoFaceCaptureEnc", "cpi", "enc",
                            "report_url", "userid"):
                    if fresh.get(key):
                        extra[key] = fresh[key]
                if fresh.get("enc"):
                    task["enc"] = fresh["enc"]
                # 缓存服务端完成判断三要素，供“签名齐备走快路径”时防重复发包
                # （快路径不回读 cards，以前 remote 恒为 None，防重复判断被短路）。
                if remote is not None:
                    extra["cached_play_ms"] = remote.get("play_ms")
                    extra["cached_has_job"] = remote.get("has_job")
                    extra["cached_filed"] = remote.get("filed")
                emit_log("DEBUG", MODULE,
                         ("已按 403 响应刷新视频签名："
                          if force_refresh else "本地缺签名，已回读 cards 补齐：")
                         + f"{task.get('title', '')[:24]}",
                         self.account_id)
            except Exception as exc:
                emit_log("WARN", MODULE,
                         f"读取视频当前签名失败：{str(exc)[:70]}", self.account_id)
        if remote is not None and extra.get("dtoken"):
            dtoken = str(extra["dtoken"])
        # 服务端已经写满 playTime，但 job 仍存在，说明上一轮单包已经被
        # 播放器/课时权限拒绝。重复发送不会再让 isPassed 变真，只会增加
        # 网关 403 概率。该判断完全基于服务端卡片，不依赖本地 done 状态。
        # 快路径（签名齐备、不回读 cards）时用上次缓存的三要素兜底，
        # 否则 remote=None 会让这段防重复判断被整体短路。
        if remote is None:
            remote = {
                "play_ms": extra.get("cached_play_ms"),
                "has_job": extra.get("cached_has_job"),
                "filed": extra.get("cached_filed"),
            }
        try:
            remote_play_ms = int(float((remote or {}).get("play_ms") or 0))
        except (TypeError, ValueError):
            remote_play_ms = 0
        if (remote and remote.get("has_job") and not remote.get("filed")
                and remote_play_ms >= int(duration) * 1000):
            raise NotPassed(
                "服务端已写满 playTime，但任务点仍未通过；"
                "直接完成包未被接受，改为页面连续播放",
                status=0,
            )
        cpi = str(extra.get("cpi") or course.get("cpi") or "")
        att_enc = str(task.get("enc") or extra.get("enc") or "")
        other_info = str(extra.get("otherinfo") or f"nodeId_{kid}")
        # ⚠️ cards 里的 otherinfo 结尾带 "&courseId=266761469"，那个 & 会让 URL
        # 参数解析错乱（otherInfo 被截断），服务端直接 403。真实抓包是没有这段的。
        other_info = other_info.split("&")[0]
        # 完整格式（对照真实抓包）：
        # nodeId_{kid}-cpi_{cpi}-rt_d-ds_1-ff_d-be_0_0-vt_1-v_6-enc_{attachment_enc}
        if "-cpi_" not in other_info:
            # 真实播放器抓包为 ff_1；ff_d 会被新版网关判成无效上报。
            other_info = (f"{other_info}-cpi_{cpi}-rt_d-ds_1-ff_1-be_0_0-vt_1-v_6"
                          f"-enc_{att_enc}")
        video_face = str(extra.get("videoFaceCaptureEnc") or "")
        att_dur_enc = str(extra.get("attDurationEnc") or att_duration_enc(duration))

        base = f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/{cpi}/{dtoken}"
        headers = {"Referer": "https://mooc1.chaoxing.com/ananas/modules/video/index.html"}
        total = int(duration)

        # ⚡ 单包模式（默认）：发一条 playingTime=duration + isdrag=4。
        # 仅在服务端认可直接完成包时有效。部分视频即使页面可拖，把 playTime
        # 写成 100% 仍会返回 isPassed=false；不能把 HTTP 200 当成完成。
        single = str(self.config.get("speed.single_packet", "1")) == "1"

        last_reply: dict[str, object] = {"status": 0, "text": ""}

        def _send(pt: int, is_last: bool, drag: int | None = None,
                  timestamp_ms: int | None = None) -> bool:
            params = {
                "clazzId": clazz_id,
                "playingTime": pt,
                "duration": total,
                "clipTime": f"0_{total}",
                "objectId": object_id,
                "otherInfo": other_info,
                "courseId": course_id,
                "jobid": jobid,
                "userid": self.uid,
                "isdrag": int(drag if drag is not None else (4 if is_last else 1)),
                "view": "pc",
                "enc": media_enc(clazz_id, self.uid, jobid, object_id, pt, total),
                "rt": "0.9",
                "videoFaceCaptureEnc": video_face,
                "dtype": "Video",
                "_t": int(timestamp_ms or time.time() * 1000),
                "attDuration": total,
                "attDurationEnc": att_dur_enc,
                "courseEngineInfo": "false",
            }
            try:
                r = self.session.client.get(base, params=params, headers=headers)
                text = (r.text or "").strip()
                last_reply["status"] = r.status
                last_reply["text"] = text[:300]
                last_reply["passed"] = False
            except Exception as exc:
                emit_log("WARN", MODULE, f"上报异常：{str(exc)[:70]}", self.account_id)
                last_reply["passed"] = False
                return False
            passed = False
            try:
                data = json.loads(text)
                passed = bool(data.get("isPassed")) if isinstance(data, dict) else False
            except (ValueError, TypeError):
                data = {}
            # 只认结构化 isPassed=true；代理/网关错误页即使含 status:true 也不能算通过。
            # 只有明确的验证码/反爬标识才进入账号风控冷却。普通 403 可能只是
            # 单次签名、dtoken 或网关瞬时限流；按账号风控处理会错误停课 20 分钟。
            # ⚠️ 9100 按结构化字段匹配：回包里的 objectId/时间戳含 "9100" 时，
            # 旧的子串匹配会误触风控冷却。
            lower_text = text.lower()
            blocked = (
                bool(re.search(r'"(?:errcode|code|status)"\s*:\s*"?9100"?', text))
                or "操作异常" in text
                or "antispider" in (getattr(r, "url", "") or "").lower()
                or "请输入验证码" in text
                or ("verify" in lower_text and "captcha" in lower_text)
            )
            if blocked:
                raise RiskBlocked(f"HTTP {r.status} {text[:60]}")
            if r.ok and passed:
                emit_log("INFO", MODULE,
                         f"任务点已通过（{pt}/{total}s）", self.account_id)
            elif not blocked:
                emit_log("WARN", MODULE,
                         f"媒体上报未通过 HTTP {r.status}：{text[:180]}",
                         self.account_id, payload={"playing_time": pt,
                                                   "duration": total})
            last_reply["passed"] = bool(r.ok and passed)
            return bool(r.ok and passed)

        def send_heartbeat_sequence() -> bool:
            """按普通播放器抓包重建初始包 + 60 秒心跳 + 结束包。

            这是可选诊断兜底，只对认可这种心跳序列的课时有机会生效。
            实测受限视频补发 14 条仍可能返回 isPassed=false，因此默认关闭，
            避免额外请求和无效重试。
            """
            base_points = [0, 1, 1, 61, 111, 111, 112, 112,
                           179, 239, 300, 360, 392, total]
            drags = [3, 2, 3, 0, 2, 3, 2, 3, 0, 0, 0, 0, 0, 4]
            if total != 392:
                points = [
                    min(total, max(0, round(p * total / 392)))
                    for p in base_points
                ]
                points[-1] = total
            else:
                points = base_points
            now_ms = int(time.time() * 1000)
            passed = 0
            emit_log("INFO", MODULE,
                     f"HTTP 心跳补全：{task.get('title', '')[:24]} "
                     f"{total}s，{len(points)} 条", self.account_id)
            for i, (pt, drag) in enumerate(zip(points, drags), 1):
                ts = now_ms - (len(points) - i) * 60_000
                if _send(pt, drag == 4, drag=drag, timestamp_ms=ts):
                    passed += 1
                    return True
                if on_progress:
                    on_progress(i, len(points), pt, total)
                time.sleep(0.12)
            emit_log("INFO", MODULE,
                     f"HTTP 心跳补全完成：{passed}/{len(points)} 条通过",
                     self.account_id)
            return passed > 0

        if single:
            emit_log("INFO", MODULE,
                     f"秒刷（单包）：{task.get('title', '')[:24]} {total}s → 1 条上报",
                     self.account_id)
            ok1 = _send(total, True)
            tail = random.uniform(*TAIL_PAUSE)
            emit_log("DEBUG", MODULE, f"单包已发，停顿 {tail:.1f}s", self.account_id)
            time.sleep(tail)
            emit_log("INFO", MODULE,
                     f"秒刷完成：{'1/1' if ok1 else '0/1'} 条通过（视频 {total}s）",
                     self.account_id)
            if not ok1:
                if str(self.config.get("speed.heartbeat_fallback", "1")) == "1":
                    if send_heartbeat_sequence():
                        return True
                raise NotPassed(
                    f"单包未通过（视频 {total}s）HTTP {last_reply['status']} "
                    f"{str(last_reply['text'])[:160]}",
                    status=int(last_reply["status"] or 0),
                )
            return True

        points = list(range(STEP, total + 1, STEP))
        if not points or points[-1] < total:
            points.append(total)

        ok = 0
        emit_log("INFO", MODULE,
                 f"秒刷（多条兜底）：{task.get('title', '')[:24]} {total}s，"
                 f"共 {len(points)} 条上报", self.account_id)
        last_passed = False
        for i, pt in enumerate(points, 1):
            is_last = i == len(points)
            if _send(pt, is_last):
                ok += 1
            if is_last:
                last_passed = bool(last_reply.get("passed"))
            if on_progress:
                on_progress(i, len(points), pt, total)
            if i < len(points):
                time.sleep(random.uniform(*DELAY))

        # 全部包发完之后**只停一次**（用户要求：1~3 秒）
        tail = random.uniform(*TAIL_PAUSE)
        emit_log("DEBUG", MODULE,
                 f"{len(points)} 条包已发完，停顿 {tail:.1f}s 收尾", self.account_id)
        time.sleep(tail)

        emit_log("INFO", MODULE,
                 f"秒刷完成：{ok}/{len(points)} 条通过（视频 {total}s）", self.account_id)
        if not last_passed:
            raise NotPassed(f"{len(points)} 条包最后一条未通过（视频 {total}s）",
                            status=int(last_reply["status"] or 0))
        return True

    # ---------------------------------------------------------- 整门课
    def report_course(self, course: dict, tasks: list[dict]) -> int:
        done = 0
        for task in tasks:
            if str(task.get("task_type")) != "video":
                continue
            try:
                if self.report_task(course, task):
                    done += 1
            except Exception as exc:
                # 单个任务的风控/未通过不能中断整门课，交给调用方按任务状态处理。
                emit_log("WARN", MODULE,
                         f"视频上报失败，跳过该任务：{str(task.get('title') or '')[:24]} — {exc}",
                         self.account_id)
            # 每个视频之间留出间隔，别连着刷
            gap = random.uniform(*VIDEO_GAP)
            emit_log("DEBUG", MODULE, f"下一个视频前停顿 {gap:.1f}s", self.account_id)
            time.sleep(gap)
        return done

