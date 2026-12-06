# -*- coding: utf-8 -*-
"""用系统 Edge + CDP（纯标准库）验证：真实浏览器里视频能不能播。

QtWebEngine 不含 H.264/AAC 解码器（已验证 canPlayType 返回空），所以播放必须
交给系统浏览器。pip 装不上 playwright，这里手写最小 CDP 客户端。

    set CX_DATA_DIR=dist\\data
    python tools/probe_cdp.py [课程名关键字]
"""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, ChapterRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

EDGE = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

PROBE_JS = r"""
(() => {
  const docs=[document];
  for (let i=0;i<docs.length && docs.length<12;i++){
    try{ docs[i].querySelectorAll('iframe').forEach(f=>{
      try{ const d=f.contentDocument; if(d && docs.indexOf(d)<0) docs.push(d); }catch(e){}
    }); }catch(e){}
  }
  const items=[];
  for (const d of docs){
    let vs=[]; try{ vs=d.querySelectorAll('video, audio'); }catch(e){}
    for (const v of vs){
      items.push({src:(v.currentSrc||v.src||'').slice(0,80), dur:v.duration||0,
                  cur:v.currentTime||0, paused:v.paused, ready:v.readyState});
    }
  }
  const v0 = document.createElement('video');
  return JSON.stringify({docs: docs.length, items: items,
    h264: v0.canPlayType('video/mp4; codecs="avc1.42E01E"')});
})()
"""


def _edge_path() -> str:
    for p in EDGE:
        if Path(p).exists():
            return p
    raise RuntimeError("Edge not found")


