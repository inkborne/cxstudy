# -*- coding: utf-8 -*-
"""管理员手动封禁 / 解禁 IP：持久化（重启仍生效）、解除自动封禁、后台管理员 API 与审计。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="manual_ban.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _no_redirect():
    return urllib.request.build_opener(_NoRedirect)


def _get(opener, url, token=None):
    req = urllib.request.Request(url, headers=({"X-Token": token} if token else {}))
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _post_json(opener, url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = token
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with opener.open(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return exc.code, {"raw": raw}


# ---------------------------------------------------------------- 纯函数：封禁/解禁/持久化字段
def test_manual_ban_unban_functions(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "mf.db")
    http_server._rate_limit_reset()
    http_server._manual_bans.clear()
    ip = "198.51.100.77"
    try:
        assert http_server.manual_ban_ip("not-an-ip")["error"] == "bad_ip"
        assert http_server.manual_ban_ip("")["error"] == "bad_ip"
        assert http_server.manual_unban_ip("999.1.1.1")["error"] == "bad_ip"
        assert http_server._ip_ban_info(ip)["banned"] is False

        r = http_server.manual_ban_ip(ip, actor="tester")
        assert r["ok"] and r["manual"] and r["indefinite"] and r["ip"] == ip
        info = http_server._ip_ban_info(ip)
        assert info == {"banned": True, "manual": True, "indefinite": True, "permanent": True, "remaining": 0}
        assert r["permanent"] is True
        # 查课端口判定：封禁（非自动刚封禁），retry 给 3600 让客户端不要狂试
        allowed, retry, strikes, just = http_server._portal_ip_check(ip)
        assert allowed is False and just is False and retry == 3600
        assert http_server._banned_ip_count() >= 1
        # 持久化：portal_ban 行（banned_until=0 表示直到手动解禁）+ 访问记录 manual_ban + 运行日志
        row = db.query_one("SELECT ip, banned_until, actor FROM portal_ban WHERE ip=?", (ip,))
        assert row and float(row["banned_until"]) == 0.0 and row["actor"] == "tester"
        kinds = [dict(x)["path"] for x in db.query("SELECT path FROM portal_visit WHERE ip=?", (ip,))]
        assert "manual_ban" in kinds
        log = db.query_one("SELECT level, message FROM run_log WHERE message LIKE ? ORDER BY id DESC LIMIT 1", (f"%手动封禁 IP {ip}%",))
        assert log and log["level"] == "WARN" and "tester" in log["message"]
        # 其他 IP 不受影响
        assert http_server._portal_ip_check("198.51.100.78")[0] is True

        # 定时手动封禁（minutes=30）→ manual=True, indefinite=False, remaining≈1800
        r = http_server.manual_ban_ip("198.51.100.79", minutes=30, actor="tester")
        info = http_server._ip_ban_info("198.51.100.79")
        assert r["ok"] and r["indefinite"] is False and r["permanent"] is False and info["permanent"] is False
        assert info["banned"] and info["manual"] and not info["indefinite"]
        assert 1790 <= info["remaining"] <= 1801
        assert "30 分钟" in str(db.query_one("SELECT query_key FROM portal_visit WHERE ip=? AND path='manual_ban' ORDER BY id DESC LIMIT 1", ("198.51.100.79",))["query_key"])
        http_server.manual_unban_ip("198.51.100.79", actor="tester")

        # 端口校验：封禁提示端口不能与查课/后台端口相同
        assert http_server._change_port(19111, 19112, 19112)["error"] == "bad_notice_port"
        assert http_server._change_port(19111, 19111, 19113)["error"] == "bad_admin_port"
        assert http_server._change_port(19111, 19112, 19111)["error"] == "bad_notice_port"

        # 解禁：立即恢复、记录删除、manual_unban 留痕
        r = http_server.manual_unban_ip(ip, actor="tester")
        assert r["ok"] and r["was_banned"] is True
        assert http_server._ip_ban_info(ip)["banned"] is False
        assert http_server._portal_ip_check(ip)[0] is True
        assert db.query_one("SELECT ip FROM portal_ban WHERE ip=?", (ip,)) is None
        kinds = [dict(x)["path"] for x in db.query("SELECT path FROM portal_visit WHERE ip=?", (ip,))]
        assert "manual_unban" in kinds
        log = db.query_one("SELECT message FROM run_log WHERE message LIKE ? ORDER BY id DESC LIMIT 1", (f"%手动解禁 IP {ip}%",))
        assert log and "tester" in log["message"]
        # 对未封禁 IP 解禁也返回 ok（was_banned=False），不报错
        r = http_server.manual_unban_ip("198.51.100.88", actor="tester")
        assert r["ok"] and r["was_banned"] is False
    finally:
        http_server._rate_limit_reset()
        http_server._manual_bans.clear()


def test_manual_unban_clears_automatic_ban_and_strikes(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    _fresh(tmp_path, "auto_clear.db")
    http_server._rate_limit_reset()
    http_server._manual_bans.clear()
    ip = "203.0.113.55"
    try:
        for _ in range(int(http_server.RATE_BUCKET_CAPACITY) + http_server.RATE_STRIKE_LIMIT):
            http_server._portal_ip_check(ip)
        info = http_server._ip_ban_info(ip)
        assert info["banned"] and info["manual"] is False and info["remaining"] > 500
        assert http_server._portal_ip_check(ip)[0] is False
        # 管理员解禁自动封禁：was_banned=True，立即恢复可用（额度满、计数清零）
        r = http_server.manual_unban_ip(ip, actor="tester")
        assert r["ok"] and r["was_banned"] is True
        assert http_server._ip_ban_info(ip)["banned"] is False
        allowed, retry, strikes, just = http_server._portal_ip_check(ip)
        assert allowed is True and retry == 0 and strikes == 0
        st = http_server._rate_state[ip]
        assert st["strikes"] == [] and st["tokens"] >= 0 and st["banned_until"] == 0.0
    finally:
        http_server._rate_limit_reset()
        http_server._manual_bans.clear()


# ---------------------------------------------------------------- HTTP：永久封禁 → 302 跳转封禁提示端口；重启仍生效；解禁立即恢复
def test_manual_ban_persists_across_restart_and_blocks_student_port(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "persist.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    AccountRepo.upsert(uid="uidM", phone="13800004001", extra={"name": "甲", "uname": "2025400401"})
    http_server._manual_bans.clear()
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    anon = urllib.request.build_opener()
    plain = _no_redirect()
    try:
        sport, aport, nport = http_server.get_port(), http_server.get_admin_port(), http_server.get_notice_port()
        assert sport and aport and nport and len({sport, aport, nport}) == 3
        sbase, nbase = f"http://127.0.0.1:{sport}", f"http://127.0.0.1:{nport}"
        st, _, _ = _get(anon, sbase + "/api/lookup?account=2025400401")
        assert st == 200
        # 未封禁时访问提示端口：302 回查课页
        st, headers, _ = _get(plain, nbase + "/")
        assert st == 302 and headers.get("Location") == sbase + "/"

        # 定时手动封禁（minutes=30）不是永久封禁：仍返回 429 JSON，不跳转提示页
        rt = http_server.manual_ban_ip("127.0.0.1", minutes=30, actor="管理员A")
        assert rt["ok"] and rt["permanent"] is False
        st, headers, body = _get(plain, sbase + "/api/summary")
        assert st == 429 and "Location" not in headers
        dj = json.loads(body.decode("utf-8"))
        assert dj["error"] == "ip_banned" and dj["manual"] is True and dj.get("permanent", False) is False
        assert http_server.manual_unban_ip("127.0.0.1", actor="管理员A")["was_banned"] is True
        assert _get(anon, sbase + "/api/summary")[0] == 200

        # 管理员永久封禁本机 IP
        r = http_server.permanent_ban_ip("127.0.0.1", actor="管理员A")
        assert r["ok"] and r["permanent"] and r["indefinite"]
        assert http_server._ip_ban_info("127.0.0.1")["permanent"] is True
        # 查课端口任何路径都 302 到封禁提示端口页面（不再返回 429 JSON）
        for path in ("/", "/api/lookup?account=2025400401", "/api/summary", "/api/qr.png", "/api/running"):
            st, headers, _ = _get(plain, sbase + path)
            assert st == 302, (path, st)
            assert headers.get("Location") == nbase + "/", (path, headers.get("Location"))
        # 跟随跳转后落在提示端口，页面显示要求的文案 + 来源 IP
        st, headers, body = _get(anon, sbase + "/")
        assert st == 200
        html = body.decode("utf-8")
        assert "您的IP已被列入黑名单，如有问题请联系管理员" in html
        assert "来源 IP" in html and "127.0.0.1" in html
        # 提示端口是独立端口，直接访问也能看到提示页面（该 IP 处于永久封禁中）
        st, _, body2 = _get(anon, nbase + "/")
        assert st == 200 and "您的IP已被列入黑名单，如有问题请联系管理员" in body2.decode("utf-8")
        # 同一 IP 的后台端口不受影响
        assert _get(anon, f"http://127.0.0.1:{aport}/api/admin/me?token=T")[0] == 200

        # 重启服务（新端口）：永久封禁从 portal_ban 载入，仍然 302 跳到新的提示端口
        http_server.stop_current()
        http_server.start("127.0.0.1", 0, token="T", admin_port=0)
        sport2, nport2 = http_server.get_port(), http_server.get_notice_port()
        sbase2, nbase2 = f"http://127.0.0.1:{sport2}", f"http://127.0.0.1:{nport2}"
        assert nport2 and nport2 != nport
        st, headers, _ = _get(plain, sbase2 + "/api/summary")
        assert st == 302 and headers.get("Location") == nbase2 + "/"
        st, _, body = _get(anon, nbase2 + "/")
        assert st == 200 and "您的IP已被列入黑名单，如有问题请联系管理员" in body.decode("utf-8")

        # 管理员解禁：立即恢复，且 portal_ban 行删除；提示端口对非封禁访问者 302 回查课页
        r = http_server.manual_unban_ip("127.0.0.1", actor="管理员A")
        assert r["ok"] and r["was_banned"] is True
        st, _, body = _get(anon, sbase2 + "/api/lookup?account=2025400401")
        assert st == 200 and json.loads(body.decode("utf-8"))["found"] is True
        st, headers, _ = _get(plain, nbase2 + "/")
        assert st == 302 and headers.get("Location") == sbase2 + "/"
        assert db.query_one("SELECT ip FROM portal_ban WHERE ip='127.0.0.1'") is None
    finally:
        http_server._rate_limit_reset()
        http_server._manual_bans.clear()
        http_server.stop_current()
        db.close_current()


# ---------------------------------------------------------------- 后台 API：仅管理员、校验参数、审计
def test_admin_ip_ban_api_admin_only_and_audit(tmp_path):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "api.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    auth.create_user("staffban", "Staff12345", role="user", perms={"view": 1, "rebuild": 1})
    db.execute("UPDATE web_user SET must_change=0 WHERE username='staffban'")
    http_server._manual_bans.clear()
    http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    abase = f"http://127.0.0.1:{http_server.get_admin_port()}"
    jar = _opener()
    try:
        jar.open(abase + "/admin?token=T", timeout=5).read()
        st, res = _post_json(jar, abase + "/api/admin/login", {"username": "admin", "password": ADMIN_PW})
        assert st == 200 and res["ok"]
        # 未登录 → 401
        assert _post_json(urllib.request.build_opener(), abase + "/api/admin/ips/ban", {"ip": "10.9.8.7"})[0] == 401

        # 管理员封禁任意合法 IP
        st, res = _post_json(jar, abase + "/api/admin/ips/ban", {"ip": "10.9.8.7"})
        assert st == 200 and res["ok"] and res["indefinite"] and res["ip"] == "10.9.8.7"
        assert http_server._ip_ban_info("10.9.8.7")["banned"] and http_server._ip_ban_info("10.9.8.7")["manual"]
        ov = json.loads(jar.open(abase + "/api/admin/overview", timeout=5).read().decode("utf-8"))
        assert ov["banned_ips"] >= 1
        visits = json.loads(jar.open(abase + "/api/admin/visits", timeout=5).read().decode("utf-8"))
        assert any(v["kind"] == "manual_ban" and v["ip"] == "10.9.8.7" for v in visits["visits"])
        # 非法 IP → bad_ip
        st, res = _post_json(jar, abase + "/api/admin/ips/ban", {"ip": "bad ip"})
        assert st == 200 and res["ok"] is False and res["error"] == "bad_ip"
        # 定时封禁参数
        st, res = _post_json(jar, abase + "/api/admin/ips/ban", {"ip": "10.9.8.8", "minutes": 15})
        assert res["ok"] and res["indefinite"] is False and res["scope"] == "15 分钟"
        info = http_server._ip_ban_info("10.9.8.8")
        assert info["banned"] and info["manual"] and 890 <= info["remaining"] <= 901

        # 管理员解禁
        st, res = _post_json(jar, abase + "/api/admin/ips/unban", {"ip": "10.9.8.7"})
        assert res["ok"] and res["was_banned"] is True
        assert http_server._ip_ban_info("10.9.8.7")["banned"] is False
        st, res = _post_json(jar, abase + "/api/admin/ips/unban", {"ip": "not-ip"})
        assert res["ok"] is False and res["error"] == "bad_ip"

        # 审计：web.audit 含「封禁 IP」「解禁 IP」及操作者
        audits = [dict(r) for r in db.query("SELECT message, payload FROM run_log WHERE module='web.audit' ORDER BY id")]
        assert any("封禁 IP" in (a["message"] or "") and "admin" in (a["message"] or "") for a in audits)
        assert any("解禁 IP" in (a["message"] or "") for a in audits)

        # 普通用户（即使是 rebuild 权限）不可封禁 / 解禁 → 403
        staff = _opener()
        staff.open(abase + "/admin?token=T", timeout=5).read()
        assert _post_json(staff, abase + "/api/admin/login", {"username": "staffban", "password": "Staff12345"})[1]["ok"]
        assert _post_json(staff, abase + "/api/admin/ips/ban", {"ip": "10.9.8.9"})[0] == 403
        assert _post_json(staff, abase + "/api/admin/ips/unban", {"ip": "10.9.8.7"})[0] == 403
        assert http_server._ip_ban_info("10.9.8.9")["banned"] is False
    finally:
        http_server._rate_limit_reset()
        http_server._manual_bans.clear()
        http_server.stop_current()
        db.close_current()
