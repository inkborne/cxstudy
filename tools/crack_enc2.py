# -*- coding: utf-8 -*-
"""用 Cookie 里的 xxtenc 当密钥，再试一次破解 multimedia/log 的 enc。

用户抓到的 monitor 请求里带了这个 Cookie：
    xxtenc=89deae781278247c1e6bec0fbd0994e2
它很可能就是前端算签名用的密钥——之前纯字段拼接 192 种全失败，
很可能就是因为漏了这一项。
"""

from __future__ import annotations

import hashlib
import itertools

# ---- 真实样本（用户抓包，playingTime=0）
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
    "cpi": "509090398",
}
TARGET_ENC = "8d3e7fbc813e613470b7603a59488db6"
TARGET_ATT = "1e488d7a1f0faec1ed0a74f3b3127323"

# 候选「密钥」
SECRETS = [
    ("xxtenc", "89deae781278247c1e6bec0fbd0994e2"),
    ("xxtenc_upper", "89DEAE781278247C1E6BEC0FBD0994E2"),
    ("'',", ""),
    ("attEnc", "a6d879af4da409e9ec2233d3b26e4560"),
    ("otherInfo", "nodeId_1238162906-cpi_509090398-rt_d-ds_1-ff_1-be_0_0-vt_1-v_6-"
                  "enc_a6d879af4da409e9ec2233d3b26e4560"),
]


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def try_att() -> None:
    """先定 attDurationEnc 的格式——它只依赖 attDuration 和一个密钥。"""
    for name, sec in SECRETS:
        for tmpl in ("{sec}{dur}", "{dur}{sec}", "{sec}[{dur}]", "[{dur}]{sec}",
                     "{sec}286", "{sec}attDuration=286"):
            s = tmpl.replace("{sec}", sec).replace("{dur}", "286")
            if md5(s) == TARGET_ATT:
                print(f"*** attDurationEnc = md5({s!r})  [{name}]")
                return
    print("attDurationEnc 仍未命中（试了 xxtenc 等密钥）")


def try_enc() -> None:
    """enc 的字段顺序：学习通经典顺序（含 dytime/clipid）。"""
    dytimes = {
        "t": S["_t"],
        "t_s": S["_t"][:10],
        "0": "0",
        "dur": S["duration"],
        "dur_ms": "286000",
        "pt": S["playingTime"],
        "pt_ms": "0",
    }
    clipids = ["0", "1", "0_286", S["clipTime"]]
    isdrags = ["3", "4", "0"]

    # 主公式（社区常见）：[clazzId][userid][jobid][objectId][playingTime][dytime][clipid][isdrag][duration][courseId]
    for secname, sec in SECRETS:
        for dyname, dy in dytimes.items():
            for clip in clipids:
                for drag in isdrags:
                    base = (f"[{S['clazzId']}][{S['userid']}][{S['jobid']}]"
                            f"[{S['objectId']}][{S['playingTime']}][{dy}][{clip}]"
                            f"[{drag}][{S['duration']}][{S['courseId']}]")
                    for cand, tag in (
                        (base, "plain"),
                        (sec + base, "sec+base"),
                        (base + sec, "base+sec"),
                        (md5(sec) + base, "md5sec+base"),
                    ):
                        if md5(cand) == TARGET_ENC:
                            print(f"*** enc 命中！{tag} 密钥={secname} dytime={dyname} "
                                  f"clipid={clip} isdrag={drag}")
                            print("    明文：", cand)
                            return
    print("主公式 + 密钥：未命中")

    # 备选：不带方括号、用 & 连接
    sep_list = ["", "&", "", "_"]
    for sep in ("&", "", "_"):
        parts = [S["clazzId"], S["userid"], S["jobid"], S["objectId"],
                 S["playingTime"], S["_t"], "0", "3", S["duration"], S["courseId"]]
        for secname, sec in SECRETS[:2]:
            for order in (parts, parts[::-1]):
                for pre in (sec, "", md5(sec)):
                    s = pre + sep.join(order)
                    if md5(s) == TARGET_ENC:
                        print(f"*** enc 命中（sep={sep!r} 前缀={pre[:8]}…）")
                        return
    print("备选格式：未命中")


def main() -> None:
    print("目标 enc   :", TARGET_ENC)
    print("目标 attEnc:", TARGET_ATT)
    print()
    try_att()
    print()
    try_enc()


if __name__ == "__main__":
    main()
