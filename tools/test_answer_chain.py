# -*- coding: utf-8 -*-
"""验证「先免费后付费」的答题链路：

  ① 在线接口（icodef）能否命中并给出可用答案
  ② 答案存进本地题库后，local 来源能否命中（第 2 次同题零成本）
  ③ 三个答题开关是否按 local → online → ai 组合
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import paths  # noqa: E402
from app.core import db  # noqa: E402

paths.ensure_dirs()
db.init_db()

from app.constants import DEFAULT_CONFIG  # noqa: E402
from app.core.repo import BankRepo, ConfigRepo  # noqa: E402
from app.engines.answer import AnswerEngine, answer_source_order  # noqa: E402

# 从真实作业里取的题（PLC 课程）
CASES = [
    ("PLC的输入模块一般使用_____来隔离内部电路和外部电路", ["光电耦合器"]),
    ("PLC的输出用M符号表示", ["I", "Q", "M", "V"]),
]


def main() -> int:
    print("=" * 76)
    print("③ 答题来源开关")
    print("=" * 76)
    cfg = ConfigRepo.load_all()
    print(f"  use_local  = {cfg.get('answer.use_local')!r}")
    print(f"  use_online = {cfg.get('answer.use_online')!r}")
    print(f"  use_ai     = {cfg.get('answer.use_ai')!r}")
    print(f"  实际顺序   = {answer_source_order(cfg)}")
    print(f"  题库阈值    = {DEFAULT_CONFIG.get('answer.bank_threshold')}")
    print()

    eng = AnswerEngine(ConfigRepo.load_all())

    print("=" * 76)
    print("① 在线接口（icodef）实测")
    print("=" * 76)
    for stem, opts in CASES:
        hit = eng.solve_online(stem, opts)
        if hit:
            print(f"  ✅ {stem[:36]}…")
            print(f"     -> answer={hit.answer!r} score={hit.score} "
                  f"searcher={(hit.detail or {}).get('searcher')}")
        else:
            print(f"  ❌ {stem[:36]}…  在线未命中")
    print()

    print("=" * 76)
    print("② 本地题库往返测试")
    print("=" * 76)
    stem, opts = CASES[0]
    from app.core.textutil import normalize

    clean = normalize(stem)
    before = BankRepo.count()
    BankRepo.add(qtype="fill", stem_raw=stem, stem_clean=clean,
                 options=opts, answer="光电耦合器", source="ai")
    after = BankRepo.count()
    print(f"  写入前后题库条数: {before} -> {after}")

    eng2 = AnswerEngine(ConfigRepo.load_all())
    hit2 = eng2.solve_local(stem, opts, "fill")
    if hit2:
        print(f"  ✅ 本地命中: answer={hit2.answer!r} score={hit2.score:.3f}")
    else:
        print("  ❌ 本地未命中（阈值 0.86 可能太严，或 normalize 结果不一致）")

    # 只换个标点的近似题，验证模糊匹配
    near = "PLC的输入模块一般使用( )来隔离内部电路和外部电路"
    hit3 = eng2.solve_local(near, opts, "fill")
    print(f"  近似题命中: {'✅ ' + repr(hit3.answer) if hit3 else '❌ 未命中'}")
    eng.close()
    eng2.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
