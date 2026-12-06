# -*- coding: utf-8 -*-
"""核对 media_report 的签名公式有没有被改坏。

用独立推导的公式（不 import 被测实现）算出期望值，再和实现比对。
"""

from __future__ import annotations

import hashlib
import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.engines import media_report as mr  # noqa: E402

SALT_EXPECTED = "d_yHJ!$pdA~5"

CASES = [
    # (clazz, uid, jobid, objectid, playing_s, duration_s)
    ("154583280", "100000001", "1608987625386716", "abc123def456", 204, 204),
    ("154583280", "100000001", "151341504734254", "deadbeef", 104, 104),
    ("154583280", "100000001", "1608988232650164", "cafe0001", 977, 977),
    ("153600009", "100000001", "1582451768297247", "0123456789abcdef", 30, 468),
]


def expected_enc(c, uid, job, oid, pt, dur) -> str:
    raw = (f"[{c}][{uid}][{job}][{oid}]"
           f"[{int(pt * 1000)}][{SALT_EXPECTED}][{int(dur * 1000)}][0_{int(dur)}]")
    return hashlib.md5(raw.encode()).hexdigest()


def expected_dur_enc(dur) -> str:
    return hashlib.md5(f"[{int(dur * 1000)}][{SALT_EXPECTED}]".encode()).hexdigest()


def main() -> int:
    ok = True

    print("=" * 74)
    print("① SALT")
    print("=" * 74)
    print(f"  期望: {SALT_EXPECTED!r}")
    print(f"  实际: {mr.SALT!r}")
    if mr.SALT != SALT_EXPECTED:
        print("  ❌ SALT 被改动")
        ok = False
    else:
        print("  ✅ 一致")

    print()
    print("=" * 74)
    print("② media_enc 逐例比对")
    print("=" * 74)
    for c, uid, job, oid, pt, dur in CASES:
        exp = expected_enc(c, uid, job, oid, pt, dur)
        try:
            got = mr.media_enc(c, uid, job, oid, pt, dur)
        except Exception as exc:
            print(f"  调用异常: {exc}")
            ok = False
            continue
        same = exp == got
        ok = ok and same
        print(f"  {dur:>4}s  {'✅' if same else '❌'}  期望 {exp}")
        print(f"          实际 {got}")

    print()
    print("=" * 74)
    print("③ att_duration_enc 逐例比对")
    print("=" * 74)
    for dur in (104, 204, 468, 977):
        exp = expected_dur_enc(dur)
        got = mr.att_duration_enc(dur)
        same = exp == got
        ok = ok and same
        print(f"  {dur:>4}s  {'✅' if same else '❌'}  {got}")

    print()
    print("=" * 74)
    print("④ 函数签名")
    print("=" * 74)
    for fn in (mr.media_enc, mr.att_duration_enc):
        print(f"  {fn.__name__}{inspect.signature(fn)}")

    print()
    print("=" * 74)
    print("结论：" + ("✅ 签名公式完好" if ok else "❌ 签名公式已被改坏，秒刷会 403"))
    print("=" * 74)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
