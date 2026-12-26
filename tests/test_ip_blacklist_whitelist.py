import time
from pathlib import Path
from app.core import db
from app.server import http_server


def _fresh(tmp_path):
    db.init_db(tmp_path / "t.db")
    http_server._rate_limit_reset()
    http_server._manual_bans.clear()


def test_blacklist_blocks_and_unban(tmp_path):
    _fresh(tmp_path)
    ip = "203.0.113.9"
    r = http_server.blacklist_add(ip, actor="tester", note="spam")
    assert r["ok"] and r["blacklisted"] and r["manual"]
    assert http_server._ip_in_table("ip_blacklist", ip)
    allowed, retry, _, _ = http_server._portal_ip_check(ip)
    assert allowed is False and retry == 3600
    assert http_server._ip_ban_info(ip)["banned"] is True
    r = http_server.blacklist_remove(ip, actor="tester")
    assert r["ok"] and not http_server._ip_in_table("ip_blacklist", ip)
    assert http_server._portal_ip_check(ip)[0] is True


def test_whitelist_bypasses_rate_limit_and_blacklist(tmp_path):
    _fresh(tmp_path)
    ip = "203.0.113.10"
    r = http_server.whitelist_add(ip, actor="tester")
    assert r["ok"] and r["whitelisted"]
    assert http_server._ip_in_table("ip_whitelist", ip)
    for _ in range(60):
        allowed, retry, strikes, just = http_server._portal_ip_check(ip)
        assert allowed is True and retry == 0 and just is False
    # 同时加入黑名单时白名单优先；加入黑名单会从白名单移除（互斥），因此先验证互斥
    http_server.whitelist_add(ip, actor="tester")
    http_server.blacklist_add(ip, actor="tester")
    assert not http_server._ip_in_table("ip_whitelist", ip)
    assert http_server._ip_in_table("ip_blacklist", ip)
    # 再加回白名单：白名单优先并解除黑名单
    http_server.whitelist_add(ip, actor="tester")
    assert http_server._ip_in_table("ip_whitelist", ip) and not http_server._ip_in_table("ip_blacklist", ip)
    assert http_server._portal_ip_check(ip)[0] is True
    http_server.whitelist_remove(ip, actor="tester")
    assert not http_server._ip_in_table("ip_whitelist", ip)


def test_invalid_ip_rejected(tmp_path):
    _fresh(tmp_path)
    for fn in (http_server.blacklist_add, http_server.whitelist_add):
        r = fn("not-an-ip")
        assert r["ok"] is False and r["error"] == "bad_ip"
