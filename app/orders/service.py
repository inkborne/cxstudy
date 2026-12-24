# -*- coding: utf-8 -*-
"""自助下单系统服务层。

流程：
1. 学员在自助下单端口（默认 8888）仅用学习通**账号/手机号 + 密码**登录；
2. 登录成功后只调用 ``CourseSync.sync_courses()`` **同步课程列表**，不调用 ``sync_course_detail`` /
   ``sync_all`` / ``get_server_progress``，不抓取任何课程进度；并把该账号的课程全部置为未勾选
   （``enabled=0``），避免定时刷课/手动刷课在审核前误刷；
3. 学员勾选要下单的课程提交 → 生成 ``study_order``（pending 待审核），订单表不保存密码；
4. 管理员在后台「订单审核」通过后：后台线程重新登录/恢复会话 → 仅对所选课程同步章节与任务点
   （刷课必需，非进度同步）→ 仅启用所选课程 → 通过桌面端注册的 Qt 信号把课程提交给调度器开始刷课；
   全部成功才把订单标为 ``approved``，失败则退回 ``pending`` 并在审核备注写明原因。
"""
from __future__ import annotations

import secrets
import threading
import time

from ..core.bus import emit_log
from ..core.repo import AccountRepo, CourseRepo, OrderRepo
from ..engines.account import AccountSession, account_manager
from ..engines.course import CourseSync

MODULE = "order"
ORDER_TTL = 1800.0          # 登录票据有效期（秒）
MAX_TICKETS = 800

_tickets: dict[str, dict] = {}
_tickets_lock = threading.Lock()

_order_review_lock = threading.Lock()
_order_approving: set[int] = set()
_order_start_handler = None


# ---------------------------------------------------------------- 桌面端刷课调度钩子
def set_order_start_handler(fn) -> None:
    """由桌面端 MainWindow 注册：接收 units 列表（经 Qt Signal 排队到主线程提交调度器）。"""
    global _order_start_handler
    _order_start_handler = fn


def desktop_handler_ready() -> bool:
    return callable(_order_start_handler)


# ---------------------------------------------------------------- 登录 / 课程列表
def _mask_name(name: str) -> str:
    return str(name or "").strip()


def _new_ticket(account_id: int) -> str:
    now = time.time()
    token = secrets.token_urlsafe(24)
    with _tickets_lock:
        for k in [k for k, v in _tickets.items() if now - float(v.get("ts") or 0) > ORDER_TTL]:
            _tickets.pop(k, None)
        if len(_tickets) >= MAX_TICKETS:
            # 丢弃最老的票据
            oldest = sorted(_tickets.items(), key=lambda kv: float(kv[1].get("ts") or 0))[: max(1, len(_tickets) - MAX_TICKETS + 1)]
            for k, _ in oldest:
                _tickets.pop(k, None)
        _tickets[token] = {"account_id": int(account_id), "ts": now}
    return token


def resolve_ticket(ticket: str) -> int | None:
    token = str(ticket or "").strip()
    if not token:
        return None
    now = time.time()
    with _tickets_lock:
        item = _tickets.get(token)
        if not item:
            return None
        if now - float(item.get("ts") or 0) > ORDER_TTL:
            _tickets.pop(token, None)
            return None
        return int(item.get("account_id") or 0) or None


def _display_name(acc: dict | None) -> tuple[str, str]:
    if not acc:
        return "", ""
    extra = acc.get("extra") or {}
    name = str(acc.get("remark") or extra.get("name") or acc.get("uid") or "")
    return name, str(extra.get("uname") or "")


