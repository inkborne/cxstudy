# -*- coding: utf-8 -*-
"""验证 Edge 无窗口模式是否保留学习通所需的 H.264/AAC 解码能力。"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.browser.cdp_runner import (  # noqa: E402
    CDP,
    browser_path,
    terminate_process_tree,
)

JS = """
(() => {
  const v = document.createElement('video');
  return JSON.stringify({
    h264: v.canPlayType('video/mp4; codecs="avc1.42E01E"'),
    aac: v.canPlayType('audio/mp4; codecs="mp4a.40.2"'),
    mp4: v.canPlayType('video/mp4'),
    vp9: v.canPlayType('video/webm; codecs="vp9"')
  });
})()
"""


def main() -> int:
    port = random.randint(9900, 10900)
    profile = tempfile.mkdtemp(prefix="cxheadless_")
    kwargs = {"creationflags": 0x08000000} if os.name == "nt" else {}
    proc = subprocess.Popen([
        browser_path(),
        "--headless=new",
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check",
        "--mute-audio", "--autoplay-policy=no-user-gesture-required",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-background-media-suspend",
        "--disable-features=CalculateNativeWinOcclusion",
        "--disable-gpu", "--disable-dev-shm-usage", "--no-sandbox",
        "--window-size=1280,860",
        "about:blank",
    ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
       stderr=subprocess.DEVNULL, **kwargs)
    cdp = CDP(port)
    try:
        cdp.attach(timeout=20)
        time.sleep(1)
        raw = cdp.evaluate(JS)
        print("canPlayType:", raw)
        data = json.loads(raw or "{}")
        return 0 if data.get("h264") and data.get("aac") else 2
    finally:
        cdp.close()
        terminate_process_tree(proc)
        try:
            import shutil

            shutil.rmtree(profile, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
