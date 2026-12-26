# -*- coding: utf-8 -*-
"""用系统 Edge + CDP 执行页面任务（真实播放）。

为什么不用 QtWebEngine
--------------------
实测：Qt 官方构建的 QtWebEngine **不含 H.264/AAC 解码器**
（``canPlayType('video/mp4; codecs="avc1.42E01E"')`` 返回空串），
而学习通视频全是 h264 mp4 —— 所以 ``<video>`` 的 ``duration`` 恒为 0、永远无法播放。
这就是「页面加载成功但进度不动」的真正原因。

改用系统 Edge（有 H.264）+ Chrome DevTools Protocol：

- 纯标准库实现 WebSocket（不依赖 playwright/selenium，pip 装不上也不影响打包）
- 默认使用 Edge ``--headless=new``：保留 H.264/AAC，但不创建可见浏览器窗口；
  同时关闭后台节流，避免媒体加载卡在 ``readyState=0``
- 完成条件按页面明示的规则：观看时长 ≥ 总时长 99.5%（``WATCH_RATIO``）

阻塞式同步实现，可直接在工作线程里调用，不需要 Qt 事件循环。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
import base64
import json
import os
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from .. import paths
from ..core.bus import EV_FACE_VERIFY, EV_TASK, bus, emit_log

MODULE = "cdp"

def _bundled_candidates() -> list[str]:
    out: list[str] = []
    for parts in (
        ("runtime", "chrome-headless-shell", "chrome-headless-shell.exe"),
        ("vendor", "chrome-headless-shell", "chrome-headless-shell.exe"),
    ):
        try:
            path = paths.resource(*parts)
            if path.exists():
                out.append(str(path))
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True); continue
    return out


# 兼容旧诊断工具；列表只包含随包 Chromium，不包含任何系统浏览器。
EDGE_CANDIDATES = _bundled_candidates()


def bundled_browser_path() -> str:
    """随包分发的 Chrome headless shell（不依赖目标电脑安装浏览器）。"""
    return EDGE_CANDIDATES[0] if EDGE_CANDIDATES else ""


def browser_path() -> str:
    """只返回随包 Chromium；禁止回退到系统 Edge/Chrome。"""
    bundled = bundled_browser_path()
    if bundled:
        return bundled
    raise RuntimeError(
        "发行包缺少随包 Chromium 运行时，无法执行页面任务；"
        "请使用完整版 CxStudy.exe")


def is_headless_shell(browser: str) -> bool:
    return Path(browser).name.lower() == "chrome-headless-shell.exe"


def system_browser_candidates() -> list[str]:
    """本机已安装的 Chromium 系浏览器（Edge / Chrome）。

    只在**随包 Chromium 起不来**时兜底（见 CdpPlaybackRunner.ensure）：有的机器上
    随包 headless shell 拿不到 CDP 端口（安全软件拦、或 IPv4 绑定失败只绑了
    [::1] 等），而系统 Edge/Chrome 是现成能用的。正常路径永远优先随包 Chromium，
    这样「发行包缺少随包 Chromium」的报错语义不变，只在启动失败时才追加备选。
    """
    import shutil

    out: list[str] = []
    bases = (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
             os.environ.get("LOCALAPPDATA"))
    for base in bases:
        if not base:
            continue
        for rel in (r"Microsoft\Edge\Application\msedge.exe",
                    r"Google\Chrome\Application\chrome.exe"):
            try:
                p = Path(base) / rel
                if p.exists() and str(p) not in out:
                    out.append(str(p))
            except OSError:
                continue
    for name in ("msedge.exe", "chrome.exe"):
        w = shutil.which(name)
        if w and w not in out:
            out.append(w)
    return out


def browser_launch_candidates() -> list[str]:
    """启动浏览器时的候选顺序：随包 Chromium → 系统 Edge → 系统 Chrome。"""
    out: list[str] = []
    try:
        out.append(browser_path())
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    for p in system_browser_candidates():
        if p not in out:
            out.append(p)
    if not out:
        raise RuntimeError(
            "发行包缺少随包 Chromium 运行时，且系统未安装 Edge/Chrome")
    return out


def browser_launch_args(browser: str, port: int, profile_dir: str) -> list[str]:
    """构造随包 Chromium 的无窗口启动参数。"""
    args = [
        browser,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run", "--no-default-browser-check",
        "--mute-audio", "--disable-blink-features=AutomationControlled",
        "--autoplay-policy=no-user-gesture-required",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-background-media-suspend",
        "--disable-features=CalculateNativeWinOcclusion",
        "--disable-gpu", "--disable-gpu-compositing",
        "--disable-dev-shm-usage", "--no-sandbox",
        # 不认系统 HTTP 代理：Windows 注册表代理开着时（加速器/VPN/安全软件），
        # Chromium 的页面请求会走代理。Python 这边 requests 本来就不读注册表代理
        # （实测接口能通），浏览器却走代理 → 会造成「探测通了但页面加载失败」。
        # 强制直连，和程序其它网络请求保持一致。
        "--no-proxy-server",
        "--window-size=1280,860",
        "--headless=new",
        "about:blank",
    ]
    return args


# ------------------------------------------------------------- 端口分配
#: 进程内已分配端口注册表：socket.bind 取到的端口立刻释放后，可能被同进程
#: 另一个线程取到同一个；注册表 + 锁保证并发分配不重复。
_USED_PORTS: set[int] = set()
_USED_PORTS_LOCK = threading.Lock()


def pick_free_port() -> int:
    """返回一个当前空闲的 TCP 端口并登记到注册表。

    用 ``socket.bind(("127.0.0.1", 0))`` 让系统挑空闲端口并立即释放；
    以前的 ``random.randint(9510, 9890)`` 会和残留实例、并发实例以及
    quiz.py 的 9800-9899 区间撞端口——撞上后 attach 连到别人的浏览器，
    把本账号 Cookie 灌进去。
    """
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])
        with _USED_PORTS_LOCK:
            if port not in _USED_PORTS:
                _USED_PORTS.add(port)
                return port


def release_port(port: int) -> None:
    """归还端口（shutdown() 在实例进入销毁流程时调用；注册表只跟踪在用端口）。"""
    with _USED_PORTS_LOCK:
        _USED_PORTS.discard(int(port))


class _CDPProtocolError(RuntimeError):
    """CDP 正常协议错误（如 Execution context was destroyed），不是链路故障。"""


def _is_cdp_error(exc: BaseException) -> bool:
    """CDP 通信链路类异常：需要关闭重建浏览器。"""
    if isinstance(exc, _CDPProtocolError):
        return False
    if isinstance(exc, (ConnectionError, socket.timeout, TimeoutError)):
        return True
    if isinstance(exc, OSError):
        return True
    return isinstance(exc, RuntimeError) and "CDP" in str(exc)


def terminate_process_tree(proc: subprocess.Popen, timeout: float = 8.0) -> None:
    """终止本模块启动的浏览器及其子进程。"""
    if proc is None or proc.poll() is not None:
        return
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=timeout,
                **kwargs,
            )
            proc.wait(timeout=timeout)
            return
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
    try:
        proc.terminate()
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    try:
        proc.wait(timeout=timeout)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=timeout)   # kill 后必须 wait：POSIX 否则留僵尸进程
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

#: 页面要求的完成条件：观看时长 ≥ 总时长 99.5%（0.995）
# 页面模式只在末尾仍未结束时才交付。受限视频在 92% 就可能被服务端拒绝，
# 程序不能提前返回；留 0.5% 给末端心跳和 ended 事件即可。
WATCH_RATIO = 0.995

_COURSE_1X_LOCK = threading.Lock()
_COURSE_1X: set[str] = set()


def _course_key(course: dict) -> str:
    ref = course.get("id") or course.get("course_ref")
    if ref:
        return f"ref:{ref}"
    return f"course:{course.get('course_id') or ''}:{course.get('clazz_id') or ''}"


def course_forced_1x(course: dict) -> bool:
    with _COURSE_1X_LOCK:
        return _course_key(course) in _COURSE_1X


def force_course_1x(course: dict) -> bool:
    """锁定本课程为 1×，返回是否首次锁定。"""
    with _COURSE_1X_LOCK:
        key = _course_key(course)
        if key in _COURSE_1X:
            return False
        _COURSE_1X.add(key)
        return True


def clear_course_1x_cache() -> None:
    """测试/重新同步使用；正常刷课不清空。"""
    with _COURSE_1X_LOCK:
        _COURSE_1X.clear()

PROBE_JS = r"""
(() => {
  const TARGET = __TARGET__;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 8) return;
    entries.push({doc: doc, hint: hint || ''});
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) {}
    for (const f of frames) {
      try {
        const d = f.contentDocument;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      } catch (e) {}
    }
  }
  collect(document, '', 0);
  const targeted = TARGET ? entries.filter(e => e.hint.indexOf(TARGET) >= 0) : [];
  // TARGET 命中的 frame 里没视频时退回全量：顶层文档（hint=''）和无
  // data/module 属性的 iframe 里的视频不能直接“不可见”（误报没有视频源）。
  const pool = (TARGET && targeted.length) ? targeted : entries;
  let found = null, scope = '';
  for (let i = 0; i < pool.length && !found; i++) {
    let vs = []; try { vs = pool[i].doc.querySelectorAll('video, audio'); } catch (e) { continue; }
    for (const v of vs) {
      const src = v.currentSrc || v.src || '';
      if (src.indexOf('http') !== 0) continue;
      // 与 PLAY_JS 保持同一选择（时长最大的视频）：多视频页面错位会让
      // dur/ended 来自 A、播放驱动作用于 B，提前报完成或停滞误判。
      if (!found || (v.duration || 0) > (found.duration || 0)) {
        found = v; scope = pool[i].hint ? 'target' : ('doc' + i);
      }
    }
  }
  if (!found) return JSON.stringify({media: null, scope: 'none', docs: entries.length, target: !!TARGET});
  let overlays = [];
  try {
    const od = found.ownerDocument;
    for (const sel of ['.mask', '.maskDiv', '.popWindow', '.AlertCon02',
                       '.ans-videoquiz-submit', '.videoMaskDiv']) {
      od.querySelectorAll(sel).forEach(el => {
        const s = od.defaultView.getComputedStyle(el);
        const r = el.getBoundingClientRect();
        if (s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0)
          overlays.push(sel);
      });
    }
  } catch (e) {}
  return JSON.stringify({media: {
    src: (found.currentSrc || found.src || '').slice(0, 80),
    dur: found.duration || 0, cur: found.currentTime || 0,
    ready: found.readyState, paused: found.paused, ended: !!found.ended,
    rate: found.playbackRate || 1, visibility: found.ownerDocument.visibilityState || '',
    network: found.networkState,
    error: found.error ? {code: found.error.code, message: found.error.message} : null,
    overlays: overlays,
  }, scope: scope, docs: entries.length, target: !!TARGET});
})()
"""

CLICK_JS = r"""
(() => {
  const TARGET = __TARGET__;
  const entries = [];
  const chain = new Map();
  function collect(doc, hint, depth) {
    if (!doc || depth > 8) return;
    entries.push({doc: doc, hint: hint || ''});
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) {}
    for (const f of frames) {
      try { const d = f.contentDocument;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        if (d) { chain.set(d, f); collect(d, data || hint, depth + 1); }
      } catch (e) {}
    }
  }
  collect(document, '', 0);
  const targeted = TARGET ? entries.filter(e => e.hint.indexOf(TARGET) >= 0) : [];
  const clickPool = (TARGET && targeted.length) ? targeted : entries;
  const docs = clickPool.map(e => e.doc);
  function top(el) {
    const r = el.getBoundingClientRect();
    let x = r.left + r.width / 2, y = r.top + r.height / 2;
    let doc = el.ownerDocument;
    while (chain.get(doc)) {
      const f = chain.get(doc), fr = f.getBoundingClientRect();
      x += fr.left; y += fr.top; doc = f.ownerDocument;
    }
    return {x: Math.round(x), y: Math.round(y), w: Math.round(r.width), h: Math.round(r.height)};
  }
  // 只点「大播放按钮」——不要碰 .vjs-play-control（那是播放/暂停切换，
  // 反复点会把已经在播的视频暂停掉，表现为进度卡死）
  for (const sel of ['.vjs-big-play-button', '.prism-big-play-btn']) {
    for (const d of docs) {
      let el = null; try { el = d.querySelector(sel); } catch (e) {}
      if (!el) continue;
      let vis = true;
      try {
        const st = el.ownerDocument.defaultView.getComputedStyle(el);
        vis = st.display !== 'none' && st.visibility !== 'hidden'
              && parseFloat(st.opacity || '1') > 0.1;
      } catch (e) {}
      const p = top(el);
      // 坐标必须落在视口内，否则点不到（之前出现过 y=-5731 这种）
      const inView = p.x > 4 && p.y > 4 && p.x < 1280 && p.y < 860;
      if (vis && inView && p.w > 4 && p.h > 4)
        return JSON.stringify({btn: Object.assign({sel}, p)});
    }
  }
  // 播放器中途自动暂停时，点控制栏的播放键。必须挑「时长最大的视频」，与
  // PROBE_JS 保持同一目标——否则点了 A 却盯 B 的进度，永远判定为卡住。
  for (const d of docs) {
    let v = null;
    try {
      for (const x of d.querySelectorAll('video, audio')) {
        const src = x.currentSrc || x.src || '';
        if (src.indexOf('http') !== 0) continue;
        if (!v || (x.duration || 0) > (v.duration || 0)) v = x;
      }
    } catch (e) {}
    if (!v || !v.paused) continue;
    let el = null;
    try { el = d.querySelector('.vjs-play-control'); } catch (e) {}
    if (!el) continue;
    const p = top(el);
    if (p.x > 4 && p.y > 4 && p.x < 1280 && p.y < 860 && p.w > 4 && p.h > 4)
      return JSON.stringify({btn: Object.assign({sel: '.vjs-play-control'}, p)});
  }
  // 兜底：点视频区域中心（仅在视频处于暂停时才值得点）
  for (const d of docs) {
    let vs = []; try { vs = d.querySelectorAll('video, audio'); } catch (e) {}
    for (const v of vs) {
      const src = v.currentSrc || v.src || '';
      if (src.indexOf('http') !== 0) continue;
      if (!v.paused) return JSON.stringify({btn: null, reason: 'already playing'});
      const p = top(v);
      if (p.x > 4 && p.y > 4 && p.x < 1280 && p.y < 860 && p.w > 4)
        return JSON.stringify({video: Object.assign({sel: 'video'}, p)});
    }
  }
  return JSON.stringify({btn: null});
})()
"""

PLAY_JS = r"""
(() => {
  const TARGET = __TARGET__;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 8) return;
    entries.push({doc: doc, hint: hint || ''});
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) {}
    for (const f of frames) {
      try {
        const d = f.contentDocument;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      } catch (e) {}
    }
  }
  collect(document, '', 0);
  const targeted = TARGET ? entries.filter(e => e.hint.indexOf(TARGET) >= 0) : [];
  const playPool = (TARGET && targeted.length) ? targeted : entries;
  const docs = playPool.map(e => e.doc);
  let best = null;
  for (const d of docs) {
    let vs = []; try { vs = d.querySelectorAll('video, audio'); } catch (e) {}
    for (const v of vs) {
      const src = v.currentSrc || v.src || '';
      if (src.indexOf('http') !== 0) continue;
      if (!best || (v.duration || 0) > (best.duration || 0)) best = v;
    }
  }
  if (!best) return JSON.stringify({ok: false, reason: 'no video with src'});
  best.muted = true;
  let err = '';
  try { const p = best.play(); if (p && p.catch) p.catch(e => { err = String(e); }); }
  catch (e) { err = String(e); }
  return JSON.stringify({ok: true, err: err, dur: best.duration || 0});
})()
"""

RESUME_JS = r"""
(() => {
  const TARGET = __TARGET__;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 8) return;
    entries.push({doc: doc, hint: hint || ''});
    try {
      doc.querySelectorAll('iframe').forEach(f => {
        let d = null;
        try { d = f.contentDocument; } catch (e) {}
        if (!d) return;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      });
    } catch (e) {}
  }
  collect(document, '', 0);
  const resumed = TARGET ? entries.filter(e => e.hint.indexOf(TARGET) >= 0) : [];
  const docs = ((TARGET && resumed.length) ? resumed : entries).map(e => e.doc);
  let state = null;
  for (const d of docs) {
    let v = null;
    try {
      for (const x of d.querySelectorAll('video, audio')) {
        const src = x.currentSrc || x.src || '';
        if (src.indexOf('http') !== 0) continue;
        // 与 PROBE_JS/CLICK_JS 保持同一目标（时长最大的视频），
        // 否则恢复了 A 却盯 B 的进度，永远判卡住
        if (!v || (x.duration || 0) > (v.duration || 0)) v = x;
      }
    } catch (e) {}
    if (!v) continue;
    try {
      const players = d.defaultView.videojs && d.defaultView.videojs.getPlayers
        ? d.defaultView.videojs.getPlayers() : {};
      for (const key of Object.keys(players)) {
        try { players[key].play(); } catch (e) {}
      }
    } catch (e) {}
    try { v.play(); } catch (e) {}
    try {
      const ctrl = d.querySelector('.vjs-play-control');
      if (ctrl && v.paused) ctrl.click();
    } catch (e) {}
    state = {
      paused: !!v.paused, ended: !!v.ended, cur: v.currentTime || 0,
      dur: v.duration || 0, rate: v.playbackRate || 1,
    };
    break;
  }
  return JSON.stringify(state || {ok: false});
})()
"""

ACTIVATE_TARGET_JS = r"""
(() => {
  const TARGET = __TARGET__;
  let hit = '';
  function scan(doc, depth) {
    if (!doc || depth > 8 || hit) return;
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) {}
    for (const f of frames) {
      const data = f.getAttribute('data') || f.getAttribute('module') || '';
      if (TARGET && data.indexOf(TARGET) >= 0) {
        try { f.scrollIntoView({block: 'center'}); } catch (e) {}
        try {
          const r = f.getBoundingClientRect();
          const ev = new MouseEvent('click', {
            bubbles: true, cancelable: true,
            clientX: r.left + r.width / 2,
            clientY: r.top + r.height / 2,
          });
          f.dispatchEvent(ev);
          hit = data.slice(0, 120);
          return;
        } catch (e) {}
      }
      try { scan(f.contentDocument, depth + 1); } catch (e) {}
      if (hit) return;
    }
  }
  scan(document, 0);
  return JSON.stringify({ok: !!hit, hit: hit});
})()
"""


# ------------------------------------------------------------------ WebSocket
class _WS:
    def __init__(self, url: str, timeout: float = 20.0):
        rest = url[5:] if url.startswith("ws://") else url
        hostport, _, path = rest.partition("/")
        # ⚠️ IPv6 的 ws 地址是 ws://[::1]:port/...。旧的 partition(":") 会把 host 解析成
        # "["、int(port) 抛 ValueError —— 即使 /json 走 [::1] 能连上，WebSocket 也连不上。
        if hostport.startswith("["):
            host, _, after = hostport[1:].partition("]")
            port = after.lstrip(":") or "80"
        else:
            host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\n"
               "Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("ws handshake failed")
            head += chunk
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("ws handshake rejected")
        self._buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("ws closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        payload = text.encode()
        mask = os.urandom(4)
        n = len(payload)
        header = bytes([0x81])
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv(self, timeout: float = 30.0) -> str:
        self.sock.settimeout(timeout)
        # ⚠️ 必须处理分片：CDP 的大消息（比如整页 innerText）会被拆成多个帧，
        # 只读第一帧会得到半截 JSON，中文就变成乱码（之前题目"创新是科学"
        # 显示成"岺新是睋科峧"就是这个原因）。
        chunks: list[bytes] = []
        try:
            while True:
                hdr = self._read(2)
                fin = hdr[0] & 0x80
                opcode = hdr[0] & 0x0F
                masked = hdr[1] & 0x80
                n = hdr[1] & 0x7F
                if n == 126:
                    n = struct.unpack(">H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack(">Q", self._read(8))[0]
                mask = self._read(4) if masked else b""
                data = self._read(n)
                if mask:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if opcode == 0x8:
                    raise RuntimeError("ws close frame")
                if opcode in (0x9, 0xA):          # ping/pong，忽略
                    continue
                chunks.append(data)
                if fin:
                    break
        except Exception:
            # 半截帧不能留在 _buf 里：下次 call 会从非帧边界续读，
            # payload 长度被解析成天文数字，级联“CDP 读取失败”把整个
            # 会话拆掉。这里丢弃缓冲：断链场景可干净收场；超时场景剩余
            # 帧字节仍在 socket 流里、帧边界实际无法重同步——所以上层
            # （_is_cdp_error）把这类异常当链路故障整体重建会话，不复用连接。
            self._buf = b""
            raise
        return b"".join(chunks).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


def _listener_pid(port: int) -> int | None:
    """Windows 下读取监听端口的 PID，用于阻止端口竞态连到别的浏览器。"""
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=5,
            creationflags=0x08000000).stdout
    except Exception:
        return None
    suffix = f":{int(port)}"
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 5 or not parts[1].endswith(suffix):
            continue
        try:
            return int(parts[-1])
        except ValueError:
            continue
    return None


def _loopback_open(url: str, timeout: float = 5.0):
    """访问本机回环地址的 CDP HTTP 端点，**强制直连、绕开系统代理**。

    Windows 注册表里一旦配了 HTTP 代理（加速器 / VPN / 安全软件 / 公司代理），
    ``urllib.request.urlopen("http://127.0.0.1:PORT/json")`` 也会把请求发给代理
    （IE 的「绕过本地地址」在 Python 这边不生效），代理回 404/502。
    实测某台机器上 127.0.0.1、[::1]、localhost 三个地址**全都回 HTTP 404**，
    而浏览器其实好好地监听着——于是误报「没有可用的 CDP 页面目标」。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=timeout)


