"""01.12 LADDER (docs/tz-ladder.md §6–7, §10): LP — the career points ledger. Manual only: the system shows a
recommendation, a person decides. The balance splits into the unsinkable protected part (follows the status)
and the bonus part; ordinary deductions and annulments never touch the protected part. An annulment is a
SEPARATE row (the original is marked «annulled», never deleted). LP are not money — the financial ledger is
untouched, and a money fine never deducts LP automatically.
"""

import sqlite3
from datetime import date, timedelta

from . import ladder, permissions as perms, services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, today_local, week_start

REASON_MAX = 500
FREE_MAX = 1_000_000
PERIODS = ("week", "month", "all")


def _may_operate(actor: dict, target: dict) -> bool:
    return perms.can(actor, "lp", target) or perms.has_grant(actor, "lp_manage")


def _may_view(actor: dict, target: dict) -> bool:
    """History/profile access is the 'lp' capability only — the lp_manage grant does NOT open it (§10.4)."""
    return perms.can(actor, "lp", target)


def _record(conn: sqlite3.Connection, user: dict, delta: int, kind: str, category: str, template_id: int | None,
            reason: str | None, comment: str | None, actor_tg: int, balance_after: int, key: str,
            recommended: int | None = None, linked_tx_id: int | None = None) -> dict:
    cur = conn.execute(
        """INSERT INTO lp_transactions (user_id, delta, kind, category, template_id, reason, comment, recommended,
                                        status, linked_tx_id, balance_after, created_by, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)""",
        (user["id"], delta, kind, category, template_id, reason, comment, recommended, linked_tx_id,
         balance_after, actor_tg, now_iso()))
    log_event(conn, user_id=user["id"], actor_id=actor_tg, event_type="LP_TX", key=key,
              new={"tx": cur.lastrowid, "delta": delta, "kind": kind, "category": category})
    return dict(conn.execute("SELECT * FROM lp_transactions WHERE id = ?", (cur.lastrowid,)).fetchone())


# ---------------------------------------------------------------- templates (owner only)

def list_templates(conn: sqlite3.Connection, kind: str | None = None, include_disabled: bool = False) -> list[dict]:
    sql, params = "SELECT * FROM lp_templates", []
    where = []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if not include_disabled:
        where.append("enabled = 1")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY kind, id"
    return [dict(r) for r in conn.execute(sql, params)]


