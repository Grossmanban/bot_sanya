"""01.12 LADDER (docs/tz-ladder.md): career statuses BROKE…PRIME, the weekly evaluation, promotion/demotion
recommendations (manual confirmation only), per-week exceptions and the status history.

Performance and quality are separate criteria. «Выполнено» = the week's checked fact (approved + rejected
reports, non-training shifts); rejected units are NOT subtracted from performance. Quality = rejected/done;
≤30% is acceptable. A status needs performance AND quality AND the LP balance at the same time.

Nothing changes a status automatically: the Monday job forms recommendations, an owner/admin confirms them
(«Ручное управление» lets the owner set any status/balance directly, silently). Late moderation recomputes the
affected week (reports hooks); a confirmed decision keeps a snapshot of the period it was based on.
"""

import json
import sqlite3
from datetime import date, timedelta

from . import app_settings, permissions as perms, services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, today_local, week_start

STATUSES = ("BROKE", "GRINDER", "CHAMP", "HUSTLER", "PRIME")
NORM = {"BROKE": 0, "GRINDER": 250, "CHAMP": 300, "HUSTLER": 400, "PRIME": 500}
MIN_ACTIVITY = {"BROKE": 0, "GRINDER": 125, "CHAMP": 150, "HUSTLER": 200, "PRIME": 250}
PROTECTED = {"BROKE": 0, "GRINDER": 200, "CHAMP": 300, "HUSTLER": 400, "PRIME": 500}
MIN_TOTAL = {"BROKE": 0, "GRINDER": 250, "CHAMP": 350, "HUSTLER": 450, "PRIME": 550}
QUALITY_MAX = 30.0
EXCEPTIONS_PER_MONTH = 2
REASON_MAX = 500
CHECKED = ("approved", "rejected")


def enabled(conn: sqlite3.Connection) -> bool:
    return bool(app_settings.get_all(conn)["ladder_enabled"])


def rank(status: str) -> int:
    return STATUSES.index(status)


def next_status(status: str) -> str | None:
    i = rank(status)
    return STATUSES[i + 1] if i + 1 < len(STATUSES) else None


def protected_of(user: dict) -> int:
    """The unsinkable part. Normally PROTECTED[status]; capped by the actual balance so a manual status
    assignment never makes the bonus negative ([ТП] — the balance floor wins over the nominal minimum)."""
    return min(PROTECTED[user["ladder_status"]], user["lp_total"])


def bonus_of(user: dict) -> int:
    return user["lp_total"] - protected_of(user)


def balance(user: dict) -> dict:
    return {"total": user["lp_total"], "protected": protected_of(user), "bonus": bonus_of(user)}


# ---------------------------------------------------------------- the weekly metrics

def week_stats(conn: sqlite3.Connection, user_id: int, ws: date) -> dict:
    """Recompute and cache one (user, week). done = checked fact (approved+rejected, non-training);
    rejected = the rejected part; plan = the requested volume of all live non-training shifts of the week."""
    first, last = ws.isoformat(), (ws + timedelta(days=6)).isoformat()
    row = conn.execute(
        f"""SELECT COALESCE(SUM(CASE WHEN report_state IN {CHECKED} AND fact_volume IS NOT NULL
                                     THEN fact_volume ELSE 0 END), 0) AS done,
                   COALESCE(SUM(CASE WHEN report_state = 'rejected' AND fact_volume IS NOT NULL
                                     THEN fact_volume ELSE 0 END), 0) AS rejected,
                   COALESCE(SUM(COALESCE(volume, 0)), 0) AS plan
            FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {svc.LIVE} AND training = 0""",
        (user_id, first, last)).fetchone()
    done, rejected, plan = row["done"], row["rejected"], row["plan"]
    pct = round(rejected / done * 100, 2) if done else None
    fulfillment = round(done / plan * 100, 2) if plan else None
    conn.execute(
        """INSERT INTO ladder_weeks (user_id, week_start, done, rejected, plan, pct, fulfillment, computed_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, week_start) DO UPDATE SET
             done = excluded.done, rejected = excluded.rejected, plan = excluded.plan,
             pct = excluded.pct, fulfillment = excluded.fulfillment, computed_at = excluded.computed_at""",
        (user_id, first, done, rejected, plan, pct, fulfillment, now_iso()))
    return _effective(dict(conn.execute("SELECT * FROM ladder_weeks WHERE user_id = ? AND week_start = ?",
                                        (user_id, first)).fetchone()))


def _effective(row: dict) -> dict:
    """10.12: неделя, заполненная по скриншоту качества: объём = опубликовано, качество = отклонения
    со скриншота (100 − качество). Отчёты и график при этом не меняются."""
    if row.get("src_published") is not None:
        row["done"] = row["src_published"]
        row["fulfillment"] = round(row["done"] / row["plan"] * 100, 2) if row["plan"] else None
    if row.get("src_quality") is not None:
        row["pct"] = row["src_quality"]
    return row


def touch_shift_week(conn: sqlite3.Connection, shift: dict) -> None:
    """reports hook: late moderation / a manual result changes the week of that shift."""
    if shift and enabled(conn):
        week_stats(conn, shift["user_id"], week_start(date.fromisoformat(shift["shift_date"])))