def login_and_list(phone: str, password: str, client_ip: str = "") -> dict:
    """学习通账号密码登录 → 仅同步课程列表（不抓章节/进度）→ 返回票据与课程。"""
    phone = str(phone or "").strip()
    password = str(password or "")
    if not phone or len(phone) > 64 or any(ch.isspace() for ch in phone):
        return {"ok": False, "error": "bad_phone", "message": "请输入正确的学习通手机号或账号"}
    if not password or len(password) > 256:
        return {"ok": False, "error": "bad_password", "message": "请输入学习通登录密码"}

    try:
        res = account_manager.login_with_password(phone, password, remark="")
    except Exception as exc:  # noqa: BLE001
        emit_log("WARN", MODULE, f"自助下单登录异常：{type(exc).__name__}")
        return {"ok": False, "error": "login_failed", "message": f"登录失败：{type(exc).__name__}，请稍后再试"}
    if not res.get("ok"):
        if res.get("need_captcha"):
            return {"ok": False, "error": "captcha_required",
                    "message": "学习通要求验证码/滑块验证。自助下单仅支持账号密码登录，请稍后重试或联系管理员。"}
        return {"ok": False, "error": "login_failed",
                "message": str(res.get("message") or "账号或密码错误，请检查后重试")[:160]}

    session = res.get("session")
    if session is None:
        return {"ok": False, "error": "login_failed", "message": "登录状态异常，请稍后再试"}
    if res.get("verify") is False or str(getattr(session, "state", "online") or "online") != "online":
        return {"ok": False, "error": "login_failed",
                "message": "登录成功但会话校验未通过，请稍后再试或联系管理员"}
    aid = int(session.account_id)

    # ⚠️ 只同步课程列表；绝不调用 sync_course_detail / sync_all / 服务端进度查询
    # 用独立工作会话同步课程列表并在结束后关闭；manager 里的会话留给后续调度使用。
    sync_session = AccountSession(AccountRepo.get(aid) or session.record)
    try:
        CourseSync(sync_session).sync_courses()
    except Exception as exc:  # noqa: BLE001
        emit_log("WARN", MODULE, f"自助下单查询课程失败：{type(exc).__name__}: {str(exc)[:100]}", aid)
        return {"ok": False, "error": "course_sync_failed",
                "message": "登录成功，但查询课程列表失败，请稍后再试"}
    finally:
        try:
            sync_session.close()
        except Exception:  # noqa: BLE001
            pass

    courses = CourseRepo.list_for_account(aid)
    # 仅对从未有过已通过订单的新账号禁用全部课程；已有批准订单的老学员
    # 再次登录不能把已批准课程静默取消启用。
    has_approved = False
    try:
        has_approved = any(o.get("status") == "approved" for o in OrderRepo.list_for_account(aid, limit=100))
    except Exception:  # noqa: BLE001
        has_approved = False
    if not has_approved:
        for c in courses:
            try:
                CourseRepo.set_enabled(int(c["id"]), False)
            except Exception:  # noqa: BLE001
                pass

    # 只返回选课所需字段：不包含任何进度/学号密码/Cookie/账号ID
    entries = []
    for c in courses:
        entries.append({
            "course_ref": int(c["id"]),
            "name": str(c.get("name") or ""),
            "teacher": str(c.get("teacher") or ""),
            "status": str(c.get("status") or "running"),
        })
    acc = AccountRepo.get(aid)
    name, uname = _display_name(acc or session.record)
    ticket = _new_ticket(aid)
    emit_log("INFO", MODULE, f"自助下单登录并同步课程列表：{name}（{uname or '无学号'}），共 {len(entries)} 门课程（仅课程列表，未同步进度）", aid)
    return {
        "ok": True,
        "ticket": ticket,
        "expires_in": int(ORDER_TTL),
        "display_name": name,
        "uname": uname,
        "courses": entries,
        "pending": _pending_public(aid),
    }


def _pending_public(account_id: int) -> dict | None:
    p = OrderRepo.has_pending(account_id)
    return public_order(p) if p else None


def public_order(order: dict | None) -> dict | None:
    if not order:
        return None
    return {
        "order_no": order.get("order_no", ""),
        "status": order.get("status", ""),
        "course_count": int(order.get("course_count") or 0),
        "courses": [str(c.get("name") or "") for c in (order.get("courses") or [])],
        "note": order.get("note", ""),
        "created_at": order.get("created_at", ""),
        "reviewed_at": order.get("reviewed_at") or "",
        "review_remark": order.get("review_remark") or "",
        "started_at": order.get("started_at") or "",
    }