_PROXY_LOGGED = False


def system_proxy_info() -> str:
    """当前用户的 Windows 系统代理（HKCU Internet Settings）。没开返回 ''。

    只用于**打日志**：浏览器已强制 --no-proxy-server、CDP 探测也直连，不受它影响；
    但系统代理开着这件事本身值得在日志里留痕（用户报「浏览器起不来」时一眼可见）。
    """
    if os.name != "nt":
        return ""
    try:
        import winreg
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as k:
            try:
                enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
            except OSError:
                enabled = 0
            if not int(enabled or 0):
                return ""
            try:
                server, _ = winreg.QueryValueEx(k, "ProxyServer")
            except OSError:
                server = ""
            return str(server or "已启用（未读到地址）")
    except Exception:
        return ""


def _log_proxy_once(account_id) -> None:
    global _PROXY_LOGGED
    if _PROXY_LOGGED:
        return
    _PROXY_LOGGED = True
    info = system_proxy_info()
    if info:
        emit_log("INFO", MODULE,
                 f"检测到系统代理 {info}：浏览器已 --no-proxy-server 强制直连、"
                 "CDP 探测也绕开代理（无需关闭系统代理）", account_id)


class CDP:
    # DevTools HTTP 端点可能只监听其中一个回环地址：
    # Chromium 先试 127.0.0.1，**IPv4 绑定失败时回退到 [::1]**（Chrome 147+ 实测有
    # 整机只绑 IPv6 的情况，见 openclaw#68666）。旧代码把 probe 写死成 127.0.0.1，
    # 于是那种机器上浏览器进程明明活着（exit=None），却永远「没有可用的 CDP 页面目标」。
    HOSTS = ("127.0.0.1", "[::1]", "localhost")

    def __init__(self, port: int):
        self.port = port
        self.ws: _WS | None = None
        self._id = 0
        self.host = "127.0.0.1"
        self.last_diag = ""
        self._events: list[dict] = []

    def attach(self, timeout: float = 25.0) -> None:
        deadline = time.time() + timeout
        target = None
        diag: list[str] = []
        while time.time() < deadline:
            diag = []
            for host in self.HOSTS:
                url = f"http://{host}:{self.port}/json"
                try:
                    with _loopback_open(url, timeout=2.5) as resp:
                        pages = [t for t in json.loads(resp.read().decode("utf-8"))
                                 if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
                        # 优先挑已经有真实 URL 的页面，避免连到启动时那个 about:blank 标签
                        real = [p for p in pages
                                if str(p.get("url", "")).startswith("http")]
                        target = (real or pages or [None])[-1]
                except Exception as exc:
                    code = getattr(exc, "code", None)
                    tag = (f"HTTP {code}" if code else
                           f"{type(exc).__name__}:{str(exc)[:36]}")
                    diag.append(f"{host}={tag}")
                    target = None
                    continue
                if target:
                    self.host = host
                    break
                diag.append(f"{host}=no-page-target")
            if target:
                break
            time.sleep(0.5)
        self.last_diag = "；".join(diag)
        if not target:
            raise RuntimeError("没有可用的 CDP 页面目标")
        self.ws = _WS(target["webSocketDebuggerUrl"])

    def call(self, method: str, timeout: float = 12.0, **params):
        if self.ws is None:
            raise RuntimeError("CDP 未连接")
        self._id += 1
        mid = self._id
        try:
            self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        except OSError as exc:
            # send 在 try 之外时 ConnectionResetError 不含 "CDP" 标记，
            # 上层 _is_cdp_error 认不出链路故障（死浏览器空转到超时）。
            raise RuntimeError(f"CDP {method} 发送失败：{str(exc)[:60]}") from exc
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(self.ws.recv(timeout=max(1.0, deadline - time.time())))
            except Exception as exc:
                raise RuntimeError(f"CDP {method} 读取失败：{str(exc)[:60]}") from exc
            if msg.get("id") == mid:
                if "error" in msg:
                    raise _CDPProtocolError(f"CDP {method} 失败：{msg['error']}")
                return msg.get("result")
            if msg.get("method"):
                # 保存事件（如 Runtime.executionContextCreated），供按 frame/context 调音频完成回调
                self._events.append(msg)
                if len(self._events) > 500:
                    del self._events[:-300]
        raise RuntimeError(f"CDP {method} 超时（{timeout:.0f}s）")

    def evaluate(self, expr: str, timeout: float = 12.0, tries: int = 2):
        """带重试的 evaluate——页面刚启动时 Runtime 上下文可能还没就绪。"""
        last = None
        for attempt in range(tries):
            try:
                res = self.call("Runtime.evaluate", timeout=timeout, expression=expr,
                                returnByValue=True, awaitPromise=True)
                if res.get("exceptionDetails"):
                    raise RuntimeError(str(res["exceptionDetails"])[:180])
                return (res.get("result") or {}).get("value")
            except Exception as exc:
                if _is_cdp_error(exc):
                    # 链路故障没有重试意义，且必须保留“CDP”标记让上层重建浏览器
                    raise
                last = exc
                time.sleep(0.8)
        raise RuntimeError(f"evaluate 失败：{str(last)[:120]}")

    def current_url(self) -> str:
        """当前页面 URL —— 走 CDP 命令，不依赖页面 JS 上下文。

        ``Runtime.evaluate('location.href')`` 在导航瞬间会失败（上下文被销毁），
        而 ``Page.getNavigationHistory`` 是浏览器进程直接返回的，稳定得多。
        """
        try:
            hist = self.call("Page.getNavigationHistory")
        except Exception:
            return ""
        entries = (hist or {}).get("entries") or []
        idx = (hist or {}).get("currentIndex", 0)
        if 0 <= idx < len(entries):
            return str(entries[idx].get("url", ""))
        return ""

    def close(self) -> None:
        if self.ws:
            self.ws.close()
            self.ws = None


# ------------------------------------------------------------------ 运行器
NET_HOOK_JS = r"""
(function(){
  if (window.__cxNet) return 'already';
  window.__cxNet = [];
  try {
    const oOpen = XMLHttpRequest.prototype.open;
    const oSend = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.open = function(m, u) { this.__cxUrl = u; return oOpen.apply(this, arguments); };
    XMLHttpRequest.prototype.send = function(body) {
      const self = this;
      this.addEventListener('loadend', function(){
        try {
          window.__cxNet.push({u: String(self.__cxUrl||'').slice(0,200), s: self.status,
                               body: body ? String(body).slice(0,120) : ''});
        } catch(e) {}
      });
      return oSend.apply(this, arguments);
    };
  } catch(e) {}
  try {
    const oFetch = window.fetch;
    window.fetch = function(input, init) {
      const u = (typeof input === 'string') ? input : (input && input.url) || '';
      return oFetch.apply(this, arguments).then(function(r){
        try { window.__cxNet.push({u: String(u).slice(0,200), s: r.status, f: 1}); } catch(e) {}
        return r;
      });
    };
  } catch(e) {}
  return 'installed';
})()
"""

READ_NET_JS = r"""
(function(){
  const hits = (window.__cxNet || []).filter(x => /multimedia\/log|knowledge\/(cards|status)/.test(x.u));
  return JSON.stringify({total: (window.__cxNet||[]).length, hits: hits.slice(-8)});
})()
"""


SCROLL_POS_JS = r"""
(function(){
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); } catch (e) {}
    }); } catch (e) {}
  }
  const out = [];
  docs.forEach(function(d, i){
    try {
      const el = d.scrollingElement || d.documentElement;
      out.push({i: i, top: Math.round(el.scrollTop || 0),
                h: Math.round(el.scrollHeight || 0), ch: Math.round(el.clientHeight || 0)});
    } catch (e) { out.push({i: i, err: 1}); }
  });
  return JSON.stringify(out);
})()
"""


def _notify_audio_completed(cdp: CDP, account_id=None) -> int:
    """学习通音频模块（insertaudio）播完后触发完成回调链：
    proxy_completed() → ed_complete() → 上层卡片 frame 的 JC.completed(window._jobindex)。
    仅从顶层 window 遍历取不到嵌套 frame 的函数；这里通过 CDP Runtime 事件拿到每个 frame 的
    executionContext，在音频模块自己的 context 调 proxy_completed，并兜底直接在卡片 context 调 JC.completed(jobindex)。"""
    called = 0
    jobindices: list[int] = []
    try:
        cdp.call("Runtime.enable", timeout=6)
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    time.sleep(0.3)
    contexts = []
    keep = []
    for ev in list(getattr(cdp, "_events", [])):
        if ev.get("method") == "Runtime.executionContextCreated":
            ctx = (ev.get("params") or {}).get("context") or {}
            aux = ctx.get("auxData") or {}
            if aux.get("isDefault", True):
                contexts.append((ctx.get("id"), aux.get("frameId") or "", ctx.get("origin") or ""))
        elif ev.get("method") not in ("Runtime.executionContextsCleared",):
            keep.append(ev)
    cdp._events = keep
    frame_urls: dict[str, str] = {}
    try:
        ft = cdp.call("Page.getFrameTree", timeout=6)
        def walk(n):
            f = n.get("frame") or {}
            frame_urls[f.get("id") or ""] = f.get("url") or ""
            for ch in n.get("childFrames") or []:
                walk(ch)
        walk(ft.get("frameTree") or {})
    except Exception:
        logger.debug("ignored exception (best-effort)", exc_info=True)
    # 第一遍：在各 frame 调 proxy_completed/ed_complete，并收集 _jobindex
    probe_expr = ("JSON.stringify((() => { const o={}; try{ o.proxy=typeof proxy_completed; o.ec=typeof ed_complete; "
                  "o.ji=(typeof window._jobindex==='number')?window._jobindex:null; o.jc=!!(window.JC&&typeof JC.completed==='function'); "
                  "if(typeof proxy_completed==='function'){ proxy_completed(); o.called=true; } "
                  "else if(typeof ed_complete==='function'){ ed_complete(); o.called=true; } }catch(e){ o.err=String(e); } return o; })())")
    for cid, fid, _origin in contexts:
        url = frame_urls.get(fid, "")
        try:
            res = cdp.call("Runtime.evaluate", timeout=5, contextId=cid, expression=probe_expr, returnByValue=True)
            raw = ((res.get("result") or {}).get("value") if isinstance(res, dict) else None)
            o = json.loads(raw) if isinstance(raw, str) else {}
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True); continue
        if isinstance(o.get("ji"), int):
            jobindices.append(int(o["ji"]))
        if o.get("called"):
            called += 1
            try:
                emit_log("INFO", MODULE, f"音频完成回调已触发：{url[:70]}", account_id)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
    # 第二遍：兜底直接在卡片 frame 调 JC.completed(jobindex)（防止音频 frame 内 ed_complete 找不到父 JC）
    if jobindices:
        ji = jobindices[0]
        jc_expr = ("JSON.stringify((() => { try{ if(window.JC && typeof JC.completed==='function'){ JC.completed(%d); return 'ok'; } }catch(e){ return String(e); } return 'none'; })())" % ji)
        for cid, fid, _origin in contexts:
            url = frame_urls.get(fid, "")
            if "audio/index_new" in url:
                continue
            try:
                res = cdp.call("Runtime.evaluate", timeout=5, contextId=cid, expression=jc_expr, returnByValue=True)
                val = ((res.get("result") or {}).get("value") if isinstance(res, dict) else None)
                if val == "ok":
                    called += 1
                    try:
                        emit_log("INFO", MODULE, f"音频完成回退 JC.completed({ji}) 已触发：{url[:60]}", account_id)
                    except Exception:
                        logger.debug("ignored exception (best-effort)", exc_info=True)
                    break
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True); continue
    return called


