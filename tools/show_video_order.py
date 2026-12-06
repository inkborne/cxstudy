# -*- coding: utf-8 -*-
"""核对视频执行顺序：秒刷（用户开启时）在前，页面播放在后；默认仍是页面播放。"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.browser import mixed  # noqa: E402
from app.constants import DEFAULT_CONFIG  # noqa: E402


def main() -> int:
    print("默认 study.speed_mode =", repr(DEFAULT_CONFIG.get("study.speed_mode")),
          "（'0' = 视频默认不开秒刷）")
    print("默认 study.video_speed =", repr(DEFAULT_CONFIG.get("study.video_speed")))
    print("默认 speed.single_packet =", repr(DEFAULT_CONFIG.get("speed.single_packet")))
    print()

    src = inspect.getsource(mixed.mixed_executor_factory)
    i_speed = src.find("and speed_mode:")
    i_page = src.find("页面播放（倍速见下方日志）")
    i_report = src.find("reporter.report_task")
    print(f"秒刷分支位置   = {i_speed}")
    print(f"report_task    = {i_report}")
    print(f"页面播放位置   = {i_page}")
    print()
    print("顺序判定：")
    print("  秒刷分支在 report_task 之前 :", 0 < i_speed < i_report)
    print("  report_task 在页面播放之前  :", 0 < i_report < i_page)
    print("  → 用户开启秒刷时直接秒刷，不再先开浏览器:", 0 < i_report < i_page)
    print()

    print("=" * 68)
    print("视频分支实际代码")
    print("=" * 68)
    start = src.find("# 视频有两条路")
    end = src.find("if use_builtin and ttype in BUILTIN_TYPES")
    print(src[start:end].rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