def ticket_orders(ticket: str) -> dict:
    aid = resolve_ticket(ticket)
    if aid is None:
        return {"ok": False, "error": "ticket_expired", "message": "登录已过期，请重新登录"}
    orders = [public_order(o) for o in OrderRepo.list_for_account(aid, limit=10)]
    return {"ok": True, "orders": orders}


# ---------------------------------------------------------------- 提交订单
def submit_order(ticket: str, course_refs, note: str = "", client_ip: str = "") -> dict:
    aid = resolve_ticket(ticket)
    if aid is None:
        return {"ok": False, "error": "ticket_expired", "message": "登录已过期（或服务已重启），请重新输入账号密码登录"}
    if not isinstance(course_refs, list) or not course_refs:
        return {"ok": False, "error": "no_courses", "message": "请至少选择一门要下单的课程"}
    pending = OrderRepo.has_pending(aid)
    if not pending:
        # 审核线程已登记 approving 但尚未写库/回滚的短暂窗口也算待审核
        try:
            for oid in list(_order_approving):
                o = OrderRepo.get(oid)
                if o and int(o.get("account_id") or 0) == aid:
                    pending = o
                    break
        except Exception:  # noqa: BLE001
            pass
    if pending:
        return {"ok": False, "error": "pending_exists",
                "message": f"您已有待审核订单 {pending.get('order_no')}，请等待管理员审核，不要重复提交",
                "order": public_order(pending)}

    refs: list[int] = []
    seen: set[int] = set()
    for raw in course_refs[:100]:
        try:
            ref = int(raw)
        except (TypeError, ValueError):
            continue
        if ref <= 0 or ref in seen:
            continue
        seen.add(ref)
        refs.append(ref)
    if not refs:
        return {"ok": False, "error": "no_courses", "message": "请至少选择一门要下单的课程"}

    selected: list[dict] = []
    for ref in refs:
        c = CourseRepo.get(ref)
        if not c or int(c.get("account_id") or 0) != aid:
            return {"ok": False, "error": "forbidden_course", "message": "所选课程不属于当前登录账号，请重新登录后再试"}
        selected.append(c)

    order = OrderRepo.create(aid, selected, note=str(note or "").strip()[:200], created_ip=client_ip)
    acc = AccountRepo.get(aid)
    name, uname = _display_name(acc)
    emit_log("INFO", MODULE,
             f"收到自助下单 {order.get('order_no')}：{name}（{uname or '无学号'}），{len(selected)} 门课程待后台审核",
             aid)
    return {"ok": True, "order": public_order(order), "message": "下单成功，请等待管理员审核；审核通过后将自动开始刷课"}


# ---------------------------------------------------------------- 后台审核
def admin_list(status: str = "") -> dict:
    st = str(status or "").strip()
    if st not in ("", "pending", "approved", "rejected"):
        st = ""
    orders = OrderRepo.list_recent(limit=200, status=st)
    cache: dict[int, dict] = {}
    out = []
    for o in orders:
        aid = int(o.get("account_id") or 0)
        if aid not in cache:
            cache[aid] = AccountRepo.get(aid) or {}
        acc = cache[aid]
        extra = acc.get("extra") or {}
        item = dict(o)
        item.update({
            "account_name": str(acc.get("remark") or extra.get("name") or acc.get("uid") or f"账号#{aid}"),
            "account_uname": str(extra.get("uname") or ""),
            "account_uid": str(acc.get("uid") or ""),
            "account_phone": str(acc.get("phone") or ""),
            "account_state": str(acc.get("state") or ""),
            "approving": int(o.get("id") or 0) in _order_approving,
        })
        out.append(item)
    return {"ok": True, "orders": out, "summary": OrderRepo.count_by_status(),
            "approving": sorted(_order_approving), "desktop_ready": desktop_handler_ready()}


