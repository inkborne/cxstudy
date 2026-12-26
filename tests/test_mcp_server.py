import json, socket, urllib.request
from pathlib import Path
from app.core import db
from app.core.repo import ConfigRepo, AccountRepo, CourseRepo
from app.server import mcp_server


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _post(url, payload, token=""):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


def test_mcp_server_initialize_tools_and_resources(tmp_path):
    db.init_db(tmp_path / "mcp.db")
    aid = AccountRepo.upsert(uid="uidMCP", phone="13800009999", extra={"name": "测试同学", "uname": "2025999999"}, state="online")
    cref = CourseRepo.upsert(aid, "cid", "clz", "测试课程", status="running")
    port = _free_port()
    ConfigRepo.set("mcp.enabled", "1"); ConfigRepo.set("mcp.port", str(port)); ConfigRepo.set("mcp.token", "tok123"); ConfigRepo.set("mcp.allow_write", "0"); ConfigRepo.set("mcp.allow_delete", "0")
    try:
        st = mcp_server.apply_config()
        assert st["ok"] if "ok" in st else st["enabled"] is True
        assert st["port"] == port and st["auth"] is True
        url = f"http://127.0.0.1:{port}/mcp"
        r = _post(url, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}, "tok123")
        assert r["result"]["serverInfo"]["name"] == "cxstudy"
        tl = _post(url, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, "tok123")
        names = {t["name"] for t in tl["result"]["tools"]}
        assert {"get_server_status", "list_accounts", "list_courses", "get_running", "lookup_account", "get_recent_logs"} <= names
        tc = _post(url, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "lookup_account", "arguments": {"query": "2025999999"}}}, "tok123")
        assert tc["result"]["isError"] is False
        payload = json.loads(tc["result"]["content"][0]["text"])
        assert payload["ok"] and payload["account"]["name"] == "测试同学"
        wd = _post(url, {"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "ip_whitelist_add", "arguments": {"ip": "203.0.113.76", "note": "blocked"}}}, "tok123")
        assert wd["result"]["isError"] is True and "write_disabled" in wd["result"]["content"][0]["text"]
        ConfigRepo.set("mcp.allow_write", "1")
        dd = _post(url, {"jsonrpc": "2.0", "id": 301, "method": "tools/call", "params": {"name": "delete_logs", "arguments": {"days": 0}}}, "tok123")
        assert dd["result"]["isError"] is True and "delete_disabled" in dd["result"]["content"][0]["text"]
        ConfigRepo.set("mcp.allow_delete", "1")
        dl = _post(url, {"jsonrpc": "2.0", "id": 302, "method": "tools/call", "params": {"name": "delete_ip_visit_logs", "arguments": {"ip": "203.0.113.250"}}}, "tok123")
        assert json.loads(dl["result"]["content"][0]["text"])["ok"] is True
        assert {"delete_account", "delete_course", "delete_logs", "delete_ip_visit_logs"} <= names
        wl = _post(url, {"jsonrpc": "2.0", "id": 31, "method": "tools/call", "params": {"name": "ip_whitelist_add", "arguments": {"ip": "203.0.113.77", "note": "mcp-test"}}}, "tok123")
        assert json.loads(wl["result"]["content"][0]["text"])["ok"] is True
        assert __import__("app.server.http_server", fromlist=["_ip_in_table"])._ip_in_table("ip_whitelist", "203.0.113.77")
        bl = _post(url, {"jsonrpc": "2.0", "id": 32, "method": "tools/call", "params": {"name": "ip_blacklist_add", "arguments": {"ip": "203.0.113.77"}}}, "tok123")
        assert json.loads(bl["result"]["content"][0]["text"])["ok"] is True
        assert __import__("app.server.http_server", fromlist=["_ip_in_table"])._ip_in_table("ip_blacklist", "203.0.113.77")
        rm = _post(url, {"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "ip_blacklist_remove", "arguments": {"ip": "203.0.113.77"}}}, "tok123")
        assert json.loads(rm["result"]["content"][0]["text"])["ok"] is True
        assert any(t["name"] == "start_course" and t["annotations"]["readOnlyHint"] is False for t in tl["result"]["tools"])
        assert {"login_account", "sync_courses", "sync_course", "sync_courses_detail", "filter_courses", "select_courses", "start_brushing", "get_logs"} <= names
        la = _post(url, {"jsonrpc": "2.0", "id": 38, "method": "tools/call", "params": {"name": "list_courses", "arguments": {}}}, "tok123")
        assert len(json.loads(la["result"]["content"][0]["text"])["courses"]) == 1
        bs = _post(url, {"jsonrpc": "2.0", "id": 39, "method": "tools/call", "params": {"name": "sync_courses_detail", "arguments": {"account_id": aid, "course_refs": [cref], "concurrency": 2}}}, "tok123")
        assert json.loads(bs["result"]["content"][0]["text"])["count"] == 1
        flt = _post(url, {"jsonrpc": "2.0", "id": 34, "method": "tools/call", "params": {"name": "filter_courses", "arguments": {"account_id": aid, "keyword": "测试"}}}, "tok123")
        assert json.loads(flt["result"]["content"][0]["text"])["count"] == 1
        sel = _post(url, {"jsonrpc": "2.0", "id": 35, "method": "tools/call", "params": {"name": "select_courses", "arguments": {"account_id": aid, "keyword": "测试", "clear_others": True}}}, "tok123")
        assert json.loads(sel["result"]["content"][0]["text"])["ok"] is True
        assert CourseRepo.get(cref)["enabled"] == 1
        en = _post(url, {"jsonrpc": "2.0", "id": 36, "method": "tools/call", "params": {"name": "set_course_enabled", "arguments": {"course_ref": cref, "enabled": False}}}, "tok123")
        assert json.loads(en["result"]["content"][0]["text"])["enabled"] is False
        lg = _post(url, {"jsonrpc": "2.0", "id": 37, "method": "tools/call", "params": {"name": "get_logs", "arguments": {"limit": 3}}}, "tok123")
        assert "logs" in json.loads(lg["result"]["content"][0]["text"])
        rl = _post(url, {"jsonrpc": "2.0", "id": 4, "method": "resources/list"}, "tok123")
        assert any(x["uri"] == "cxstudy://courses" for x in rl["result"]["resources"])
        # 未带 token 401
        try:
            _post(url, {"jsonrpc": "2.0", "id": 5, "method": "tools/list"})
            raise AssertionError("expected 401")
        except urllib.error.HTTPError as e:
            assert e.code == 401
    finally:
        mcp_server.stop()
        ConfigRepo.set("mcp.enabled", "0"); ConfigRepo.set("mcp.allow_write", "0"); ConfigRepo.set("mcp.allow_delete", "0")
