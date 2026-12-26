"""CxStudy MCP Server（方案 A）：本机 Streamable HTTP 读写工具服务（写操作含调度器控制/IP 名单）。
- 默认关闭，由配置 mcp.enabled=1 开启；只监听 127.0.0.1，默认端口 8765，路径 /mcp。
- 支持 MCP 2025-03-26 JSON-RPC：initialize / notifications/initialized / ping /
  tools/list / tools/call / resources/list / resources/read。
- 不依赖外部 SDK，独立线程 ThreadingHTTPServer；读工具 + 写工具（start/pause/resume/stop 调度器、IP 黑名单/白名单）；默认关闭、仅本机、可选 Bearer token。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..core import db
from ..core.repo import AccountRepo, ConfigRepo, CourseRepo

MODULE = "mcp"
SERVER_NAME = "cxstudy"
SERVER_VERSION = "0.1.2"
PROTOCOL_VERSION = "2025-03-26"

_lock = threading.RLock()
_server: ThreadingHTTPServer | None = None
_thread: threading.Thread | None = None
_bound_port = 0
_bound_token = ""

TOOLS = [
    {"name": "get_server_status", "description": "查看 CxStudy 查课/后台/IP 服务端口、MCP 服务状态、全局学习进度和当前运行单元。", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "list_accounts", "description": "列出本地已同步的账号（仅 id/uid/姓名/状态，不含 Cookie/密码）。", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "lookup_account", "description": "按学号/账号/姓名查询一个账号的公开信息及课程进度。", "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "学号、账号、UID 或姓名"}}, "required": ["query"]}},
    {"name": "list_courses", "description": "列出课程及其任务点进度；可传 account_id 过滤。", "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}}}},
    {"name": "get_running", "description": "获取当前正在运行/暂停的刷课单元（含课程名、当前任务点、已运行秒数、done/total）。", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_recent_logs", "description": "读取最近的运行日志（可按 level 过滤）。", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 200}, "level": {"type": "string"}}}},
    {"name": "get_ip_lists", "description": "查看 IP 黑名单和白名单。", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "get_task_summary", "description": "按任务类型/状态汇总某门课程的任务点数量。", "inputSchema": {"type": "object", "properties": {"course_ref": {"type": "integer"}}, "required": ["course_ref"]}},
    {"name": "get_queue", "description": "查看桌面端调度器队列/正在运行/最近完成单元及 unit_id，供写工具控制。", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "start_course", "description": "写操作：向桌面端调度器提交一个账号的课程刷课任务。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "course_ref": {"type": "integer"}, "priority": {"type": "integer", "minimum": 0, "maximum": 9, "default": 0}}, "required": ["account_id", "course_ref"]}},
    {"name": "pause_unit", "description": "写操作：暂停指定 unit_id 的运行/排队任务。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"unit_id": {"type": "string"}}, "required": ["unit_id"]}},
    {"name": "resume_unit", "description": "写操作：继续指定 unit_id 的已暂停任务。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"unit_id": {"type": "string"}}, "required": ["unit_id"]}},
    {"name": "stop_unit", "description": "写操作：停止/取消指定 unit_id 的任务。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"unit_id": {"type": "string"}}, "required": ["unit_id"]}},
    {"name": "stop_all_tasks", "description": "写操作：停止桌面端调度器全部排队/运行任务（等同桌面端「全部停止」）。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {}}},
    {"name": "ip_blacklist_add", "description": "写操作：将 IP 加入黑名单（移出白名单）。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"ip": {"type": "string"}, "note": {"type": "string"}}, "required": ["ip"]}},
    {"name": "ip_blacklist_remove", "description": "写操作：将 IP 移出黑名单。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"ip": {"type": "string"}}, "required": ["ip"]}},
    {"name": "ip_whitelist_add", "description": "写操作：将 IP 加入白名单（移出黑名单，免限速/自动封禁）。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"ip": {"type": "string"}, "note": {"type": "string"}}, "required": ["ip"]}},
    {"name": "ip_whitelist_remove", "description": "写操作：将 IP 移出白名单。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"ip": {"type": "string"}}, "required": ["ip"]}},
    {"name": "login_account", "description": "写操作：仅使用学习通账号（手机号/账号）和密码登录并保存账号，不支持扫码/Cookie。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"phone": {"type": "string"}, "password": {"type": "string"}, "remark": {"type": "string"}}, "required": ["phone", "password"]}},
    {"name": "sync_courses", "description": "写操作：向学习通同步该账号的课程列表并落库。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}}, "required": ["account_id"]}},
    {"name": "sync_course", "description": "写操作：同步某门课程的章节与任务点详情。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "course_ref": {"type": "integer"}}, "required": ["account_id", "course_ref"]}},
    {"name": "filter_courses", "description": "只读：按账号/关键词/状态/是否未完成筛选课程，返回 course_ref 列表。", "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "keyword": {"type": "string"}, "status": {"type": "string"}, "unfinished_only": {"type": "boolean", "default": True}}}},
    {"name": "select_courses", "description": "写操作：按筛选条件勾选要刷的课程（enabled=1），可选 clear_others 取消该账号其他课程勾选。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "keyword": {"type": "string"}, "status": {"type": "string"}, "unfinished_only": {"type": "boolean", "default": True}, "clear_others": {"type": "boolean", "default": False}}, "required": ["account_id"]}},
    {"name": "set_course_enabled", "description": "写操作：勾选/取消勾选单门课程（是否参与刷课）。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"course_ref": {"type": "integer"}, "enabled": {"type": "boolean", "default": True}}, "required": ["course_ref"]}},
    {"name": "start_brushing", "description": "写操作：按筛选条件自动执行刷课：同步课程列表（可选同步详情）、勾选匹配的未完成课程并提交到桌面端调度器。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "keyword": {"type": "string"}, "status": {"type": "string"}, "unfinished_only": {"type": "boolean", "default": True}, "course_refs": {"type": "array", "items": {"type": "integer"}}, "sync_first": {"type": "boolean", "default": True}, "sync_detail": {"type": "boolean", "default": False}, "clear_others": {"type": "boolean", "default": False}, "priority": {"type": "integer", "default": 0}}, "required": ["account_id"]}},
    {"name": "get_logs", "description": "只读：查看日志（可按账号、级别过滤），等同于 get_recent_logs 的账号过滤版本。", "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "level": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}}},
    {"name": "sync_courses_detail", "description": "写操作：批量同步某账号多门课程的章节与任务点详情（内部并发，默认 concurrency=4，可传 course_refs 或只同步所有 total=0 的未同步课程）。", "annotations": {"readOnlyHint": False}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}, "course_refs": {"type": "array", "items": {"type": "integer"}}, "only_unsynced": {"type": "boolean", "default": False}, "concurrency": {"type": "integer", "minimum": 1, "maximum": 6, "default": 4}, "timeout_seconds": {"type": "integer", "minimum": 30, "maximum": 1800, "default": 300}}, "required": ["account_id"]}},
    {"name": "delete_account", "description": "删除操作（需同时开启允许写入+允许删除）：删除本地账号及其课程数据。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"account_id": {"type": "integer"}}, "required": ["account_id"]}},
    {"name": "delete_course", "description": "删除操作（需同时开启允许写入+允许删除）：删除一门本地课程及其章节/任务数据。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"course_ref": {"type": "integer"}}, "required": ["course_ref"]}},
    {"name": "delete_logs", "description": "删除操作（需同时开启允许写入+允许删除）：删除 N 天前的运行日志（可指定 account_id）；days=0 表示删除全部。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 0, "default": 30}, "account_id": {"type": "integer"}}}},
    {"name": "delete_ip_visit_logs", "description": "删除操作（需同时开启允许写入+允许删除）：删除访问记录（可指定 ip，不指定则全部删除）。", "annotations": {"readOnlyHint": False, "destructiveHint": True}, "inputSchema": {"type": "object", "properties": {"ip": {"type": "string"}}}},
]

RESOURCES = [
    {"uri": "cxstudy://status", "name": "CxStudy 服务状态", "description": "端口、运行单元、全局进度", "mimeType": "application/json"},
    {"uri": "cxstudy://courses", "name": "课程列表", "description": "全部课程与进度", "mimeType": "application/json"},
    {"uri": "cxstudy://running", "name": "运行单元", "description": "当前正在刷课的单元", "mimeType": "application/json"},
]


def _public_account(acc: dict) -> dict:
    extra = acc.get("extra") or {}
    if isinstance(extra, str):
        try:
            extra = json.loads(extra)
        except Exception:  # noqa: BLE001
            extra = {}
    return {"id": int(acc.get("id") or 0), "uid": acc.get("uid") or "", "uname": extra.get("uname") or "",
            "name": extra.get("name") or acc.get("remark") or "", "state": acc.get("state") or ""}


def _course_rows(account_id: int | None = None) -> list[dict]:
    rows = CourseRepo.list_for_account(int(account_id)) if account_id else CourseRepo.list_all()
    out = []
    for c in rows:
        out.append({"id": int(c.get("id") or 0), "account_id": int(c.get("account_id") or 0),
                    "name": c.get("name") or "", "done": int(c.get("done_points") or 0),
                    "total": int(c.get("total_points") or 0), "status": c.get("status") or "",
                    "progress": c.get("progress") or ""})
    return out


def _tool_get_server_status(_args: dict) -> dict:
    from . import http_server  # noqa: PLC0415
    from ..engines.progress import global_progress  # noqa: PLC0415
    ports = {}
    for name, fn in (("student", http_server.get_port), ("admin", http_server.get_admin_port),
                     ("notice", http_server.get_notice_port), ("order", http_server.get_order_port)):
        try:
            ports[name] = int(fn() or 0)
        except Exception:  # noqa: BLE001
            ports[name] = 0
    try:
        running = http_server._all_running_payload()
    except Exception:  # noqa: BLE001
        running = []
    return {"ok": True, "version": SERVER_VERSION, "mcp": status(), "ports": ports,
            "global_progress": global_progress(), "running": running}


def _tool_list_accounts(_args: dict) -> dict:
    return {"accounts": [_public_account(a) for a in AccountRepo.list_public()]}


def _tool_lookup_account(args: dict) -> dict:
    q = str(args.get("query") or "").strip()
    if not q:
        return {"ok": False, "error": "query_required"}
    acc = None
    try:
        acc = AccountRepo.find_by_ident(q)
    except Exception:  # noqa: BLE001
        acc = None
    if acc is None:
        for a in AccountRepo.list_public():
            pa = _public_account(a)
            if q in (pa["uid"], pa["uname"], pa["name"], str(pa["id"])):
                acc = a; break
    if acc is None:
        return {"ok": False, "error": "account_not_found", "query": q}
    pa = _public_account(acc)
    pa["courses"] = _course_rows(pa["id"])
    return {"ok": True, "account": pa}


def _tool_list_courses(args: dict) -> dict:
    aid = args.get("account_id")
    try:
        aid_i = int(aid) if aid not in (None, "") else None
    except (TypeError, ValueError):
        aid_i = None
    if aid_i is None:
        # 不传 account_id：汇总所有本地账号的课程（原先调用不存在的 CourseRepo.list_all 返回空）
        rows: list[dict] = []
        for a in AccountRepo.list_public():
            try:
                rows.extend(_course_rows(int(a["id"])))
            except Exception:  # noqa: BLE001
                continue
        return {"courses": rows}
    return {"courses": _course_rows(aid_i)}


def _tool_get_running(_args: dict) -> dict:
    from . import http_server  # noqa: PLC0415
    try:
        return {"running": http_server._all_running_payload()}
    except Exception:  # noqa: BLE001
        return {"running": []}


def _tool_get_recent_logs(args: dict) -> dict:
    try:
        limit = max(1, min(200, int(args.get("limit") or 50)))
    except (TypeError, ValueError):
        limit = 50
    level = str(args.get("level") or "").strip().upper()
    if level:
        rows = db.query("SELECT id,created_at,level,module,account_id,substr(message,1,1000) AS message FROM run_log WHERE level=? ORDER BY id DESC LIMIT ?", (level, limit))
    else:
        rows = db.query("SELECT id,created_at,level,module,account_id,substr(message,1,1000) AS message FROM run_log ORDER BY id DESC LIMIT ?", (limit,))
    return {"logs": [dict(r) for r in rows]}


def _tool_get_ip_lists(_args: dict) -> dict:
    def rows(table: str) -> list[dict]:
        try:
            return [dict(r) for r in db.query(f"SELECT ip,note,actor,created_at FROM {table} ORDER BY created_at DESC")]
        except Exception:  # noqa: BLE001
            return []
    return {"blacklist": rows("ip_blacklist"), "whitelist": rows("ip_whitelist")}


def _tool_get_task_summary(args: dict) -> dict:
    try:
        cref = int(args.get("course_ref") or 0)
    except (TypeError, ValueError):
        cref = 0
    rows = db.query("SELECT task_type,status,COUNT(*) AS n FROM task WHERE course_ref=? GROUP BY task_type,status ORDER BY task_type,status", (cref,))
    return {"course_ref": cref, "counts": [dict(r) for r in rows]}


def _scheduler():
    from ..scheduler import scheduler as sched_mod  # noqa: PLC0415
    s = getattr(sched_mod, "_live_scheduler", None)
    if s is None:
        raise RuntimeError("desktop_scheduler_unavailable（桌面端调度器未启动）")
    return s


def _tool_get_queue(_args: dict) -> dict:
    try:
        return {"ok": True, "queue": _scheduler().snapshot()}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "queue": {"queued": [], "running": [], "finished": []}}


def _tool_start_course(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0); cref = int(args.get("course_ref") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_id", "message": "account_id/course_ref 必须是整数"}
    acc = AccountRepo.get(aid); course = CourseRepo.get(cref)
    if not acc:
        return {"ok": False, "error": "account_not_found"}
    if not course:
        return {"ok": False, "error": "course_not_found"}
    if int(course.get("account_id") or 0) != aid:
        return {"ok": False, "error": "course_not_belong_to_account"}
    try:
        s = _scheduler()
        extra = acc.get("extra") or {}
        name = extra.get("name") or acc.get("remark") or acc.get("uid") or str(aid) if isinstance(extra, dict) else str(aid)
        unit = s.submit(aid, cref, course_name=str(course.get("name") or ""), account_label=str(name), priority=int(args.get("priority") or 0))
        counts = {"total_tasks": 0, "pending_tasks": 0}
        try:
            rr = db.query("SELECT status, COUNT(*) AS n FROM task WHERE course_ref=? GROUP BY status", (cref,))
            for x in rr:
                n = int(x["n"] or 0); counts["total_tasks"] += n
                if str(x["status"] or "") != "done":
                    counts["pending_tasks"] += n
        except Exception:  # noqa: BLE001
            pass
        out = {"ok": True, "unit_id": getattr(unit, "unit_id", ""), "account_id": aid, "course_ref": cref,
               "state": str(getattr(getattr(unit, "state", None), "value", getattr(unit, "state", ""))), **counts}
        if counts["pending_tasks"] == 0:
            out["note"] = "no_pending_tasks（本地无待完成任务点，启动后可能立即结束）"
        return out
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _unit_action(action: str, args: dict) -> dict:
    uid = str(args.get("unit_id") or "").strip()
    if not uid:
        return {"ok": False, "error": "unit_id_required"}
    try:
        s = _scheduler()
        fn = {"pause": s.pause, "resume": s.resume, "stop": s.stop}[action]
        ok = bool(fn(uid))
        return {"ok": ok, "unit_id": uid, "action": action} if ok else {"ok": False, "error": "unit_not_found_or_action_invalid", "unit_id": uid, "action": action}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _tool_pause_unit(args: dict) -> dict:
    return _unit_action("pause", args)


def _tool_resume_unit(args: dict) -> dict:
    return _unit_action("resume", args)


def _tool_stop_unit(args: dict) -> dict:
    return _unit_action("stop", args)


def _tool_stop_all_tasks(_args: dict) -> dict:
    try:
        _scheduler().stop_all()
        return {"ok": True, "action": "stop_all"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _ip_write(kind: str, args: dict) -> dict:
    from . import http_server  # noqa: PLC0415
    ip = str(args.get("ip") or "").strip()
    if not ip:
        return {"ok": False, "error": "ip_required"}
    fn = {"blacklist_add": http_server.blacklist_add, "blacklist_remove": http_server.blacklist_remove,
          "whitelist_add": http_server.whitelist_add, "whitelist_remove": http_server.whitelist_remove}[kind]
    if kind.endswith("_add"):
        res = fn(ip, actor="mcp", note=str(args.get("note") or "")[:120])
    else:
        res = fn(ip, actor="mcp")
    res = dict(res or {}); res["action"] = kind
    return res


def _tool_ip_blacklist_add(args: dict) -> dict:
    return _ip_write("blacklist_add", args)


def _tool_ip_blacklist_remove(args: dict) -> dict:
    return _ip_write("blacklist_remove", args)


def _tool_ip_whitelist_add(args: dict) -> dict:
    return _ip_write("whitelist_add", args)


def _tool_ip_whitelist_remove(args: dict) -> dict:
    return _ip_write("whitelist_remove", args)


def _tool_login_account(args: dict) -> dict:
    phone = str(args.get("phone") or "").strip()
    password = str(args.get("password") or "")
    remark = str(args.get("remark") or "").strip()
    if not phone or not password:
        return {"ok": False, "error": "phone_password_required", "message": "仅支持学习通账号/手机号 + 密码登录"}
    try:
        from ..engines.account import account_manager  # noqa: PLC0415
        # 始终以学习通返回的真实姓名作为 remark，避免备注覆盖姓名显示（如“MCP登录”）
        res = account_manager.login_with_password(phone, password, remark="")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    if not res.get("ok"):
        return {"ok": False, "error": "login_failed", "message": res.get("message") or "登录失败", "need_captcha": bool(res.get("need_captcha"))}
    sess = res.get("session")
    aid = int(getattr(sess, "account_id", 0) or 0)
    acc = AccountRepo.get(aid) or {}
    out = _public_account(acc) if acc else {"id": aid}
    out.update({"ok": True, "message": res.get("message") or "登录成功", "verify": bool(res.get("verify"))})
    return out


def _session_for(account_id: int):
    """取得账号会话；仅当账号已保存密码时自动重登，绝不使用扫码/Cookie 作为登录方式。"""
    from ..engines.account import AccountSession, account_manager  # noqa: PLC0415
    rec = AccountRepo.get(int(account_id))
    if not rec:
        raise RuntimeError("account_not_found")
    sess = account_manager.get(int(account_id))
    if sess is None:
        sess = AccountSession(rec)
    return sess


def _tool_sync_courses(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
        from ..engines.course import CourseSync  # noqa: PLC0415
        sess = _session_for(aid)
        rows = CourseSync(sess).sync_courses()
        return {"ok": True, "account_id": aid, "count": len(rows), "courses": _course_rows(aid)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _tool_sync_course(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0); cref = int(args.get("course_ref") or 0)
        c = CourseRepo.get(cref)
        if not c:
            return {"ok": False, "error": "course_not_found"}
        if int(c.get("account_id") or 0) != aid:
            return {"ok": False, "error": "course_not_belong_to_account"}
        from ..engines.course import CourseSync  # noqa: PLC0415
        sess = _session_for(aid)
        res = CourseSync(sess).sync_course_detail(cref)
        return {"ok": bool(res.get("ok", False)), "course_ref": cref, "result": res}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _filter_course_rows(aid: int, keyword: str = "", status: str = "", unfinished_only: bool = True) -> list[dict]:
    kw = str(keyword or "").strip().lower()
    st = str(status or "").strip().lower()
    out = []
    for c in _course_rows(aid):
        done = int(c.get("done") or 0); total = int(c.get("total") or 0)
        if kw and kw not in str(c.get("name") or "").lower():
            continue
        if st and st not in str(c.get("status") or "").lower():
            continue
        if unfinished_only and total > 0 and done >= total:
            continue
        if unfinished_only and total == 0:
            # 未同步课程没有任务点数据，保留（可能刚同步）；调用方可用 sync_first 先同步
            pass
        out.append(c)
    return out


def _tool_filter_courses(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
    except (TypeError, ValueError):
        aid = 0
    rows = _filter_course_rows(aid, args.get("keyword", ""), args.get("status", ""), bool(args.get("unfinished_only", True))) if aid else _filter_course_rows(0, args.get("keyword", ""), args.get("status", ""), bool(args.get("unfinished_only", True)))
    if not aid:
        # 无 account_id 时遍历全部课程
        rows = []
        for a in AccountRepo.list_public():
            rows.extend(_filter_course_rows(int(a["id"]), args.get("keyword", ""), args.get("status", ""), bool(args.get("unfinished_only", True))))
    return {"ok": True, "count": len(rows), "courses": rows}


def _tool_set_course_enabled(args: dict) -> dict:
    try:
        cref = int(args.get("course_ref") or 0)
    except (TypeError, ValueError):
        cref = 0
    c = CourseRepo.get(cref)
    if not c:
        return {"ok": False, "error": "course_not_found"}
    enabled = bool(args.get("enabled", True))
    CourseRepo.set_enabled(cref, enabled)
    return {"ok": True, "course_ref": cref, "enabled": enabled, "name": c.get("name") or ""}


def _tool_select_courses(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "account_id_required"}
    if not AccountRepo.get(aid):
        return {"ok": False, "error": "account_not_found"}
    matches = _filter_course_rows(aid, args.get("keyword", ""), args.get("status", ""), bool(args.get("unfinished_only", True)))
    ids = {int(c["id"]) for c in matches}
    if args.get("course_refs") is not None:
        try:
            ids &= {int(x) for x in (args.get("course_refs") or [])}
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad_course_refs"}
    all_rows = _course_rows(aid)
    for c in all_rows:
        ref = int(c["id"])
        if args.get("clear_others") and ref not in ids:
            CourseRepo.set_enabled(ref, False)
        elif ref in ids:
            CourseRepo.set_enabled(ref, True)
    return {"ok": True, "account_id": aid, "selected": [c for c in matches if int(c["id"]) in ids]}


def _tool_start_brushing(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "account_id_required"}
    if not AccountRepo.get(aid):
        return {"ok": False, "error": "account_not_found"}
    try:
        s = _scheduler()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    sync_info = {}
    if bool(args.get("sync_first", True)):
        r = _tool_sync_courses({"account_id": aid})
        sync_info["sync_courses"] = r
        if not r.get("ok"):
            return {"ok": False, "error": "sync_courses_failed", "detail": r}
    try:
        refs = {int(x) for x in (args.get("course_refs") or [])}
    except (TypeError, ValueError):
        return {"ok": False, "error": "bad_course_refs"}
    # 先按关键词/状态/指定 refs 选候选；未同步(total=0)课程若在候选内自动补拉详情（可用 sync_detail=true 全量刷新）
    cand = _filter_course_rows(aid, args.get("keyword", ""), args.get("status", ""), False)
    if refs:
        cand = [c for c in cand if int(c["id"]) in refs]
    force_detail = bool(args.get("sync_detail", False))
    need = [c for c in cand if force_detail or int(c.get("total") or 0) == 0]
    details = []
    if need:
        details, _timed_out = _parallel_sync_details(aid, need, workers=4, timeout=300)
    # 详情同步后重新读取并筛选
    all_after = _course_rows(aid)
    unfinished_only = bool(args.get("unfinished_only", True))
    matches = []
    skipped_empty = []
    for c in all_after:
        cid = int(c["id"])
        if refs and cid not in refs:
            continue
        kw = str(args.get("keyword") or "").strip().lower(); st = str(args.get("status") or "").strip().lower()
        if kw and kw not in str(c.get("name") or "").lower():
            continue
        if st and st not in str(c.get("status") or "").lower():
            continue
        total = int(c.get("total") or 0); done = int(c.get("done") or 0)
        if unfinished_only:
            if total <= 0:
                skipped_empty.append({"course_ref": cid, "name": c.get("name") or "", "reason": "no_task_points(total=0)"})
                continue
            if done >= total:
                continue
        matches.append(c)
    if args.get("clear_others"):
        allowed = {int(c["id"]) for c in matches}
        for c in all_after:
            if int(c["id"]) not in allowed:
                CourseRepo.set_enabled(int(c["id"]), False)
    submitted = []
    for c in matches:
        cref = int(c["id"])
        CourseRepo.set_enabled(cref, True)
        try:
            rr = _tool_start_course({"account_id": aid, "course_ref": cref, "priority": args.get("priority", 0)})
            if rr.get("ok"):
                submitted.append({"course_ref": cref, "name": c.get("name") or "", "unit_id": rr.get("unit_id") or "", "pending_tasks": rr.get("pending_tasks")})
            else:
                submitted.append({"course_ref": cref, "name": c.get("name") or "", "error": rr.get("error") or "submit_failed"})
        except Exception as exc:  # noqa: BLE001
            submitted.append({"course_ref": cref, "error": str(exc)})
    return {"ok": True, "account_id": aid, "submitted": submitted, "count": len(submitted),
            "skipped_empty": skipped_empty, "sync": sync_info, "details": details}


def _tool_get_logs(args: dict) -> dict:
    out = _tool_get_recent_logs({"limit": args.get("limit", 50), "level": args.get("level", "")})
    aid = args.get("account_id")
    if aid not in (None, ""):
        try:
            aid_i = int(aid)
            rows = [r for r in out.get("logs", []) if int(r.get("account_id") or 0) == aid_i]
            out = {"logs": rows}
        except (TypeError, ValueError):
            pass
    return out


def _delete_allowed() -> bool:
    try:
        return str(ConfigRepo.get("mcp.allow_delete", "0") or "0") in ("1", "true", "True")
    except Exception:  # noqa: BLE001
        return False


def _parallel_sync_details(aid: int, rows: list[dict], workers: int = 4, timeout: int = 300) -> tuple[list[dict], int]:
    """有界并发同步课程详情，带总超时与未完成取消（写库由 db._write_lock 串行化）。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FTimeout  # noqa: PLC0415
    workers = max(1, min(6, int(workers or 4)))
    results: list[dict] = []
    timed_out = 0
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futs = {pool.submit(_tool_sync_course, {"account_id": aid, "course_ref": int(c["id"])}): c for c in rows}
        done_count = 0
        try:
            for fut in as_completed(futs, timeout=timeout):
                c = futs[fut]
                done_count += 1
                try:
                    r = fut.result()
                    results.append({"course_ref": int(c["id"]), "name": c.get("name") or "", "ok": bool(r.get("ok")), "error": r.get("error") or (r.get("result") or {}).get("error") or ""})
                except Exception as exc:  # noqa: BLE001
                    results.append({"course_ref": int(c["id"]), "name": c.get("name") or "", "ok": False, "error": str(exc)})
        except FTimeout:
            pass
        for fut, c in futs.items():
            if not fut.done():
                timed_out += 1
                fut.cancel()
                results.append({"course_ref": int(c["id"]), "name": c.get("name") or "", "ok": False, "error": "timeout_or_cancelled"})
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results, timed_out


