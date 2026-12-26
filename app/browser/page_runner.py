# -*- coding: utf-8 -*-
"""页面级刷课执行器（兜底模式）。

约束：QtWebEngine 只能在 GUI 主线程工作，而刷课引擎跑在工作线程。
因此这里提供一条**跨线程同步通道**：

    工作线程  ──queue+emit──▶  主线程 _PageJob（真正加载页面/注入脚本）
        ▲                                   │
        └──────── Event 唤醒 ◀── finished ───┘

这样 ``StudyEngine`` 可以像调用普通函数一样调 ``run_blocking``，
调用方完全不需要知道页面必须跑在主线程。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import json
import queue
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineUrlRequestInterceptor
from PySide6.QtWebEngineWidgets import QWebEngineView

from .. import paths
from ..constants import MOOC1
from ..core.bus import EV_TASK, bus, emit_log
from .bridge import BridgeObject
from .profile import ProfileManager, profile_manager

MODULE = "page"
JS_PATH = paths.resource("app", "browser", "js", "ocs_bridge.js")

# 文档/PPT 翻页：用 JS 逐段下滚并派发 scroll 事件。
# 不用 QWheelEvent（QApplication.sendEvent 在 QtWebEngine 上会同步等渲染进程，
# 渲染进程一忙就把主线程锁死，表现为「点开始刷课后整个程序卡死」）。
SCROLL_DOWN_JS = r"""
(function(){
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); }
      catch (e) {}
    }); } catch (e) {}
  }
  let moved = 0;
  for (const d of docs) {
    try {
      const el = d.scrollingElement || d.documentElement;
      if (el) {
        el.scrollTop = Math.min(el.scrollTop + 900, el.scrollHeight);
        moved++;
      }
      if (d.body && d.body !== el) {
        d.body.scrollTop = Math.min(d.body.scrollTop + 900, d.body.scrollHeight);
      }
      const ev = d.createEvent ? d.createEvent('Event') : null;
      if (ev) { ev.initEvent('scroll', true, true); d.dispatchEvent(ev); }
    } catch (e) {}
  }
  return moved;
})()
"""

# 直接在页面里执行的播放驱动脚本（不依赖注入脚本周期的可靠性）。
# 实测：视频在 iframe#iframe(cards) 里，主文档 querySelectorAll('video') 为 0，
# 必须逐层展开 contentDocument 才能拿到；这也是唯一稳定拿到播放进度的方式。
PLAYER_JS = r"""
(function(){
  var docs=[document], media=[];
  for (var i=0; i<docs.length && docs.length<12; i++) {
    var d=docs[i], list=[];
    try { list = d.querySelectorAll('video, audio'); } catch(e) { list = []; }
    for (var j=0;j<list.length;j++) media.push(list[j]);
    var frames=[];
    try { frames = d.querySelectorAll('iframe'); } catch(e) { frames = []; }
    for (var k=0;k<frames.length;k++) {
      try { var cd = frames[k].contentDocument; if (cd && docs.indexOf(cd)<0) docs.push(cd); } catch(e) {}
    }
  }
  // 只盯「时长最大的」媒体（与 cdp PROBE_JS 同一目标选择）：全页聚合会让
  // cur/dur 跨元素错位，且伴音/循环元素永不 ended → 任务永远判不了完成。
  var best=null;
  for (var m=0;m<media.length;m++){
    var el=media[m];
    var src=(el.currentSrc||el.src||'');
    if (src && src.indexOf('http')!==0) continue;
    if (!best || (el.duration||0) > (best.duration||0)) best=el;
  }
  var cur=0, dur=0, ended=false, paused=true;
  if (best){
    cur = best.currentTime || 0;
    dur = best.duration || 0;
    ended = !!best.ended;
    paused = !!best.paused;
  }
  // 计算「播放按钮」在顶层视口的坐标，供 Python 发真实鼠标事件
  function topPoint(el){
    var r = el.getBoundingClientRect();
    var x = r.left + r.width/2, y = r.top + r.height/2;
    var w = window;
    while (w !== window.top) {
      try {
        var f = w.frameElement, fr = f.getBoundingClientRect();
        x += fr.left; y += fr.top; w = w.parent;
      } catch(e) { break; }
    }
    return {x: Math.round(x), y: Math.round(y)};
  }
  var btn = null, sel = ['.vjs-big-play-button', '.prism-big-play-btn',
                         '.vjs-play-control', 'video', '.ans-video-container'];
  for (var s=0; s<sel.length && !btn; s++){
    for (var di=0; di<docs.length; di++){
      try {
        var el = docs[di].querySelector(sel[s]);
        if (el) { var rr = el.getBoundingClientRect(); if (rr.width>0 && rr.height>0) btn = topPoint(el); }
      } catch(e) {}
      if (btn) break;
    }
  }
  return JSON.stringify({n: media.length, docs: docs.length, cur: cur, dur: dur,
                         ended: ended, paused: paused, btn: btn});
})()
"""


class _QuietPage(QWebEnginePage):
    """吞掉页面里的 alert / confirm / prompt。

    学习通会在进入章节页时用 alert 弹「多终端登录」警告；``alert()`` 会挂起页面 JS，
    连我们注入的脚本一起停摆，表现就是「页面卡住不动」。这里一律不弹窗直接返回。
    """

    def __init__(self, profile, parent=None, on_alert=None):
        super().__init__(profile, parent)
        self._on_alert = on_alert

    def javaScriptAlert(self, origin, msg):  # noqa: N802
        if self._on_alert:
            try:
                self._on_alert(str(msg))
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    def javaScriptConfirm(self, origin, msg) -> bool:  # noqa: N802
        return True

    def javaScriptPrompt(self, origin, msg, default_value):  # noqa: N802
        return True, default_value or ""


def chapter_url(course: dict, task: dict, enc: str = "") -> str:
    """章节播放页 URL。

    ⚠️ 必须带 ``enc``：不带 enc 的 studentstudy 只会返回空白壳页面（实测 body 仅 191 字节），
    带 enc 才有完整 DOM（含附件 iframe）。enc 由 ``ChaoxingAPI.get_chapter_enc`` 提供。
    """
    from urllib.parse import urlencode

    params = {
        "chapterId": task.get("knowledge_id") or task.get("chapter_id") or "",
        "courseId": course.get("course_id", ""),
        "clazzid": course.get("clazz_id", ""),
        "cpi": course.get("cpi", "") or "",
        "enc": enc or task.get("enc") or "",
        "mooc2": "1",
    }
    return f"{MOOC1}/mycourse/studentstudy?{urlencode(params)}"


def load_js() -> str:
    try:
        return JS_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""


class _PageJob(QObject):
    """一次页面任务（主线程对象）。"""

    finished = Signal(bool)

    def __init__(self, request: dict, profiles: ProfileManager, timeout_ms: int = 600_000,
                 view=None):
        super().__init__()
        self.request = request
        self.profiles = profiles
        self.ok = False
        self._closed = False
        self._shared_view = view is not None
        self.bridge = BridgeObject()
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        self.bridge.finished.connect(self._on_bridge_finished)
        self.bridge.log.connect(lambda m: emit_log("DEBUG", MODULE, str(m)[:400]))
        self.bridge.progress.connect(self._on_progress)

        profile = profiles.profile_for(request["uid"])
        # 关键：账号密码登录只写库，Profile 里可能一个 Cookie 都没有，
        # 那样打开章节页就是未登录状态，学习通直接返回错误页 → 页面加载失败。
        self._ensure_login(profile, request["uid"])

        self.page = _QuietPage(profile, self, on_alert=self._on_page_alert)
        self.page.setWebChannel(self.channel)
        self.page.loadFinished.connect(self._on_load)
        self.page.loadStarted.connect(self._on_load_started)
        # 注入到所有 frame 的方案先禁用：QWebEngineScript 注入后主 frame 的
        # __cxState 反而消失了（实测），比主 frame 注入更差。保留函数备用。
        # self._install_frame_script(profile)
        # 复用一个 view：反复创建/销毁 QWebEngineView 会触发 Qt 的栈溢出
        # （C00000FD，实测连续跑多个任务点必崩）
        self.view = view if view is not None else QWebEngineView()
        self.view.setPage(self.page)
        if view is None:
            self.view.resize(1280, 860)
            # 页面必须"可见"，否则 Chromium 会暂停视频/降低定时器精度；
            # 所以不 hide()，而是挪到屏幕外
            self.view.move(-32000, -32000)
            self.view.show()

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._on_timeout)
        self.timer.start(timeout_ms)

        # 轮询兜底：WebChannel 不通（学习通页面拦 qrc 资源）时靠它拿状态
        self.poller = QTimer(self)
        self.poller.setInterval(2000)
        self.poller.timeout.connect(self._poll_state)
        self._warned_no_media = False

        # 播放驱动：Python 侧每 3 秒在页面里跑一次 PLAYER_JS，自己拿播放进度，
        # 不依赖注入脚本的生命周期（注入脚本会被页面导航冲掉）
        self.player_timer = QTimer(self)
        self.player_timer.setInterval(3000)
        self.player_timer.timeout.connect(self._tick_play)
        self._play_started = False
        self._click_tries = 0
        self._last_cur = 0.0
        self._scroll_i = 0
        self._scroll_rounds = 24
        self._scroll_timer = None

        # 就绪探测：不依赖 loadFinished（章节页可能长时间不触发）
        self._injected = False
        self._ready_checks = 0
        self.ready_timer = QTimer(self)
        self.ready_timer.setInterval(1200)
        self.ready_timer.timeout.connect(self._check_ready)

    # ---------------------------------------------------------- 全 frame 注入
    def _install_frame_script(self, profile) -> None:
        """把自动化脚本挂到 Profile 上，DocumentReady 时注入所有子 frame。

        只靠 ``page.runJavaScript`` 只能注入主 frame，而学习通的播放器在
        ``#iframe → attach-module`` 两层嵌套里，主 frame 看不到 ``<video>``
        （实测媒体数量恒为 0）。
        """
        if getattr(profile, "_cx_frame_script", False):
            return
        source = load_js()
        if not source:
            return
        script = QWebEngineScript()
        script.setName("cx_auto")
        script.setSourceCode(source)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        try:
            profile.scripts().insert(script)
            profile._cx_frame_script = True     # type: ignore[attr-defined]
            emit_log("INFO", MODULE, "已在 Profile 上挂载全 frame 注入脚本",
                     self.request.get("account_id"))
        except Exception as exc:
            emit_log("WARN", MODULE, f"挂载全 frame 脚本失败：{exc}",
                     self.request.get("account_id"))

    # ---------------------------------------------------------- 弹窗
    def _on_page_alert(self, msg: str) -> None:
        """页面弹窗统一记录（不阻塞 JS）。学习通的风控提醒都属于这一类。"""
        text = (msg or "").strip().replace("\n", " ")
        if not text:
            return
        level = "WARN" if ("终端" in text or "异常" in text or "密码" in text) else "DEBUG"
        emit_log(level, MODULE, f"页面弹窗（已自动关闭）：{text[:120]}",
                 self.request.get("account_id"))

    # ---------------------------------------------------------- 登录态
    def _ensure_login(self, profile, uid: str) -> None:
        """确保 Profile 里有该账号的 Cookie（缺了就补）。"""
        from ..core.repo import AccountRepo
        from .profile import seed_profile_cookies

        account = AccountRepo.get_by_uid(uid)
        if not account:
            return
        cookies = account.get("cookies") or {}
        if not cookies:
            emit_log("WARN", MODULE, f"账号 {uid} 没有可用 Cookie，页面模式会失败",
                     account.get("id"))
            return
        qsize = getattr(profile, "cookieStore", lambda: None)
        store = qsize()
        if store is None:
            return
        # 已经灌过就不重复（同一个 Profile 复用）
        if getattr(profile, "_cx_seeded", False):
            return
        count = seed_profile_cookies(profile, cookies)
        try:
            profile._cx_seeded = True   # type: ignore[attr-defined]
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        emit_log("INFO", MODULE,
                 f"已向浏览器 Profile 提交 {count} 条 Cookie 写入（setCookie 异步，{uid}）",
                 account.get("id"))

    # ---------------------------------------------------------- 启动
    def start(self) -> None:
        url = chapter_url(self.request["course"], self.request["task"],
                          self.request.get("enc", ""))
        emit_log("INFO", MODULE, f"页面模式加载：{url}", self.request.get("account_id"))
        self.page.load(QUrl(url))
        # 不能只依赖 loadFinished：学习通章节页会挂着长连接/埋点请求，
        # 实测有时 loadFinished 半天不触发。改用「DOM 有内容就算就绪」的轮询。
        self._ready_checks = 0
        self.ready_timer.start(1200)

    # ---------------------------------------------------------- 页面就绪
    def _check_ready(self) -> None:
        if self._injected or self._closed:
            self.ready_timer.stop()
            return
        self.page.runJavaScript(
            "document.readyState + '|' + (document.body ? document.body.innerText.length : 0)",
            0, self._on_ready_probe,
        )

    def _on_ready_probe(self, result) -> None:
        if self._injected or self._closed:
            return
        text = str(result or "")
        state, _, length = text.partition("|")
        try:
            body_len = int(length or 0)
        except ValueError:
            body_len = 0
        self._ready_checks += 1
        if body_len >= 200:
            # 就绪不能只看 body 长度：Cookie 没带上时落到登录页 body 也 ≥200，
            # 文档任务会在登录页上滚 24 屏还报 True（服务端回查兜底前就假成功）。
            self.page.runJavaScript("location.href", 0, self._on_ready_url)
            return
        if self._ready_checks == 5:
            emit_log("WARN", MODULE,
                     f"页面内容很少（{state}, {body_len} 字符），继续等待…",
                     self.request.get("account_id"))
        if self._ready_checks > 75:      # 90 秒还没有内容
            self.ready_timer.stop()
            self._dump_page("超时未见内容")
            QTimer.singleShot(500, lambda: self._finish(False))

    def _on_ready_url(self, result) -> None:
        if self._injected or self._closed:
            return
        url = str(result or "")
        if any(k in url for k in ("passport", "login", "scanLogin")):
            emit_log("WARN", MODULE,
                     f"页面落在登录页（{url[:100]}），会话可能未生效，按失败收尾",
                     self.request.get("account_id"))
            self.ready_timer.stop()
            self._dump_page("未登录落登录页")
            QTimer.singleShot(500, lambda: self._finish(False))
            return
        self.ready_timer.stop()
        emit_log("INFO", MODULE, f"页面就绪（{url[:100]}）", self.request.get("account_id"))
        self._inject()

    def _dump_page(self, reason: str) -> None:
        acc = self.request.get("account_id")
        emit_log("WARN", MODULE, f"页面异常：{reason} url={self.page.url().toString()[:150]}", acc)
        self.page.runJavaScript(
            "JSON.stringify({t: document.title, u: location.href,"
            " len: (document.body?document.body.innerText.length:0),"
            " txt: (document.body?document.body.innerText:'').slice(0,150)})",
            0, lambda r: emit_log("WARN", MODULE, f"页面实际内容：{str(r)[:260]}", acc),
        )

    # ---------------------------------------------------------- 页面事件
    def _on_load_started(self) -> None:
        """学习通页面会自己跳转（换章节/换卡片），每次导航都要重新注入。"""
        if self._closed:
            return
        self._injected = False
        self._empty_polls = 0
        # 播放状态也要清零：否则导航后新视频被 _play_started 短路（不自动点播），
        # _idle_ticks 残留也让“2 分钟无进度放弃”失效。
        self._play_started = False
        self._last_cur = 0.0
        self._idle_ticks = 0
        self._click_tries = 0
        self.ready_timer.start(1200)

    def _on_load(self, ok: bool) -> None:
        if self._closed:
            return
        if not ok:
            self._dump_page("loadFinished=False")
            # 不立刻失败：有些子资源失败也会给 False，交给 ready 轮询判定
            return
        self._check_ready()

    def _inject(self) -> None:
        if self._injected:
            return
        self._injected = True
        self.poller.start()

        # ⚠️ 注入 ocs_bridge.js 会在部分课程页面触发 C++ 栈溢出（0xC00000FD，
        # 进程直接消失）。已定位到「注入之后」但无法进一步缩小，因此默认
        # 只做「打开页面 → 停留 → 判定」，让学习通前端自己上报；
        # 需要实验时把 config 的 browser.inject_js 设 1。
        from ..core.repo import ConfigRepo

        want_js = ConfigRepo.get("browser.inject_js", "0") == "1"
        task_type = str((self.request.get("task") or {}).get("task_type") or "")

        if want_js:
            script = load_js()
            if script:
                ctx = {
                    "task": self.request["task"],
                    "course": {k: self.request["course"].get(k) for k in
                               ("course_id", "clazz_id", "cpi", "name")},
                    "account_id": self.request.get("account_id"),
                }
                self.page.runJavaScript(
                    f"window.__CX_CONTEXT = {json.dumps(ctx, ensure_ascii=False)};")
                from .bridge import bridge_source

                self.page.runJavaScript(bridge_source())
                self.page.runJavaScript(script)
                emit_log("INFO", MODULE, "已注入页面自动化脚本（实验模式）",
                         self.request.get("account_id"))

        if ConfigRepo.get("browser.enable_player", "1") == "1":
            self.player_timer.start()
            QTimer.singleShot(1500, self._tick_play)

        # 文档/PPT：学习通的完成条件是「翻到底」→ 用真实滚轮滚下去
        if task_type in ("document", "ppt", "read"):
            self._start_scroll()
            return

        # 其它类型：停留一段时间，交给学习通前端。
        # ⚠️ 不能对媒体类无条件 _finish(True)：视频任务若被路由进 _PageJob，
        # 30 秒“假成功”会掩盖没播完的事实。媒体交给播放驱动判定
        # （ended 才成功、2 分钟无进展失败）；测验/作业必须由答题链路判定，
        # 页面模式不能替它报成功；其余停留类任务停留 30 秒兜底。
        if task_type in ("video", "audio"):
            return
        if task_type in ("quiz", "homework"):
            emit_log("WARN", MODULE,
                     f"任务 {task_type} 不应由页面模式判定完成，按失败收尾",
                     self.request.get("account_id"))
            QTimer.singleShot(1000, lambda: self._finish(False))
            return
        grace = 30_000
        emit_log("INFO", MODULE,
                 f"页面停留 {grace // 1000} 秒（{task_type or 'task'}），等待学习通前端上报",
                 self.request.get("account_id"))
        QTimer.singleShot(grace, lambda: self._finish(True))

    def _start_scroll(self, rounds: int = 24) -> None:
        """分段滚动（必须用定时器，不能在这个函数里 sleep —— 会阻塞主线程）。"""
        # 滚动已在进行时不能清零 _scroll_i：重注入会再次走进这里，
        # 清零后 24 轮永远滚不完（滚动耗时 7.7s > 6s 重注入间隔）。
        if self._scroll_timer is not None and self._scroll_timer.isActive():
            return
        self._scroll_i = 0
        self._scroll_rounds = rounds
        if not hasattr(self, "_scroll_timer") or self._scroll_timer is None:
            self._scroll_timer = QTimer(self)
            self._scroll_timer.timeout.connect(self._scroll_step)
        self._scroll_timer.start(320)

    def _scroll_step(self) -> None:
        if self._closed:
            if self._scroll_timer:
                self._scroll_timer.stop()
            return
        # ⚠️ 不要在 QtWebEngine 里用 QApplication.sendEvent 发 QWheelEvent：
        # 那个调用会同步等待渲染进程，渲染进程一忙就把主线程锁死（实测直接卡死）。
        # 改用 runJavaScript 异步滚动，配合 dispatchEvent 触发前端的 scroll 监听。
        try:
            self.page.runJavaScript(SCROLL_DOWN_JS)
        except RuntimeError:
            if self._scroll_timer:
                self._scroll_timer.stop()
            return
        self._scroll_i += 1
        if self._scroll_i >= self._scroll_rounds:
            self._scroll_timer.stop()
            emit_log("INFO", MODULE,
                     f"非视频任务：已滚动 {self._scroll_i} 屏到页面底部，等待上报",
                     self.request.get("account_id"))
            QTimer.singleShot(5000, lambda: self._finish(True))

    def _scroll_bottom_qt(self, rounds: int = 24) -> int:
        """保留同步版（仅在没有事件循环的场景下用，勿在 GUI 主线程调用）。"""
        import time as _time

        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QApplication

        try:
            target = self.view.focusProxy() or self.view
        except RuntimeError:
            return 0
        center = QPointF(self.view.width() / 2, self.view.height() / 2)
        done = 0
        for i in range(rounds):
            try:
                ev = QWheelEvent(center, QPointF(target.mapToGlobal(center.toPoint())),
                                 QPoint(0, 0), QPoint(0, -900),
                                 Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
                QApplication.sendEvent(target, ev)
                done += 1
            except RuntimeError:
                break
            _time.sleep(1.0 if i % 3 == 2 else 0.3)
        return done

    def _on_progress(self, data: dict) -> None:
        emit_log("DEBUG", MODULE, f"页面进度 {data}", self.request.get("account_id"))

    # ---------------------------------------------------------- 播放驱动
    def _tick_play(self) -> None:
        if self._closed:
            return
        self.page.runJavaScript(PLAYER_JS, 0, self._on_play_state)

    def _on_play_state(self, raw) -> None:
        if self._closed or not raw:
            return
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return
        count = int(data.get("n") or 0)
        cur = float(data.get("cur") or 0)
        dur = float(data.get("dur") or 0)
        ended = bool(data.get("ended"))
        paused = bool(data.get("paused"))
        btn = data.get("btn")

        self._emit_progress(state={"video": {
            "count": count, "currentTime": cur, "duration": dur, "ended": ended,
            "playing": not paused,
        }})

        if count:
            if cur > self._last_cur + 0.3:
                self._last_cur = cur
                self._play_started = True
                self._click_tries = 0
                self._idle_ticks = 0      # 有进展就重置停滞计数
            elif not ended and paused and self._click_tries < 8:
                # 没在播（含播放中途被播放器自动暂停——cdp 模式实测 2 秒后
                # 就会自动暂停，页面模式必须同样能恢复）→ 用**真实鼠标事件**
                # 点播放器按钮（不用 JS 的 play()，那会触发播放器内部递归
                # 把进程搞成栈溢出）。只在 paused 时点，避免把在播视频点暂停。
                self._click_play(btn)
            if ended and dur > 0:
                emit_log("INFO", MODULE,
                         f"视频播放完毕（{int(dur)}s），等待服务端记账",
                         self.request.get("account_id"))
                self._finish(True)
                return

        # 兜底：长时间没有任何播放进展（没开始、中途卡死都算），判定失败
        # （不要卡到 600s 超时）
        self._idle_ticks = getattr(self, "_idle_ticks", 0) + 1
        if self._idle_ticks > 40:     # ≈2 分钟无进展
            emit_log("WARN", MODULE,
                     "两分钟内没有播放进展（未开始或中途停滞），放弃该任务点",
                     self.request.get("account_id"))
            self._finish(False)

    def _click_play(self, point) -> None:
        """在播放器按钮的位置发一对真实的鼠标按下/抬起。"""
        from PySide6.QtCore import QEvent, QPointF, Qt
        from PySide6.QtGui import QMouseEvent
        from PySide6.QtWidgets import QApplication

        if not isinstance(point, dict):
            return
        x, y = int(point.get("x") or -1), int(point.get("y") or -1)
        if x < 0 or y < 0:
            return
        self._click_tries = getattr(self, "_click_tries", 0) + 1
        pos = QPointF(x, y)
        try:
            # focusProxy() 在对象已销毁时会抛 RuntimeError（炸出 Qt 槽），必须在 try 内
            target = self.view.focusProxy() or self.view
            for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
                # buttons 是事件后的按键状态：松开事件必须传 NoButton，
                # 两个事件都传 LeftButton 会被当成「一直按着」，click 不触发
                buttons = (Qt.LeftButton if kind == QEvent.MouseButtonPress
                           else Qt.NoButton)
                ev = QMouseEvent(kind, pos, target.mapToGlobal(pos.toPoint()),
                                 Qt.LeftButton, buttons, Qt.NoModifier)
                QApplication.sendEvent(target, ev)
            emit_log("INFO", MODULE,
                     f"点击播放器按钮 ({x},{y})，第 {self._click_tries} 次",
                     self.request.get("account_id"))
        except Exception as exc:
            emit_log("WARN", MODULE, f"发送鼠标事件失败：{exc}",
                     self.request.get("account_id"))

    def _on_bridge_finished(self, data: dict) -> None:
        self.ok = bool(data.get("ok", True))
        self._finish(self.ok)

    def _poll_state(self) -> None:
        self.page.runJavaScript(
            "window.__cxState ? JSON.stringify(window.__cxState) : ''", 0, self._on_state,
        )

    def _on_state(self, raw) -> None:
        if not raw:
            # 导航后注入的 __cxState 会消失：连续空就重新注入（学习通会自己跳转）。
            # ⚠️ 仅实验模式（inject_js=1）才需要重注入——inject_js=0 时根本没注入
            # 脚本、没有 __cxState 可丢，重注入只会把 _start_scroll 的滚动进度清零
            # （24 轮需 7.7s > 6s 重注入间隔，文档任务永远滚不完）。
            self._empty_polls = getattr(self, "_empty_polls", 0) + 1
            if self._empty_polls >= 3 and not self._closed:
                self._empty_polls = 0
                try:
                    from ..core.repo import ConfigRepo

                    inject_js = ConfigRepo.get("browser.inject_js", "0") == "1"
                except Exception:
                    inject_js = False
                if inject_js:
                    emit_log("INFO", MODULE, "页面状态丢失，重新注入脚本",
                             self.request.get("account_id"))
                    self._injected = False
                    self._inject()
            return
        self._empty_polls = 0
        try:
            state = json.loads(raw)
        except (ValueError, TypeError):
            return
        # 把播放进度透给界面：视频在播的时候界面上必须能看到东西在动，
        # 否则 0/283 的进度条会让人以为程序卡死
        self._emit_progress(state)
        if state.get("done"):
            reason = str(state.get("reason") or "")
            if reason in ("video_ended", "task_finished") and state.get("ok") is not False:
                self.ok = True
                self._finish(True)
            else:
                emit_log("WARN", MODULE,
                         f"页面任务结束但未成功：reason={reason or 'unknown'}",
                         self.request.get("account_id"))
                self.ok = False
                self._finish(False)
        elif state.get("reason") == "no_media" and not self._warned_no_media:
            self._warned_no_media = True
            emit_log("WARN", MODULE,
                     "页面里找不到视频/音频元素（可能是文档、或媒体在跨域 iframe 里）",
                     self.request.get("account_id"))

    def _emit_progress(self, state: dict) -> None:
        task = self.request.get("task") or {}
        course = self.request.get("course") or {}
        video = state.get("video") or {}
        bus.emit(EV_TASK, {
            "account_id": self.request.get("account_id"),
            "course_ref": course.get("id"),
            "course_name": course.get("name", ""),
            "chapter": task.get("chapter_name", "") or task.get("title", ""),
            "title": task.get("title", ""),
            "task_type": task.get("task_type"),
            "state": "playing",
            "current_time": video.get("currentTime", 0),
            "duration": video.get("duration", 0),
            "media_count": video.get("count", 0),
            "task_id": task.get("id"),
        })

    # ---------------------------------------------------------- 收尾
    def _on_timeout(self) -> None:
        emit_log("WARN", MODULE, "页面模式超时", self.request.get("account_id"))
        self._finish(False)

    def _finish(self, ok: bool) -> None:
        if self._closed:
            return
        self._closed = True
        self.ok = ok
        try:
            self.poller.stop()
            self.timer.stop()
            self.ready_timer.stop()
            if self._scroll_timer:
                self._scroll_timer.stop()
            self.player_timer.stop()
            if self._shared_view:
                self.view.setPage(None)      # 共享 view 只解绑，不销毁
            else:
                self.view.hide()
                self.view.deleteLater()
            self.page.deleteLater()
        except RuntimeError:
            pass
        self.finished.emit(ok)

    def cancel(self) -> None:
        self._finish(False)


class PageRunnerService(QObject):
    """跨线程页面任务服务（单例）。"""

    _invoke = Signal(object)
    _instance: "PageRunnerService | None" = None
    _instance_lock = threading.Lock()

    def __init__(self, profiles: ProfileManager | None = None):
        super().__init__()
        self.profiles = profiles or profile_manager
        self._requests: queue.Queue = queue.Queue()
        self._jobs: dict[str, _PageJob] = {}
        self._view = None
        self._invoke.connect(self._handle)

    # ---------------------------------------------------------- 共享 view
    def _ensure_view(self):
        """整程序只用一个 QWebEngineView —— 反复创建/销毁会栈溢出。"""
        if self._view is None:
            self._view = QWebEngineView()
            self._view.resize(1280, 860)
            self._view.move(-32000, -32000)
            self._view.show()
        return self._view

    @classmethod
    def instance(cls, profiles: ProfileManager | None = None) -> "PageRunnerService":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls(profiles)
                # 防御：单例可能在 QThreadPool 工作线程被首次创建——那样 QTimer 没有
                # 事件循环、并发账号信号永不派发。在创建线程内 moveToThread 是合法的
                # （对象当前就属于创建线程），挪回 GUI 主线程后信号/定时器才正常工作。
                from PySide6.QtWidgets import QApplication

                app = QApplication.instance()
                if app is not None and cls._instance.thread() is not app.thread():
                    cls._instance.moveToThread(app.thread())
            return cls._instance

    # ---------------------------------------------------------- 对外入口
    def run_blocking(self, uid: str, course: dict, task: dict, timeout: float = 900.0,
                     enc: str = "", gate=None) -> bool:
        """任意线程可调用；阻塞返回页面模式是否成功。

        ⚠️ 时间预算只在页面任务**真正开始后**消耗：页面任务全局单槽串行，
        排队等待不能算进 900s（多账号并发时排第 3+ 的任务会在队列里被
        自己的超时杀掉）。总等待有 4 倍预算的硬上限兜底，防止故障时无限等。
        """
        box: dict = {"started": False}
        event = threading.Event()
        request_id = uuid.uuid4().hex
        self._requests.put({"request_id": request_id, "uid": uid, "course": course,
                            "task": task, "enc": enc, "box": box, "event": event})
        self._invoke.emit(None)
        hard_cap = time.monotonic() + timeout * 4
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if event.wait(0.2):
                return bool(box.get("ok"))
            if gate is not None and gate.stopped:
                self._requests.put({"cancel": request_id})
                self._invoke.emit(None)
                return False
            if not box.get("started"):
                # 还在排队：顺延预算，同时受硬上限约束
                end = time.monotonic() + timeout
                if time.monotonic() > hard_cap:
                    break
        self._requests.put({"cancel": request_id})
        self._invoke.emit(None)
        return False

    def make_executor(self, session, gate=None):
        """给 StudyEngine 的 page_executor 工厂。"""
        def _executor(course: dict, task: dict) -> bool:
            enc = ""
            try:
                api = getattr(session, "api", None)
                if api is not None:
                    enc = api.get_chapter_enc(
                        course.get("course_id", ""), course.get("clazz_id", ""),
                        task.get("knowledge_id") or "",
                    )
            except Exception as exc:
                emit_log("WARN", MODULE, f"取章节 enc 失败：{exc}", getattr(session, "account_id", None))
            return self.run_blocking(session.uid, course, task, enc=enc, gate=gate)
        return _executor

    def invalidate_seeds(self, uid: str = "") -> None:
        """会话更新（重新登录）后调用：清空 Cookie 补种标记 ``_cx_seeded``。

        ``_ensure_login`` 靠该标记避免重复灌 Cookie，但置位后就不再补种；
        重新登录后必须清掉，下次任务才把新 Cookie 重新灌进 Profile。
        不传 uid 时清空全部 Profile 的标记。
        """
        profiles = getattr(self.profiles, "_profiles", None) or {}
        for key, profile in profiles.items():
            if uid and key != uid:
                continue
            try:
                profile._cx_seeded = False   # type: ignore[attr-defined]
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

    def shutdown(self) -> None:
        """取消当前页面任务和排队任务，供应用退出时调用。"""
        for request_id in list(self._jobs):
            self._requests.put({"cancel": request_id})
        while True:
            try:
                req = self._requests.get_nowait()
            except queue.Empty:
                break
            cancel_id = req.get("cancel")
            if cancel_id:
                # drain 不能把 cancel 条目直接丢掉：活动任务要靠它真正取消
                job = self._jobs.pop(cancel_id, None)
                if job is not None:
                    job.cancel()
                continue
            event = req.get("event")
            if event is not None:
                event.set()
        self._invoke.emit(None)
        view = getattr(self, "_view", None)
        self._view = None
        if view is not None:
            try:
                view.setPage(None)
                view.close()
                view.deleteLater()
            except RuntimeError:
                pass
        try:
            if PageRunnerService._instance is self:
                PageRunnerService._instance = None
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

    # ---------------------------------------------------------- 主线程处理
    def _handle(self, _payload) -> None:
        # 串行执行：同时开多个 Chromium 页面会吃掉大量内存，且学习通会互相干扰
        try:
            req = self._requests.get_nowait()
        except queue.Empty:
            return
        cancel_id = req.get("cancel")
        if cancel_id:
            # 请求可能还在 _requests 里排队：一并移除，否则取消后它照常开跑，
            # 变成 600s 孤儿任务。queue 不支持按下标删除，只能全量过一遍。
            kept: list = []
            while True:
                try:
                    other = self._requests.get_nowait()
                except queue.Empty:
                    break
                if other.get("request_id") == cancel_id:
                    event = other.get("event")
                    if event is not None:
                        event.set()      # 唤醒等待方，让它直接返回 False
                else:
                    kept.append(other)
            for other in kept:
                self._requests.put(other)
            job = self._jobs.pop(cancel_id, None)
            if job is not None:
                job.cancel()
            if not self._requests.empty():
                self._invoke.emit(None)
            return
        if self._jobs:
            # 当前已有页面任务。请求放回队列，等当前任务结束后由 _done 再次唤醒。
            self._requests.put(req)
            return
        request_id = req["request_id"]
        try:
            job = _PageJob(req, self.profiles, view=self._ensure_view())
        except Exception as exc:
            # 构造失败（DB 异常/QtWebEngine 对象创建失败/退出竞态）若不就地
            # 收尾，event 永不 set，发起线程会在 run_blocking 里挂到超时
            # （最长 15 分钟），账号整条任务链停摆。
            emit_log("ERROR", MODULE,
                     f"页面任务构造失败：{type(exc).__name__}: {exc}",
                     req.get("account_id"))
            box = req.get("box") or {}
            box["ok"] = False
            event = req.get("event")
            if event is not None:
                event.set()
            if not self._requests.empty():
                self._invoke.emit(None)
            return
        req["box"]["started"] = True   # 从此刻起才消耗 run_blocking 的时间预算
        self._jobs[request_id] = job

        def _done(ok: bool) -> None:
            req["box"]["ok"] = ok
            req["event"].set()
            self._jobs.pop(request_id, None)
            job.deleteLater()
            # 队列里还有就继续（串行）
            if not self._requests.empty():
                self._invoke.emit(None)

        job.finished.connect(_done)
        job.start()


def page_executor_factory(session, gate=None):
    """供 Scheduler 使用：给定会话，返回页面任务执行函数。"""
    return PageRunnerService.instance().make_executor(session, gate=gate)
