# -*- coding: utf-8 -*-
"""查章节里每个 attachment 的完成标记，确认拖动播放到底有没有被记账。"""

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


def main() -> int:
    kid = sys.argv[1] if len(sys.argv) > 1 else "1236000564"
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    cards = s.api.get_cards(c["course_id"], c["clazz_id"], kid, num=0)
    # get_cards 返回 {"ok":.., "tasks":[..], "defaults":.., ...}，不是卡片列表
    print(f"章节 {kid}  返回类型={type(cards).__name__}")
    tasks = cards.get("tasks") if isinstance(cards, dict) else cards
    print(f"tasks: {type(tasks).__name__} 长度={len(tasks) if tasks else 0}\n")
    if isinstance(tasks, dict):
        tasks = list(tasks.values())

    for ci, card in enumerate(tasks or []):
        if not isinstance(card, dict):
            print(f"card{ci} 非 dict: {str(card)[:100]}")
            continue
        atts = card.get("attachments") or []
        print(f"--- card{ci}: {len(atts)} 个 attachment  keys={list(card.keys())[:8]} ---")
        for att in atts:
            if not isinstance(att, dict):
                print("  非 dict:", str(att)[:80])
                continue
            prop = att.get("property") or {}
            print(f"  module={prop.get('module')} title={str(prop.get('title'))[:26]}")
            keys = ("isFiled", "jobFinish", "status", "isPassed", "objectId", "jobid",
                    "finishJob", "isjob", "isPass")
            got = {k: att.get(k) for k in keys if att.get(k) is not None}
            print("    flags=" + json.dumps(got, ensure_ascii=False))
            print("    prop=" + json.dumps({k: prop.get(k) for k in ("module", "jobid", "workid", "objectid")
                                            if prop.get(k) is not None}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
