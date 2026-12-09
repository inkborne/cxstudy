# -*- coding: utf-8 -*-
"""内网查课系统：接口返回正确、鉴权生效、且绝不外发敏感字段。"""

from __future__ import annotations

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

    from app.server.http_server import start  # noqa: PLC0415

    httpd = start("127.0.0.1", 0, token="t0k")   # 端口 0 = 自动分配
    port = httpd.server_address[1]
    try:
        # 按学号查询：只能拿到这个账号，且过滤后 0/0 课程不显示
        res = _get(port, "/api/lookup?account=2024001", token="t0k")
        assert res["found"] is True and res["name"] == "查课测试"
        dumped = json.dumps(res)
        assert "pwd_enc" not in dumped and "cookie" not in dumped.lower()
        # 现在全量显示（与运行监控一致）：0/0 的课也在，状态 not_started
        assert len(res["courses"]) == 1
        assert res["courses"][0]["status"] == "not_started"
        # 不存在的账号
        nf = _get(port, "/api/lookup?account=no_such_user", token="t0k")
        assert nf["found"] is False
        # 所有账号列表接口已移除（防泄露）
        try:
            _get(port, "/api/accounts", token="t0k")
            raise AssertionError("/api/accounts 不应存在")
        except urllib.error.HTTPError as e:
            assert e.code == 404

        courses = _get(port, "/api/courses?account_id=%d" % aid, token="t0k")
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

        # 章节接口：无章节数据时返回空数组（不报错）
        chs = _get(port, "/api/chapters?course_ref=%d" % courses[0]["id"],
                   token="t0k")
        assert isinstance(chs, list)

        # 运行态：初始为空列表
        assert _get(port, "/api/running", token="t0k") == []

        # 重刷：不存在的课程直接拒（不能起线程）
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/rebuild?course_ref=999999",
            data=b"", method="POST", headers={"X-Token": "t0k"})
        bad = json.loads(urllib.request.urlopen(req, timeout=5).read())
        assert bad.get("ok") is False and bad.get("error") == "course_not_found"
    finally:
        httpd.shutdown()
        db.close_current()
