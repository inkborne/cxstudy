# -*- coding: utf-8 -*-
"""从 cards 的 mArg 里挖签名相关的字段（defenc / mtEnc / attDurationEnc 等）。

学习通的 multimedia/log 签名很可能用服务端下发的密钥算，而不是纯字段拼接。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402

KEYS = ("defenc", "enc", "mtEnc", "attDurationEnc", "attDuration", "duration",
        "objectid", "objectId", "jobid", "otherInfo", "clipTime", "isdrag")


def walk(obj, prefix="", depth=0, out=None):
    if out is None:
        out = []
    if depth > 4:
        return out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else k
            if isinstance(v, (dict, list)):
                walk(v, key, depth + 1, out)
            else:
                out.append((key, v))
    elif isinstance(obj, list):
        for i, v in enumerate(obj[:3]):
            walk(v, f"{prefix}[{i}]", depth + 1, out)
    return out


def main() -> int:
    accounts = AccountRepo.list_all()
    acc = accounts[-1]
    session = AccountSession(acc)
    courses = [c for c in CourseRepo.list_for_account(acc["id"]) if "可编程" in c["name"]]
    course = courses[0]
    tasks = [t for t in TaskRepo.list_for_course(course["id"]) if t["task_type"] == "video"]
    task = tasks[0]
    print(f"课程={course['name']} clazz={course['clazz_id']}")
    print(f"任务={task['title'][:40]} kid={task['knowledge_id']}")

    cards = session.api.get_cards(course["course_id"], course["clazz_id"],
                                  task["knowledge_id"])
    if not cards:
        print("拿不到 cards")
        return 1
    marg = cards.get("mArg") or {}
    print("\n=== mArg 顶层 keys ===")
    print(sorted(marg.keys()) if isinstance(marg, dict) else type(marg))

    flat = walk(marg)
    print(f"\n=== 含签名/时长关键字的字段（共 {len(flat)} 项）===")
    for k, v in flat:
        lk = k.lower()
        if any(t in lk for t in ("enc", "duration", "objectid", "jobid", "clip", "answerid")):
            print(f"  {k} = {str(v)[:90]}")

    print("\n=== defaults ===")
    defaults = marg.get("defaults") if isinstance(marg, dict) else None
    if isinstance(defaults, dict):
        for k, v in defaults.items():
            print(f"  defaults.{k} = {str(v)[:80]}")
    Path(ROOT, "_marg_dump.json").write_text(
        json.dumps(marg, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n完整 mArg 已写入 _marg_dump.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