def _flags(user: dict, row: dict) -> list[str]:
    out = []
    if row["pct"] is not None and row["pct"] > QUALITY_MAX:
        out.append("quality_over")
    if user["ladder_status"] != "BROKE" and row["done"] < MIN_ACTIVITY[user["ladder_status"]]:
        out.append("below_activity")
    if user["lp_total"] < MIN_TOTAL[user["ladder_status"]]:
        out.append("lp_below")
    return out


def _qualifies(row: dict, status: str) -> bool:
    return row["done"] >= NORM[status] and (row["pct"] is None or row["pct"] <= QUALITY_MAX)


def evaluated_weeks(conn: sqlite3.Connection, user_id: int, n: int = 8) -> list[dict]:
    """Recent non-neutral weeks, newest first (neutral weeks are skipped, they don't reset a streak — [ТП])."""
    return [_effective(dict(r)) for r in conn.execute(
        "SELECT * FROM ladder_weeks WHERE user_id = ? AND neutral_kind IS NULL ORDER BY week_start DESC LIMIT ?",
        (user_id, n))]


def _streak(weeks: list[dict], flag: str) -> int:
    n = 0
    for w in weeks:
        if flag in (w["flags"] or "").split(","):
            n += 1
        else:
            break
    return n


def _suggest_demotion(current: str, done: int) -> str:
    lower = [s for s in STATUSES if rank(s) < rank(current) and MIN_ACTIVITY[s] <= done]
    return lower[-1] if lower else "BROKE"


def recommendations_for(conn: sqlite3.Connection, user: dict) -> list[dict]:
    """What the Monday job proposes for one person (no writes)."""
    weeks = evaluated_weeks(conn, user["id"], 8)
    for w in weeks:  # flags follow the current status
        w["flags"] = ",".join(_flags(user, w))
    current = user["ladder_status"]
    out = []
    nxt = next_status(current)
    fast = None
    if len(weeks) >= 4:
        for target in reversed(STATUSES[rank(current) + 2:]):
            if all(_qualifies(w, target) for w in weeks[:4]):
                fast = target
                break
    if fast:
        out.append({"kind": "promote", "target": fast, "weeks": weeks[:4], "fast": True})
    elif nxt and len(weeks) >= 2 and all(_qualifies(w, nxt) for w in weeks[:2]):
        out.append({"kind": "promote", "target": nxt, "weeks": weeks[:2], "fast": False})
    if weeks and current != "BROKE":
        below = _streak(weeks, "below_activity")
        quality = _streak(weeks, "quality_over")
        lp = _streak(weeks, "lp_below")
        if below >= 2 or quality >= 2 or lp >= 2:
            out.append({"kind": "demote", "target": _suggest_demotion(current, weeks[0]["done"]),
                        "weeks": weeks[:max(below, quality, lp)],
                        "tracks": {"below_activity": below, "quality_over": quality, "lp_below": lp}})
    return out


def _pending_rec(conn: sqlite3.Connection, user_id: int, kind: str, target: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM ladder_recommendations WHERE user_id = ? AND kind = ? AND target_status = ? AND status = 'pending'",
        (user_id, kind, target)).fetchone()
    return dict(row) if row else None


