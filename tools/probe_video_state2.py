# -*- coding: utf-8 -*-
"""在 dist\\data 库里定位「可编程控制器应用技术」，列出待刷视频的服务端状态。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import MOOC1  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402


def att_map(s, c, kid: str) -> dict[str, dict]:
    url = f"{MOOC1}/mooc-ans/knowledge/cards"
    params = {"clazzid": c["clazz_id"], "courseid": c["course_id"], "knowledgeid": kid,
              "num": "0", "ut": "s", "cpi": c.get("cpi") or "509090398",
              "v": "2025-0424-1038-3", "mooc2": "1",
              "isMicroCourse": "false", "editorPreview": "0"}
    try:
        h = s.client.get(url, params=params).text
    except Exception:
        return {}
    m = re.search(r"mArg\s*=\s*(\{.*?\});", h, re.S)
    if not m:
        return {}
    try:
        atts = json.loads(m.group(1)).get("attachments") or []
    except ValueError:
        return {}
    out = {}
    for a in atts:
        if isinstance(a, dict) and a.get("jobid"):
            out[str(a["jobid"])] = a
    return out


def main() -> int:
    a = AccountRepo.list_all()[-1]
    s = AccountSession(a)
    print(f"账号 uid={a.get('uid')}  DB={paths.DB_PATH}")

    cs = [x for x in CourseRepo.list_for_account(a["id"]) if "可编程" in (x["name"] or "")]
    print(f"「可编程」相关课程 {len(cs)} 门：")
    for c in cs:
        n = len(TaskRepo.list_for_course(c["id"]))
        p = len(TaskRepo.list_for_course(c["id"], pending_only=True))
        print(f"  id={c['id']} {c['name'][:22]:24} 任务 {n:4} 待完成 {p:4} "
              f"course={c['course_id']} clazz={c['clazz_id']}")
    if not cs:
        return 1

    # 选「还有待刷视频」的那门
    def pend_vids(course: dict) -> list[dict]:
        return [t for t in TaskRepo.list_for_course(course["id"], pending_only=True)
                if t["task_type"] == "video"]

    cand = [(len(pend_vids(x)), x) for x in cs]
    cand.sort(key=lambda p: -p[0])
    if not cand or cand[0][0] == 0:
        print("\n三门课都没有待刷视频了")
        return 0
    c = cand[0][1]
    print(f"\n选中 id={c['id']}（course={c['course_id']} clazz={c['clazz_id']}），展开：\n")
    vids = pend_vids(c)
    print(f"待刷视频 {len(vids)} 个（只读服务端状态）：\n")
    print(f"{'标题':38} {'时长':>6} {'playTime':>10} {'百分比':>7} {'isPassed':>9} {'hasJob':>7}")
    print("-" * 86)
    cache: dict[str, dict] = {}
    for t in vids[:24]:
        kid = str(t["knowledge_id"])
        if kid not in cache:
            cache[kid] = att_map(s, c, kid)
        jobid = str((t.get("extra") or {}).get("workid") or t.get("job_id") or "")
        # 兼容 jobid 带/不带 work- 前缀
        att = cache[kid].get(jobid) or cache[kid].get(jobid.replace("work-", ""))
        dur = int(float(t.get("duration") or 0))
        if not att:
            print(f"{(t['title'] or '')[:36]:38} {dur:>6} {'(卡片无此项)':>10}")
            continue
        pm = att.get("playTime")
        passed = att.get("isPassed")
        has_job = att.get("hasJob")
        pct = f"{int(pm) / (dur * 1000) * 100:.0f}%" if pm and dur else "-"
        print(f"{(t['title'] or '')[:36]:38} {dur:>6} {str(pm):>10} {pct:>7} "
              f"{str(passed):>9} {str(has_job):>7}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