class CdpPlaybackRunner:
    """一个账号一个 Edge 实例；任务串行执行（同一 Tab 导航）。"""

    def __init__(self, session, port: int = 0):
        self.session = session
        self.uid = getattr(session, "uid", "")
        self.account_id = getattr(session, "account_id", None)
        # 端口每次动态分配：随机区间会和残留实例/并发实例以及 quiz.py 的
        # 9800-9899 撞上，导致连到一个别人的浏览器实例
        # （表现就是 Network.setCookie 成功、Runtime.evaluate 却一直 timeout）
        self.port = port or pick_free_port()
        self._edge: subprocess.Popen | None = None
        self._cdp: CDP | None = None
        self._ready = False
        self._stopping = False
        self._lock = threading.Lock()
        # close() 可能被播放线程（CDP 断链兜底）和后台清理线程并发进入，
        # 单独一把锁保证不重复杀进程/重复关句柄
        self._close_lock = threading.Lock()
        # 每次启动都用全新的临时目录：复用旧目录时 Edge 可能把 URL 交给残留实例，
        # 结果新进程立刻退出、我们连到的还是 about:blank。
        # 放在 paths.TEMP_DIR（启动时清空），不要扔系统 TEMP——打包后 TEMP 就是
        # exe 同级目录，一堆 cxedge_* 会堆在 dist 里。
        self._profile_dir = self._new_profile_dir()
        # 拖尾模式保持关闭（CHANGELOG 2026-11-09「秒刷失败后取消拖尾，直接 2×
        # 播放」）。cdp_executor_factory 并不会打开它，_seek_and_finish 整段
        # 是保留的休眠代码；谁要重新启用拖尾，把这里置 True 并回归验证即可。
        # 以前注释说“工厂会临时打开”与实现矛盾，误导维护。
        self._seek_tail = False

    # ---------------------------------------------------------- 生命周期
    def _new_profile_dir(self) -> str:
        """在程序自己的 temp 目录下建一个一次性 profile 目录。"""
        import uuid

        base = Path(tempfile.gettempdir())
        try:
            from .. import paths as _paths

            _paths.TEMP_DIR.mkdir(parents=True, exist_ok=True)
            base = _paths.TEMP_DIR
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        d = base / f"cxedge_{self.port}_{uuid.uuid4().hex[:8]}"
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            # 兜底才退回系统 TEMP（启动清理不覆盖）：仅在 TEMP_DIR 不可用的
            # 罕见异常路径触发，正常路径绝不扔系统 TEMP。
            return tempfile.mkdtemp(prefix=f"cxedge_{self.port}_")
        return str(d)

    def _drop_profile_dir(self) -> None:
        """关掉浏览器后删掉 profile 目录，别在磁盘上留垃圾。"""
        import shutil

        d = getattr(self, "_profile_dir", "")
        if not d:
            return
        try:
            shutil.rmtree(d, ignore_errors=True)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)

    def _browser_path(self) -> str:
        return browser_path()

    def _verify_attach(self, cdp: "CDP") -> None:
        """attach 成功后校验归属：必须是我们启动的那个浏览器进程。

        撞上残留/别人的浏览器时会 attach 到别人的 /json 页面，
        再把本账号 Cookie 灌进去——必须在这里拦下来。
        """
        if self._edge is not None and self._edge.poll() is not None:
            cdp.close()
            raise RuntimeError(
                "CDP 归属校验失败：本实例启动的浏览器进程已退出"
                "（端口可能被残留实例占用）")
        owner_pid = _listener_pid(cdp.port)
        if (self._edge is not None and owner_pid is not None
                and owner_pid != self._edge.pid):
            cdp.close()
            raise RuntimeError(
                f"CDP 归属校验失败：端口 {cdp.port} 被 PID {owner_pid} 占用，"
                f"不是本实例 PID {self._edge.pid}")
        try:
            with _loopback_open(
                    f"http://{getattr(cdp, 'host', '127.0.0.1')}:{cdp.port}/json/version",
                    timeout=5) as resp:
                info = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            cdp.close()
            raise RuntimeError(
                f"CDP 归属校验失败：读取 /json/version 失败：{str(exc)[:60]}") from exc
        browser = str(info.get("Browser") or "")
        if not browser or ("Headless" not in browser
                           and not any(k in browser
                                       for k in ("Chrome", "Chromium", "Edge"))):
            cdp.close()
            raise RuntimeError(
                f"CDP 归属校验失败：/json/version Browser={browser!r} 不是浏览器进程")
        emit_log("DEBUG", MODULE, f"CDP 归属校验通过：{browser}", self.account_id)

    def ensure(self, initial_url: str = "") -> None:
        if getattr(self, "_stopping", False):
            raise RuntimeError("浏览器实例正在关闭，不再重建")
        if self._cdp is not None and self._ready:
            # 活性探测：浏览器崩溃/WS 断连后 _ready 仍是 True，若直接早退，
            # 后续所有任务都会永久失败。探测失败就 close() 重建并重灌 Cookie。
            try:
                self._cdp.call("Page.getNavigationHistory", timeout=5)
                return
            except Exception as exc:
                emit_log("WARN", MODULE,
                         f"浏览器连接失效（{str(exc)[:60]}），重建浏览器并重灌 Cookie",
                         self.account_id)
                self.close()
        try:
            if self._cdp is not None or self._edge is not None:
                self.close()
            Path(self._profile_dir).mkdir(parents=True, exist_ok=True)
            candidates = browser_launch_candidates()
            cdp = None
            last_exc: Exception | None = None
            for idx, executable in enumerate(candidates):
                try:
                    cdp = self._launch_ready(executable)
                    break
                except Exception as exc:
                    last_exc = exc
                    # 随包 Chromium 起不来（安全软件拦 / 只绑 IPv6 / 启动超时）→ 换系统
                    # Edge 再试，别让整台机器「所有视频都失败」。日志写明是哪个候选。
                    emit_log(
                        "WARN", MODULE,
                        f"浏览器启动失败（候选 {idx + 1}/{len(candidates)}："
                        f"{Path(executable).name}）：{exc}",
                        self.account_id)
                    self._teardown_launch()
                    Path(self._profile_dir).mkdir(parents=True, exist_ok=True)
                    continue
            if cdp is None:
                raise last_exc or RuntimeError("浏览器启动失败")
            if self._stopping:
                # 与后台清理竞态：清理线程已判定本实例作废时，半初始化状态
                # 不能就地生效，统一走异常回滚（外层 except 会 close）
                raise RuntimeError("浏览器实例正在关闭，丢弃半初始化连接")
            self._cdp = cdp
            # 把 Cookie 灌进去（CDP 的 Network.setCookie 需要先有 target）
            injected = 0
            for name, value in (self.session.cookies() or {}).items():
                try:
                    cdp.call("Network.setCookie", name=str(name), value=str(value),
                             domain=".chaoxing.com", path="/")
                    injected += 1
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True); continue
            self._ready = True
            emit_log("INFO", MODULE,
                     f"已启动浏览器（端口 {self.port}，Cookie {injected} 条）",
                     self.account_id)
        except Exception:
            # 半初始化状态必须回滚，否则下一次 ensure() 会误以为浏览器可用。
            self.close()
            raise

    def _teardown_launch(self) -> None:
        """放弃一次失败的启动：杀进程 / 关 ws / 关日志句柄（profile 目录留给 close 删）。"""
        if self._cdp is not None:
            try:
                self._cdp.close()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            self._cdp = None
        if self._edge is not None:
            try:
                terminate_process_tree(self._edge)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            self._edge = None
        fh = getattr(self, "_edge_fh", None)
        if fh:
            try:
                fh.close()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            self._edge_fh = None

    def _launch_ready(self, executable: str) -> "CDP":
        """启动指定浏览器并等到 CDP 上下文可用；失败抛带诊断的 RuntimeError。"""
        # 打包成 windowed 程序后没有控制台，直接 Popen 浏览器会让它的控制台
        # 初始化卡住，因此必须显式给 DEVNULL + CREATE_NO_WINDOW。
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        self._edge_log = Path(self._profile_dir) / "edge.log"
        try:
            self._edge_fh = open(self._edge_log, "wb")
        except OSError:
            self._edge_fh = None
        bundled_shell = is_headless_shell(executable)
        args = browser_launch_args(executable, self.port, self._profile_dir)
        bundled = str(executable) == (bundled_browser_path() or "")
        if bundled_shell:
            mode = "浏览器模式：随包无窗口 Chromium（H.264/AAC）"
        elif bundled:
            mode = "浏览器模式：随包 Chromium（无窗口）"
        else:
            mode = f"浏览器模式：系统浏览器兜底（{Path(executable).name}）"
        emit_log("INFO", MODULE, mode, self.account_id)
        try:
            _log_proxy_once(self.account_id)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        if self._stopping:
            raise RuntimeError("浏览器实例正在关闭，不再启动新进程")
        self._edge = subprocess.Popen(
            args, stdin=subprocess.DEVNULL,
            stdout=self._edge_fh or subprocess.DEVNULL,
            stderr=self._edge_fh or subprocess.DEVNULL, **kwargs)

        cdp = CDP(self.port)
        try:
            cdp.attach(timeout=40)
        except Exception as exc:
            # 浏览器没起来时必须留下证据：exit 码（None=进程还活着但没开 CDP 端口）
            # + 每个回环地址各自的探测结果 + 浏览器自己的 stderr。
            code = self._edge.poll() if self._edge is not None else None
            self._dump_edge_log()
            raise RuntimeError(
                f"{exc}（exit={code}，端口 {self.port}，"
                f"探测：{cdp.last_diag or '无'}）") from exc
        self._verify_attach(cdp)   # 校验连的是本实例启动的浏览器
        # 等浏览器的 window/渲染进程初始化好，再开始导航。
        time.sleep(4)
        ready = False
        for attempt in range(3):
            try:
                cdp.evaluate("1+1", timeout=6, tries=1)
                ready = True
                emit_log("DEBUG", MODULE, "CDP 上下文就绪", self.account_id)
                break
            except Exception as exc:
                emit_log("DEBUG", MODULE,
                         f"CDP 上下文第 {attempt + 1} 次探测失败：{str(exc)[:60]}",
                         self.account_id)
                time.sleep(2)
        if not ready:
            try:
                cdp.close()
                cdp.attach(timeout=10)
                self._verify_attach(cdp)
                cdp.evaluate("1+1", timeout=6, tries=1)
                ready = True
                emit_log("INFO", MODULE, "重新连接后 CDP 上下文就绪", self.account_id)
            except Exception as exc:
                self._dump_edge_log()
                raise RuntimeError(f"CDP 上下文不可用：{str(exc)[:80]}") from exc
        return cdp

    def _dump_edge_log(self) -> None:
        """把 Edge 自己的报错挑出来写进日志——这是排查「Runtime 不响应」的关键。"""
        try:
            if not getattr(self, "_edge_log", None) or not self._edge_log.exists():
                return
            text = self._edge_log.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        keys = ("ERROR", "FATAL", "crash", "failed", "refused", "sandbox")
        picked = [ln.strip()[:200] for ln in text.splitlines()
                  if any(k in ln for k in keys)]
        if not picked:
            picked = [ln.strip()[:200] for ln in text.splitlines()[-6:] if ln.strip()]
        emit_log("WARN", MODULE,
                 f"Edge 日志 {self._edge_log}（{len(picked)} 行）：", self.account_id)
        for line in picked[-8:]:
            emit_log("WARN", MODULE, f"  {line}", self.account_id)

    def close(self) -> None:
        with self._close_lock:
            self._close_inner()

    def _close_inner(self) -> None:
        self._ready = False
        if self._cdp:
            self._cdp.close()
            self._cdp = None
        if self._edge:
            # 连同子进程一起杀，否则残留的 Edge 会占着下一次的端口/profile。
            terminate_process_tree(self._edge)
            self._edge = None
        fh = getattr(self, "_edge_fh", None)
        if fh:
            try:
                fh.close()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            self._edge_fh = None
        # 浏览器彻底退出后删 profile，否则 dist 里会堆满 cxedge_*
        self._drop_profile_dir()

    def shutdown(self) -> None:
        """退出清理：**限时**等播放锁，绝不无限阻塞调用方（通常是 GUI 线程）。

        run_task 全程持锁（最长 3600s），无限等锁会把关窗卡死；
        拿不到锁时先置停止标志、断开 CDP 通道让播放循环尽快退出，
        真正的清理交给后台线程兜底。

        ⚠️ 清理线程必须是**非 daemon**：daemon 线程在解释器退出时会被
        直接掐死，taskkill 没跑完就留下 chrome-headless-shell 僵尸进程
        （closeEvent → QApplication.quit → sys.exit 之间只有几毫秒）。
        """
        self._stopping = True
        # close() 里的 taskkill(/T) 最长 8s + rmtree，多账号逐个执行会把关窗
        # 卡十几秒。统一丢后台线程：限时抢锁 → 抢到就关；抢不到也直接关
        # （runner 已作废，宁可打断在播任务，也不能让清理线程死在锁上）。
        cdp = self._cdp
        if cdp is not None:
            try:
                cdp.close()      # 打断播放循环里的 CDP 调用，让它尽快退出
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)

        t = threading.Thread(target=self._close_bg,
                             name=f"cx-shutdown-{self.port}")
        # ⚠️ 必须**显式**设成非 daemon：Thread 默认继承创建者的 daemon 属性，
        # 而 shutdown() 常常由工作线程（daemon）调用——那样清理线程也是 daemon，
        # 解释器退出时被直接掐死，taskkill 没跑完就留下浏览器僵尸进程。
        # 只写注释不设属性等于没修。
        t.daemon = False
        with _SHUTDOWN_THREADS_LOCK:
            _SHUTDOWN_THREADS.add(t)
        t.start()
        release_port(self.port)

    def _close_bg(self) -> None:
        """后台清理：限时抢锁；拿不到锁就不再等（close 自身幂等且线程安全）。"""
        try:
            locked = self._lock.acquire(timeout=15)
            try:
                self.close()
            finally:
                if locked:
                    self._lock.release()
        finally:
            with _SHUTDOWN_THREADS_LOCK:
                _SHUTDOWN_THREADS.discard(threading.current_thread())

    # ---------------------------------------------------------- 执行
    def run_task(self, course: dict, task: dict, enc: str, max_wait: float = 3600.0,
                 config: dict[str, str] | None = None,
                 should_stop=None) -> bool:
        from .page_runner import chapter_url

        self._run_config = config
        url = chapter_url(course, task, enc)
        with self._lock:
            if should_stop and should_stop():
                return False
            try:
                self.ensure(url)
            except Exception as exc:
                emit_log("ERROR", MODULE, f"浏览器启动失败：{exc}", self.account_id)
                return False
            try:
                return self._play(course, task, url, max_wait, should_stop)
            except Exception as exc:
                emit_log("ERROR", MODULE, f"播放异常：{type(exc).__name__}: {exc}",
                         self.account_id)
                if _is_cdp_error(exc):
                    # CDP 通信链路已断：关掉（置 _ready=False），下次 ensure 自动重建
                    try:
                        self.close()
                    except Exception:
                        logger.debug("ignored exception (best-effort)", exc_info=True)
                return False

    def _click_video(self, target_object: str = "") -> bool:
        """用 CDP 发**真实鼠标事件**点播放器。

        为什么不用 JS 的 ``video.play()``：那样不是用户手势（isTrusted=false），
        学习通播放器的上报逻辑不会正常启动，播放了也不记账（实测：播满 7 分钟，
        服务端仍是 0/111）。
        """
        try:
            script = CLICK_JS.replace("__TARGET__", json.dumps(target_object or ""))
            data = json.loads(self._cdp.evaluate(script) or "{}")
        except Exception as exc:
            emit_log("DEBUG", MODULE, f"取点击坐标失败：{exc}", self.account_id)
            return False
        target = data.get("btn") or data.get("video")
        if not target:
            return False
        x, y = int(target["x"]), int(target["y"])
        try:
            # 按下 buttons=1、松开必须 buttons=0。两个都发 1 时浏览器认为鼠标
            # 一直按着没松开，click 事件不触发——播放/暂停切换静默失效，
            # 表现就是点了无数次播放器、进度始终不动。
            self._cdp.call("Input.dispatchMouseEvent", type="mousePressed",
                           x=x, y=y, button="left", clickCount=1, buttons=1)
            self._cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                           x=x, y=y, button="left", clickCount=1, buttons=0)
            emit_log("INFO", MODULE,
                     f"点击播放器（{target.get('sel')} @{x},{y}）", self.account_id)
            return True
        except Exception as exc:
            emit_log("WARN", MODULE, f"鼠标事件失败：{exc}", self.account_id)
            return False

    def _select_task_card(self, task: dict) -> bool:
        """单页任务直接定位；多卡片任务先切换到目标顶部卡片。

        新版课程会把同一知识点拆成 ``num=0..N`` 多张卡片，例如
        ``1教学目标 / 2微课视频 / 3教学设计 / ...``。studentstudy 默认只加载
        num=0，必须在主页面的 ``#prev_tab`` 上点击目标任务卡片，目标 iframe
        才会出现。

        另一类课程把视频/文档全部放在同一张页面里，不存在 ``#prev_tab``；
        这种结构不能再按卡片序号等待或点击，直接在已加载页面里定位目标
        iframe 即可。两种结构都通过运行时的顶部标签数量判定。
        """
        cardid = str((task.get("extra") or {}).get("cardid") or "")
        if not cardid:
            emit_log("DEBUG", MODULE, "任务卡未提供 cardid，按单页结构继续定位",
                     self.account_id)
            return True
        js = r"""
(function(){
  const cardid = %CARDID%;
  const root = document.querySelector('#prev_tab .prev_ul');
  if (!root) return JSON.stringify({
    ok:true, mode:'single', tabs:false, count:1, active:true
  });
  const lis = Array.from(root.querySelectorAll('li'));
  if (lis.length <= 1) return JSON.stringify({
    ok:true, mode:'single', tabs:true, count:lis.length, active:true
  });
  const li = lis.find(x => String(x.getAttribute('cardid') || '') === cardid);
  if (!li) return JSON.stringify({
    ok:false, mode:'multi', tabs:true, count:lis.length, cardid:cardid,
    available:lis.map(x => String(x.getAttribute('cardid') || ''))
  });
  const index = lis.indexOf(li) + 1;
  const r = li.getBoundingClientRect();
  return JSON.stringify({
    ok:true, mode:'multi', tabs:true, count:lis.length, index:index,
    active:li.classList.contains('active'),
    text:String(li.innerText || '').replace(/\s+/g,' ').trim(),
    x:Math.round(r.left + r.width / 2),
    y:Math.round(r.top + r.height / 2),
    width:Math.round(r.width), height:Math.round(r.height)
  });
})()
"""
        try:
            data = json.loads(self._cdp.evaluate(
                js.replace("%CARDID%", json.dumps(cardid))) or "{}")
        except Exception as exc:
            emit_log("DEBUG", MODULE, f"读取顶部任务卡失败：{str(exc)[:60]}",
                     self.account_id)
            return False
        mode = str(data.get("mode") or "single")
        if mode == "single" or not data.get("tabs"):
            emit_log("DEBUG", MODULE, "检测到单页任务结构，直接在当前页定位目标任务",
                     self.account_id)
            return True
        if data.get("active"):
            emit_log("DEBUG", MODULE,
                     f"检测到多卡片结构，当前已在第 {data.get('index')}/"
                     f"{data.get('count')} 张：{data.get('text') or cardid}",
                     self.account_id)
            return True
        if not data.get("ok") or not data.get("width"):
            emit_log("WARN", MODULE,
                     f"未找到目标任务卡 cardid={cardid}", self.account_id)
            return False
        x, y = int(data["x"]), int(data["y"])
        try:
            self._cdp.call("Input.dispatchMouseEvent", type="mouseMoved",
                           x=x, y=y, button="none", buttons=0)
            for kind in ("mousePressed", "mouseReleased"):
                self._cdp.call("Input.dispatchMouseEvent", type=kind,
                               x=x, y=y, button="left",
                               buttons=1 if kind == "mousePressed" else 0,
                               clickCount=1)
            emit_log("INFO", MODULE,
                     f"切换顶部任务页（{data.get('index')}/{data.get('count')}）："
                     f"{data.get('text') or cardid}",
                     self.account_id)
            time.sleep(3)
            return True
        except Exception as exc:
            emit_log("WARN", MODULE, f"切换顶部任务页失败：{str(exc)[:60]}",
                     self.account_id)
            return False

    def _finish_document_job(self) -> bool:
        """调 PDF 模块的 finishJob()，真正把文档任务点标记完成。

        滚动只是「看完」的前置动作，学习通只在 finishJob() 里发上报。
        顺序：先把 panView（幻灯片容器）滚到底，再 finishJob()。
        """
        cdp = self._cdp
        js = r"""
(function(){
  function findPdf(doc, depth) {
    if (depth > 5) return null;
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        const s = (f.getAttribute('src') || '');
        if (s.indexOf('/pdf/') >= 0 || s.indexOf('modules/pdf') >= 0) return f;
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const g = findPdf(d, depth + 1);
        if (g) return g;
      }
    } catch (e) {}
    return null;
  }
  const f = findPdf(document, 0);
  if (!f) return JSON.stringify({ok: false, why: 'no pdf iframe'});
  let w = null;
  try { w = f.contentWindow; } catch (e) { return JSON.stringify({ok: false, why: 'no window'}); }
  const steps = [];

  // 1) 滚 panView（幻灯片容器）到底
  try {
    const pv = f.contentDocument.getElementById('panView');
    if (pv && pv.contentWindow) {
      const dd = pv.contentWindow.document;
      const el = dd.documentElement || dd.body;
      if (el) {
        let last = -1, guard = 0;
        while (el.scrollTop !== last && guard < 60) {
          last = el.scrollTop;
          el.scrollTop = el.scrollHeight;
          guard++;
        }
        steps.push('scrollTop=' + el.scrollTop + '/' + el.scrollHeight);
      }
    }
  } catch (e) { steps.push('scrollErr'); }

  // 2) 调 bindScroll（内部会在内容不满屏时自动 finishJob）
  try {
    if (typeof w.bindScroll === 'function') { w.bindScroll(); steps.push('bindScroll'); }
  } catch (e) { steps.push('bindScrollErr'); }

  // 3) 直接 finishJob（最关键的一步）
  let done = false;
  try {
    if (typeof w.finishJob === 'function') { w.finishJob(); done = true; steps.push('finishJob'); }
  } catch (e) { steps.push('finishJobErr'); }

  // 4) 兜底：关闭可能存在的遮罩（unMaskAndFinishJob 内部也会调 finishJob）
  if (!done) {
    try {
      if (typeof w.unMaskAndFinishJob === 'function') {
        w.unMaskAndFinishJob(); done = true; steps.push('unMaskAndFinishJob');
      }
    } catch (e) { steps.push('unMaskErr'); }
  }
  return JSON.stringify({ok: done, steps: steps});
})()
"""
        try:
            res = cdp.evaluate(js)
        except Exception as exc:
            emit_log("WARN", MODULE, f"finishJob 调用异常：{str(exc)[:70]}", self.account_id)
            return False
        emit_log("DEBUG", MODULE, f"文档完成步骤：{res}", self.account_id)
        try:
            data = json.loads(res or "{}")
        except ValueError:
            return False
        return bool(data.get("ok"))

    def _finish_insertbook_job(self, should_stop=None) -> bool:
        """完成 Chaoxing ``insertbook`` 电子书任务。

        真正的入口在 ``ananas/modules/innerbook/index.html``：
        阅读器到达 ``end`` 页后调用 ``onchangepage(end, readstyle)``，
        前端再请求 ``/mooc-ans/job/book``。
        """
        js = r"""
(function(){
  function findInnerbook(doc, depth) {
    if (!doc || depth > 7) return null;
    let frames = [];
    try { frames = Array.from(doc.querySelectorAll('iframe')); } catch (e) {}
    for (const f of frames) {
      let w = null, d = null;
      try { w = f.contentWindow; d = f.contentDocument; } catch (e) {}
      if (!w) continue;
      let href = '';
      try { href = String(w.location.href || ''); } catch (e) {}
      if (href.includes('/ananas/modules/innerbook/')) return w;
      const found = findInnerbook(d, depth + 1);
      if (found) return found;
    }
    return null;
  }
  const w = findInnerbook(document, 0);
  if (!w) return JSON.stringify({ok:false, why:'innerbook not found'});
  const end = Number(w.frameElement && w.frameElement.getAttribute('end') || 0);
  const readstyle = Number(w.readstyle || 4);
  const result = {
    ok:false, end:end, readstyle:readstyle, called:false,
    type:typeof w.onchangepage, error:''
  };
  if (!end || typeof w.onchangepage !== 'function') {
    result.error = 'missing end/onchangepage';
    return JSON.stringify(result);
  }
  try {
    w.onchangepage(end, readstyle);
    result.called = true;
    result.ok = true;
  } catch (e) {
    result.error = String(e);
  }
  return JSON.stringify(result);
})()
"""
        try:
            res = self._cdp.evaluate(js)
            data = json.loads(res or "{}")
        except Exception as exc:
            emit_log("WARN", MODULE,
                     f"电子书完成探测异常：{str(exc)[:70]}", self.account_id)
            return False
        emit_log("DEBUG", MODULE,
                 f"电子书完成步骤：{json.dumps(data, ensure_ascii=False)[:500]}",
                 self.account_id)
        if not data.get("called"):
            return False

        # onchangepage 只发起 Ajax；等待前端把任务卡标成完成。
        status_js = r"""
(function(){
  function findInnerbook(doc, depth) {
    if (!doc || depth > 7) return null;
    let frames = [];
    try { frames = Array.from(doc.querySelectorAll('iframe')); } catch (e) {}
    for (const f of frames) {
      let w = null, d = null;
      try { w = f.contentWindow; d = f.contentDocument; } catch (e) {}
      if (!w) continue;
      let href = '';
      try { href = String(w.location.href || ''); } catch (e) {}
      if (href.includes('/ananas/modules/innerbook/')) return w;
      const found = findInnerbook(d, depth + 1);
      if (found) return found;
    }
    return null;
  }
  const w = findInnerbook(document, 0);
  const finished = !!(w && w.frameElement
      && w.frameElement.parentElement
      && w.frameElement.parentElement.classList.contains('ans-job-finished'));
  let noPending = null;
  try { noPending = typeof checkJob === 'function' ? !checkJob() : null; } catch (e) {}
  return JSON.stringify({finished:finished, noPending:noPending});
})()
"""
        deadline = time.time() + 20
        while time.time() < deadline:
            if should_stop and should_stop():
                return False
            time.sleep(1)
            try:
                status = json.loads(self._cdp.evaluate(
                    status_js, timeout=8, tries=1) or "{}")
            except Exception as exc:
                if _is_cdp_error(exc):
                    raise
                continue
            if status.get("finished") or status.get("noPending") is True:
                return True
        return False

    def _face_verification_state(self) -> dict:
        """检测学习通视频前置的人脸采集遮罩，并提取二维码。"""
        js = r"""
(function(){
  function scan(doc, depth) {
    if (!doc || depth > 6) return null;
    let roots = [];
    try {
      roots = Array.from(doc.querySelectorAll(
        '.chapterVideoFaceQrMaskDiv,[class*=FaceQr],[class*=faceQr]'));
    } catch (e) {}
    for (const root of roots) {
      let style = null;
      try { style = getComputedStyle(root); } catch (e) {}
      if (style && (style.display === 'none' || style.visibility === 'hidden')) {
        continue;
      }
      const text = String(root.innerText || '').replace(/\s+/g,' ').trim();
      if (!/人脸|采集|扫码/.test(text)) continue;
      let img = null;
      try {
        img = root.querySelector('#fcqrimg')
            || root.querySelector('img[src*="/qrc?"]');
      } catch (e) {}
      return {
        required:true,
        text:text.slice(0,500),
        qr_url:img ? String(img.src || '') : '',
        expired:!!root.querySelector('.qrCoverbar')
      };
    }
    let frames = [];
    try { frames = Array.from(doc.querySelectorAll('iframe')); } catch (e) {}
    for (const f of frames) {
      try {
        if (f.contentDocument) {
          const found = scan(f.contentDocument, depth + 1);
          if (found) return found;
        }
      } catch (e) {}
    }
    return null;
  }
  return JSON.stringify(scan(document, 0) || {required:false});
})()
"""
        try:
            data = json.loads(self._cdp.evaluate(js, timeout=8, tries=1) or "{}")
        except Exception as exc:
            if _is_cdp_error(exc):
                # 链路故障不能当成「没人脸遮罩」吞掉，交给上层重建浏览器
                raise
            return {"required": False}
        return data if isinstance(data, dict) else {"required": False}

    def _stop_for_face_verification(self, task: dict) -> bool:
        """检测到人脸遮罩时写回任务原因，并通知界面弹二维码。"""
        face = self._face_verification_state()
        if not face.get("required"):
            return False
        if face.get("expired"):
            try:
                self._cdp.evaluate(
                    "typeof getQRCodeURLShow1==='function'"
                    " && getQRCodeURLShow1()", timeout=8, tries=1)
                time.sleep(2)
                refreshed = self._face_verification_state()
                if refreshed.get("qr_url"):
                    face = refreshed
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
        task["_face_verification_required"] = face
        emit_log(
            "ERROR", MODULE,
            "检测到学习通人脸信息采集遮罩；当前任务需要账号本人"
            "用手机 App 扫码完成验证，已停止继续尝试",
            self.account_id,
        )
        bus.emit(EV_FACE_VERIFY, {
            "account_id": self.account_id,
            "task_title": str(task.get("title") or ""),
            "qr_url": str(face.get("qr_url") or ""),
            "text": str(face.get("text") or ""),
        })
        return True

    def _scroll_to_bottom(self, rounds: int = 24, should_stop=None) -> int:
        """用真实鼠标滚轮把阅读页滚到底。

        文档/PPT 任务点的完成条件是「翻到最后一页」，学习通前端靠滚动事件记进度。
        JS 改 scrollTop 不算用户操作，所以这里发 ``Input.dispatchMouseEvent``
        的 mouseWheel（isTrusted=true）。
        """
        x, y = 640, 430          # 内容区中心（窗口 1280x860）
        before_pos = ""
        try:
            before_pos = str(self._cdp.evaluate(SCROLL_POS_JS))[:300]
            emit_log("DEBUG", MODULE, f"滚动前位置：{before_pos}", self.account_id)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        # 先挂网络钩子，看看前端到底有没有发上报、以及状态码
        try:
            self._cdp.evaluate(NET_HOOK_JS)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        # 先点一下内容区，确保焦点在阅读器上。按下 buttons=1、松开必须
        # buttons=0（与 _click_video 同一约定），否则 click 不触发、页面
        # 残留鼠标按下态。
        try:
            for kind in ("mousePressed", "mouseReleased"):
                self._cdp.call("Input.dispatchMouseEvent", type=kind, x=x, y=y,
                               button="left", clickCount=1,
                               buttons=1 if kind == "mousePressed" else 0)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        done = 0
        for i in range(rounds):
            if should_stop and should_stop():
                break
            try:
                self._cdp.call("Input.dispatchMouseEvent", type="mouseWheel",
                               x=x, y=y, deltaX=0, deltaY=900)
                done += 1
            except Exception:
                break
            # 每 3 屏停一下，模拟真实阅读节奏（学习通按停留时间记进度）
            time.sleep(1.0 if i % 3 == 2 else 0.3)
        time.sleep(4)
        try:
            after_pos = str(self._cdp.evaluate(SCROLL_POS_JS))[:300]
            emit_log("DEBUG", MODULE, f"滚动后位置：{after_pos}", self.account_id)
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        # 如果滚轮没让页面动，退化成在文档内部直接滚 + 派发 scroll 事件
        # 把滚动期间发生的关键请求打出来（判断上报有没有发、成败如何）
        try:
            net = json.loads(self._cdp.evaluate(READ_NET_JS) or "{}")
            emit_log("INFO", MODULE,
                     f"滚动期间请求：总 {net.get('total')} 条，关键 "
                     f"{len(net.get('hits') or [])} 条", self.account_id)
            for h in (net.get("hits") or [])[-5:]:
                emit_log("INFO", MODULE,
                         f"  {h.get('s')} {str(h.get('u'))[-110:]}", self.account_id)
        except Exception as exc:
            emit_log("DEBUG", MODULE, f"读网络钩子失败：{exc}", self.account_id)
        return done

    # ---------------------------------------------------------- 秒刷
    def _speed(self) -> float:
        """读页面播放倍速；HTTP 倍速秒刷由 study.speed_mode 单独控制。"""
        config = getattr(self, "_run_config", None)
        if config is not None:
            if str(config.get("study.page_speed_mode", "1") or "1") != "1":
                return 1.0
            try:
                return max(1.0, min(4.0, float(config.get("study.video_speed", "4") or 4)))
            except (TypeError, ValueError):
                return 1.0
        try:
            from ..core.repo import ConfigRepo

            if ConfigRepo.get("study.page_speed_mode", "1") != "1":
                return 1.0
            raw = ConfigRepo.get("study.video_speed", "1") or "1"
            val = float(raw)
        except Exception:
            return 1.0
        return max(1.0, min(val, 4.0))

    def _seek_and_finish(self, duration: float, should_stop=None,
                         target_object: str = "") -> bool:
        """拖到接近尾部，让最后几秒真实播完。

        ⚠️ 不能用 `v.currentTime = x` —— 学习通播放器会检测非用户拖动并
        立刻把 currentTime 弹回 0 附近（实测设 561 秒后 2 秒就变回 3.8）。
        必须用 CDP 的 Input.dispatchMouseEvent 模拟真实鼠标拖进度条
        （isTrusted=true，前端才认）。
        """
        cdp = self._cdp
        # 找进度条坐标
        rect_js = r"""
(function(){
  function find(doc, depth, ox, oy) {
    if (depth > 5) return null;
    try {
      const el = doc.querySelector('.vjs-progress-holder') ||
                 doc.querySelector('.vjs-progress-control') ||
                 doc.querySelector('.vjs-seek-bar');
      if (el) {
        // 播放器右侧的“写笔记”浮层会覆盖进度条 75%~100% 区域，
        // 导致真实鼠标点到浮层而不是进度条。拖动前只关闭它的指针拦截，
        // 不改变页面视觉和其它功能。
        try {
          doc.querySelectorAll('[class*="writeNote"]').forEach(x => {
            x.style.pointerEvents = 'none';
          });
        } catch (e) {}
        const r = el.getBoundingClientRect();
        if (r.width > 50 && r.height > 0) {
          return JSON.stringify({x:r.left+ox, y:r.top+oy, w:r.width, h:r.height});
        }
      }
    } catch (e) {}
    try {
      for (const f of doc.querySelectorAll('iframe')) {
        let d = null; try { d = f.contentDocument; } catch (e) { continue; }
        if (!d) continue;
        const fr = f.getBoundingClientRect();
        const got = find(d, depth + 1, ox+fr.left, oy+fr.top); if (got) return got;
      }
    } catch (e) {}
    return null;
  }
  return find(document, 0, 0, 0) || 'null';
})()
"""
        try:
            rect_raw = cdp.evaluate(rect_js)
        except Exception as exc:
            emit_log("WARN", MODULE, f"找进度条失败：{str(exc)[:60]}", self.account_id)
            return False
        if not rect_raw or rect_raw == "null":
            emit_log("WARN", MODULE, "页面里没有进度条元素", self.account_id)
            return False
        try:
            rect = json.loads(rect_raw)
        except ValueError:
            return False
        x0 = float(rect["x"])
        y = float(rect["y"]) + float(rect["h"]) / 2
        w = float(rect["w"])
        emit_log("INFO", MODULE,
                 f"进度条 @({x0:.0f},{y:.0f}) 宽 {w:.0f}", self.account_id)

        # 真实鼠标拖到 98%（留一点余量，避免正好卡在末尾不触发 ended）
        # ⚠️ buttons 是位掩码：拖动过程中必须传 1（左键按住），否则 Chromium
        #    只当成「鼠标划过」，学习通进度条不会跟手（实测只走到 39% 就停）。
        x_start = x0 + w * 0.02
        x_end = x0 + w * 0.985
        pressed = False
        try:
            cdp.call("Input.dispatchMouseEvent", type="mouseMoved",
                     x=x_start, y=y, button="none", buttons=0)
            time.sleep(0.2)
            cdp.call("Input.dispatchMouseEvent", type="mousePressed",
                     x=x_start, y=y, button="left", buttons=1, clickCount=1)
            pressed = True
            time.sleep(0.25)
            steps = 24
            for i in range(1, steps + 1):
                if should_stop and should_stop():
                    return False
                xm = x_start + (x_end - x_start) * i / steps
                cdp.call("Input.dispatchMouseEvent", type="mouseMoved",
                         x=xm, y=y, button="left", buttons=1)
                time.sleep(0.09)
            time.sleep(0.3)
            cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                     x=x_end, y=y, button="left", buttons=0, clickCount=1)
            pressed = False
        except Exception as exc:
            emit_log("WARN", MODULE, f"模拟拖动失败：{str(exc)[:70]}", self.account_id)
            return False
        finally:
            # 拖动中途 return/异常也要抬起左键，否则页面卡在按下态
            if pressed:
                try:
                    cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                             x=x_end, y=y, button="left", buttons=0, clickCount=1)
                except Exception:
                    logger.debug("ignored exception (best-effort)", exc_info=True)

        time.sleep(1.5)
        # 看看实际落点，没跟手就再拖一次
        try:
            st = json.loads(cdp.evaluate(
                PROBE_JS.replace("__TARGET__", json.dumps(target_object))))
            landed = float((st.get("media") or {}).get("cur") or 0)
        except Exception:
            landed = 0.0
        emit_log("INFO", MODULE,
                 f"已模拟拖动进度条到 {x_end - x0:.0f}px，落到 {landed:.0f}s/{duration:.0f}s",
                 self.account_id)
        if landed < duration * 0.8:
            emit_log("WARN", MODULE,
                     f"落点偏早（{landed:.0f}s），进度条可能限制跳转范围，再拖一次",
                     self.account_id)
            pressed = False
            try:
                cdp.call("Input.dispatchMouseEvent", type="mousePressed",
                         x=x_end - 20, y=y, button="left", buttons=1, clickCount=1)
                pressed = True
                for i in range(1, 9):
                    cdp.call("Input.dispatchMouseEvent", type="mouseMoved",
                             x=x_end - 20 + 2.5 * i, y=y, button="left", buttons=1)
                    time.sleep(0.12)
                cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                         x=x_end, y=y, button="left", buttons=0, clickCount=1)
                pressed = False
                time.sleep(1.5)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            finally:
                # 同上：异常也要抬起左键
                if pressed:
                    try:
                        cdp.call("Input.dispatchMouseEvent", type="mouseReleased",
                                 x=x_end, y=y, button="left", buttons=0, clickCount=1)
                    except Exception:
                        logger.debug("ignored exception (best-effort)", exc_info=True)

        # 等真的播到底（最多 30 秒）
        for i in range(15):
            if should_stop and should_stop():
                return False
            time.sleep(2)
            try:
                st = json.loads(cdp.evaluate(
                    PROBE_JS.replace("__TARGET__", json.dumps(target_object))))
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True); continue
            media = st.get("media") or {}
            ended = bool(media.get("ended"))
            cur = float(media.get("cur") or 0)
            dur = float(media.get("dur") or duration)
            emit_log("DEBUG", MODULE,
                     f"拖尾后 {2*(i+1)}s：cur={cur:.1f}/{dur:.0f} ended={ended}",
                     self.account_id)
            if ended or (dur > 0 and cur >= dur - 1.0):
                emit_log("INFO", MODULE,
                         f"尾部已播完（{cur:.0f}/{dur:.0f}s）", self.account_id)
                time.sleep(4)   # 留时间给播放器上报
                return True
        return False

    def _read_rate(self, target_object: str = "") -> float:
        """读当前视频**真实**倍速（倍速探顶用）。

        不能复用 `_apply_speed` 的返回值：那是「设完立刻读」，播放器随后会异步
        重置，必须等过重申窗口再读才准。
        """
        try:
            data = json.loads(self._cdp.evaluate(
                PROBE_JS.replace("__TARGET__", json.dumps(target_object or ""))) or "{}")
        except Exception:
            return 1.0
        return float(((data.get("media") or {}).get("rate")) or 1.0)

    def _apply_speed(self, speed: float, target_object: str = "") -> float:
        """把页面里所有 video 的 playbackRate 设成 speed，返回**实际生效**的倍速。

        学习通播放器是 video.js 包的一层。直接改 `v.playbackRate` 有时会被
        播放器的内部控制重置（设 16 读回来还是 1），必须同时调它的 API：
            videojs.getPlayers()[id].playbackRate(16)
        这里两种都试，最后读回真实值回报给上层——不然日志写着「16x」，
        实际还在 1x 播（用户看到的就是「倍速没效果」）。

        注意：**不要**用 Object.defineProperty 覆盖 playbackRate 的 setter。
        实测那样会让 Chromium 的媒体管线卡住（currentTime 不再增长），
        播放器也就再不上报了。
        """
        js = r"""
(function(){
  const TARGET = __TARGET__;
  const entries = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 8) return;
    entries.push({doc: doc, hint: hint || ''});
    let frames = [];
    try { frames = doc.querySelectorAll('iframe'); } catch (e) {}
    for (const f of frames) {
      try {
        const d = f.contentDocument;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      } catch (e) {}
    }
  }
  collect(document, '', 0);
  const targeted = TARGET ? entries.filter(e => e.hint.indexOf(TARGET) >= 0) : [];
  const docs = (TARGET ? targeted : entries).map(e => e.doc);
  const SPEED = %SPEED%;
  let n = 0;
  const rates = [];
  const viaApi = [];

  // ① video.js 的官方 API —— 它自己会同步 UI 和内部状态。
  //    关键：先扩展播放器允许的倍速档位（默认 playbackRates 常只到 2x，
  //    直接 playbackRate(4) 会被忽略/重置回 2x），把目标倍速加进档位后才能生效。
  for (const d of docs) {
    try {
      const w = d.defaultView;
      if (!w || !w.videojs || typeof w.videojs.getPlayers !== 'function') continue;
      const players = w.videojs.getPlayers() || {};
      for (const id in players) {
        try {
          const p = players[id];
          if (p && typeof p.playbackRate === 'function') {
            const want = [0.5, 1, 1.5, 2, 3, 4, 6, 8, 16];
            try { if (p.options_) p.options_.playbackRates = want; } catch (e) {}
            try { if (typeof p.options === 'function') { const o = p.options(); if (o) o.playbackRates = want; } } catch (e) {}
            try { p.playbackRates = want; } catch (e) {}
            p.playbackRate(SPEED);
            viaApi.push(id);
          }
        } catch (e) {}
      }
    } catch (e) {}
  }

  // ② 直接设 playbackRate + 必要时拉起播放；并延迟重申几次压过播放器的瞬时重置
  for (const d of docs) {
    let vs = []; try { vs = d.querySelectorAll('video, audio'); } catch (e) {}
    for (const v of vs) {
      try {
        if (Math.abs((v.playbackRate || 1) - SPEED) > 0.01) v.playbackRate = SPEED;
        n++;
        rates.push(Math.round((v.playbackRate || 1) * 100) / 100);
        // 播放器可能在本次返回后异步把倍速改回 2x，延迟重申几次压过它
        try {
          for (const t of [120, 450, 1200, 2500]) {
            (function(tt){
              setTimeout(function(){
                try { if (Math.abs((v.playbackRate || 1) - SPEED) > 0.01) v.playbackRate = SPEED; } catch (e) {}
              }, tt);
            })(t);
          }
        } catch (e) {}
      } catch (e) { rates.push(-1); }
    }
  }
  const best = rates.length ? Math.max.apply(null, rates) : 0;
  return JSON.stringify({n: n, best: best, rates: rates, api: viaApi});
})()
""".replace("%SPEED%", f"{speed:g}").replace("__TARGET__", json.dumps(target_object or ""))
        try:
            res = self._cdp.evaluate(js)
        except Exception as exc:
            emit_log("DEBUG", MODULE, f"设置倍速失败：{exc}", self.account_id)
            return 0.0
        try:
            data = json.loads(res or "{}")
        except ValueError:
            return 0.0
        actual = float(data.get("best") or 0)
        if data.get("n") and abs(actual - speed) > 0.5:
            emit_log("WARN", MODULE,
                     f"倍速没生效：想设 {speed:g}x，实际 {actual:g}x"
                     f"（video.js api={data.get('api')}，rates={data.get('rates')}）",
                     self.account_id)
        return actual

    def _play(self, course: dict, task: dict, url: str, max_wait: float,
              should_stop=None) -> bool:
        cdp = self._cdp
        if cdp is None:
            return False
        target_object = str(task.get("object_id") or "")
        probe_js = PROBE_JS.replace("__TARGET__", json.dumps(target_object))
        play_js = PLAY_JS.replace("__TARGET__", json.dumps(target_object))
        activate_js = ACTIVATE_TARGET_JS.replace(
            "__TARGET__", json.dumps(target_object))
        try:
            cdp.call("Page.navigate", url=url)
        except Exception as exc:
            emit_log("WARN", MODULE, f"Page.navigate 失败：{str(exc)[:80]}", self.account_id)
        time.sleep(2)
        # 校验真的导航走了：用 CDP 的导航历史（浏览器进程直接给，不依赖页面 JS）
        here = ""
        for attempt in range(8):
            if should_stop and should_stop():
                return False
            here = cdp.current_url()
            if here.startswith("http") and "about:blank" not in here:
                break
            if attempt == 0:
                emit_log("INFO", MODULE,
                         f"导航未生效（{here!r}），重试 navigate / location.href",
                         self.account_id)
            try:
                cdp.call("Page.navigate", url=url)
            except Exception as exc:
                emit_log("DEBUG", MODULE, f"navigate 重试失败：{exc}", self.account_id)
            try:
                cdp.evaluate(f"location.href = {json.dumps(url)}")
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            time.sleep(2)
        emit_log("INFO", MODULE,
                 f"打开章节：{task.get('title', '')[:30]}（{here[:60]}）", self.account_id)
        try:
            cdp.call("Page.bringToFront")
        except Exception:
            logger.debug("ignored exception (best-effort)", exc_info=True)
        self._select_task_card(task)
        if target_object:
            try:
                activated = json.loads(cdp.evaluate(activate_js) or "{}")
                if activated.get("ok"):
                    emit_log("DEBUG", MODULE, "已定位并展开目标任务 iframe",
                             self.account_id)
                    time.sleep(2)
            except Exception as exc:
                emit_log("DEBUG", MODULE, f"展开目标任务失败：{str(exc)[:60]}",
                         self.account_id)

        if self._stop_for_face_verification(task):
            return False

        # 非视频任务（PPT/PDF 文档）：
        # ⚠️ 单纯滚动**完全不上报**（实测抓包 0 条请求，服务端不记账，
        # 所以用户看到「好多 PPT 没完成」）。真正的完成入口在 PDF 模块里：
        #     bindScroll: if (panView.scrollHeight == panView.clientHeight)
        #                     !checkJobFinish() && finishJob();
        # 也就是**调 finishJob()** 才会发上报。这里两手都做：
        # 先把 panView 滚到底（长文档需要），再直接调 finishJob()。
        task_type = str(task.get("task_type") or "")
        extra = task.get("extra") or {}
        module = str(extra.get("module") or extra.get("raw_type") or "")
        if module == "insertbook":
            ok = self._finish_insertbook_job(should_stop=should_stop)
            emit_log("INFO" if ok else "WARN", MODULE,
                     f"电子书阅读完成调用：{'已触发阅读器上报' if ok else '未找到阅读器完成入口'}",
                     self.account_id)
            time.sleep(3)
            return ok
        if task_type not in ("video", "audio", ""):
            rounds = self._scroll_to_bottom(should_stop=should_stop)
            if should_stop and should_stop():
                return False
            emit_log("INFO", MODULE,
                     f"非视频任务（{task_type}）：已滚动 {rounds} 屏", self.account_id)
            ok = self._finish_document_job()
            emit_log("INFO" if ok else "WARN", MODULE,
                     f"文档完成调用：{'finishJob 已执行' if ok else '没找到 PDF 模块的 finishJob'}",
                     self.account_id)
            time.sleep(3)
            # finishJob 没找到时不能报 True：上层把 True 当“动作完成”进入服务端
            # 回查，回查不到又重试，每次重开页面滚 24 屏，纯空耗。如实返回，
            # 由调用方决定是否兜底（insertbook 分支同样返回 ok）。
            return ok

        # 等页面里出现带 src 的 video
        started = time.time()
        state = {}
        while time.time() - started < 60:
            if should_stop and should_stop() or getattr(self, "_stopping", False):
                return False
            time.sleep(3)
            if self._stop_for_face_verification(task):
                return False
            try:
                data = json.loads(cdp.evaluate(probe_js))
            except Exception as exc:
                # CDP 断链不能吞掉续等 60 秒（close_for/shutdown 落在该阶段
                # 时要能立刻退出释放锁）；瞬时 JS 异常继续等。
                if _is_cdp_error(exc):
                    raise
                continue
            state = data.get("media") or {}
            if state.get("dur"):
                break
        if not state.get("dur"):
            # 还没取到时长：主动 play 一次再等
            try:
                cdp.evaluate(play_js)
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)
            for _ in range(10):
                if should_stop and should_stop() or getattr(self, "_stopping", False):
                    return False
                time.sleep(3)
                if self._stop_for_face_verification(task):
                    return False
                try:
                    data = json.loads(cdp.evaluate(probe_js))
                except Exception as exc:
                    if _is_cdp_error(exc):
                        raise
                    continue
                state = data.get("media") or {}
                if state.get("dur"):
                    break
        duration = float(state.get("dur") or 0)
        if duration <= 0:
            emit_log("WARN", MODULE, "页面里没有可播放的视频源", self.account_id)
            # 传给 StudyEngine：这类任务多为「拍摄/上传视频」的作业或视频占位，重试 4 次也不会出现视频源，
            # 由上层标记为需人工处理（skipped），不再浪费重试时间。
            task["_manual_reason"] = "需人工处理：页面没有可播放的视频源（疑似需拍摄/上传视频的作业，程序无法自动播放完成）"
            return False

        emit_log("INFO", MODULE, f"视频时长 {duration:.0f}s", self.account_id)
        if self._stop_for_face_verification(task):
            return False
        # 先用真实鼠标点击启动（用户手势，学习通播放器才会上报）
        clicked = self._click_video(target_object)
        if not clicked:
            try:
                cdp.evaluate(play_js)
            except Exception as exc:
                emit_log("DEBUG", MODULE, f"play() 调用异常：{exc}", self.account_id)
        time.sleep(2)
        if self._stop_for_face_verification(task):
            return False

        # ① 拖尾模式（默认）：跳到 duration-5 真实播完最后 5 秒。
        #    实测有效——服务端 isPassed 会置 true（手动拖动同样可行）。
        #    好处是不走 HTTP 秒刷，不会撞 multimedia/log 的限流。
        if self._seek_tail:
            ok = self._seek_and_finish(
                duration, should_stop=should_stop, target_object=target_object)
            if ok:
                return True
            emit_log("WARN", MODULE, "拖尾没成功，退回倍速播放", self.account_id)

        # 秒刷：直接把 playbackRate 拉高（推文里验证过倍速不会被判异常）
        ex = task.get("extra") or {}
        prop = ex.get("property") or {}
        allow_double = str(prop.get("doublespeed", "1")) not in ("0", "false", "False")
        forced_1x = course_forced_1x(course)
        speed = self._speed() if allow_double and not forced_1x else 1.0
        if not allow_double:
            emit_log("INFO", MODULE,
                     "该视频服务端未开启倍速（doublespeed=0），按 1x 播放",
                     self.account_id)
        elif forced_1x:
            emit_log("INFO", MODULE,
                     "该课程已被播放器标记为强制 1x，后续视频按 1x 播放",
                     self.account_id)
        if speed > 1.01:
            # 自动降级倍速重试：从目标倍速逐级往下试（4x→3x→2x→1.5x→1x；
            # _speed() 已把倍速钳在 4x 以内，8x/6x 档位永远不会进入），
            # 取播放器**真正接受**的最高倍速。
            # ⚠️ 每一级必须「设完之后等过播放器的重申窗口再读」（JS 里在
            # 120/450/1200/2500ms 会重置回默认），否则读到的是瞬时值 4x，
            # 实际过几秒又变回 1x —— 用户看到的就是「设了倍速还是 1x 播」。
            ladder = [s for s in (4.0, 3.0, 2.0, 1.5, 1.0)
                      if s <= speed + 0.01] or [1.0]
            actual = 1.0
            chosen = 1.0
            for cand in ladder:
                self._apply_speed(cand, target_object)
                time.sleep(2.7 if cand > 1.01 else 0.3)
                got = self._read_rate(target_object)
                if got < cand - 0.5:
                    self._apply_speed(cand, target_object)
                    time.sleep(2.7 if cand > 1.01 else 0.3)
                    got = self._read_rate(target_object)
                actual = got
                if got >= cand - 0.5:
                    chosen = cand
                    if cand > 1.01:
                        emit_log("INFO", MODULE,
                                 f"该视频支持最高 {actual:g}x（目标 {speed:g}x），"
                                 "按此倍速播放", self.account_id)
                    break
            if chosen <= 1.01:
                force_course_1x(course)
                speed = 1.0
                emit_log(
                    "WARN", MODULE,
                    f"播放器拒绝 {self._speed():g}x，已切回 1x；"
                    "该课程后续视频默认 1x",
                    self.account_id,
                )
            else:
                speed = chosen
                if actual >= speed - 0.01:
                    emit_log("INFO", MODULE,
                             f"秒刷模式：播放速度 {actual:g}x（{duration:.0f}s 预计 "
                             f"{duration / max(actual, 0.1):.0f}s 看完）", self.account_id)
                else:
                    emit_log("WARN", MODULE,
                             f"倍速只到 {actual:g}x（目标 {self._speed():g}x），"
                             f"预计 {duration / max(actual, 1.0):.0f}s 看完", self.account_id)

        # max_wait 只算真正「看片」的窗口：导航重试/等视频出现/倍速阶梯
        # （合计最长约 2 分钟）不占预算，否则长视频临界时差这几分钟报超时。
        started = time.time()
        target = duration * WATCH_RATIO
        last = -1.0
        stall = 0
        stall_since = time.time()       # 上次有进展的时间，按「秒」判定停滞
        speed_tick = 0
        speed_rejections = 0
        resume_count = 0
        tick = 0
        while time.time() - started < max_wait:
            if should_stop and should_stop():
                return False
            if getattr(self, "_stopping", False):
                return False
            time.sleep(2 if speed > 1.01 else 5)
            try:
                data = json.loads(cdp.evaluate(probe_js))
            except Exception as exc:
                if _is_cdp_error(exc):
                    # 通信链路断了：关掉浏览器（置 _ready=False），
                    # 不然这个循环会一直空转到超时，任务变成 3600s 孤儿
                    emit_log("ERROR", MODULE,
                             f"CDP 通信中断，关闭浏览器等待重建：{str(exc)[:80]}",
                             self.account_id)
                    self.close()
                    return False
                continue
            media = data.get("media") or {}
            cur = float(media.get("cur") or 0)
            dur = float(media.get("dur") or duration)
            ended = bool(media.get("ended"))
            rate = float(media.get("rate") or 1)
            paused = bool(media.get("paused"))
            tick += 1
            # 人脸遮罩常在视频开始加载后才出现，必须持续检查。
            if tick % 3 == 0 and self._stop_for_face_verification(task):
                return False
            self._emit(course, task, cur, dur)
            # 每轮都记下真实倍速和播放状态；1x 时也定期打一次（否则 5 分钟没
            # 日志，用户以为整个程序卡死了）
            if speed > 1.01 or tick % 6 == 0:
                emit_log("DEBUG", MODULE,
                         f"进度 {cur:.0f}/{dur:.0f}s  倍速={rate:g}x  "
                         f"paused={media.get('paused')}  ready={media.get('ready')} "
                         f"visibility={media.get('visibility')} "
                         f"net={media.get('network')} error={media.get('error')} "
                         f"overlays={media.get('overlays')}",
                         self.account_id)
            # 部分课程播放器会在 2 秒后自动暂停，并把倍速重置为 1x。
            # 只靠“连续 6 次不动才点击”会变成每 14 秒前进 2 秒，永远看不完。
            if paused and not ended:
                resume_count += 1
                if resume_count <= 3 or resume_count % 20 == 0:
                    emit_log("DEBUG", MODULE,
                             f"播放器自动暂停，立即恢复（第 {resume_count} 次）",
                             self.account_id)
                self._click_video(target_object)
                if speed > 1.01:
                    self._apply_speed(speed, target_object)
                try:
                    resumed_state = json.loads(cdp.evaluate(
                        RESUME_JS.replace("__TARGET__", json.dumps(target_object))))
                except Exception:
                    resumed_state = {}
                if resumed_state.get("paused"):
                    try:
                        cdp.evaluate(play_js)
                    except Exception:
                        logger.debug("ignored exception (best-effort)", exc_info=True)
            # 播放器可能把倍速改回去，定期重申
            if speed > 1.01:
                speed_tick += 1
                if abs(rate - speed) > 0.5:
                    speed_rejections += 1
                    self._apply_speed(speed, target_object)
                    if speed_rejections >= 2:
                        force_course_1x(course)
                        speed = 1.0
                        emit_log(
                            "WARN", MODULE,
                            f"播放器持续重置为 {rate:g}x，停止强设倍速；"
                            "当前及该课程后续视频改 1x",
                            self.account_id,
                        )
                else:
                    speed_rejections = 0
                if speed > 1.01 and speed_tick % 3 == 0:
                    self._apply_speed(speed, target_object)
            if ended or cur >= target:
                emit_log("INFO", MODULE,
                         f"观看进度 {cur:.0f}/{dur:.0f}s（≥{WATCH_RATIO:.1%}），"
                         "页面播放完成，等待服务端确认",
                         self.account_id)
                # 学习通 <audio> 播放器（insertaudio/audio 模块）进度上报后还需触发模块自身的完成回调
                # proxy_completed()（greenligth + ed_complete → 上层 JC.completed）才把任务点记为完成；
                # 必须在音频模块 iframe 的 executionContext 里调用（顶层遍历 window.frames 取不到）。
                try:
                    _ex = task.get("extra") or {}
                    _is_audio = (str(task.get("task_type") or "") == "audio"
                                 or str(_ex.get("module") or "") == "insertaudio"
                                 or str(task.get("title") or "").lower().endswith((".wav", ".mp3", ".m4a")))
                    if _is_audio:
                        _n = _notify_audio_completed(cdp, self.account_id)
                        emit_log("INFO", MODULE, f"音频完成回调 proxy_completed 已触发（{_n} 个 frame），等待服务端确认", self.account_id)
                        time.sleep(2.0)
                except Exception:  # noqa: BLE001
                    pass
                return True
            if cur <= last + 0.05:
                stall += 1
                if stall % 6 == 0:      # 卡住就再点一次播放器
                    if not self._click_video(target_object):
                        try:
                            cdp.evaluate(play_js)
                        except Exception:
                            logger.debug("ignored exception (best-effort)", exc_info=True)
                # 按「秒」判停滞：1x 时 tick=5s，原来的 60 次要等 5 分钟，
                # 用户看到的就是「卡住不动」。90 秒无任何进展就放弃该任务点。
                if time.time() - stall_since >= 90:
                    err_msg = ""
                    try:
                        raw_err = (media or {}).get("error") if isinstance(media, dict) else None
                        if isinstance(raw_err, dict):
                            err_msg = str(raw_err.get("message") or raw_err.get("code") or "")
                        elif raw_err:
                            err_msg = str(raw_err)
                    except Exception:  # noqa: BLE001
                        err_msg = ""
                    emit_log("WARN", MODULE,
                             f"播放停滞在 {cur:.0f}/{dur:.0f}s 超过 90 秒，"
                             "放弃该任务点（下一轮重试）", self.account_id)
                    # 记录明确原因：StudyEngine 读到后本轮快速失败并写入课程小结，
                    # 不再在同一位置重试 4 次（同一分段断流重试无意义，换网络/稍后再试更有效）。
                    stall_txt = f"视频播放停滞在 {cur:.0f}/{dur:.0f}s 超过 90 秒"
                    if err_msg:
                        stall_txt += f"，媒体错误：{err_msg[:160]}"
                    task["_media_stall"] = stall_txt + "（建议换网络或稍后再试；本轮不再重试）"
                    return False
            else:
                stall = 0
                last = cur
                stall_since = time.time()
        emit_log("WARN", MODULE, "等待观看时长超时", self.account_id)
        return False

    def _emit(self, course: dict, task: dict, cur: float, dur: float) -> None:
        bus_payload = {
            "account_id": self.account_id,
            "course_ref": course.get("id"),
            "course_name": course.get("name", ""),
            "chapter": task.get("chapter_name", "") or "",
            "title": task.get("title", ""),
            "task_type": task.get("task_type"),
            "state": "playing",
            "current_time": cur,
            "duration": dur,
            "media_count": 1,
            "task_id": task.get("id"),
        }
        from ..core.bus import bus

        bus.emit(EV_TASK, bus_payload)