def weekly_job(conn: sqlite3.Connection, today: date | None = None) -> list[dict]:
    """Monday: refresh the past week for everyone, store flags, form new recommendations (once per kind+target)."""
    today = today or today_local()
    prev = week_start(today) - timedelta(days=7)
    created = []
    with transaction(conn):
        for user in svc.list_users(conn):
            if user["account_state"] == "blocked":
                continue
            week_stats(conn, user["id"], prev)
            row = _effective(dict(conn.execute("SELECT * FROM ladder_weeks WHERE user_id = ? AND week_start = ?",
                                               (user["id"], prev.isoformat())).fetchone()))
            conn.execute("UPDATE ladder_weeks SET flags = ? WHERE user_id = ? AND week_start = ?",
                         (",".join(_flags(user, row)), user["id"], prev.isoformat()))
            for rec in recommendations_for(conn, user):
                if _pending_rec(conn, user["id"], rec["kind"], rec["target"]):
                    continue
                cur = conn.execute(
                    """INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (user["id"], rec["kind"], rec["target"],
                     json.dumps([{k: w[k] for k in ("week_start", "done", "rejected", "pct", "plan", "fulfillment")}
                                 for w in rec["weeks"]], ensure_ascii=False),
                     user["lp_total"], now_iso()))
                log_event(conn, user_id=user["id"], actor_id=0, event_type="LADDER_RECOMMENDED", key=svc.new_key(),
                          new={"recommendation": cur.lastrowid, "kind": rec["kind"], "target": rec["target"]})
                created.append(dict(conn.execute("SELECT * FROM ladder_recommendations WHERE id = ?",
                                                 (cur.lastrowid,)).fetchone()))
    return created


def _ranked(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        f"""SELECT u.* FROM users u WHERE u.status = 'approved' AND u.account_state != 'blocked' AND u.hidden_at IS NULL
            AND u.rating_exempt = 0
            ORDER BY u.lp_total DESC, CASE u.ladder_status {' '.join(f"WHEN '{s}' THEN {i}" for i, s in enumerate(STATUSES))}
            END DESC, u.id ASC""")]


def snapshot_ranks(conn: sqlite3.Connection, ws: date | None = None) -> None:
    ws = ws or week_start(today_local())
    with transaction(conn):
        for place, user in enumerate(_ranked(conn), start=1):
            conn.execute(
                """INSERT INTO ladder_rank_snapshots (user_id, week_start, place, lp_total) VALUES (?, ?, ?, ?)
                   ON CONFLICT(user_id, week_start) DO UPDATE SET place = excluded.place, lp_total = excluded.lp_total""",
                (user["id"], ws.isoformat(), place, user["lp_total"]))


# ---------------------------------------------------------------- exceptions

def exceptions_used(conn: sqlite3.Connection, user_id: int, month: str, status: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM ladder_exceptions WHERE user_id = ? AND month = ? AND status = ? AND kind = 'excused'",
        (user_id, month, status)).fetchone()[0]


def grant_exception(conn: sqlite3.Connection, actor: dict, user_id: int, ws: date, kind: str, reason: str,
                    key: str) -> tuple[dict, bool]:
    _check_key(key)
    if kind not in ("excused", "no_tasks"):
        raise ServiceError("Неизвестный вид исключения", 422, "bad_kind")
    reason = " ".join((reason or "").split())[:REASON_MAX]
    if not reason:
        raise ServiceError("Укажите причину", 422, "bad_reason")
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_exceptions WHERE user_id = ? AND week_start = ?",
                               (user_id, ws.isoformat())).fetchone()
            return (dict(row) if row else None), False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "ladder"):
            raise ServiceError("Исключения согласует владелец или администратор", 403, "forbidden")
        user = svc.get_user(conn, user_id)
        if user is None or user["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        month = ws.isoformat()[:7]
        if kind == "excused" and exceptions_used(conn, user_id, month, user["ladder_status"]) >= EXCEPTIONS_PER_MONTH:
            raise ServiceError("Лимит исключений на этот месяц исчерпан (2 на статус)", 409, "quota_exceeded")
        if conn.execute("SELECT 1 FROM ladder_exceptions WHERE user_id = ? AND week_start = ?",
                        (user_id, ws.isoformat())).fetchone():
            raise ServiceError("На эту неделю уже есть исключение", 409, "already_exists")
        week_stats(conn, user_id, ws)
        conn.execute(
            """UPDATE ladder_weeks SET neutral_kind = ?, neutral_reason = ?, neutral_by = ?, neutral_at = ?
               WHERE user_id = ? AND week_start = ?""",
            (kind, reason, actor["telegram_id"], now_iso(), user_id, ws.isoformat()))
        cur = conn.execute(
            """INSERT INTO ladder_exceptions (user_id, week_start, month, status, kind, reason, granted_by, granted_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, ws.isoformat(), month, user["ladder_status"], kind, reason, actor["telegram_id"], now_iso()))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LADDER_EXCEPTION", key=key,
                  new={"exception": cur.lastrowid, "week": ws.isoformat(), "kind": kind, "reason": reason})
    return dict(conn.execute("SELECT * FROM ladder_exceptions WHERE id = ?", (cur.lastrowid,)).fetchone()), True


# ---------------------------------------------------------------- status changes

