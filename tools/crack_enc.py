# -*- coding: utf-8 -*-
"""用用户抓到的真实 URL 反推学习通上报的 enc / attDurationEnc 算法。"""

from __future__ import annotations

import hashlib
import itertools

# 来自用户抓包的真实样本
S = {
    "clazzId": "154583280",
    "courseId": "266761469",
    "jobid": "1671616057730226",
    "objectId": "63275fc2d6f91e9ba9233a39e84d92e8",
    "userid": "100000001",
    "playingTime": "0",
    "duration": "286",
    "clipTime": "0_286",
    "attDuration": "286",
    "isdrag": "3",
    "view": "pc",
    "rt": "0.9",
    "_t": "1793875517656",
    "otherInfo": ("nodeId_1238162906-cpi_509090398-rt_d-ds_1-ff_1-be_0_0-"
                  "vt_1-v_6-enc_a6d879af4da409e9ec2233d3b26e4560"),
    "attEnc": "a6d879af4da409e9ec2233d3b26e4560",   # otherInfo 里的 enc_
}
TARGET_ENC = "8d3e7fbc813e613470b7603a59488db6"
TARGET_ATT = "1e488d7a1f0faec1ed0a74f3b3127323"


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def try_att_duration() -> str:
    """attDurationEnc 明显只跟 attDuration 有关，先把它的格式定下来。"""
    cands = [
        "286", "[286]", "attDuration=286", "attDuration286", "286.0",
        "0_286", "286286", "duration286", "286286.0",
    ]
    for c in cands:
        if md5(c) == TARGET_ATT:
            print(f"*** attDurationEnc = md5({c!r})")
            return c
    print("attDurationEnc 未命中，样本：", [md5(c) for c in cands[:3]])
    return ""


def try_enc() -> None:
    clazz = S["clazzId"]
    course = S["courseId"]
    jobid = S["jobid"]
    obj = S["objectId"]
    uid = S["userid"]
    pt = S["playingTime"]
    dur = S["duration"]
    t = S["_t"]

    # dytime 候选：时间戳、0、duration、播放时间
    dytimes = {
        "_t": t,
        "t_ms": t,
        "0": "0",
        "dur": dur,
        "dur_ms": str(int(dur) * 1000),
        "t_s": t[:10],
    }
    clipids = ["0", "1", S["clipTime"], "0_286"]
    isdrags = ["3", "4"]

    # 字段顺序的各种常见写法
    orders = [
        ("classic", lambda: f"[{clazz}][{uid}][{jobid}][{obj}][{pt}][{{dy}}][{{clip}}][{{drag}}][{dur}][{course}]"),
        ("classic_ms", lambda: f"[{clazz}][{uid}][{jobid}][{obj}][{int(pt) * 1000}][{{dy}}][{{clip}}][{{drag}}][{dur}][{course}]"),
        ("dur_first", lambda: f"[{dur}][{obj}][{uid}]"),
        ("no_brackets", lambda: f"{clazz}{uid}{jobid}{obj}{pt}{{dy}}{{clip}}{drag}{dur}{course}"),
    ]
    tried = 0
    for name, fmt in orders:
        for dyname, dy in dytimes.items():
            for clip in clipids:
                for drag in isdrags:
                    try:
                        s = fmt().replace("{dy}", dy).replace("{clip}", clip).replace("{drag}", drag)
                    except Exception:
                        continue
                    tried += 1
                    if md5(s) == TARGET_ENC:
                        print(f"*** enc 命中！变体={name} dytime={dyname}({dy}) "
                              f"clipid={clip} isdrag={drag}")
                        print("    明文：", s)
                        return
    print(f"enc 未命中，试了 {tried} 种组合")
    # 打印几个样本便于人工判断
    s = (f"[{clazz}][{uid}][{jobid}][{obj}][{pt}][{t}][0][3][{dur}][{course}]")
    print("  样本明文：", s)
    print("  样本 md5：", md5(s))


def main() -> None:
    print("目标 enc   :", TARGET_ENC)
    print("目标 attEnc:", TARGET_ATT)
    print()
    try_att_duration()
    print()
    try_enc()


if __name__ == "__main__":
    main()
