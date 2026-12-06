# -*- coding: utf-8 -*-
"""在播放器 iframe 内提交一条 multimedia/log 请求。"""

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

FETCH = r"""
(async function(){
  const TARGET = %TARGET%;
  const URL = %URL%;
  const FORCE = %FORCE%;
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
  for (const e of docs.filter(x => x.hint.indexOf(TARGET) >= 0)) {
    if (!e.win) continue;
    if (FORCE) {
      try {
        const w = e.win;
        const players = w.videojs && w.videojs.getPlayers
          ? (w.videojs.getPlayers() || {}) : {};
        for (const id in players) {
          const p = players[id];
          p.canDragSeekBar = true;
          p.ignoreSeek = false;
          p.disableSeek = false;
          p.dragCutOffTime = Number(p.duration() || 0) + 1;
          if (p.options_ && p.options_.plugins && p.options_.plugins.seekBarControl) {
            p.options_.plugins.seekBarControl.enableFastForward = 1;
          }
        }
      } catch (err) {}
    }
    const code = `(async()=>{const r=await fetch(${JSON.stringify(URL)},` +
      `{credentials:'include',headers:{'Accept':'*/*','Content-Type':'application/json'}});` +
      `return JSON.stringify({status:r.status,text:await r.text()});})()`;
    return await e.win.eval(code);
  }
  return JSON.stringify({status:0,text:'target iframe not found'});
})()
"""


def main() -> int:
    task_id = int(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "end4"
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
    other = str(fresh.get("otherinfo") or extra.get("otherinfo") or "").split("&")[0]
    if "-cpi_" not in other:
        other = f"{other}-cpi_{course.get('cpi') or ''}-rt_d-ds_1-ff_1-be_0_0-vt_1-v_6"
    timestamp_ms = int(time.time() * 1000)
    if mode == "range":
        playing = f"0-{duration}"
        drag = 1
    elif mode == "end2":
        playing = str(duration)
        drag = 2
    elif mode == "end0":
        playing = str(duration)
        drag = 0
    elif mode == "backdate4":
        playing = str(duration)
        drag = 4
        timestamp_ms -= duration * 1000
    elif mode == "backdate0":
        playing = str(duration)
        drag = 0
        timestamp_ms -= duration * 1000
    elif mode == "p92":
        playing = str(int(duration * 0.92))
        drag = 0
    elif mode in ("force4", "spoof", "spoof_all"):
        playing = str(duration)
        drag = 4
    else:
        playing = str(duration)
        drag = 4
    end = int(str(playing).split("-")[-1])
    params = {
        "clazzId": course["clazz_id"],
        "playingTime": playing,
        "duration": duration,
        "clipTime": f"0_{duration}",
        "objectId": task["object_id"],
        "otherInfo": other,
        "courseId": course["course_id"],
        "jobid": task["job_id"],
        "userid": session.uid,
        "isdrag": drag,
        "view": "pc",
        "enc": media_enc(course["clazz_id"], session.uid, task["job_id"],
                          task["object_id"], end, duration),
        "rt": "0.9",
        "videoFaceCaptureEnc": str(fresh.get("videoFaceCaptureEnc") or ""),
        "dtype": "Video",
        "_t": timestamp_ms,
        "attDuration": duration,
        "attDurationEnc": str(fresh.get("attDurationEnc") or ""),
        "courseEngineInfo": "false",
    }
    if mode in ("spoof", "spoof_all"):
        params["enableFastForward"] = "1"
    if mode == "spoof_all":
        params["fastforward"] = "1"
        params["canDragSeekBar"] = "1"
    url = (f"https://mooc1.chaoxing.com/mooc-ans/multimedia/log/a/"
           f"{course.get('cpi') or ''}/{dtoken}?{urlencode(params)}")
    enc = session.api.get_chapter_enc(
        course["course_id"], course["clazz_id"], task["knowledge_id"])
    runner = CdpPlaybackRunner(session)
    try:
        page = chapter_url(course, task, enc)
        runner.ensure(page)
        cdp = runner._cdp
        cdp.call("Page.navigate", url=page)
        time.sleep(15)
        script = (FETCH.replace("%TARGET%", json.dumps(str(task["object_id"])))
                  .replace("%URL%", json.dumps(url))
                  .replace("%FORCE%", "true" if mode.startswith("force") else "false"))
        print(cdp.evaluate(script), flush=True)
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
