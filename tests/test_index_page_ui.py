# -*- coding: utf-8 -*-
"""内网查课页面（app/server/index.html）改版后的结构与交互契约。"""

from __future__ import annotations

import re
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "app" / "server" / "index.html").read_text(encoding="utf-8")


def test_lookup_page_keeps_required_ids():
    for el_id in ("account", "btn-query", "btn-copy", "result", "tip", "mask", "mTitle", "mSub", "mCancel", "mOk"):
        assert 'id="' + el_id + '"' in HTML, el_id


def test_lookup_page_no_native_dialogs_and_token_passthrough():
    code = HTML.split("<script>", 1)[1]
    assert not re.search(r"(?<![.\w])(prompt|confirm|alert)\s*\(", code), "原生弹窗应改为页内模态框"
    # 带 ?token=xxx 打开时，接口请求要带同一个 token（否则 401）
    assert "function withToken(" in code
    assert "new URLSearchParams(location.search).get('token')" in code
    assert "fetch(withToken(u)" in code


def test_lookup_page_buttons_always_restore_after_query():
    """「没找到」分支 return 也必须经 finally 恢复按钮可用状态与文案（之前会永远停在「查询中…」）。"""
    assert "} finally {" in HTML
    i_fin = HTML.index("} finally {")
    i_restore = HTML.index("$('btn-query').textContent = '查询';")
    assert i_restore > i_fin
    assert "$('btn-query').disabled = false;" in HTML[i_fin:i_restore + 80]


def test_lookup_page_apple_design_pass():
    for marker in ("button:active:not(:disabled) { transform:scale(.97); }",
                   "backdrop-filter:blur(20px) saturate(180%)",
                   "animation:modal-in .26s cubic-bezier(.2,.9,.25,1) both",
                   ".mask.closing .modal { animation:modal-out",
                   "@media (prefers-reduced-motion: reduce)",
                   "@media (prefers-reduced-transparency: reduce)",
                   "@media (prefers-contrast: more)",
                   "font-optical-sizing:auto",
                   "_lastPointer",
                   "@keyframes item-in"):
        assert marker in HTML, marker


def test_lookup_page_preserves_expanded_courses_and_a11y():
    assert "_expanded = new Set()" in HTML            # 轮询重绘后保持展开
    assert "aria-expanded" in HTML and "aria-live" in HTML
    assert "e.key === 'Enter' || e.key === ' '" in HTML   # 课程行可键盘展开
    assert 'role="progressbar"' in HTML
    assert "stateCard(ICON_EMPTY, '输入学号开始查课'" in HTML