def _worker_session(aid: int) -> AccountSession:
    """审核通过后取得可用会话：优先用保存的加密密码重新登录，失败则退回已有 Cookie 会话。"""
    rec = AccountRepo.get(aid)
    if not rec:
        raise RuntimeError("学习通账号不存在（可能已被管理员删除）")
    extra = rec.get("extra") or {}
    if extra.get("pwd_enc"):
        try:
            res = account_manager.relogin(aid)
            if res.get("ok") and res.get("session") is not None:
                return res["session"]
        except Exception:  # noqa: BLE001
            pass
    session = AccountSession(rec)
    try:
        if not session.verify():
            # 旧 Cookie 可能已失效但数据库 state 还是 online；审核前必须真校验。
            raise RuntimeError("账号会话不可用，需重新登录")
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"账号会话校验异常：{type(exc).__name__}") from exc
    return session


def _approve_worker(order_id: int, actor: str, ip: str = "") -> None:
    order = OrderRepo.get(order_id)
    order_no = (order or {}).get("order_no", f"#{order_id}")
    aid = int((order or {}).get("account_id") or 0)
    try:
        if not order or order.get("status") != "pending":
            raise RuntimeError("订单状态已变化，无法审核")
        acc = AccountRepo.get(aid)
        if not acc:
            raise RuntimeError("学习通账号不存在（可能已被删除）")
        name, _uname = _display_name(acc)
        snap = order.get("courses") or []
        selected_refs: list[int] = []
        for c in snap:
            try:
                ref = int(c.get("course_ref") or 0)
            except (TypeError, ValueError):
                ref = 0
            cur = CourseRepo.get(ref) if ref > 0 else None
            if cur and int(cur.get("account_id") or 0) == aid and ref not in selected_refs:
                selected_refs.append(ref)
        if not selected_refs:
            raise RuntimeError("订单中的课程已不存在或不属于该账号")
        if not desktop_handler_ready():
            raise RuntimeError("桌面端未运行（或未启动网页服务），无法提交刷课；请先打开 CxStudy 桌面端后再审核")

        session = _worker_session(aid)
        # 快照原启用状态：审核失败时恢复，不能污染既有课程集合。
        enabled_before = {int(c["id"]): int(c.get("enabled") or 0)
                          for c in CourseRepo.list_for_account(aid)}

        sync = CourseSync(session)
        units: list[dict] = []
        failed: list[str] = []
        label = name or f"账号{aid}"
        for ref in selected_refs:
            course = CourseRepo.get(ref)
            if not course or int(course.get("account_id") or 0) != aid:
                failed.append(f"课程#{ref}（不存在）")
                continue
            try:
                r = sync.sync_course_detail(ref) or {}
            except Exception as exc:  # noqa: BLE001
                r = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            if r.get("ok"):
                units.append({
                    "account_id": aid,
                    "course_ref": int(ref),
                    "course_name": str(course.get("name") or ""),
                    "account_label": label,
                })
            else:
                failed.append(f"{course.get('name') or ('课程#' + str(ref))}（{str(r.get('error') or '同步失败')[:60]}）")
        if not units:
            raise RuntimeError("所选课程同步章节/任务点失败：" + "；".join(failed)[:180])

        handler = _order_start_handler
        if not callable(handler):
            raise RuntimeError("桌面端未运行（或未启动网页服务），无法提交刷课；请先打开 CxStudy 桌面端后再审核")
        receipt = handler(units)       # 主线程提交回执：None/{ok:True,accepted} 或 {ok:False,error}
        if isinstance(receipt, dict) and receipt.get("ok") is False:
            raise RuntimeError("提交刷课失败：" + str(receipt.get("error") or "未知错误")[:180])
        # 全部同步成功且已确认调度接收后，才启用本订单课程并写 approved。
        for c in CourseRepo.list_for_account(aid):
            CourseRepo.set_enabled(int(c["id"]), int(c["id"]) in selected_refs)
        remark = f"审核通过，已提交 {len(units)} 门课程开始刷课"
        if failed:
            remark += "；未提交：" + "；".join(failed)
        if not OrderRepo.transition(order_id, ("pending",), "approved",
                                    reviewed_by=actor, remark=remark, started=True):
            raise RuntimeError("订单状态已变化，无法审核通过")
        emit_log("INFO", MODULE,
                 f"订单 {order_no} 审核通过（{actor}）：{name}，已提交刷课 {len(units)} 门"
                 + (f"，{len(failed)} 门同步失败" if failed else ""), aid)
    except Exception as exc:  # noqa: BLE001
        message = str(exc) or type(exc).__name__
        try:
            # 只回滚本次仍处于 approving/pending 的订单；绝不复活已拒绝/已终结订单。
            OrderRepo.transition(order_id, ("pending",), "pending",
                                 remark=f"开始刷课失败：{message}")
        except Exception:  # noqa: BLE001
            pass
        try:
            if "enabled_before" in locals() and locals()["enabled_before"]:
                for cid2, en in enabled_before.items():
                    CourseRepo.set_enabled(cid2, bool(en))
        except Exception:  # noqa: BLE001
            pass
        emit_log("WARN", MODULE, f"订单 {order_no} 审核通过后启动失败（已退回待审核）：{message[:180]}", aid or None)
    finally:
        with _order_review_lock:
            _order_approving.discard(order_id)