def _tool_sync_courses_detail(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "account_id_required"}
    if not AccountRepo.get(aid):
        return {"ok": False, "error": "account_not_found"}
    rows = _course_rows(aid)
    refs = args.get("course_refs")
    if refs:
        try:
            wanted = {int(x) for x in refs}
            rows = [c for c in rows if int(c["id"]) in wanted]
        except (TypeError, ValueError):
            return {"ok": False, "error": "bad_course_refs"}
    elif bool(args.get("only_unsynced", False)):
        rows = [c for c in rows if int(c.get("total") or 0) == 0]
    try:
        workers = max(1, min(6, int(args.get("concurrency") or 4)))
        timeout = max(30, min(1800, int(args.get("timeout_seconds") or 300)))
    except (TypeError, ValueError):
        workers, timeout = 4, 300
    results, timed_out = _parallel_sync_details(aid, rows, workers=workers, timeout=timeout)
    return {"ok": True, "account_id": aid, "count": len(results),
            "succeeded": sum(1 for x in results if x.get("ok")), "timed_out": timed_out, "results": results}


def _tool_delete_account(args: dict) -> dict:
    try:
        aid = int(args.get("account_id") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "account_id_required"}
    if not AccountRepo.get(aid):
        return {"ok": False, "error": "account_not_found"}
    try:
        from ..engines.account import account_manager  # noqa: PLC0415
        try:
            account_manager.remove(aid)
        except Exception:  # noqa: BLE001
            pass
        db.execute("DELETE FROM account WHERE id=?", (aid,))
        return {"ok": True, "account_id": aid, "deleted": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _tool_delete_course(args: dict) -> dict:
    try:
        cref = int(args.get("course_ref") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "error": "course_ref_required"}
    c = CourseRepo.get(cref)
    if not c:
        return {"ok": False, "error": "course_not_found"}
    try:
        db.execute("DELETE FROM task WHERE course_ref=?", (cref,))
        db.execute("DELETE FROM chapter WHERE course_ref=?", (cref,))
        db.execute("DELETE FROM course WHERE id=?", (cref,))
        return {"ok": True, "course_ref": cref, "name": c.get("name") or "", "deleted": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _tool_delete_logs(args: dict) -> dict:
    try:
        days = max(0, int(args.get("days", 30)))
    except (TypeError, ValueError):
        days = 30
    aid = args.get("account_id")
    params: list = []
    sql = "DELETE FROM run_log WHERE 1=1"
    if days > 0:
        sql += " AND created_at < datetime('now','localtime', ?)"; params.append(f"-{days} days")
    if aid not in (None, ""):
        try:
            sql += " AND account_id=?"; params.append(int(aid))
        except (TypeError, ValueError):
            pass
    try:
        db.execute(sql, tuple(params))
        return {"ok": True, "days": days, "account_id": aid}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _tool_delete_ip_visit_logs(args: dict) -> dict:
    ip = str(args.get("ip") or "").strip()
    try:
        if ip:
            db.execute("DELETE FROM portal_visit WHERE ip=?", (ip,))
        else:
            db.execute("DELETE FROM portal_visit")
        return {"ok": True, "ip": ip, "deleted": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


_DELETE_TOOLS = {"delete_account", "delete_course", "delete_logs", "delete_ip_visit_logs"}

_WRITE_TOOLS = {
    "start_course", "pause_unit", "resume_unit", "stop_unit", "stop_all_tasks",
    "ip_blacklist_add", "ip_blacklist_remove", "ip_whitelist_add", "ip_whitelist_remove",
    "login_account", "sync_courses", "sync_course", "select_courses", "set_course_enabled",
    "start_brushing", "sync_courses_detail",
}

#: MCP 请求体上限（字节）；与 HTTP 服务的 _body_json 上限保持同一量级。
MAX_BODY_BYTES = 1_000_000


def _write_allowed() -> bool:
    try:
        return str(ConfigRepo.get("mcp.allow_write", "0") or "0") in ("1", "true", "True")
    except Exception:  # noqa: BLE001
        return False


_HANDLERS = {
    "get_server_status": _tool_get_server_status, "list_accounts": _tool_list_accounts,
    "lookup_account": _tool_lookup_account, "list_courses": _tool_list_courses,
    "get_running": _tool_get_running, "get_recent_logs": _tool_get_recent_logs,
    "get_ip_lists": _tool_get_ip_lists, "get_task_summary": _tool_get_task_summary,
    "get_queue": _tool_get_queue, "start_course": _tool_start_course,
    "pause_unit": _tool_pause_unit, "resume_unit": _tool_resume_unit,
    "stop_unit": _tool_stop_unit, "stop_all_tasks": _tool_stop_all_tasks,
    "ip_blacklist_add": _tool_ip_blacklist_add, "ip_blacklist_remove": _tool_ip_blacklist_remove,
    "ip_whitelist_add": _tool_ip_whitelist_add, "ip_whitelist_remove": _tool_ip_whitelist_remove,
    "login_account": _tool_login_account, "sync_courses": _tool_sync_courses,
    "sync_course": _tool_sync_course, "filter_courses": _tool_filter_courses,
    "select_courses": _tool_select_courses, "set_course_enabled": _tool_set_course_enabled,
    "start_brushing": _tool_start_brushing, "get_logs": _tool_get_logs,
    "sync_courses_detail": _tool_sync_courses_detail,
    "delete_account": _tool_delete_account, "delete_course": _tool_delete_course,
    "delete_logs": _tool_delete_logs, "delete_ip_visit_logs": _tool_delete_ip_visit_logs,
}


def _read_resource(uri: str) -> str:
    if uri == "cxstudy://status":
        return json.dumps(_tool_get_server_status({}), ensure_ascii=False)
    if uri == "cxstudy://courses":
        return json.dumps(_tool_list_courses({}), ensure_ascii=False)
    if uri == "cxstudy://running":
        return json.dumps(_tool_get_running({}), ensure_ascii=False)
    raise KeyError(uri)


class _McpHandler(BaseHTTPRequestHandler):
    server_version = "CxStudyMCP/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # noqa: A003
        return

    def _send(self, code: int, obj=None, extra_headers=None):
        body = b"" if obj is None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        if obj is not None:
            self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _authorized(self) -> bool:
        if not _bound_token:
            return True
        auth = self.headers.get("Authorization", "")
        if auth == f"Bearer {_bound_token}":
            return True
        q = parse_qs(urlparse(self.path).query)
        return (q.get("token") or [""])[0] == _bound_token

    def do_OPTIONS(self):  # noqa: N802
        self._send(204, None, {"Allow": "POST, OPTIONS"})

    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/health", "/"):
            return self._send(200, {"ok": True, "service": SERVER_NAME, "version": SERVER_VERSION,
                                    "mcp": "/mcp", "auth": bool(_bound_token)})
        if parsed.path == "/mcp":
            return self._send(200, {"ok": True, "service": SERVER_NAME, "transport": "streamable-http",
                                    "protocolVersion": PROTOCOL_VERSION, "endpoint": "/mcp"})
        return self._send(404, {"error": "not_found"})

    def do_POST(self):  # noqa: N802
        if urlparse(self.path).path != "/mcp":
            return self._send(404, {"error": "not_found"})
        if not self._authorized():
            return self._send(401, {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "unauthorized"}}, {"WWW-Authenticate": "Bearer"})
        try:
            raw_len = self.headers.get("Content-Length")
            n = int(raw_len) if raw_len not in (None, "") else 0
            if n < 0:
                return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid Content-Length"}})
            if n > MAX_BODY_BYTES:
                return self._send(413, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "request body too large"}})
            raw = self.rfile.read(n) if n > 0 else b"{}"
            req = json.loads(raw.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        if not isinstance(req, dict):
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}})
        method = str(req.get("method") or "")
        rid = req.get("id")
        params = req.get("params") or {}
        if method == "notifications/initialized" or (method.startswith("notifications/") and rid is None):
            return self._send(202, None)
        if method == "initialize":
            pv = str(params.get("protocolVersion") or PROTOCOL_VERSION) if isinstance(params, dict) else PROTOCOL_VERSION
            result = {"protocolVersion": pv, "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
                      "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": result})
        if method == "ping":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {}})
        if method == "tools/list":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
        if method == "resources/list":
            return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"resources": RESOURCES}})
        if method == "resources/read":
            uri = str((params or {}).get("uri") or "") if isinstance(params, dict) else ""
            try:
                text = _read_resource(uri)
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": text}]}})
            except Exception as exc:  # noqa: BLE001
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"contents": [{"uri": uri, "mimeType": "text/plain", "text": f"resource error: {exc}"}], "isError": True}})
        if method == "tools/call":
            if not isinstance(params, dict):
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "invalid params"}})
            name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                arguments = {}
            fn = _HANDLERS.get(name)
            if fn is None:
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}})
            if name in _WRITE_TOOLS and not _write_allowed():
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "write_disabled", "message": "MCP 写入未开启：请在 CxStudy 配置中心「MCP 服务」勾选「允许写入」"}, ensure_ascii=False)}], "isError": True}})
            if name in _DELETE_TOOLS and not (_write_allowed() and _delete_allowed()):
                if not _write_allowed():
                    return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "write_disabled", "message": "MCP 写入未开启：请在 CxStudy 配置中心「MCP 服务」勾选「允许写入」"}, ensure_ascii=False)}], "isError": True}})
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "delete_disabled", "message": "MCP 删除未开启：请在 CxStudy 配置中心「MCP 服务」勾选「允许删除」"}, ensure_ascii=False)}], "isError": True}})
            try:
                out = fn(arguments)
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "isError": False}})
            except Exception as exc:  # noqa: BLE001
                return self._send(200, {"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": f"tool error: {exc}"}], "isError": True}})
        if rid is None:
            return self._send(202, None)
        return self._send(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"method not found: {method}"}})


