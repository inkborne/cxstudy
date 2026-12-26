"""CxStudy MCP Server（方案 A）：本机 Streamable HTTP 只读工具服务。
- 默认关闭，由配置 mcp.enabled=1 开启；只监听 127.0.0.1，默认端口 8765，路径 /mcp。
- 支持 MCP 2025-03-26 JSON-RPC：initialize / notifications/initialized / ping /
  tools/list / tools/call / resources/list / resources/read。
- 不依赖外部 SDK，独立线程 ThreadingHTTPServer；所有工具只读，不修改账号/任务。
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


_HANDLERS = {
    "get_server_status": _tool_get_server_status, "list_accounts": _tool_list_accounts,
    "lookup_account": _tool_lookup_account, "list_courses": _tool_list_courses,
    "get_running": _tool_get_running, "get_recent_logs": _tool_get_recent_logs,
    "get_ip_lists": _tool_get_ip_lists, "get_task_summary": _tool_get_task_summary,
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
            n = int(self.headers.get("Content-Length") or 0)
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
                "auth": bool(_bound_token)}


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
            emit_log("INFO", MODULE, f"MCP 服务已启动：http://127.0.0.1:{_bound_port}/mcp（Streamable HTTP，只读工具）")
        except Exception:  # noqa: BLE001
            pass
        return status()