def approve_order(order_id: int, actor: str, ip: str = "") -> dict:
    try:
        oid = int(order_id or 0)
    except (TypeError, ValueError):
        oid = 0
    order = OrderRepo.get(oid) if oid > 0 else None
    if not order:
        return {"ok": False, "error": "order_not_found", "message": "订单不存在"}
    if order.get("status") != "pending":
        return {"ok": False, "error": "bad_status", "message": f"订单当前状态为 {order.get('status')}，不能审核通过"}
    if not desktop_handler_ready():
        return {"ok": False, "error": "desktop_not_running",
                "message": "桌面端未运行（或未启动网页服务），无法在审核通过后开始刷课；请先在运行本程序的电脑打开网页服务后再审核。"}
    with _order_review_lock:
        if oid in _order_approving:
            return {"ok": False, "error": "processing", "message": "该订单正在审核处理中，请稍候"}
        # 锁内重新读取状态并占位，消除 approve/reject 的读-检-加锁 TOCTOU。
        fresh = OrderRepo.get(oid)
        if not fresh or fresh.get("status") != "pending":
            return {"ok": False, "error": "bad_status", "message": "订单状态已变化，不能审核通过"}
        _order_approving.add(oid)
    try:
        threading.Thread(target=_approve_worker, args=(oid, str(actor or "admin"), ip),
                         daemon=True, name=f"order-approve-{oid}").start()
    except Exception as exc:  # noqa: BLE001
        with _order_review_lock:
            _order_approving.discard(oid)
        OrderRepo.transition(oid, ("pending",), "pending",
                             remark=f"审核线程启动失败：{type(exc).__name__}")
        return {"ok": False, "error": "start_failed", "message": "审核线程启动失败，请稍后重试"}
    emit_log("INFO", MODULE, f"管理员 {actor} 通过订单 {order.get('order_no')}，正在同步课程并提交刷课…",
             int(order.get("account_id") or 0))
    return {"ok": True, "order_id": oid, "state": "approving", "message": "已通过，正在同步课程并提交刷课…"}


def reject_order(order_id: int, actor: str, remark: str = "", ip: str = "") -> dict:
    try:
        oid = int(order_id or 0)
    except (TypeError, ValueError):
        oid = 0
    order = OrderRepo.get(oid) if oid > 0 else None
    if not order:
        return {"ok": False, "error": "order_not_found", "message": "订单不存在"}
    if order.get("status") != "pending":
        return {"ok": False, "error": "bad_status", "message": "只能拒绝待审核订单"}
    with _order_review_lock:
        if oid in _order_approving:
            return {"ok": False, "error": "processing", "message": "该订单正在审核处理中，请稍候"}
        if not OrderRepo.transition(oid, ("pending",), "rejected",
                                    reviewed_by=str(actor or "admin"),
                                    remark=str(remark or "审核未通过").strip()[:400]):
            return {"ok": False, "error": "bad_status", "message": "只能拒绝待审核订单"}
    emit_log("INFO", MODULE, f"管理员 {actor} 拒绝订单 {order.get('order_no')}：{str(remark or '审核未通过')[:120]}",
             int(order.get("account_id") or 0))
    return {"ok": True, "order_id": oid, "state": "rejected", "message": "已拒绝该订单"}
