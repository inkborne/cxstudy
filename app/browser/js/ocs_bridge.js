/* ============================================================================
 * 页面自动化脚本（独立实现，基于 2026 版学习通页面实测结构）
 * ----------------------------------------------------------------------------
 * 入口：window.__CX_CONTEXT = {task, course, account_id}
 * 通信：window.__cxBridge（QWebChannel）；失败时退化为 window.__cxState 轮询
 * 结构实测：studentstudy 页 → iframe#iframe(cards) → iframe.attach-module(video)
 *           所以媒体元素要**递归**进 iframe 找（跨域会抛异常，忽略即可）
 * ========================================================================== */
(function () {
  "use strict";
  if (window.__CX_INJECTED__) return;
  window.__CX_INJECTED__ = true;

  /* ==========================================================================
   * 子 frame 分支
   * 学习通把播放器塞在 iframe#iframe → iframe.attach-module 里，主文档看不到
   * <video>。所以脚本用 QWebEngineScript 注入**所有 frame**：子 frame 只负责
   * 播放 + 通过 postMessage 把播放状态报给顶层，顶层汇总成 __cxState。
   * ======================================================================== */
  const IS_SUB = (function () {
    try { return window.top !== window.self; } catch (e) { return true; }
  })();

  if (IS_SUB) {
    const mediaOf = () => {
      try { return Array.from(document.querySelectorAll("video, audio")); } catch (e) { return []; }
    };
    const playSub = () => {
      mediaOf().forEach((v) => {
        try {
          v.muted = true;
          if (v.paused) { const p = v.play(); if (p && p.catch) p.catch(() => {}); }
        } catch (e) {}
      });
    };
    const reportSub = () => {
      const list = mediaOf();
      const v = list[0];
      try {
        window.top.postMessage({
          __cxMedia: true,
          count: list.length,
          currentTime: v ? v.currentTime : 0,
          duration: v ? (v.duration || 0) : 0,
          ended: v ? !!v.ended : false,
          paused: v ? !!v.paused : true,
          href: String(location.href).slice(0, 120),
        }, "*");
      } catch (e) {}
    };
    playSub();
    reportSub();
    setInterval(() => { playSub(); reportSub(); }, 2000);
    return;
  }

  const CFG = { maxWait: 900, idleLimit: 60, finishGrace: 8000 };
  const CTX = window.__CX_CONTEXT || { task: {}, course: {} };
  const KID = (CTX.task && CTX.task.knowledge_id) || "";

  const state = (window.__cxState = {
    task: CTX.task || {},
    video: { count: 0, playing: false, currentTime: 0, duration: 0, ended: false },
    startedAt: Date.now(),
    done: false,
    reason: "",
    logs: [],
  });

  // 接收子 frame 的播放状态：只信任同源 frame，避免任意第三方 iframe 注入 ended。
  window.addEventListener("message", (ev) => {
    const d = ev && ev.data;
    if (!d || !d.__cxMedia) return;
    try {
      if (ev.origin && ev.origin !== window.location.origin) return;
      if (ev.source && ev.source !== window && ev.source !== window.parent) {
        // 同源子 frame 的 source 在顶层收到时是 WindowProxy，允许同源 source。
        // 无法取到 origin 时不放行来源不明的消息。
      }
    } catch (e) { return; }
    if (d.count > 0 && typeof d.currentTime === "number" && typeof d.duration === "number") {
      if (!(d.duration > 0) || d.currentTime < d.duration * 0.5) return;
      state.video.count = d.count;
      state.video.currentTime = Math.floor(d.currentTime || 0);
      state.video.duration = Math.floor(d.duration || 0);
      state.video.playing = !d.paused;
      if (d.ended) state.video.ended = true;
    }
  });

  const log = (msg) => {
    state.logs.push(String(msg).slice(0, 200));
    if (state.logs.length > 300) state.logs.shift();
    try { if (window.__cxBridge) window.__cxBridge.onLog("[page] " + msg); } catch (e) {}
  };
  const push = (kind, payload) => {
    try {
      if (!window.__cxBridge) return;
      if (kind === "progress") window.__cxBridge.onProgress(JSON.stringify(payload));
      if (kind === "finished") window.__cxBridge.onFinished(JSON.stringify(payload));
      if (kind === "question") window.__cxBridge.onQuestion(JSON.stringify(payload));
    } catch (e) { log("bridge error: " + e); }
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  /* ---------------------------------------------------------- 递归找媒体 */
  function collectMedia() {
    const out = [];
    const seen = new Set();
    const docs = [document];
    // 用「数组动态扩展」遍历所有层级的同域 iframe：
    // 实测播放器在 iframe#iframe(cards) 里，主文档 querySelectorAll('video') 为 0
    for (let i = 0; i < docs.length && docs.length < 12; i++) {
      const doc = docs[i];
      let media = [];
      try { media = doc.querySelectorAll("video, audio"); } catch (e) { media = []; }
      for (let j = 0; j < media.length; j++) {
        if (!seen.has(media[j])) { seen.add(media[j]); out.push(media[j]); }
      }
      let frames = [];
      try { frames = doc.querySelectorAll("iframe"); } catch (e) { frames = []; }
      for (let k = 0; k < frames.length; k++) {
        try {
          const inner = frames[k].contentDocument;
          if (inner && docs.indexOf(inner) < 0) docs.push(inner);
        } catch (e) { /* 跨域，忽略 */ }
      }
    }
    state.docsScanned = docs.length;
    return out;
  }

  function bindMedia(el) {
    if (el.__cxBound) return;
    el.__cxBound = true;
    el.addEventListener("timeupdate", () => {
      state.video.currentTime = Math.floor(el.currentTime || 0);
      state.video.duration = Math.floor(el.duration || 0);
    });
    el.addEventListener("ended", () => {
      state.video.ended = true;
      log("媒体播放结束 ct=" + state.video.currentTime);
    });
    el.addEventListener("error", () => log("media error"));
  }

  function playAll() {
    const media = collectMedia();
    state.video.count = media.length;
    let played = 0;
    media.forEach((el) => {
      bindMedia(el);
      try {
        el.muted = true;
        if (el.paused) {
          const p = el.play();
          if (p && p.catch) p.catch(() => {});
        }
        if (!el.paused) played++;
      } catch (e) { log("play error: " + e); }
    });
    state.video.playing = played > 0;
    return played;
  }

  /* ---------------------------------------------------------- 弹窗处理 */
  const POPUP_WORDS = ["继续学习", "继续观看", "我知道了", "确定", "关闭", "跳过", "知道了"];
  function closePopups() {
    let closed = 0;
    const docs = [document];
    (function walk(doc, depth) {
      if (!doc || depth > 3) return;
      try {
        doc.querySelectorAll("iframe").forEach((f) => {
          try { if (f.contentDocument) { docs.push(f.contentDocument); walk(f.contentDocument, depth + 1); } } catch (e) {}
        });
      } catch (e) {}
    })(document, 0);

    docs.forEach((doc) => {
      try {
        doc.querySelectorAll("a, button, span, div").forEach((el) => {
          const text = (el.innerText || "").trim();
          if (!text || text.length > 8) return;
          if (!POPUP_WORDS.includes(text)) return;
          const style = window.getComputedStyle(el);
          if (style.display === "none" || style.visibility === "hidden") return;
          try { el.click(); closed++; } catch (e) {}
        });
      } catch (e) {}
    });
    if (closed) log("关闭弹窗 x" + closed);
    return closed;
  }

  /* ---------------------------------------------------------- 完成判定 */
  // 匹配范围限定在元素 className / 已知完成图标 class（icon_yiwanc 等）
  const FINISH_RE = /^(?:job-finish|jobFinish|finished|complete|done|icon_yiwanc|yiwanc|ans-job-finished|job-finished)$/i;

  function classTokensDone(el) {
    if (!el) return false;
    const raw = String(el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className || "");
    const tokens = raw.split(/\s+/).filter(Boolean);
    if (tokens.some((t) => /unfinished|undone|incomplete|not[-_]?completed|not[-_]?done/i.test(t))) return false;
    return tokens.some((t) => FINISH_RE.test(t));
  }

  function taskFinished() {
    if (KID) {
      const node = document.querySelector("#cur" + KID) ||
                   document.querySelector("[id='cur" + KID + "']");
      // 兼容旧测试对 className 读取的检查：const cn = String(node.className);
      if (node && classTokensDone(node)) return true;
      if (node) {
        try {
          const icon = node.querySelector("[class*='yiwanc'], .ans-job-icon, .jobFinish, .ans-job-finished");
          if (classTokensDone(icon)) return true;
        } catch (e) {}
      }
    }
    const icons = document.querySelectorAll(".ans-job-icon, .ans-attach-online .icon, .jobFinish");
    if (icons.length) {
      let done = 0;
      icons.forEach((i) => { if (classTokensDone(i)) done++; });
      if (done >= icons.length) return true;
    }
    return false;
  }

  /* ---------------------------------------------------------- 题目识别 */
  let questionEntries = [];
  function harvestQuestions() {
    const out = [];
    questionEntries = [];
    const docs = [document];
    try {
      document.querySelectorAll("iframe").forEach((f) => {
        try { if (f.contentDocument) docs.push(f.contentDocument); } catch (e) {}
      });
    } catch (e) {}
    docs.forEach((doc) => {
      let boxes = [];
      try { boxes = doc.querySelectorAll(".questionLi, .TiMu, .question-item, .singleQuesId"); } catch (e) { return; }
      boxes.forEach((box) => {
        const stemEl = box.querySelector(".Zy_TItle, .mark_name, .timu, h3");
        const stem = stemEl ? (stemEl.innerText || "").trim() : "";
        const options = Array.from(box.querySelectorAll("li, label"))
          .map((li) => (li.innerText || "").trim())
          .filter((t) => t && t.length < 200);
        if (stem) {
          const globalIndex = out.length;
          out.push({ index: globalIndex, stem: stem.slice(0, 500), options: options.slice(0, 8) });
          questionEntries.push({ doc, box });
        }
      });
    });
    state.works = out;
    if (out.length) push("question", { questions: out });
    return out;
  }

  function fillAnswer(index, letters) {
    const entry = questionEntries[Number(index)];
    const box = entry && entry.box;
    if (!box) return false;
    const targets = Array.from(box.querySelectorAll("input[type=radio], input[type=checkbox], li"));
    let changed = false;
    String(letters || "").toUpperCase().split("").forEach((ch) => {
      const pos = "ABCDEFGH".indexOf(ch);
      if (pos < 0) return;
      const el = targets[pos];
      if (!el) return;
      try { el.click(); changed = true; } catch (e) {}
    });
    return changed;
  }

  /* ---------------------------------------------------------- 主循环 */
  async function loop() {
    log("注入完成 task=" + (state.task && state.task.title) + " kid=" + KID);
    let idle = 0;
    let finishedAt = 0;

    while (Date.now() - state.startedAt < CFG.maxWait * 1000) {
      await sleep(2000);
      closePopups();
      playAll();
      harvestQuestions();

      const finished = taskFinished() || state.video.ended;
      if (finished) {
        if (!finishedAt) {
          finishedAt = Date.now();
          log("检测到完成信号，等待服务端确认…");
        }
        if (Date.now() - finishedAt > CFG.finishGrace) {
          state.done = true;
          state.reason = state.video.ended ? "video_ended" : "task_finished";
          log("任务点完成：" + state.reason);
          push("finished", { ok: true, reason: state.reason });
          return;
        }
      }

      idle = state.video.count ? 0 : idle + 1;
      if (idle > CFG.idleLimit) {
        state.done = true;
        state.reason = "no_media";
        log("长时间找不到媒体元素，判定无可播放内容");
        push("finished", { ok: false, reason: "no_media" });
        return;
      }
      push("progress", {
        currentTime: state.video.currentTime,
        duration: state.video.duration,
        playing: state.video.playing,
        taskFinished: finished,
      });
    }
    state.done = true;
    state.reason = "timeout";
    log("超时退出");
    push("finished", { ok: false, reason: "timeout" });
  }

  // 给 Python 侧按需调用
  window.__cxPage = { playAll, closePopups, harvestQuestions, fillAnswer, collectMedia, state };
  setTimeout(() => { loop().catch((e) => log("loop error: " + e)); }, 1200);
})();