def _apply_status(conn: sqlite3.Connection, actor_tg: int, user: dict, new_status: str, kind: str,
                  reason: str | None, basis: dict | None, key: str, recommendation_id: int | None = None) -> dict:
    """Inside the caller's transaction. The protected part follows the status by itself (protected_of)."""
    old = user["ladder_status"]
    conn.execute("UPDATE users SET ladder_status = ? WHERE id = ?", (new_status, user["id"]))
    cur = conn.execute(
        """INSERT INTO ladder_status_history (user_id, old_status, new_status, kind, reason, basis, changed_by,
                                              changed_at, recommendation_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user["id"], old, new_status, kind, reason, json.dumps(basis, ensure_ascii=False) if basis else None,
         actor_tg, now_iso(), recommendation_id))
    log_event(conn, user_id=user["id"], actor_id=actor_tg, event_type="LADDER_STATUS_CHANGED", key=key,
              old={"status": old}, new={"status": new_status, "kind": kind}, description=reason)
    _sync_protected_floor(conn, actor_tg, user, new_status, key)
    return dict(conn.execute("SELECT * FROM ladder_status_history WHERE id = ?", (cur.lastrowid,)).fetchone())


def _sync_protected_floor(conn: sqlite3.Connection, actor_tg: int, user: dict, new_status: str, key: str) -> None:
    """19.12 (просьба владельца): несгораемая часть следует за ступенью статуса. Итог = PROTECTED[новый статус] + бонус;
    бонусные LP сохраняются. Повышение добавляет недостающие несгораемые (BROKE→GRINDER +200), понижение снимает
    разницу (GRINDER→BROKE −200). `user` здесь — снимок ДО смены статуса, поэтому bonus_of считает бонус по старому.
    Системная строка журнала «Защищённый минимум статуса» (kind manual) не аннулируется как обычная операция."""
    from . import lp

    bonus = bonus_of(user)
    new_total = PROTECTED[new_status] + bonus
    delta = new_total - user["lp_total"]
    if delta == 0:
        return
    lp._record(conn, user, delta, "manual", "Защищённый минимум статуса", None,
               f"Статус {new_status}: несгораемый минимум {PROTECTED[new_status]} LP", None,
               actor_tg, new_total, f"{key}:floor")
    conn.execute("UPDATE users SET lp_total = ? WHERE id = ?", (new_total, user["id"]))
    log_event(conn, user_id=user["id"], actor_id=actor_tg, event_type="LADDER_PROTECTED_SYNC", key=f"{key}:floorlog",
              old={"lp_total": user["lp_total"]},
              new={"lp_total": new_total, "status": new_status, "protected": PROTECTED[new_status], "bonus": bonus})


def decide_recommendation(conn: sqlite3.Connection, actor: dict, rec_id: int, approve: bool,
                          target_status: str | None, reason: str | None, key: str) -> tuple[dict, dict | None, bool]:
    """Owner/admin confirm or reject. Returns (recommendation, history_row_or_None, changed)."""
    _check_key(key)
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_recommendations WHERE id = ?", (rec_id,)).fetchone()
            return (dict(row) if row else None), None, False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "ladder"):
            raise ServiceError("Статусы подтверждает владелец или администратор", 403, "forbidden")
        rec = conn.execute("SELECT * FROM ladder_recommendations WHERE id = ?", (rec_id,)).fetchone()
        if rec is None:
            raise ServiceError("Рекомендация не найдена", 404, "not_found")
        if rec["status"] != "pending":
            return dict(rec), None, False
        rec = dict(rec)
        user = svc.get_user(conn, rec["user_id"])
        history = None
        if approve:
            target = rec["target_status"]
            if rec["kind"] == "demote":
                target = target_status or target
                if target not in STATUSES or rank(target) >= rank(user["ladder_status"]):
                    raise ServiceError("Понижение — на статус ниже текущего", 422, "bad_status")
            elif target != rec["target_status"]:
                raise ServiceError("Повышение — на предложенный статус", 422, "bad_status")
            if rec["kind"] == "promote" and user["lp_total"] < MIN_TOTAL[target]:
                raise ServiceError(f"Недостаточно LP для {target}: нужно {MIN_TOTAL[target]}, "
                                   f"есть {user['lp_total']}", 409, "lp_insufficient")
            basis = {"weeks": json.loads(rec["weeks"]), "lp": user["lp_total"],
                     "exceptions": exceptions_used(conn, user["id"], today_local().isoformat()[:7], user["ladder_status"])}
            history = _apply_status(conn, actor["telegram_id"], user, target,
                                    "promotion" if rec["kind"] == "promote" else "demotion",
                                    reason, basis, f"{key}:status", rec_id)
        conn.execute(
            """UPDATE ladder_recommendations SET status = ?, decided_by = ?, decided_at = ?, decision_reason = ?
               WHERE id = ? AND status = 'pending'""",
            ("confirmed" if approve else "rejected", actor["telegram_id"], now_iso(), reason, rec_id))
        log_event(conn, user_id=rec["user_id"], actor_id=actor["telegram_id"], event_type="LADDER_DECIDED", key=key,
                  new={"recommendation": rec_id, "approve": approve, "reason": reason})
        rec = dict(conn.execute("SELECT * FROM ladder_recommendations WHERE id = ?", (rec_id,)).fetchone())
    return rec, history, True


def manual_status(conn: sqlite3.Connection, actor: dict, user_id: int, status: str, reason: str | None,
                  key: str) -> tuple[dict, bool]:
    """Owner «Ручное управление»: any status, no requirements, no notification (§9)."""
    _check_key(key)
    if status not in STATUSES:
        raise ServiceError("Неизвестный статус", 422, "bad_status")
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    with transaction(conn):
        if _seen(conn, key):
            return svc.get_user(conn, user_id), False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Ручное управление — только владелец", 403, "owner_only")
        user = svc.get_user(conn, user_id)
        if user is None or user["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if user["ladder_status"] == status:
            return user, False
        _apply_status(conn, actor["telegram_id"], user, status, "manual", reason, None, key)
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LADDER_MANUAL_STATUS",
                  key=f"{key}:log", new={"status": status, "reason": reason})
    return svc.get_user(conn, user_id), True


def manual_lp(conn: sqlite3.Connection, actor: dict, user_id: int, total: int, reason: str | None,
              key: str) -> tuple[dict, bool]:
    """Owner «Ручное управление»: set the TOTAL balance (≥ the status protected minimum, §9.3), silent."""
    _check_key(key)
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    with transaction(conn):
        if _seen(conn, key):
            return svc.get_user(conn, user_id), False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Ручное управление — только владелец", 403, "owner_only")
        user = svc.get_user(conn, user_id)
        if user is None or user["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise ServiceError("Баланс — целое число от 0", 422, "bad_amount")
        if total < PROTECTED[user["ladder_status"]]:
            raise ServiceError(f"Баланс не может быть ниже защищённого минимума {user['ladder_status']} "
                               f"({PROTECTED[user['ladder_status']]} LP)", 422, "protected_floor")
        if total == user["lp_total"]:
            return user, False
        from . import lp

        lp._record(conn, user, total - user["lp_total"], "manual", "Ручное управление", None, reason, None,
                   actor["telegram_id"], total, f"{key}:tx")
        conn.execute("UPDATE users SET lp_total = ? WHERE id = ?", (total, user["id"]))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LADDER_MANUAL_LP", key=key,
                  old={"lp_total": user["lp_total"]}, new={"lp_total": total, "reason": reason})
    return svc.get_user(conn, user_id), True


# ---------------------------------------------------------------- views

def _warnings(conn: sqlite3.Connection, user: dict) -> dict:
    weeks = evaluated_weeks(conn, user["id"], 8)
    for w in weeks:
        w["flags"] = ",".join(_flags(user, w))
    return {"quality_over": _streak(weeks, "quality_over"),
            "below_activity": _streak(weeks, "below_activity"),
            "lp_below": user["lp_total"] < MIN_TOTAL[user["ladder_status"]]}


def me_view(conn: sqlite3.Connection, user: dict) -> dict:
    today = today_local()
    current = week_stats(conn, user["id"], week_start(today))
    nxt = next_status(user["ladder_status"])
    month = today.isoformat()[:7]
    return {
        "enabled": enabled(conn),
        "status": user["ladder_status"],
        "lp": balance(user),
        "next": ({"status": nxt, "norm": NORM[nxt], "min_total": MIN_TOTAL[nxt], "protected": PROTECTED[nxt],
                  "lp_enough": user["lp_total"] >= MIN_TOTAL[nxt]} if nxt else None),
        "requirements": {"norm": NORM[user["ladder_status"]], "min_activity": MIN_ACTIVITY[user["ladder_status"]],
                         "min_total": MIN_TOTAL[user["ladder_status"]], "quality_max": QUALITY_MAX},
        "week": {k: current[k] for k in ("week_start", "done", "rejected", "pct", "plan", "fulfillment")},
        "warnings": _warnings(conn, user),
        "exceptions": {"used": exceptions_used(conn, user["id"], month, user["ladder_status"]),
                       "limit": EXCEPTIONS_PER_MONTH, "month": month},
        "pending": [public_rec(r, conn) for r in conn.execute(
            "SELECT * FROM ladder_recommendations WHERE user_id = ? AND status = 'pending' ORDER BY id DESC",
            (user["id"],))],
        # 16.12 (ТЗ заказчика): справка по всем статусам и заявка на инструкторство
        "statuses": statuses_catalog(conn),
        "instructor_from": instructor_from(conn),
        "instructor_request": my_instructor_request(conn, user["id"]),
        "can_apply_instructor": can_apply_instructor(conn, user),
        "is_employee": perms.role_of(user) == perms.EMPLOYEE,
    }


def public_rec(rec: dict, conn: sqlite3.Connection) -> dict:
    user = svc.get_user(conn, rec["user_id"])
    decider = svc.get_user_by_tg(conn, rec["decided_by"]) if rec["decided_by"] else None
    return {"id": rec["id"], "user_id": rec["user_id"], "name": svc.full_name(user) if user else None,
            "kind": rec["kind"], "target_status": rec["target_status"],
            "current_status": user["ladder_status"] if user else None,
            "weeks": json.loads(rec["weeks"]), "lp_at_creation": rec["lp_at_creation"],
            "status": rec["status"], "created_at": rec["created_at"], "decided_at": rec["decided_at"],
            "decision_reason": rec["decision_reason"],
            "decided_by_name": svc.full_name(decider) if decider else None}


def status_history(conn: sqlite3.Connection, user_id: int, staff_view: bool) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM ladder_status_history WHERE user_id = ? ORDER BY id DESC", (user_id,)):
        if not staff_view and r["hidden_from_employee"]:
            continue
        changer = svc.get_user_by_tg(conn, r["changed_by"]) if r["changed_by"] else None
        item = {"id": r["id"], "old_status": r["old_status"], "new_status": r["new_status"], "kind": r["kind"],
                "reason": r["reason"], "changed_at": r["changed_at"]}
        if staff_view:
            item.update({"basis": json.loads(r["basis"]) if r["basis"] else None,
                         "changed_by_name": svc.full_name(changer) if changer else None,
                         "hidden_from_employee": bool(r["hidden_from_employee"]),
                         "recommendation_id": r["recommendation_id"]})
        out.append(item)
    return out


def hide_history(conn: sqlite3.Connection, actor: dict, user_id: int, history_id: int, on: bool,
                 key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_status_history WHERE id = ?", (history_id,)).fetchone()
            return (dict(row) if row else None), False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "ladder"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        row = conn.execute("SELECT * FROM ladder_status_history WHERE id = ? AND user_id = ?",
                           (history_id, user_id)).fetchone()
        if row is None:
            raise ServiceError("Запись не найдена", 404, "not_found")
        conn.execute("UPDATE ladder_status_history SET hidden_from_employee = ? WHERE id = ?",
                     (1 if on else 0, history_id))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LADDER_HISTORY_HIDDEN", key=key,
                  new={"history": history_id, "on": on})
    return dict(conn.execute("SELECT * FROM ladder_status_history WHERE id = ?", (history_id,)).fetchone()), True


def delete_history(conn: sqlite3.Connection, actor: dict, user_id: int, history_id: int,
                   key: str) -> tuple[dict | None, bool]:
    """11.12 (просьба заказчика): владелец чистит историю присвоений статуса — например, тестовые ручные
    GRINDER, из-за которых условие «достигнут статус» вечно выполняется и достижение снова предлагается.
    Удаление записи не меняет текущий статус (users.ladder_status); оно убирает её из истории и из расчёта
    «высшего достигнутого статуса». Только владелец; текущий статус человека остаётся как есть."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_status_history WHERE id = ?", (history_id,)).fetchone()
            return (dict(row) if row else None), False
        actor = _fresh_actor(conn, actor)
        if not perms.is_owner(actor):
            raise ServiceError("Историю статусов чистит только владелец", 403, "owner_only")
        row = conn.execute("SELECT * FROM ladder_status_history WHERE id = ? AND user_id = ?",
                           (history_id, user_id)).fetchone()
        if row is None:
            raise ServiceError("Запись не найдена", 404, "not_found")
        row = dict(row)
        conn.execute("DELETE FROM ladder_status_history WHERE id = ?", (history_id,))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LADDER_HISTORY_DELETED", key=key,
                  old={"status": row["new_status"], "kind": row["kind"]}, new={"history": history_id})
    return row, True


