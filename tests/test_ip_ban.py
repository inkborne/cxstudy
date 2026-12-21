# -*- coding: utf-8 -*-
"""查课端口按 IP 限速：额度耗尽后的高强度访问累计 5 次 → 封禁该 IP 10 分钟（429 + Retry-After）。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo  # noqa: E402
from app.server import auth  # noqa: E402

ADMIN_PW = "Admin12345"


def _fresh(tmp_path, name="ipban.db"):
    db.close_current()
    db.init_db(tmp_path / name)
    return auth.ensure_schema()


def _opener():
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def _raw_get(opener, url):
    try:
        with opener.open(url, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


# ---------------------------------------------------------------- 令牌桶/封禁判定（确定性时间）
def test_token_bucket_five_strikes_bans_ip_for_ten_minutes():
    from app.server import http_server  # noqa: PLC0415

    http_server._rate_limit_reset()
    ip = "203.0.113.7"
    t = 1000.0
    # 突发额度 20 次全部放行
    for _ in range(int(http_server.RATE_BUCKET_CAPACITY)):
        allowed, retry, strikes, just = http_server._portal_ip_check(ip, now=t)
        assert allowed is True and just is False
    # 额度耗尽后继续请求：前 4 次只记「高强度访问」并返回 429（暂不封禁）
    for k in range(1, http_server.RATE_STRIKE_LIMIT):
        allowed, retry, strikes, just = http_server._portal_ip_check(ip, now=t + 0.01 * k)
        assert allowed is False and just is False and strikes == k and retry == 0
    assert ip not in [k for k, v in http_server._rate_state.items() if v["banned_until"] > 0]
    # 第 5 次 → 直接封禁 10 分钟
    allowed, retry, strikes, just = http_server._portal_ip_check(ip, now=t + 0.1)
    assert allowed is False and just is True and retry == 600
    assert http_server._rate_state[ip]["banned_until"] == t + 0.1 + 600.0
    assert http_server.IP_BAN_SECONDS == 600.0 and http_server.RATE_STRIKE_LIMIT == 5
    # 封禁期间即使令牌已回补也一律拒绝（返回剩余秒数）
    allowed, retry, _, just = http_server._portal_ip_check(ip, now=t + 30.0)
    assert allowed is False and just is False and 570 <= retry <= 571
    # 其他 IP 不受影响
    assert http_server._portal_ip_check("203.0.113.8", now=t + 30.0)[0] is True
    # 第 10 分钟到期后自动解封并恢复额度
    allowed, retry, strikes, just = http_server._portal_ip_check(ip, now=t + 0.1 + 600.0 + 0.2)
    assert allowed is True and retry == 0 and just is False
    # 封禁记录计入「当前封禁 IP 数」
    http_server._rate_limit_reset()
    for _ in range(21):
        http_server._portal_ip_check("203.0.113.9", now=5000.0)
    for _ in range(3):
        http_server._portal_ip_check("203.0.113.9", now=5000.01)
    assert http_server._portal_ip_check("203.0.113.9", now=5000.02)[3] is True
    assert http_server._banned_ip_count(now=5000.05) >= 1
    http_server._rate_limit_reset()
    assert http_server._banned_ip_count() == 0


# ---------------------------------------------------------------- 真实 HTTP：连续高强度访问 → 封禁
def test_student_port_bans_noisy_ip_and_admin_port_stays_reachable(tmp_path, monkeypatch):
    from app.server import http_server  # noqa: PLC0415

    initial = _fresh(tmp_path, "ipban_http.db")
    assert auth.change_own_password(1, initial, ADMIN_PW)["ok"]
    AccountRepo.upsert(uid="uidB", phone="13800003001", extra={"name": "张三", "uname": "2025300301"})
    httpd = http_server.start("127.0.0.1", 0, token="T", admin_port=0)
    sport, aport = http_server.get_port(), http_server.get_admin_port()
    sbase, abase = f"http://127.0.0.1:{sport}", f"http://127.0.0.1:{aport}"
    try:
        anon = urllib.request.build_opener()
        # 正常使用（打开页面 + 查询 + 10 秒轮询）不会被限速
        for path in ("/", "/api/lookup?account=2025300301", "/api/running", "/api/running", "/api/summary"):
            st, _, _ = _raw_get(anon, sbase + path)
            assert st == 200, path

        # 高强度连打：额度耗尽后开始 429 too_many_requests，累计第 5 次升级为 ip_banned
        first_429 = None
        ban_body = None
        ban_headers = {}
        st = 200
        results = []
        for i in range(60):
            st, headers, body = _raw_get(anon, sbase + "/api/summary")
            results.append(st)
            if st == 429 and first_429 is None:
                first_429 = i
                d = json.loads(body.decode("utf-8"))
                assert d["error"] == "too_many_requests" and d["message"]
            if st == 429:
                d = json.loads(body.decode("utf-8"))
                if d.get("error") == "ip_banned":
                    ban_body, ban_headers = d, headers
                    break
        assert first_429 is not None, results
        assert ban_body is not None, results
        assert "封禁 10 分钟" in ban_body["message"]
        assert 590 <= int(ban_body["retry_after"]) <= 601
        assert 590 <= int(ban_headers.get("Retry-After", "0")) <= 601

        # 封禁期间：同一 IP 对查课端口的任何路径都 429 ip_banned（页面、查询、二维码、刷新）
        for path in ("/", "/api/lookup?account=2025300301", "/api/qr.png", "/api/running?scope=x"):
            st, headers, body = _raw_get(anon, sbase + path)
            assert st == 429, (path, st)
            d = json.loads(body.decode("utf-8"))
            assert d["error"] == "ip_banned" and int(headers.get("Retry-After", "0")) >= 590
        # 封禁写入了访问记录（ban）与运行日志（WARN），后台「访问记录」能看到
        ban_rows = [dict(r) for r in db.query("SELECT ip, path, status, ua FROM portal_visit WHERE path='ban'")]
        assert len(ban_rows) == 1 and ban_rows[0]["ip"] == "127.0.0.1" and ban_rows[0]["status"] == 429
        warn = db.query_one("SELECT message FROM run_log WHERE level='WARN' AND message LIKE '%封禁 IP%' ORDER BY id DESC LIMIT 1")
        assert warn and "127.0.0.1" in warn["message"] and "10 分钟" in warn["message"]

        # 后台端口不受查课端口封禁影响：同一 IP 仍可凭后台口令 + 账号登录
        jar = _opener()
        jar.open(abase + "/admin?token=T", timeout=5).read()
        req = urllib.request.Request(abase + "/api/admin/login", data=json.dumps({"username": "admin", "password": ADMIN_PW}).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        with jar.open(req, timeout=10) as r:
            assert json.loads(r.read().decode("utf-8"))["ok"] is True
        with jar.open(abase + "/api/admin/overview", timeout=10) as r:
            ov = json.loads(r.read().decode("utf-8"))
        assert ov["banned_ips"] == 1 and ov["visitor_ips"] >= 1
        with jar.open(abase + "/api/admin/visits", timeout=10) as r:
            visits = json.loads(r.read().decode("utf-8"))
        assert any(v["kind"] == "ban" and v["ip"] == "127.0.0.1" and v["status"] == 429 for v in visits["visits"])

        # 模拟 10 分钟到期：同一 IP 重新可访问
        with http_server._rate_lock:
            http_server._rate_state["127.0.0.1"]["banned_until"] = time.time() - 1
        st, _, _ = _raw_get(anon, sbase + "/api/summary")
        assert st == 200
    finally:
        http_server._rate_limit_reset()
        http_server.stop_current()
        db.close_current()
