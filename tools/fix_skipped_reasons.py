# -*- coding: utf-8 -*-
"""把 study.py 里裸的 TaskFailed("skipped") 补上具体原因。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
P = ROOT / "app" / "engines" / "study.py"

REPLACEMENTS = [
    # 非测验类作业
    (
        'emit_log("DEBUG", MODULE, f"非测验类作业，跳过：{title[:30]}",\n'
        '                         self.session.account_id)\n'
        '                raise TaskFailed("skipped")',
        'emit_log("DEBUG", MODULE, f"非测验类作业，跳过：{title[:30]}",\n'
        '                         self.session.account_id)\n'
        '                raise TaskFailed("skipped:非测验类作业")',
    ),
    # QuizSolver 返回 skipped（已提交/作业不可访问/题型不支持）
    (
        'raise TaskFailed("skipped")',
        'raise TaskFailed(f"skipped:{result.get(\'detail\') or \'跳过\'}")',
    ),
]


def main() -> int:
    src = P.read_text(encoding="utf-8")
    before = src.count('raise TaskFailed("skipped")')
    print(f"替换前裸 skipped 数量: {before}")

    # 只替换出现在 _do_quiz 里的那几处（带 result 上下文）
    lines = src.split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        if 'raise TaskFailed("skipped")' not in line:
            out.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        # 往前找 20 行内有没有 result.get("skipped")
        window = "\n".join(lines[max(0, i - 20):i])
        if 'result.get("skipped")' in window:
            out.append(f'{indent}raise TaskFailed(f"skipped:{{result.get(\'detail\') or \'跳过\'}}")')
        elif "非测验" in window:
            out.append(f'{indent}raise TaskFailed("skipped:非测验类作业")')
        elif "题目接口无数据" in window:
            out.append(f'{indent}raise TaskFailed("skipped:题目接口无数据")')
        elif "答案未命中" in window:
            out.append(f'{indent}raise TaskFailed("skipped:答案未命中")')
        else:
            out.append(f'{indent}raise TaskFailed("skipped:其他原因")')
    src = "\n".join(out)
    P.write_text(src, encoding="utf-8")
    print(f"剩余裸 skipped: {src.count(chr(34) + 'skipped' + chr(34))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
