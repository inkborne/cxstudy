# -*- coding: utf-8 -*-
"""验证关键假设：QtWebEngine 到底能不能解码学习通的 h264/mp4。

Qt 官方构建的 QtWebEngine **不含专有编解码器**（H.264/AAC），如果这里返回空，
那 `duration=0`、`video` 无源就全部解释得通——不是播放器没初始化，是没法解码。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "QTWEBENGINE_CHROMIUM_FLAGS",
    "--no-sandbox --disable-gpu --disable-background-timer-throttling",
)

from PySide6.QtCore import QTimer, QUrl  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

JS = """
(() => {
  const v = document.createElement('video');
  const probe = {
    h264: v.canPlayType('video/mp4; codecs="avc1.42E01E"'),
    mp4:  v.canPlayType('video/mp4'),
    aac:  v.canPlayType('audio/mp4; codecs="mp4a.40.2"'),
    webm: v.canPlayType('video/webm; codecs="vp8"'),
    vp9:  v.canPlayType('video/webm; codecs="vp9"'),
    ogg:  v.canPlayType('video/ogg; codecs="theora"'),
  };
  return JSON.stringify(probe);
})()
"""


def main() -> int:
    app = QApplication([])
    profile = QWebEngineProfile("codecprobe", app)
    page = QWebEnginePage(profile, app)
    page.loadFinished.connect(lambda ok: page.runJavaScript(JS, 0, done))
    page.load(QUrl("about:blank"))
    QTimer.singleShot(20000, app.quit)
    return app.exec()


def done(result) -> None:
    print("canPlayType:", result)
    import json

    try:
        data = json.loads(result)
    except (ValueError, TypeError):
        data = {}
    if not data.get("h264"):
        print("\n>>> 结论：QtWebEngine 不能解码 H.264/MP4 —— 这就是视频 duration=0 的原因")
    else:
        print("\n>>> 能解码 H.264，问题在别处")
    QApplication.quit()


if __name__ == "__main__":
    sys.exit(main())