def overview(conn: sqlite3.Connection, actor: dict) -> list[dict]:
    today = today_local()
    ws = week_start(today)
    out = []
    for user in svc.list_users(conn):
        if user["account_state"] == "blocked" or user.get("hidden_at"):
            continue
        if not (perms.sees_everyone(actor) or perms.manages(actor, user) or user["id"] == actor["id"]):
            continue
        current = week_stats(conn, user["id"], ws)
        out.append({"user": user, "lp": balance(user),
                    "week": {k: current[k] for k in ("done", "rejected", "pct", "plan", "fulfillment")},
                    "warnings": _warnings(conn, user),
                    "pending": [public_rec(dict(r), conn) for r in conn.execute(
                        "SELECT * FROM ladder_recommendations WHERE user_id = ? AND status = 'pending'", (user["id"],))]})
    return out


def leaderboard(conn: sqlite3.Connection, viewer: dict, network: bool = False) -> dict:
    """The LP ranking (§12–13). Recomputed on every request (no cache) so it is fresh after each LP operation.
    Two independent protections: block_profiles strips the Telegram identifiers (no profile jump), hide_names
    replaces the name with a stable anonymous number. Staff always see real data.
    Хотфикс 10.12 (заказчик): защита закрывает переход в Telegram-профиль, а не шторку достижений —
    `user_id` остаётся в строке и при защите (по нему шторка тянет достижения), telegram_id/username убираются;
    переход в профиль закрыт и флагом `protected` на клиенте.
    10.12 (этап 3 дорожной карты): `network` — «моя сеть»: only the viewer's own network, the viewer's own row
    always included; the places are counted inside the network, so there are no weekly moves here (the snapshot
    keeps the general places). The filter is the server's: no network of another person reaches the client."""
    from . import achievements  # local: achievements imports ladder

    s = app_settings.get_all(conn)
    staff = perms.is_staff(viewer)
    protected = not staff and (s["ladder_hide_names"] or s["ladder_block_profiles"])
    hide_names = not staff and s["ladder_hide_names"]
    today = today_local()
    ws = week_start(today)
    prev_ws = (ws - timedelta(days=7)).isoformat()
    prev = {r["user_id"]: r["place"] for r in conn.execute(
        "SELECT user_id, place FROM ladder_rank_snapshots WHERE week_start = ?", (prev_ws,))}
    first = ws.isoformat()
    mine_net = (viewer or {}).get("network_id")
    net_row = conn.execute("SELECT name FROM networks WHERE id = ?", (mine_net,)).fetchone() if mine_net else None
    scoped = bool(network and net_row)
    ranked = _ranked(conn)
    if scoped:
        ranked = [u for u in ranked if u["network_id"] == mine_net or u["id"] == viewer["id"]]
    rows = []
    for place, user in enumerate(ranked, start=1):
        week_tx = conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN delta > 0 THEN delta ELSE 0 END), 0) AS awarded,
                      COALESCE(SUM(CASE WHEN delta < 0 THEN -delta ELSE 0 END), 0) AS deducted
               FROM lp_transactions WHERE user_id = ? AND status = 'active' AND substr(created_at, 1, 10) >= ?""",
            (user["id"], first)).fetchone()
        item = {
            "place": place, "status": user["ladder_status"], "lp": balance(user),
            # 08.12: the ranking is an employee screen — «Имя Ф.» for everyone, anonymity unchanged
            "name": (f"Сотрудник №{user['ladder_anon_no']}" if hide_names else svc.short_name(user)),
            "inactive": user["account_state"] == "paused" or user["work_status"] == "not_working",
            "week_delta": None if scoped else ((prev[user["id"]] - place) if user["id"] in prev else None),
            "week": {"awarded": week_tx["awarded"], "deducted": week_tx["deducted"],
                     "net": week_tx["awarded"] - week_tx["deducted"]},
            "achievements": achievements.top5(conn, user["id"]),
            # 09.12: the viewer's own row — «моё место» in the rating is found by it, anonymity unchanged
            "mine": user["id"] == (viewer or {}).get("id"),
        }
        item["user_id"] = user["id"]  # нужен шторке достижений и при защите (Telegram-переход закрыт ниже)
        if not protected:
            item.update({"telegram_id": user["telegram_id"], "username": user["username"]})
        rows.append(item)
    return {"enabled": s["ladder_enabled"], "protected": protected, "hide_names": hide_names, "items": rows,
            "network": {"id": mine_net, "name": net_row["name"]} if scoped else None,
            "can_network": net_row is not None}


def list_recommendations(conn: sqlite3.Connection, status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM ladder_recommendations"
    params = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT 500"
    return [public_rec(dict(r), conn) for r in conn.execute(sql, params)]


def set_week_source(conn: sqlite3.Connection, actor: dict, ws: date, entries: list[dict],
                    key: str) -> tuple[list[dict], bool]:
    """10.12: «Заполнить по скриншоту» — объём недели LADDER = опубликовано, качество = 100 − качество
    со скриншота (решение владельца: только недели LADDER, отчёты/график/налог не трогаются).
    entries: [{user_id, published, quality_dev}]; повторный вызов перезаписывает источник недели."""
    _check_key(key)
    # 19.12 (просьба владельца): источник недели всегда пишется в понедельник–воскресенье; выбор любого дня
    # внутри недели нормализуется к её понедельнику (иначе неделя смещалась относительно остальных расчётов).
    ws = week_start(ws)
    with transaction(conn):
        if _seen(conn, key):
            return [], False
        if not perms.can(actor, "ladder"):
            raise ServiceError("Недели LADDER заполняет руководитель", 403, "forbidden")
        if not entries or len(entries) > 100:
            raise ServiceError("Нет строк для записи", 422, "bad_rows")
        out = []
        for e in entries:
            user = svc.get_user(conn, e["user_id"])
            if user is None or user["status"] != "approved":
                raise ServiceError("Сотрудник не найден", 404, "not_found")
            published = int(e["published"])
            dev = e.get("quality_dev")
            if published < 0 or (dev is not None and not 0 <= float(dev) <= 100):
                raise ServiceError("Объём и качество вне диапазона", 422, "bad_values")
            week_stats(conn, user["id"], ws)
            conn.execute("UPDATE ladder_weeks SET src_published = ?, src_quality = ?, src_at = ?, src_by = ? "
                         "WHERE user_id = ? AND week_start = ?",
                         (published, None if dev is None else round(float(dev), 2), now_iso(),
                          actor["telegram_id"], user["id"], ws.isoformat()))
            out.append(week_stats(conn, user["id"], ws))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="LADDER_WEEK_SOURCE_SET",
                  key=key, new={"week": ws.isoformat(),
                                "rows": [{"user_id": e["user_id"], "published": int(e["published"])} for e in entries]})
    return out, True


# ---------------------------------------------------------------- 16.12 (ТЗ заказчика): справка статусов и заявка на инструкторство


def instructor_from(conn: sqlite3.Connection) -> str:
    """Статус, с которого открывается заявка на инструкторство (решение заказчика 16.12 — CHAMP)."""
    return app_settings.get_all(conn)["ladder_instructor_from"]


def statuses_catalog(conn: sqlite3.Connection) -> list[dict]:
    """Все статусы с действующими критериями и тем, что открывается на уровне (справка «Карьеры»)."""
    start = rank(instructor_from(conn))
    return [{"status": s, "norm": NORM[s], "min_activity": MIN_ACTIVITY[s], "min_total": MIN_TOTAL[s],
             "protected": PROTECTED[s], "quality_max": QUALITY_MAX, "opens_instructor": rank(s) >= start}
            for s in STATUSES]


def public_instructor_request(conn: sqlite3.Connection, r: dict) -> dict:
    user = svc.get_user(conn, r["user_id"])
    decider = svc.get_user_by_tg(conn, r["decided_by"]) if r["decided_by"] else None
    return {"id": r["id"], "user_id": r["user_id"], "name": svc.full_name(user) if user else None,
            "ladder_status": user["ladder_status"] if user else None, "status": r["status"],
            "created_at": r["created_at"], "decided_at": r["decided_at"], "reason": r["reason"],
            "decided_by_name": svc.full_name(decider) if decider else None}


def my_instructor_request(conn: sqlite3.Connection, user_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM instructor_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1",
                     (user_id,)).fetchone()
    return public_instructor_request(conn, dict(r)) if r else None


def can_apply_instructor(conn: sqlite3.Connection, user: dict) -> bool:
    return (perms.role_of(user) == perms.EMPLOYEE
            and rank(user["ladder_status"]) >= rank(instructor_from(conn))
            and not conn.execute("SELECT 1 FROM instructor_requests WHERE user_id = ? AND status = 'pending'",
                                 (user["id"],)).fetchone())


def request_instructor(conn: sqlite3.Connection, user: dict, key: str) -> tuple[dict | None, bool]:
    key = _check_key(key)
    if _seen(conn, key):
        return my_instructor_request(conn, user["id"]), False
    if perms.role_of(user) != perms.EMPLOYEE:
        raise ServiceError("Заявка на инструкторство — для сотрудников: у руководителей роль уже есть", 409, "bad_role")
    need = instructor_from(conn)
    if rank(user["ladder_status"]) < rank(need):
        raise ServiceError(f"Заявка на инструкторство открывается с {need}", 409, "status_low")
    with transaction(conn):
        if conn.execute("SELECT 1 FROM instructor_requests WHERE user_id = ? AND status = 'pending'",
                        (user["id"],)).fetchone():
            raise ServiceError("Заявка уже ждёт решения владельца", 409, "pending")
        cur = conn.execute("INSERT INTO instructor_requests (user_id, created_at) VALUES (?, ?)",
                           (user["id"], now_iso()))
        log_event(conn, user_id=user["id"], actor_id=user["id"], event_type="INSTRUCTOR_REQUESTED", key=key,
                  new={"ladder_status": user["ladder_status"], "from": need})
        r = conn.execute("SELECT * FROM instructor_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
    return public_instructor_request(conn, dict(r)), True


def cancel_instructor(conn: sqlite3.Connection, user: dict, key: str) -> tuple[dict | None, bool]:
    key = _check_key(key)
    if _seen(conn, key):
        return my_instructor_request(conn, user["id"]), False
    with transaction(conn):
        r = conn.execute("SELECT * FROM instructor_requests WHERE user_id = ? AND status = 'pending'",
                         (user["id"],)).fetchone()
        if not r:
            raise ServiceError("Нет заявки, ждущей решения", 409, "no_pending")
        conn.execute("UPDATE instructor_requests SET status = 'cancelled', decided_at = ? WHERE id = ?",
                     (now_iso(), r["id"]))
        log_event(conn, user_id=user["id"], actor_id=user["id"], event_type="INSTRUCTOR_CANCELLED", key=key)
    return my_instructor_request(conn, user["id"]), True


def instructor_list(conn: sqlite3.Connection, viewer: dict) -> list[dict]:
    if not perms.is_owner(viewer):
        raise ServiceError("Заявки на инструкторство решает владелец", 403, "forbidden")
    rows = conn.execute("SELECT * FROM instructor_requests ORDER BY (status = 'pending') DESC, id DESC LIMIT 100").fetchall()
    return [public_instructor_request(conn, dict(r)) for r in rows]


def decide_instructor(conn: sqlite3.Connection, actor: dict, req_id: int, accept: bool,
                      reason: str | None, key: str) -> tuple[dict, bool]:
    key = _check_key(key)
    if _seen(conn, key):
        r = conn.execute("SELECT * FROM instructor_requests WHERE id = ?", (req_id,)).fetchone()
        if not r:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        return public_instructor_request(conn, dict(r)), False
    if not perms.is_owner(actor):
        raise ServiceError("Заявки на инструкторство решает владелец", 403, "forbidden")
    reason = (reason or "").strip()[:REASON_MAX] or None
    r = conn.execute("SELECT * FROM instructor_requests WHERE id = ?", (req_id,)).fetchone()
    if not r:
        raise ServiceError("Заявка не найдена", 404, "not_found")
    if r["status"] != "pending":
        raise ServiceError("По заявке уже решено", 409, "already_decided")
    # set_role opens its own transaction — outside this one; its key makes a retry after a failure harmless
    if accept:
        svc.set_role(conn, actor, r["user_id"], perms.INSTRUCTOR, key + ":role")
    with transaction(conn):
        r = conn.execute("SELECT * FROM instructor_requests WHERE id = ?", (req_id,)).fetchone()
        if r["status"] != "pending":
            raise ServiceError("По заявке уже решено", 409, "already_decided")
        conn.execute("UPDATE instructor_requests SET status = ?, decided_at = ?, decided_by = ?, reason = ? WHERE id = ?",
                     ("accepted" if accept else "rejected", now_iso(), actor["telegram_id"], reason, req_id))
        log_event(conn, user_id=r["user_id"], actor_id=actor["id"], event_type="INSTRUCTOR_DECIDED", key=key,
                  new={"accept": accept, "reason": reason})
        r = conn.execute("SELECT * FROM instructor_requests WHERE id = ?", (req_id,)).fetchone()
    return public_instructor_request(conn, dict(r)), True