def _template(conn: sqlite3.Connection, template_id: int) -> dict:
    row = conn.execute("SELECT * FROM lp_templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise ServiceError("Категория не найдена", 404, "not_found")
    return dict(row)


def create_template(conn: sqlite3.Connection, actor: dict, data: dict, key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return None, False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Шаблоны LP меняет только владелец", 403, "owner_only")
        kind = data.get("kind")
        title = " ".join((data.get("title") or "").split())[:80]
        if kind not in ("award", "deduct") or not title:
            raise ServiceError("Нужны вид (начисление/списание) и название", 422, "bad_template")
        lo, hi = data.get("min"), data.get("max")
        free = 1 if data.get("free_form") else 0
        if free:
            lo, hi = 1, FREE_MAX
        elif (isinstance(lo, bool) or not isinstance(lo, int) or isinstance(hi, bool) or not isinstance(hi, int)
              or not 1 <= lo <= hi <= FREE_MAX):
            raise ServiceError("Диапазон — целые числа от 1", 422, "bad_range")
        cur = conn.execute(
            """INSERT INTO lp_templates (kind, title, min, max, free_form, recommended, enabled, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)""",
            (kind, title, lo, hi, free, 1 if data.get("recommended") else 0, actor["telegram_id"], now_iso()))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="LP_TEMPLATE_CREATED", key=key,
                  new={"template": cur.lastrowid, "title": title})
    return _template(conn, cur.lastrowid), True


def update_template(conn: sqlite3.Connection, actor: dict, template_id: int, data: dict, key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return _template(conn, template_id), False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Шаблоны LP меняет только владелец", 403, "owner_only")
        tpl = _template(conn, template_id)
        title = " ".join((data.get("title") or tpl["title"]).split())[:80]
        free = 1 if data.get("free_form", tpl["free_form"]) else 0
        lo, hi = data.get("min", tpl["min"]), data.get("max", tpl["max"])
        if free:
            lo, hi = 1, FREE_MAX
        elif (isinstance(lo, bool) or not isinstance(lo, int) or isinstance(hi, bool) or not isinstance(hi, int)
              or not 1 <= lo <= hi <= FREE_MAX):
            raise ServiceError("Диапазон — целые числа от 1", 422, "bad_range")
        enabled = 1 if data.get("enabled", tpl["enabled"]) else 0
        conn.execute(
            """UPDATE lp_templates SET title = ?, min = ?, max = ?, free_form = ?, recommended = ?, enabled = ?,
                                       updated_at = ? WHERE id = ?""",
            (title, lo, hi, free, 1 if data.get("recommended", tpl["recommended"]) else 0, enabled, now_iso(), template_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="LP_TEMPLATE_CHANGED", key=key,
                  new={"template": template_id, "title": title})
    return _template(conn, template_id), True


def delete_template(conn: sqlite3.Connection, actor: dict, template_id: int, key: str) -> bool:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Шаблоны LP меняет только владелец", 403, "owner_only")
        _template(conn, template_id)
        conn.execute("DELETE FROM lp_templates WHERE id = ?", (template_id,))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="LP_TEMPLATE_DELETED", key=key,
                  new={"template": template_id})
    return True


# ---------------------------------------------------------------- recommendations (hints, never automatic)

def recommendations(conn: sqlite3.Connection, user_id: int, ws: date | None = None) -> dict:
    ws = ws or week_start(today_local())
    row = ladder.week_stats(conn, user_id, ws)
    pct, ful = row["pct"], row["fulfillment"]
    quality = None
    if pct is not None:
        if pct <= 10:
            quality = {"amount": 30, "category": "Высокое качество работы"}
        elif pct <= 15:
            quality = {"amount": 20, "category": "Высокое качество работы"}
        elif pct <= 20:
            quality = {"amount": 10, "category": "Высокое качество работы"}
        elif pct <= 30:
            quality = {"amount": 0, "category": "Высокое качество работы"}
        else:
            quality = {"amount": 0, "deduct": True, "category": "Некачественная работа", "min": 10, "max": 30}
    performance = None
    if ful is not None and pct is not None and pct <= ladder.QUALITY_MAX:
        amount = 50 if ful >= 200 else 30 if ful >= 150 else 10 if ful >= 120 else 0
        performance = {"amount": amount, "category": "Перевыполнение объёма", "fulfillment": ful}
    return {"week": {k: row[k] for k in ("week_start", "done", "rejected", "pct", "plan", "fulfillment")},
            "quality": quality, "performance": performance}


# ---------------------------------------------------------------- operations

def _apply_op(conn: sqlite3.Connection, actor: dict, target: dict, kind: str, template_id: int | None,
              category: str | None, amount: int, reason: str | None, comment: str | None, key: str,
              recommended: int | None = None) -> dict:
    """The operation itself, INSIDE the caller's transaction (permissions already checked)."""
    if kind not in ("award", "deduct"):
        raise ServiceError("Неизвестный вид операции", 422, "bad_kind")
    reason = " ".join((reason or "").split())[:REASON_MAX]
    comment = " ".join((comment or "").split())[:REASON_MAX] or None
    if not reason:
        raise ServiceError("Укажите причину", 422, "bad_reason")
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise ServiceError("Сумма — целое число больше нуля", 422, "bad_amount")
    if template_id is not None:
        tpl = _template(conn, template_id)
        if tpl["kind"] != kind or not tpl["enabled"]:
            raise ServiceError("Категория недоступна", 422, "bad_template")
        category = tpl["title"]
        if not tpl["free_form"]:
            if not tpl["min"] <= amount <= tpl["max"] or amount % 10:
                raise ServiceError(f"Сумма — от {tpl['min']} до {tpl['max']}, кратна 10", 422, "bad_amount")
    else:
        category = " ".join((category or "").split())[:80]
        if not category:
            raise ServiceError("Укажите категорию", 422, "bad_category")
    if amount > FREE_MAX:
        raise ServiceError("Слишком большая сумма", 422, "bad_amount")
    if kind == "deduct":
        bonus = ladder.bonus_of(target)
        if bonus <= 0:
            raise ServiceError("Списывать нечего: бонусных LP нет, защищённые не списываются", 422, "nothing_to_deduct")
        amount = min(amount, bonus)
        delta = -amount
    else:
        delta = amount
    new_total = target["lp_total"] + delta
    tx = _record(conn, target, delta, kind, category, template_id, reason, comment, actor["telegram_id"],
                 new_total, key, recommended=recommended)
    conn.execute("UPDATE users SET lp_total = ? WHERE id = ?", (new_total, target["id"]))
    log_event(conn, user_id=target["id"], actor_id=actor["telegram_id"],
              event_type="LP_AWARD" if kind == "award" else "LP_DEDUCT", key=f"{key}:op",
              old={"lp_total": target["lp_total"]}, new={"lp_total": new_total, "tx": tx["id"]}, description=reason)
    return tx


def op(conn: sqlite3.Connection, actor: dict, user_id: int, kind: str, template_id: int | None, category: str | None,
       amount: int, reason: str | None, comment: str | None, key: str,
       recommended: int | None = None) -> tuple[dict | None, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return None, False
        actor = _fresh_actor(conn, actor)
        target = svc.get_user(conn, user_id)
        if target is None or target["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if not _may_operate(actor, target):
            raise ServiceError("Недостаточно прав для LP-операции", 403, "forbidden")
        tx = _apply_op(conn, actor, target, kind, template_id, category, amount, reason, comment, key, recommended)
    return tx, True


def annul(conn: sqlite3.Connection, actor: dict, tx_id: int, reason: str | None, key: str) -> tuple[dict | None, bool]:
    _check_key(key)
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM lp_transactions WHERE id = ?", (tx_id,)).fetchone()
            return (dict(row) if row else None), False
        actor = _fresh_actor(conn, actor)
        tx = conn.execute("SELECT * FROM lp_transactions WHERE id = ?", (tx_id,)).fetchone()
        if tx is None:
            raise ServiceError("Операция не найдена", 404, "not_found")
        tx = dict(tx)
        target = svc.get_user(conn, tx["user_id"])
        allowed = perms.can(actor, "lp", target)
        if not allowed and perms.has_grant(actor, "lp_manage"):
            allowed = tx["created_by"] == actor["telegram_id"]  # only their own operations (§8.5)
        if not allowed:
            raise ServiceError("Недостаточно прав для аннулирования", 403, "forbidden")
        if tx["status"] != "active" or tx["kind"] == "annul":
            return tx, False
        if tx["category"] == "Защищённый минимум статуса":
            raise ServiceError("Системную строку защищённого минимума нельзя аннулировать", 422, "system_tx")
        if tx["delta"] > 0:
            change = -min(tx["delta"], ladder.bonus_of(target))  # never below the protected part
        else:
            change = -tx["delta"]
        new_total = target["lp_total"] + change
        conn.execute(
            "UPDATE lp_transactions SET status = 'annulled', annulled_by = ?, annulled_at = ?, annul_reason = ? "
            "WHERE id = ? AND status = 'active'", (actor["telegram_id"], now_iso(), reason, tx_id))
        if change:
            _record(conn, target, change, "annul", tx["category"], None, reason, None, actor["telegram_id"],
                    new_total, f"{key}:annul", linked_tx_id=tx_id)
            conn.execute("UPDATE users SET lp_total = ? WHERE id = ?", (new_total, target["id"]))
        log_event(conn, user_id=target["id"], actor_id=actor["telegram_id"], event_type="LP_ANNULLED", key=key,
                  new={"tx": tx_id, "change": change, "reason": reason})
    return dict(conn.execute("SELECT * FROM lp_transactions WHERE id = ?", (tx_id,)).fetchone()), True


# ---------------------------------------------------------------- history and statistics

def public_tx(tx: dict) -> dict:
    return {k: tx[k] for k in ("id", "user_id", "delta", "kind", "category", "reason", "comment", "recommended",
                               "status", "linked_tx_id", "annulled_by", "annulled_at", "annul_reason",
                               "balance_after", "created_by", "created_at")}


def _period_range(period: str, today: date) -> tuple[str, str] | None:
    if period == "week":
        ws = week_start(today)
        return ws.isoformat(), (ws + timedelta(days=6)).isoformat()
    if period == "month":
        return today.replace(day=1).isoformat(), today.isoformat()
    return None


def journal(conn: sqlite3.Connection, viewer: dict, user_id: int | None, period: str = "all",
            kind: str | None = None) -> dict:
    if period not in PERIODS:
        raise ServiceError("Период: неделя, месяц или всё время", 422, "bad_period")
    if user_id is not None:
        target = svc.get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if user_id != viewer["id"] and not _may_view(viewer, target):
            raise ServiceError("Чужая история LP недоступна", 403, "forbidden")
        ids = [user_id]
    elif perms.sees_everyone(viewer):
        ids = None
    elif perms.can(viewer, "lp"):
        ids = [u["id"] for u in svc.list_users(conn) if u["id"] == viewer["id"] or perms.manages(viewer, u)]
    else:
        ids = [viewer["id"]]  # an lp_manage holder sees only their own history
    rng = _period_range(period, today_local())
    where, params = [], []
    if ids is not None:
        where.append(f"user_id IN ({','.join('?' * len(ids))})")
        params += ids
    if rng:
        where.append("substr(created_at, 1, 10) BETWEEN ? AND ?")
        params += list(rng)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    rows = [dict(r) for r in conn.execute(f"SELECT * FROM lp_transactions{clause} ORDER BY id DESC LIMIT 1000", params)]
    awarded = sum(r["delta"] for r in rows if r["delta"] > 0 and r["status"] == "active")
    deducted = sum(-r["delta"] for r in rows if r["delta"] < 0 and r["status"] == "active")
    items = []
    for r in rows:
        author = svc.get_user_by_tg(conn, r["created_by"]) if r["created_by"] else None
        items.append({**public_tx(r), "author_name": svc.full_name(author) if author else None})
    return {"period": period, "stats": {"awarded": awarded, "deducted": deducted, "net": awarded - deducted},
            "items": items}


def similar_deductions(conn: sqlite3.Connection, user_id: int, category: str) -> list[dict]:
    return [public_tx(dict(r)) for r in conn.execute(
        """SELECT * FROM lp_transactions WHERE user_id = ? AND kind = 'deduct' AND category = ? AND status = 'active'
           ORDER BY id DESC LIMIT 10""", (user_id, category))]