_runners: dict[str, CdpPlaybackRunner] = {}
_runners_lock = threading.Lock()
#: 后台清理线程注册表：清理线程是**非 daemon**（daemon 线程在解释器退出时
#: 被掐死，taskkill 跑不完就留下浏览器僵尸进程），close_all 退出前限时 join。
_SHUTDOWN_THREADS: set[threading.Thread] = set()
_SHUTDOWN_THREADS_LOCK = threading.Lock()


def runner_for(session) -> CdpPlaybackRunner:
    key = getattr(session, "uid", "") or str(getattr(session, "account_id", ""))
    with _runners_lock:
        runner = _runners.get(key)
        if runner is None:
            runner = CdpPlaybackRunner(session)
            _runners[key] = runner
        return runner


def close_for(uid: str) -> None:
    """按 uid 关闭并移除缓存 runner（重新登录/会话更新后由调用方触发）。

    runner_for 按 uid 永久缓存且 ensure() 只在重建时重灌 Cookie，
    不主动作废的话，重新登录后页面任务会一直用旧 Cookie 跑到进程结束。
    """
    key = str(uid or "")
    with _runners_lock:
        stale = [k for k, r in _runners.items()
                 if k == key or getattr(r, "uid", "") == key]
        runners = [_runners.pop(k, None) for k in stale]
    for r in runners:
        if r is not None:
            try:
                r.shutdown()
            except Exception:
                logger.debug("ignored exception (best-effort)", exc_info=True)


def cdp_executor_factory(session, gate=None, config: dict[str, str] | None = None):
    """给 Scheduler 用：返回 ``(course, task) -> bool``。"""

    def _executor(course: dict, task: dict) -> bool:
        runner = runner_for(session)
        enc = ""
        try:
            enc = session.api.get_chapter_enc(
                course.get("course_id", ""), course.get("clazz_id", ""),
                task.get("knowledge_id") or "")
        except Exception as exc:
            emit_log("WARN", MODULE, f"取章节 enc 失败：{exc}", getattr(session, "account_id", None))
        should_stop = (lambda: gate.stopped) if gate is not None else None
        return runner.run_task(course, task, enc, should_stop=should_stop, config=config)

    return _executor


def close_all() -> None:
    with _runners_lock:
        runners = list(_runners.values())
        _runners.clear()
    for r in runners:
        r.shutdown()
    # 退出路径：限时等清理线程把 taskkill 跑完，避免留下浏览器僵尸进程。
    with _SHUTDOWN_THREADS_LOCK:
        threads = list(_SHUTDOWN_THREADS)
    deadline = time.time() + 30.0
    for t in threads:
        t.join(timeout=max(0.0, deadline - time.time()))


