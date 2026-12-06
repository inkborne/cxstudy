# -*- coding: utf-8 -*-
"""用 14 条真实样本反推 multimedia/log 的 enc。

关键观察（从你抓的包推出来）：
  playingTime=89-99 的两条，_t 不同但 enc 完全相同  → enc 不含 _t
  playingTime=468（isdrag=4）和 468-468（isdrag=1）enc 相同 → 不含 isdrag
  327-347 → 5336c384…，327-348 → 5b8e2493…          → 用的是 playingTime 的**结束值**
  461-468 → 7eee6adc…，444-461 → a5d62c49…          → 同上

所以 enc 只是「某个固定串 + 当前秒数」的摘要。剩下就是猜模板。
"""

from __future__ import annotations

import hashlib
import itertools

# 同一视频（0.1.1PLC的基本概念，468 秒）的固定字段
FIX = {
    "clazzId": "154583280",
    "courseId": "266761469",
    "jobid": "1513211717486276",
    "objectId": "611a90fce496ef03ef2cbdbf9bc99d3a",
    "userid": "100000001",
    "attDuration": "468",
    "clipTime": "0_468",
    "cpi": "509090398",
    "duration": "468",
    "ff": "d",
}

# (playingTime 结束值, enc)
SAMPLES = [
    (66, "f98dde53c292e89cd016bc24c8494e20"),
    (99, "89f0b041e1b16556cf9b94578f9e713e"),
    (175, "3aec869e643b5f7ad7d04340caaa2fa1"),
    (347, "5336c384ebc5bd47b72bc4fbf9fbc869"),
    (348, "5b8e24934ca617e129115b7414c3b6f9"),
    (350, "d7392690b0c154b5076ab7a0104eb529"),
    (399, "e976da081560d0cdf4ba669a315de807"),
    (444, "1fc13f15bad2bcaa3a482aa87698a770"),
    (461, "a5d62c493737fb2c42a0b3dcca92bf90"),
    (468, "7eee6adcad4acb91e900811edebb6ce4"),
]

# attDuration=468 的签名已知，可当"字典的已知明文"
TARGET_ATT = "549922c703743b427209c8de6e792554"
# videoFaceCaptureEnc 在整段播放里固定
VIDEO_FACE = "642802abc84cdb56e9f65d24cb3029db"
# otherInfo 里的那一段
OTHER_ENC = "b7d3ab7c8fe33d8fe9e595367fdd4221"
# cookie 里的
XXTENC = "89deae781278247c1e6bec0fbd0994e2"

SECRETS = {
    "xxtenc": XXTENC,
    "videoFace": VIDEO_FACE,
    "otherEnc": OTHER_ENC,
    "attEnc": TARGET_ATT,
    "empty": "",
}


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def check(tmpl_fn, name: str) -> bool:
    """用全部 10 个样本验证同一个模板，全中才算。"""
    ok = 0
    for pt, want in SAMPLES:
        if md5(tmpl_fn(str(pt))) == want:
            ok += 1
    if ok == len(SAMPLES):
        print(f"*** 全中！模板 = {name}")
        for pt, want in SAMPLES[:3]:
            print(f"    pt={pt} 明文={tmpl_fn(str(pt))}")
        return True
    if ok >= 2:
        print(f"  (部分命中 {ok}/{len(SAMPLES)}) {name}")
    return False


def main() -> None:
    print(f"样本 {len(SAMPLES)} 条，固定字段：{FIX}\n")

    # ---------- 1) attDurationEnc 先定格式：它只依赖 468 和一个密钥
    print("=== attDurationEnc（468 -> %s）===" % TARGET_ATT)
    for sname, sec in SECRETS.items():
        for tmpl in (f"{sec}468", f"468{sec}", f"[468]{sec}", f"{sec}[468]",
                     f"{sec}attDuration=468", f"attDuration=468{sec}"):
            if md5(tmpl) == TARGET_ATT:
                print(f"*** attDurationEnc = md5({tmpl!r})  密钥={sname}")
    print()

    # ---------- 2) enc 主搜索
    print("=== enc 搜索 ===")
    tried = 0
    for sname, sec in SECRETS.items():
        dicts = [
            # 经典方括号顺序
            ("bracket_classic",
             lambda pt: f"[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{FIX['duration']}][{FIX['courseId']}]"),
            ("bracket_classic+sec",
             lambda pt: f"{sec}[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{FIX['duration']}][{FIX['courseId']}]"),
            ("bracket_rev",
             lambda pt: f"[{FIX['courseId']}][{FIX['duration']}][{pt}]"
                        f"[{FIX['objectId']}][{FIX['jobid']}][{FIX['userid']}][{FIX['clazzId']}]"),
            ("plain_concat",
             lambda pt: f"{FIX['clazzId']}{FIX['userid']}{FIX['jobid']}"
                        f"{FIX['objectId']}{pt}{FIX['duration']}"),
            ("plain+course",
             lambda pt: f"{FIX['clazzId']}{FIX['userid']}{FIX['jobid']}"
                        f"{FIX['objectId']}{pt}{FIX['courseId']}"),
            ("objectId_pt",
             lambda pt: f"{FIX['objectId']}{pt}"),
            ("objectId_pt_dur",
             lambda pt: f"{FIX['objectId']}{pt}{FIX['duration']}"),
            ("uid_pt",
             lambda pt: f"{FIX['userid']}{pt}"),
            ("jobid_pt",
             lambda pt: f"{FIX['jobid']}{pt}"),
            ("pt_only",
             lambda pt: pt),
            ("sec+pt", lambda pt: f"{sec}{pt}"),
            ("pt+sec", lambda pt: f"{pt}{sec}"),
            ("sec[pt]", lambda pt: f"{sec}[{pt}]"),
            ("[pt]+sec", lambda pt: f"[{pt}]{sec}"),
            ("sec+objectId+pt",
             lambda pt: f"{sec}{FIX['objectId']}{pt}"),
            ("sec+clazz+uid+job+obj+pt",
             lambda pt: f"{sec}{FIX['clazzId']}{FIX['userid']}{FIX['jobid']}"
                        f"{FIX['objectId']}{pt}"),
            # 带 cpi / clipTime / attDuration
            ("with_cpi",
             lambda pt: f"[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{FIX['duration']}][{FIX['cpi']}]"),
            ("with_clip",
             lambda pt: f"[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{FIX['clipTime']}][{FIX['duration']}][{FIX['courseId']}]"),
            ("with_attDur",
             lambda pt: f"[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{FIX['attDuration']}]"),
            ("double_pt",
             lambda pt: f"[{FIX['clazzId']}][{FIX['userid']}][{FIX['jobid']}]"
                        f"[{FIX['objectId']}][{pt}][{pt}][{FIX['duration']}][{FIX['courseId']}]"),
        ]
        for name, fn in dicts:
            tried += 1
            tag = f"{name} (secret={sname})" if "sec" in name or sname != "empty" else name
            if check(fn, tag):
                return
    print(f"\n共试 {tried} 个模板，未命中")


if __name__ == "__main__":
    main()
