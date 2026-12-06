# -*- coding: utf-8 -*-
"""用真实播放器 iframe 对多媒体日志做受控参数矩阵测试。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.browser.cdp_runner import CdpPlaybackRunner  # noqa: E402
from app.browser.page_runner import chapter_url  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo, TaskRepo  # noqa: E402
from app.engines.account import AccountSession  # noqa: E402
from app.engines.media_report import media_enc  # noqa: E402

course = None
session = None

FETCH = r"""
(async function(target, url, method) {
  const docs = [];
  function collect(doc, hint, depth) {
    if (!doc || depth > 10) return;
    docs.push({doc: doc, win: doc.defaultView, hint: hint || ''});
    try {
      doc.querySelectorAll('iframe').forEach(f => {
        let d = null;
        try { d = f.contentDocument; } catch (e) {}
        if (!d) return;
        const data = f.getAttribute('data') || f.getAttribute('module') || '';
        collect(d, data || hint, depth + 1);
      });
    } catch (e) {}
  }
  collect(document, '', 0);
  for (const e of docs.filter(x => x.hint.indexOf(target) >= 0)) {
    if (!e.win) continue;
    const opts = {
      method: method,
      credentials: 'include',
      headers: {'Accept':'*/*','Content-Type':'application/json'}
    };
    if (method !== 'GET') opts.body = '';
    const r = await e.win.fetch(url, opts);
    return JSON.stringify({status:r.status, text:await r.text()});
  }
  return JSON.stringify({status:0, text:'target iframe not found'});
})(%TARGET%, %URL%, %METHOD%)
"""


def make_url(base: str, duration: int, object_id: str, job_id: str,
             playing: str, drag: int, actual_duration: int,
             face: str, att_enc: str, other: str,
             dtype: str = "Video", rt: str = "0.9",
             extra: dict | None = None, declared_duration: int | None = None,
             att_duration: int | None = None) -> str:
    declared = declared_duration if declared_duration is not None else duration
    att = att_duration if att_duration is not None else declared
    end = int(str(playing).split("-")[-1])
    params = {
        "clazzId": course["clazz_id"],
        "playingTime": playing,
        "duration": declared,
        "clipTime": f"0_{declared}",
        "objectId": object_id,
        "otherInfo": other,
        "courseId": course["course_id"],
        "jobid": job_id,
        "userid": session.uid,
        "isdrag": drag,
        "view": "pc",
        "enc": media_enc(course["clazz_id"], session.uid, job_id,
                          object_id, end, declared),
        "rt": rt,
        "videoFaceCaptureEnc": face,
        "dtype": dtype,
        "_t": int(time.time() * 1000),
        "attDuration": att,
        "attDurationEnc": att_enc,
        "courseEngineInfo": "false",
    }
    if extra:
        params.update(extra)
    return base + "?" + urlencode(params)


def main() -> int:
    global course, session
    task_id = int(sys.argv[1]) if len(sys.argv) > 1 else 1879
    session = AccountSession(AccountRepo.get(3))
    task = TaskRepo.get(task_id)
    course = CourseRepo.get(int(task["course_ref"]))
    extra = task.get("extra") or {}
    meta = session.api.get_video_meta(
        task["object_id"], course["course_id"], course["clazz_id"]) or {}
    duration = int(float(meta.get("duration") or task.get("duration") or 0))
    dtoken = str(meta.get("dtoken") or extra.get("dtoken") or "")
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in cards.get("tasks", [])
                   if str(x.get("job_id")) == str(task["job_id"])), {})
    fresh = remote.get("extra") or {}
    face = str(fresh.get("videoFaceCaptureEnc") or "")
    att_enc = str(fresh.get("attDurationEnc") or "")
    other = str(fresh.get("otherinfo") or "").split("&")[0]
    base = (f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/"
            f"{course.get('cpi') or ''}/{dtoken}")

    cases = [
        ("control_drag4", str(duration), 4, "Video", other, {}, 1.0),
        ("other_ff0", str(duration), 4, "Video", other.replace("ff_1", "ff_0"), {}, 1.0),
        ("other_ds1", str(duration), 4, "Video", other.replace("ds_0", "ds_1"), {}, 1.0),
        ("other_vt0", str(duration), 4, "Video", other.replace("vt_1", "vt_0"), {}, 1.0),
        ("dtype_audio", str(duration), 4, "Audio", other, {}, 1.0),
        ("range_drag4", f"0-{duration}", 4, "Video", other, {}, 1.0),
        ("nine2_drag4", str(int(duration * 0.92)), 4, "Video", other, {}, 1.0),
        ("drag5", str(duration), 5, "Video", other, {}, 1.0),
        ("rt_1", str(duration), 4, "Video", other, {"rt": "1"}, 1.0),
        ("courseEngine_true", str(duration), 4, "Video", other,
         {"courseEngineInfo": "true"}, 1.0),
        ("short_declared_1", "1", 4, "Video", other, {}, 1.0),
        ("blank_other", str(duration), 4, "Video", "", {}, 1.0),
    ]
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    page = chapter_url(course, task, enc)
    runner = CdpPlaybackRunner(session)
    try:
        runner.ensure(page)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=page)
        time.sleep(15)
        for name, playing, drag, dtype, oth, opts, pause in cases:
            declared = 1 if name == "short_declared_1" else None
            url = make_url(
                base, duration, str(task["object_id"]), str(task["job_id"]),
                playing, drag, duration, face, att_enc, oth, dtype=dtype,
                extra=opts, declared_duration=declared,
                att_duration=1 if declared else None,
            )
            script = (FETCH.replace("%TARGET%", json.dumps(str(task["object_id"])))
                      .replace("%URL%", json.dumps(url))
                      .replace("%METHOD%", json.dumps("GET")))
            raw = cdp.evaluate(script)
            print(name, raw, flush=True)
            if raw and '"isPassed":true' in raw:
                print("PASSED", name, flush=True)
                break
            time.sleep(max(1.0, pause))
        # POST 只测一次，避免批量无效请求。
        url = make_url(base, duration, str(task["object_id"]), str(task["job_id"]),
                       str(duration), 4, duration, face, att_enc, other)
        script = (FETCH.replace("%TARGET%", json.dumps(str(task["object_id"])))
                  .replace("%URL%", json.dumps(url))
                  .replace("%METHOD%", json.dumps("POST")))
        print("post", cdp.evaluate(script), flush=True)
    finally:
        runner.close()
    time.sleep(5)
    cards = session.api.get_cards(
        course["course_id"], course["clazz_id"], task["knowledge_id"],
        num=0, cpi=course.get("cpi") or "")
    remote = next((x for x in cards.get("tasks", [])
                   if str(x.get("job_id")) == str(task["job_id"])), {})
    print("cards", remote.get("filed"), remote.get("play_ms"),
          remote.get("has_job"), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
