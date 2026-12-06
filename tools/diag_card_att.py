# -*- coding: utf-8 -*-
"""打印 quiz 任务的 get_cards attachment 完整字段，找出「已提交」标记在哪。"""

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
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    c = [x for x in CourseRepo.list_for_account(a["id"]) if "创新创业" in x["name"]][0]
    qs = [x for x in TaskRepo.list_for_course(c["id"]) if x["task_type"] == "quiz"]
    t = qs[0]
    print(f"测验: {t['title']} knowledge_id={t['knowledge_id']} object_id={t['object_id']}")
    print(f"extra: {json.dumps(t.get('extra'), ensure_ascii=False)[:300]}\n")

    cards = s.api.get_cards(c["course_id"], c["clazz_id"], str(t["knowledge_id"]), num=0)
    print(f"cards: {len(cards)}")
    for i, card in enumerate(cards):
        atts = card.get("attachments") or []
        print(f"\n=== card {i}: {len(atts)} 个 attachment ===")
        for att in atts:
            if not isinstance(att, dict):
                print("  (非 dict):", str(att)[:120])
                continue
            prop = att.get("property") or {}
            oid = str(att.get("objectId") or att.get("objectid") or "")
            mark = " <<< 该题" if oid == str(t["object_id"]) else ""
            print(f"  objectId={oid} module={prop.get('module')}"
                  f" jobid={att.get('jobid')}{mark}")
            if mark:
                print("  完整字段:")
                print("  " + json.dumps(att, ensure_ascii=False, indent=1).replace("\n", "\n  ")[:2000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
