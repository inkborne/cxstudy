#!/usr/bin/env python3
"""列出 app/ 中静默吞异常的 except Exception: pass/continue，供 P1 异常收敛跟踪。"""
import pathlib, re, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent / "app"
PAT = re.compile(r"except\s+Exception[^\n]*:\s*\n\s*(pass|continue)\b")
rows = []
for p in sorted(ROOT.rglob("*.py")):
    text = p.read_text(encoding="utf-8", errors="ignore")
    hits = [(text.count("\n", 0, m.start()) + 1, m.group(1)) for m in PAT.finditer(text)]
    if hits:
        rows.append((len(hits), str(p.relative_to(ROOT.parent)), hits))
total = sum(n for n, _, _ in rows)
print(f"silent except Exception count: {total} in {len(rows)} files")
for n, f, hits in sorted(rows, reverse=True):
    print(f"{n:3d}  {f}  lines={[ln for ln, _ in hits[:16]]}")