def status() -> dict:
    with _lock:
        running = _server is not None
        return {"enabled": running, "host": "127.0.0.1", "port": int(_bound_port or 0),
                "endpoint": f"http://127.0.0.1:{int(_bound_port or 0)}/mcp" if running else "",
                "auth": bool(_bound_token), "allow_write": _write_allowed(), "allow_delete": _delete_allowed()}


def stop() -> None:
    global _server, _thread, _bound_port, _bound_token
    srv = None
    with _lock:
        srv = _server
        _server = None
        _thread = None
        _bound_port = 0
        _bound_token = ""
    if srv is not None:
        try:
            srv.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            srv.server_close()
        except Exception:  # noqa: BLE001
            pass


def apply_config() -> dict:
    """按配置启动/停止/重启 MCP 服务；供主窗口启动和配置页开关调用。"""
    global _server, _thread, _bound_port, _bound_token
    try:
        enabled = str(ConfigRepo.get("mcp.enabled", "0") or "0") in ("1", "true", "True")
        port = int(str(ConfigRepo.get("mcp.port", "8765") or "8765"))
        token = str(ConfigRepo.get("mcp.token", "") or "").strip()
    except Exception:  # noqa: BLE001
        enabled, port, token = False, 8765, ""
    if not (1024 <= int(port) <= 65535):
        port = 8765
    with _lock:
        cur = _server
        same = cur is not None and int(_bound_port) == int(port) and _bound_token == token
        if cur is not None and (not enabled or not same):
            try:
                cur.shutdown()
            except Exception:  # noqa: BLE001
                pass
            try:
                cur.server_close()
            except Exception:  # noqa: BLE001
                pass
            _server = None; _thread = None; _bound_port = 0; _bound_token = ""
        if not enabled:
            return status()
        if _server is not None:
            return status()
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", int(port)), _McpHandler)
            srv.daemon_threads = True
        except Exception as exc:  # noqa: BLE001
            try:
                from ..core.bus import emit_log  # noqa: PLC0415
                emit_log("ERROR", MODULE, f"MCP 服务启动失败（127.0.0.1:{port}）：{exc}")
            except Exception:  # noqa: BLE001
                pass
            return {"enabled": False, "host": "127.0.0.1", "port": 0, "endpoint": "", "auth": bool(token), "error": str(exc)}
        _bound_token = token
        _server = srv
        _bound_port = int(srv.server_address[1])
        t = threading.Thread(target=srv.serve_forever, name="cxstudy-mcp", daemon=True)
        t.start()
        _thread = t
        try:
            from ..core.bus import emit_log  # noqa: PLC0415
            emit_log("INFO", MODULE, f"MCP 服务已启动：http://127.0.0.1:{_bound_port}/mcp（Streamable HTTP，读写工具）")
        except Exception:  # noqa: BLE001
            pass
        return status()
