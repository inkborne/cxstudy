# -*- coding: utf-8 -*-
"""验证三件事：停止能中断、已提交会跳过、非测验不答。"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, ConfigRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.quiz import QuizAborted, QuizSolver  # noqa: E402
from app.engines.study import StudyEngine  # noqa: E402


class FakeGate:
    """前 N 次 wait 返回 True，之后返回 False（模拟点停止）。"""

    def __init__(self, allow: int = 1):
        self.allow = allow
        self.calls = 0

    def wait(self) -> bool:
        self.calls += 1
        return self.calls <= self.allow

    def sleep(self, sec: float) -> bool:
        return self.wait()


def test_stop() -> None:
    gate = FakeGate(allow=2)
    solver = QuizSolver.__new__(QuizSolver)
    solver.gate = gate
    print("=== 停止信号 ===")
    try:
        solver._nap(10)
        print("  ❌ _nap 没被中断")
    except QuizAborted:
        print(f"  ✅ _nap 第 {gate.calls} 次检查时中断（没有傻等 10 秒）")


def test_states() -> None:
    print("\n=== 已提交检测 ===")
    cases = [
        ('<input id="stuStatus" value="3">', "已提交"),
        ('stuStatus = "4"', "已批阅"),
        ('<input name="submit" value="true">', "submit=true"),
        ("isFiled = 1", "isFiled=1"),
        ("<p>已提交</p>", "页面提示"),
        ('<input id="stuStatus" value="0">', "未提交"),
        ("", "空页面"),
    ]
    for html, want in cases:
        got = QuizSolver._submitted_state(html)
        mark = "✅" if bool(got) == (want not in ("未提交", "空页面")) else "❌"
        print(f"  {mark} {want:12} -> {got!r}")

    print("\n=== 特殊题型检测 ===")
    for html, want in [
        ('qtype="0"', "normal"),
        ('<input name="fileUpload">', "unsupported"),
        ("请上传附件", "unsupported"),
        ("作图题：画出接线图", "unsupported"),
    ]:
        got = QuizSolver._work_kind(html)
        print(f"  {'✅' if got == want else '❌'} {want:12} -> {got}")


def test_quiz_only_filter() -> None:
    print("\n=== 仅答题模式：非测验跳过 ===")
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"])
         if "可编程" in x["name"]][0]
    qs = [t for t in TaskRepo.list_for_course(c["id"], pending_only=True)
          if t["task_type"] == "quiz"]
    cfg = ConfigRepo.load_all()
    cfg["study.quiz_only"] = "1"
    eng = StudyEngine(session=s, config=cfg)
    kept, dropped = [], []
    for t in qs:
        title = t.get("title") or ""
        if any(k in title for k in ("测验", "测试", "考试", "练习")):
            kept.append(title)
        else:
            dropped.append(title)
    print(f"  会答 {len(kept)} 个：{kept[:6]}")
    print(f"  会跳过 {len(dropped)} 个：{dropped[:8]}")


if __name__ == "__main__":
    test_stop()
    test_states()
    test_quiz_only_filter()
