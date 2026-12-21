# -*- coding: utf-8 -*-
"""内网查课系统：接口返回正确、鉴权生效、且绝不外发敏感字段。"""

from __future__ import annotations

import http.cookiejar
import json
import os
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core import db  # noqa: E402
from app.core.repo import AccountRepo, CourseRepo  # noqa: E402


def _get(port, path, token=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
    if token is not None:
        req.add_header("X-Token", token)
    return json.loads(urllib.request.urlopen(req, timeout=5).read())


def test_web_server_endpoints_and_no_secret_leak(tmp_path):
    db.close_current()
    db.init_db(tmp_path / "web_srv.db")
    aid = AccountRepo.upsert(uid="13800000001", phone="13800000001",
                             extra={"name": "查课测试", "uname": "2024001",
                                    "pwd_enc": "SECRET_SHOULD_NOT_LEAK"})
    CourseRepo.upsert(aid, "c1", "cl1", "查课测试课")

    from app.server import http_server  # noqa: PLC0415

    httpd = http_server.start("127.0.0.1", 0, token="t0k")   # 端口 0 = 自动分配
    port = httpd.server_address[1]
    try:
        admin_pw = http_server.get_bootstrap_password()
        assert admin_pw   # 首次启动把随机初始管理员密码交付一次
        assert http_server.get_bootstrap_password() == ""   # 交付后不再保留
        # 初始管理员 must_change=1：改完初始密码后才允许重刷等操作（这里直接清标记模拟已完成）
        db.execute("UPDATE web_user SET must_change=0 WHERE username='admin'")

        # 按学号查询（匿名学员端）：姓名脱敏、不回 uid、签发只读 scope；全量课程照常展示
        res = _get(port, "/api/lookup?account=2024001", token="t0k")
        assert res["found"] is True and res["name"] == "查***"
        assert res.get("masked") is True and res.get("uid") == ""
        assert res.get("scope")
        dumped = json.dumps(res)
        assert "pwd_enc" not in dumped and "cookie" not in dumped.lower()
        assert "查课测试" not in dumped            # 完整姓名不外泄
        # 现在全量显示（与运行监控一致）：0/0 且本地没有任何任务的课 → 「未同步」（不再冒充 0% 的未开始）
        assert len(res["courses"]) == 1
        assert res["courses"][0]["status"] == "unsynced"
        assert "synced_at" in res["courses"][0]
        # 不存在的账号
        nf = _get(port, "/api/lookup?account=no_such_user", token="t0k")
        assert nf["found"] is False and not nf.get("scope")
        # 所有账号列表接口已移除（防泄露）
        try:
            _get(port, "/api/accounts", token="t0k")
            raise AssertionError("/api/accounts 不应存在")
        except urllib.error.HTTPError as e:
            assert e.code == 404

        scope = res["scope"]
        # 猜自增 account_id 不带 scope → 403；带匹配 scope → 200
        try:
            _get(port, "/api/courses?account_id=%d" % aid, token="t0k")
            raise AssertionError("无 scope 不应能按 account_id 拉课程")
        except urllib.error.HTTPError as e:
            assert e.code == 403
        courses = _get(port, "/api/courses?account_id=%d&scope=%s" % (aid, scope), token="t0k")
        assert courses[0]["name"] == "查课测试课"

        summary = _get(port, "/api/summary", token="t0k")
        assert "percent" in summary

        # 鉴权：错 token 401
        try:
            _get(port, "/api/lookup?account=2024001", token="wrong")
            raise AssertionError("错 token 应 401")
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # 首页是 HTML
        req = urllib.request.Request(f"http://127.0.0.1:{port}/",
                                     headers={"X-Token": "t0k"})
        html = urllib.request.urlopen(req, timeout=5).read().decode("utf-8")
        assert "CxStudy" in html and "课程" in html

        # 章节接口：无章节数据时返回空数组（不报错）；必须带匹配 scope
        chs = _get(port, "/api/chapters?course_ref=%d&scope=%s" % (courses[0]["id"], scope),
                   token="t0k")
        assert isinstance(chs, list)
        try:
            _get(port, "/api/chapters?course_ref=%d" % courses[0]["id"], token="t0k")
            raise AssertionError("无 scope 不应能拉章节")
        except urllib.error.HTTPError as e:
            assert e.code == 403

        # 运行态：初始为空列表
        assert _get(port, "/api/running", token="t0k") == []

        # 重刷：匿名（只有共享口令）→ 401 login_required
        def post(op, path, body=None):
            data = json.dumps(body).encode() if body is not None else b""
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}", data=data, method="POST",
                headers={"Content-Type": "application/json", "X-Token": "t0k"})
            return json.loads(op.open(req, timeout=5).read())

        anon = urllib.request.build_opener()
        try:
            post(anon, "/api/rebuild?course_ref=999999")
            raise AssertionError("匿名不应能触发重刷")
        except urllib.error.HTTPError as e:
            assert e.code == 401
            assert json.loads(e.read().decode("utf-8")).get("error") == "login_required"

        # 管理员登录后：不存在的课程直接拒（不能起线程）
        admin = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        assert post(admin, "/api/admin/login",
                    {"username": "admin", "password": admin_pw})["ok"]
        bad = post(admin, "/api/rebuild?course_ref=999999")
        assert bad.get("ok") is False and bad.get("error") == "course_not_found"
    finally:
        httpd.shutdown()
        httpd.server_close()
        db.close_current()
