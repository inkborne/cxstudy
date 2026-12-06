# -*- coding: utf-8 -*-
"""核对秒刷实现：把关键代码段原样打印出来，跟说明对照。"""

from __future__ import annotations

import inspect
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.browser import mixed  # noqa: E402
from app.engines.media_report import MediaReporter  # noqa: E402
from app.engines.study import StudyEngine  # noqa: E402


def cut(src: str, start: str, end: str | None = None, pad: int = 0) -> str:
    i = src.find(start)
    if i < 0:
        return f"(未找到 {start!r})"
    if end:
        j = src.find(end, i)
        return src[i:j + pad] if j > 0 else src[i:i + 800]
    return src[i:i + 800]


def main() -> int:
    print("=" * 70)
    print("① 视频：单包开关与分支（MediaReporter.report_task）")
    print("=" * 70)
    src = inspect.getsource(MediaReporter.report_task)
    for line in src.splitlines():
        s = line.strip()
        if s.startswith("single =") or "single_packet" in s:
            print("  ", s)
    print()
    print(cut(src, "if single:", "return True") + "return True")

    print()
    print("=" * 70)
    print("② 视频：请求参数键列表")
    print("=" * 70)
    i = src.find("def _send")
    body = src[i:i + 1500]
    keys = re.findall(r'"(\w+)":', body)
    print("  ", keys)

    print()
    print("=" * 70)
    print("③ 视频：风控判定")
    print("=" * 70)
    print(cut(src, "blocked = (", "raise RiskBlocked", pad=80))

    print()
    print("=" * 70)
    print("④ PPT：_do_doc 的 jtoken 来源与判定")
    print("=" * 70)
    ds = inspect.getsource(StudyEngine._do_doc)
    print(cut(ds, 'jtoken = str(', 'job_id = str(', pad=30))
    print("  ...")
    print(cut(ds, "body = getattr", 'raise NeedPageFallback', pad=70))

    print()
    print("=" * 70)
    print("⑤ 分派：mixed._executor 里视频走哪条")
    print("=" * 70)
    ms = inspect.getsource(mixed.mixed_executor_factory)
    for line in ms.splitlines():
        if "cdp_executor(course, task)" in line or "reporter.report_task" in line \
           or "speed_mode" in line or "DOCUMENT" in line:
            print("  ", line.strip())

    print()
    print("=" * 70)
    print("⑥ 分派：study._dispatch 里 document 优先 HTTP")
    print("=" * 70)
    esp = inspect.getsource(StudyEngine._dispatch)
    print(cut(esp, "if ttype in (TaskType.DOCUMENT.value", "NeedPageFallback", pad=30))
    return 0


if __name__ == "__main__":
    sys.exit(main())
