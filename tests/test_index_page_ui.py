# -*- coding: utf-8 -*-
"""内网查课页面（app/server/index.html）改版后的结构与交互契约。"""

from __future__ import annotations

import re
from pathlib import Path

HTML = (Path(__file__).resolve().parent.parent / "app" / "server" / "index.html").read_text(encoding="utf-8")


def test_lookup_page_keeps_required_ids():
    for el_id in ("account", "btn-query", "btn-copy", "result", "tip"):
        assert 'id="' + el_id + '"' in HTML, el_id
    # 学员页只保留查询：不再有重刷按钮 / 确认模态框（重刷统一收进后台控制台的课程视图）
    for gone in ("doRebuild", "button.rebuild", "/api/rebuild", 'id="mask"', 'href="/admin"', "后台管理"):
        assert gone not in HTML, gone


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
                   "@media (prefers-reduced-motion: reduce)",
                   "@media (prefers-reduced-transparency: reduce)",
                   "@media (prefers-contrast: more)",
                   "font-optical-sizing:auto",
                   "@keyframes item-in"):
        assert marker in HTML, marker


def test_lookup_page_preserves_expanded_courses_and_a11y():
    assert "_expanded = new Set()" in HTML            # 轮询重绘后保持展开
    assert "aria-expanded" in HTML and "aria-live" in HTML
    assert "e.key === 'Enter' || e.key === ' '" in HTML   # 课程行可键盘展开
    assert 'role="progressbar"' in HTML
    assert "stateCard(ICON_EMPTY, '输入学号开始查课'" in HTML


def test_lookup_page_light_theme_and_student_panel_features():
    """第三轮审查：浅色跟随系统 / 新鲜度 / 手动回源刷新 / 二维码分享 / 记住设备 / 变化对比 / 下一章高亮。"""
    for marker in ("@media (prefers-color-scheme: light)", "--bg:#F2F3F5",
                   "prefers-reduced-transparency: reduce",
                   'id="btnShare"', 'id="shareQr"', 'id="btn-summary"',
                   "freshLabel(", "fresh-tag", "数据更新于 ",
                   "localStorage.getItem(LS_LAST)", "cx_last_account",
                   "readSnapshot(", "saveSnapshot(", "delta up", "chap-next", "下一章：",
                   "桌面端刷课中", "unsynced: '未同步'", "未同步",
                   "async function doRefresh()", "/api/refresh?account_id=", "rate_limited",
                   'id="runBanner"', "正在刷课：", "5 * 60 * 1000", "renderRunningBanner",
                   "location.origin + location.pathname", "reloadAccount(",
                   "/api/qr.png"):
        assert marker in HTML, marker
    # 轮询不再以「有网页端重刷在跑」为前提
    assert "if (!Object.keys(_running).length || !_account) return;" not in HTML
    assert "if (!_account || _pollBusy || document.hidden) return;" in HTML
    assert 'id="btn-refresh"' not in HTML and "刷新进度" not in HTML.split("<script>")[0]


def test_admin_page_console_and_light_theme_markers():
    from pathlib import Path

    html = (Path(__file__).resolve().parent.parent / "app" / "server" / "admin.html").read_text(encoding="utf-8")
    for marker in ("@media (prefers-color-scheme: light)", "--bg:#F2F3F5",
                   'id="adminTabs"', 'data-tab="overview"', 'data-tab="accounts"', 'data-tab="running"',
                   'data-tab="logs"', 'data-tab="service"', 'id="alertBanner"', 'id="bankStats"',
                   'id="accountRows"', 'id="courseRows"', 'id="runningRows"', 'id="logRows"', 'id="logAuditOnly"',
                   'id="btnExportLogs"', 'id="btnBackupNow"', 'id="batchBar"', 'id="chkAll"',
                   'id="setLocalOnly"', 'id="setRequireToken"', 'id="serviceInfoGrid"',
                   "openForceChange()", "/api/admin/password",
                   "/api/admin/overview", "/api/admin/accounts", "/api/admin/courses?account_id=",
                   "/api/admin/running", "/api/admin/alerts", "/api/admin/bank-stats", "/api/admin/logs?",
                   "/api/admin/sessions", "/api/admin/sessions/revoke", "/api/admin/backup",
                   "/api/admin/settings", "/api/admin/users/batch",
                   "function loadOverview(", "function loadAccounts(", "function loadConsoleRunning(",
                   "function loadLogs(", "function batchAction(", "function exportLogsCsv(",
                   "function adminBackup(", "function adminRebuild(", "function pwProblem(",
                   "桌面端调度器", "网页端重刷",
                   'data-tab="visits"', 'id="visitRows"', 'id="visitIp"', 'id="visitDistinct"',
                   "/api/admin/visits", "function loadVisits(", "访问记录",
                   'id="adminPort"', "查课端口", "后台端口", "独立后台端口", "查课访客 IP",
                   'id="btnAddAccount"', "openAddAccount()", "async function syncAccount(", "async function deleteAccount(",
                   "waitAccountJob(", "naPhone", "naPwd", "a-sync", "a-del",
                   "/api/admin/accounts/add", "/api/admin/accounts/sync", "/api/admin/accounts/delete",
                   "/api/admin/accounts/job", "添加账号", "添加并同步",
                   'id="btnSyncAllCourses"', "async function syncCourse(", "async function syncAllCourses(",
                   "sync-course", "/api/admin/courses/sync", "/api/admin/courses/sync-all",
                   "同步全部进度", "同步列表",
                   'id="logAccount"', "总学习进度（全部课程）", "account_name", "row.account_name",
                   'id="noticePort"', "封禁提示端口", "永久封禁",
                   'data-tab="orders"', "订单审核", 'id="orderPort"', "自助下单端口", "通过并开始刷课",
                   "/api/admin/orders/approve", "/api/admin/orders/reject"):
        assert marker in html, marker
    code = html.split("<script>", 1)[1]
    assert "function withToken(" in code and "fetch(withToken(path)" in code
    # 后台页运行在后台端口上：查课端口输入框只能由概览数据（ov.port）回填，不能用 location.port
    assert "location.port" not in code
    assert "if (pt && ov.port) pt.value = ov.port;" in code