def _http_json(port: int, path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


class WS:
    """最小 WebSocket 客户端（只处理文本帧）。"""

    def __init__(self, url: str, timeout: float = 20.0):
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, _, path = rest.partition("/")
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
            raise RuntimeError(f"ws handshake bad: {head[:120]!r}")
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
        header = bytes([0x81])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def recv(self) -> str:
        hdr = self._read(2)
        opcode = hdr[0] & 0x0F
        n = hdr[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._read(8))[0]
        data = self._read(n)
        if opcode == 0x8:
            raise RuntimeError("ws close frame")
        return data.decode("utf-8", "ignore")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class CDP:
    def __init__(self, port: int = 9222):
        self.port = port
        self.ws: WS | None = None
        self._id = 0

    def attach(self, timeout: float = 20.0) -> None:
        deadline = time.time() + timeout
        target = None
        while time.time() < deadline:
            try:
                for t in _http_json(self.port, "/json"):
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        target = t
                        break
            except Exception:
                pass
            if target:
                break
            time.sleep(0.5)
        if not target:
            raise RuntimeError("no CDP target")
        self.ws = WS(target["webSocketDebuggerUrl"])

    def call(self, method: str, **params):
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        deadline = time.time() + 30
        while time.time() < deadline:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error: {msg['error']}")
                return msg.get("result")
        raise RuntimeError("CDP timeout")

    def evaluate(self, expr: str):
        res = self.call("Runtime.evaluate", expression=expr, returnByValue=True,
                        awaitPromise=True)
        if "exceptionDetails" in (res or {}):
            raise RuntimeError(str(res["exceptionDetails"])[:200])
        return (res or {}).get("result", {}).get("value")


PLAY_JS = r"""
(() => {
  const all = [];
  const docs = [document];
  for (let i = 0; i < docs.length && docs.length < 12; i++) {
    try { docs[i].querySelectorAll('iframe').forEach(f => {
      try { const d = f.contentDocument; if (d && docs.indexOf(d) < 0) docs.push(d); } catch (e) {}
    }); } catch (e) {}
  }
  for (const d of docs) {
    let vs = []; try { vs = d.querySelectorAll('video'); } catch (e) {}
    for (const v of vs) all.push(v);
  }
  const withSrc = all.filter(v => (v.currentSrc || v.src || '').indexOf('http') === 0);
  if (!withSrc.length) return JSON.stringify({ok: false, reason: 'no video with src',
                                              total: all.length});
  const v = withSrc[withSrc.length - 1];
  v.muted = true;
  let err = '';
  try { const p = v.play(); if (p && p.catch) p.catch(e => { err = String(e); }); }
  catch (e) { err = String(e); }
  return JSON.stringify({ok: true, total: all.length, src: (v.currentSrc || v.src).slice(0, 70),
                         err: err, dur: v.duration || 0});
})()
"""


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else "可编程"
    acc = AccountRepo.list_all()[0]
    session = AccountSession(acc)
    course = [c for c in CourseRepo.list_for_account(acc["id"]) if keyword in c["name"]][0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    if not tasks:
        print("no video task")
        return 1
    task = tasks[0]
    enc = session.api.get_chapter_enc(course["course_id"], course["clazz_id"],
                                      task["knowledge_id"] or "")
    url = (f"https://mooc1.chaoxing.com/mycourse/studentstudy?"
           f"chapterId={task['knowledge_id']}&courseId={course['course_id']}"
           f"&clazzid={course['clazz_id']}&cpi={course.get('cpi') or ''}"
           f"&enc={enc}&mooc2=1")
    print("task:", task["title"])
    print("url:", url[:140])

    profile_dir = tempfile.mkdtemp(prefix="cxedge_")
    edge = subprocess.Popen([
        _edge_path(),
        "--remote-debugging-port=9222",
        f"--user-data-dir={profile_dir}",
        "--no-first-run", "--no-default-browser-check", "--mute-audio",
        "--disable-blink-features=AutomationControlled",
        "--autoplay-policy=no-user-gesture-required",
        "--window-position=40,40", "--window-size=1280,860",
        url,
    ])
    try:
        cdp = CDP(9222)
        cdp.attach(timeout=25)

        # 注入 cookie（先导航到域名，再设置）
        cdp.call("Network.enable")
        for name, value in session.cookies().items():
            try:
                cdp.call("Network.setCookie", name=str(name), value=str(value),
                         domain=".chaoxing.com", path="/")
            except Exception:
                pass
        cdp.call("Page.navigate", url=url)
        print("navigated")

        for i in range(6):
            time.sleep(3)
            try:
                data = json.loads(cdp.evaluate(PROBE_JS))
            except Exception as exc:
                print(f"  probe#{i} failed: {str(exc)[:120]}")
                continue
            items = data.get("items") or []
            print(f"\n--- probe#{i} docs={data.get('docs')} media={len(items)} "
                  f"h264={data.get('h264')!r}")
            for it in items[:3]:
                print("   ", json.dumps(it, ensure_ascii=False))

        # 试着真正播放
        print("\n=== 触发播放 ===")
        try:
            print("play:", cdp.evaluate(PLAY_JS))
        except Exception as exc:
            print("play failed:", str(exc)[:150])
        for i in range(15):
            time.sleep(4)
            try:
                data = json.loads(cdp.evaluate(PROBE_JS))
            except Exception:
                continue
            for it in (data.get("items") or []):
                if it.get("src", "").startswith("http") and "cards" not in it["src"]:
                    print(f"  +{4*(i+1)}s  cur={it['cur']:.1f}/{it['dur']:.1f} "
                          f"ready={it['ready']} paused={it['paused']}")
                    break
            else:
                print(f"  +{4*(i+1)}s  (no media with src)")

        # 截图 + 把视频元素的详细状态导出来（判断是防盗链还是播放器没初始化）
        try:
            shot = cdp.call("Page.captureScreenshot", format="png")
            out = Path(ROOT) / "_cdp_shot.png"
            out.write_bytes(base64.b64decode(shot["data"]))
            print("\nscreenshot ->", out)
        except Exception as exc:
            print("screenshot failed:", str(exc)[:120])
        try:
            detail = cdp.evaluate(r"""
(() => {
  const docs=[document];
  for (let i=0;i<docs.length && docs.length<12;i++){
    try{ docs[i].querySelectorAll('iframe').forEach(f=>{
      try{ const d=f.contentDocument; if(d && docs.indexOf(d)<0) docs.push(d); }catch(e){}
    }); }catch(e){}
  }
  const out=[];
  for (const d of docs){
    let vs=[]; try{ vs=d.querySelectorAll('video'); }catch(e){}
    for (const v of vs){
      out.push({src:(v.currentSrc||v.src||''), networkState:v.networkState,
                readyState:v.readyState, err: v.error ? v.error.code : null,
                errMsg: v.error ? v.error.message : null,
                w:v.clientWidth, h:v.clientHeight, paused:v.paused});
    }
  }
  return JSON.stringify(out, null, 1);
})()
""")
            print("video detail:", detail[:900])
        except Exception as exc:
            print("detail failed:", str(exc)[:120])
    finally:
        try:
            edge.terminate()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
