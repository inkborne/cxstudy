# -*- coding: utf-8 -*-
"""最终版：盐已经挖出来了 —— 'd_yHJ!$pdA~5'。

从 videojs-ext.min.js 里还原的调用（混淆变量已对照）：

    var s = Ext.String.<fmt>( 模板,
        clazzId,                       // 1
        userid,                        // 2
        objectId,                      // 3
        jobid,                         // 4
        播放时间毫秒,                   // 5
        'd_yHJ!$pdA~5',                // 6  ← 硬编码盐
        duration * 1000,               // 7
        (b1 || '0') + '_' + (b2 || duration)   // 8
    );
    enc = md5(s)

剩下只差模板的分隔符形式。
"""

from __future__ import annotations

import hashlib
import itertools

CLAZZ = "154583280"
USER = "100000001"
OBJ = "611a90fce496ef03ef2cbdbf9bc99d3a"
JOB = "1513211717486276"
DUR = 468
DUR_MS = DUR * 1000
SALT = "d_yHJ!$pdA~5"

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


def md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def parts(pt: int) -> list[str]:
    """8 个参数值（模板占位符怎么排都试）。"""
    return [CLAZZ, USER, OBJ, JOB, str(pt * 1000), SALT, str(DUR_MS), f"0_{DUR}"]


def try_templates() -> bool:
    # 模板变体：分隔符 + 是否加方括号
    seps = ["", "&", "_", "|"]
    orders = [
        [0, 1, 2, 3, 4, 5, 6, 7],
        [0, 1, 3, 2, 4, 5, 6, 7],   # objectId/jobid 互换
        [0, 2, 1, 3, 4, 5, 6, 7],
    ]
    for order in orders:
        for sep in seps:
            for wrap in ("bare", "bracket"):
                def build(pt: int, order=order, sep=sep, wrap=wrap) -> str:
                    vals = [parts(pt)[i] for i in order]
                    if wrap == "bracket":
                        return "".join(f"[{v}]" for v in vals)
                    return sep.join(vals)

                ok = sum(1 for pt, want in SAMPLES if md5(build(pt)) == want)
                if ok == len(SAMPLES):
                    print("*** 全中！")
                    print("    order =", order, " sep =", repr(sep), " wrap =", wrap)
                    for pt, _ in SAMPLES[:2]:
                        print(f"    pt={pt} 明文={build(pt)}")
                    return True
                if ok:
                    print(f"   部分命中 {ok}/{len(SAMPLES)}: order={order} sep={sep!r} {wrap}")
    return False


def try_without_salt() -> bool:
    """有的版本盐只在某一处，试去掉几个字段。"""
    variants = []
    base = [CLAZZ, USER, OBJ, JOB, None, SALT, str(DUR_MS), f"0_{DUR}"]
    # 只留时间（毫秒）+ 盐
    variants.append(("time+salt", lambda pt: f"{pt * 1000}{SALT}"))
    variants.append(("salt+time", lambda pt: f"{SALT}{pt * 1000}"))
    variants.append(("[time][salt]", lambda pt: f"[{pt * 1000}][{SALT}]"))
    variants.append(("obj+time+salt", lambda pt: f"{OBJ}{pt * 1000}{SALT}"))
    variants.append(("time+salt+obj", lambda pt: f"{pt * 1000}{SALT}{OBJ}"))
    for name, fn in variants:
        ok = sum(1 for pt, want in SAMPLES if md5(fn(pt)) == want)
        if ok == len(SAMPLES):
            print(f"*** 全中（简化式 {name}）")
            return True
    return False


def main() -> None:
    print(f"盐 = {SALT!r}，duration={DUR}")
    print(f"样本 {len(SAMPLES)} 条\n")
    if try_templates():
        return
    if try_without_salt():
        return
    print("\n模板仍未命中，打印 pt=66 的所有候选明文供比对：")
    p = parts(66)
    print("  参数：", p)
    for sep in ("", "&"):
        print(f"  sep={sep!r}:", md5(sep.join(p)), "<- want f98dde53c292e89cd016bc24c8494e20")


if __name__ == "__main__":
    main()
