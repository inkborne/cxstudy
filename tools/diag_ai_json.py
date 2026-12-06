# -*- coding: utf-8 -*-
"""调试 AI 的 JSON 输出格式。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.engines.ai import ask, ask_json  # noqa: E402

KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()

PROMPT = """下面是课程测验的题目。请逐题给出答案，输出 JSON 数组，每项形如 {"no":1,"answer":"C"}。
1. [简答题] 你能找到一瓶矿泉水的更多用途吗?请列举
2. [简答题] 简述发散思维的方式有哪些"""


def main() -> int:
    if not KEY:
        print("Set DEEPSEEK_API_KEY before running this diagnostic.", file=sys.stderr)
        return 2
    raw = ask(PROMPT + "\n\n只输出 JSON，不要代码块标记。", KEY, timeout=60)
    print(f"raw 长度 {len(raw)}")
    print("raw 内容:")
    print(raw[:800])
    print("\nask_json 解析结果:", ask_json(PROMPT, KEY, timeout=60))
    return 0


if __name__ == "__main__":
    sys.exit(main())
