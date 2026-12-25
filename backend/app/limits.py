"""01.12: командные дневные лимиты объёма во вкладке «График».

The owner/admin sets the whole team's ceiling for a day (settings: team_limits_enabled, team_daily_limit,
per-weekday overrides team_limit_days). The day's reserve = the volumes of live bookings (BUSY, urgent
requests included — as check_point counts them) + the pending exception requests. «Доступно» = limit −
reserve; at 0 a plain employee's own booking is refused (409 limit_full) inside the same BEGIN IMMEDIATE
transaction that writes the shift — parallel bookings cannot overflow the limit. Admin paths («День»,
«Распределение», admin edit) are not bound: the limit governs self-booking.

An exception is an individual approval to book OVER the limit on a date: it never raises the common
limit and never opens the day for anyone else. One pending request per (user, date) (partial unique
index); an approval is one-time — create_shift consumes it (used_at/used_shift_id) in the same
transaction — and expires at the end of its date (the scheduler marks unused approvals «expired»).
Statuses: pending / approved / rejected / cancelled (by the employee) / expired.

Week metrics stay separate: «Сделано» = the week's accepted fact (approved reports, non-training),
«Запросили» = the week's reserved volume (live bookings + pending requests). The visibility toggle
(team_limits_show_remaining) hides the numbers from plain employees only — the limits still apply.

11.12: a personal per-employee toggle (users.limits_history, «Команда», right work_status, self allowed)
shows THIS person the accepted fact against the day limit on past days («Сделано 430 из 400») and adds the
figures to a «выполнено/заполнено» day. Display only — reserve, blocking and exceptions are unchanged.
"""

from datetime import date, datetime, time

from . import app_settings, permissions as perms, services as svc
from .config import settings
from .db import transaction
from .services import BUSY, ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, today_local

COMMENT_MAX = 500
ACCEPTED = ("approved", "auto_approved", "approved_team")
LOW_SHARE = 0.15  # «мало остатка» — янтарь в карточке дня


def limit_for(conn, day: date) -> int | None:
    """The team's ceiling for this date; None when the system is off."""
    s = app_settings.get_all(conn)
    if not s["team_limits_enabled"]:
        return None
    overrides = s["team_limit_days"]
    if overrides and overrides[day.weekday()] is not None:
        return overrides[day.weekday()]
    return s["team_daily_limit"]


def reserved_on(conn, day: date) -> int:
    iso = day.isoformat()
    shifts = conn.execute(
        f"SELECT COALESCE(SUM(volume), 0) FROM shifts WHERE shift_date = ? AND status IN {BUSY}", (iso,)
    ).fetchone()[0]
    requests = conn.execute(
        "SELECT COALESCE(SUM(volume), 0) FROM limit_requests WHERE shift_date = ? AND status = 'pending'", (iso,)
    ).fetchone()[0]
    return shifts + requests


def done_on(conn, day: date) -> int:
    return conn.execute(
        f"SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE shift_date = ? AND training = 0 "
        f"AND report_state IN {ACCEPTED}", (day.isoformat(),)
    ).fetchone()[0]


def pending_fact_on(conn, day: date) -> int:
    """19.12 (ТЗ индикации): the fact of reports still waiting for review — shown apart («ещё N на проверке»),
    never added to «Сделано» (that stays the accepted fact)."""
    return conn.execute(
        "SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE shift_date = ? AND training = 0 "
        "AND report_state = 'pending_review'", (day.isoformat(),)
    ).fetchone()[0]


def people_on(conn, day: date) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM shifts WHERE shift_date = ? AND status IN {BUSY}", (day.isoformat(),)
    ).fetchone()[0]


def day_summary(conn, day: date, *, requested: int | None = None, done: int | None = None,
                pending_fact: int | None = None, people: int | None = None) -> dict:
    """19.12 (ТЗ индикации объёма дня): the single source of the day's figures for every screen —
    «Запрошено / Сделано / Лимит / %». requested/done/pending_fact/people may be passed for a trainer's
    sphere; the limit is always the team's. pct_done may exceed 100 (done over requested) — the text shows
    it as is, only the bar width is capped."""
    req = reserved_on(conn, day) if requested is None else requested
    dn = done_on(conn, day) if done is None else done
    pf = pending_fact_on(conn, day) if pending_fact is None else pending_fact
    ppl = people_on(conn, day) if people is None else people
    limit = limit_for(conn, day)
    return {
        "requested": req, "done": dn, "pending_fact": pf, "people": ppl,
        "limit": limit,
        "available": max(0, limit - req) if limit is not None else None,
        "over": max(0, req - limit) if limit is not None else 0,
        "pct_done": round(dn * 100 / req) if req > 0 else None,
        "pct_fill": round(req * 100 / limit) if limit else None,
    }


def summary_for_ids(conn, day: date, ids: set[int] | None) -> dict:
    """volume_summary of the admin day screens («День», «Распред», «Распределение»). None — the whole team;
    a set — the viewer's sphere: requested/done/pending_fact/pct_done are the sphere's, limit/available/over
    stay the team's, plus team_requested/team_done for reference («вся команда: 420 / 500»)."""
    if ids is None:
        return day_summary(conn, day)
    if not ids:
        s = day_summary(conn, day, requested=0, done=0, pending_fact=0, people=0)
    else:
        ph = ",".join("?" * len(ids))
        args = (day.isoformat(), *sorted(ids))
        req = conn.execute(
            f"SELECT COALESCE(SUM(volume), 0) FROM shifts WHERE shift_date = ? AND status IN {BUSY} AND user_id IN ({ph})",
            args).fetchone()[0]
        req += conn.execute(
            f"SELECT COALESCE(SUM(volume), 0) FROM limit_requests WHERE shift_date = ? AND status = 'pending' AND user_id IN ({ph})",
            args).fetchone()[0]
        dn = conn.execute(
            f"SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE shift_date = ? AND training = 0 "
            f"AND report_state IN {ACCEPTED} AND user_id IN ({ph})", args).fetchone()[0]
        pf = conn.execute(
            "SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE shift_date = ? AND training = 0 "
            f"AND report_state = 'pending_review' AND user_id IN ({ph})", args).fetchone()[0]
        ppl = conn.execute(
            f"SELECT COUNT(*) FROM shifts WHERE shift_date = ? AND status IN {BUSY} AND user_id IN ({ph})",
            args).fetchone()[0]
        s = day_summary(conn, day, requested=req, done=dn, pending_fact=pf, people=ppl)
    s["team_requested"] = reserved_on(conn, day)
    s["team_done"] = done_on(conn, day)
    return s


def approved_exception(conn, user_id: int, day: date) -> dict | None:
    row = conn.execute(
        "SELECT * FROM limit_requests WHERE user_id = ? AND shift_date = ? AND status = 'approved' "
        "AND used_at IS NULL", (user_id, day.isoformat())
    ).fetchone()
    return dict(row) if row else None


def check_team_limit(conn, user: dict, day: date, volume: int, exclude_shift_id: int | None = None) -> dict | None:
    """Called INSIDE the caller's transaction (create/edit/restore). Returns the approved exception the
    booking consumes (the caller marks it used after the INSERT), or None. Raises 409 limit_full when the
    day is full and the person has no exception of their own."""
    limit = limit_for(conn, day)
    if limit is None:
        return None
    exception = approved_exception(conn, user["id"], day)
    if exception is not None:
        return exception
    reserved = reserved_on(conn, day)
    if exclude_shift_id is not None:
        old = conn.execute("SELECT volume FROM shifts WHERE id = ?", (exclude_shift_id,)).fetchone()
        reserved -= old[0] if old else 0
    if reserved + volume > limit:
        raise ServiceError("Лимит команды на этот день заполнен — запросите индивидуальное разрешение",
                           409, "limit_full")
    return None


def consume_exception(conn, exception: dict, shift_id: int, actor_tg: int, key: str) -> None:
    stamp = now_iso()
    conn.execute("UPDATE limit_requests SET used_at = ?, used_shift_id = ? WHERE id = ?",
                 (stamp, shift_id, exception["id"]))
    log_event(conn, user_id=exception["user_id"], actor_id=actor_tg, event_type="LIMIT_EXCEPTION_USED",
              key=f"{key}:lim", shift_id=shift_id, new={"request": exception["id"], "volume": exception["volume"]})


# ---------------------------------------------------------------- the week picture for «График»

def public_request(r: dict | None) -> dict | None:
    if r is None:
        return None
    return {"id": r["id"], "date": r["shift_date"], "volume": r["volume"], "comment": r["comment"],
            "status": r["status"], "created_at": r["created_at"], "decided_at": r["decided_at"],
            "decision_reason": r["decision_reason"], "expires_at": r["expires_at"],
            "point": r.get("point"),
            "used": r["used_at"] is not None}


def _state(limit: int, reserved: int, fact: int, req: dict | None) -> str:
    if req is not None:
        if req["status"] == "pending":
            return "requested"
        if req["status"] == "approved" and req["used_at"] is None:
            return "allowed"
        if req["status"] == "rejected":
            return "rejected"
    if fact >= limit:
        return "done"
    available = max(0, limit - reserved)
    if available == 0:
        return "full"
    if available <= limit * LOW_SHARE:
        return "low"
    return "open"


def week_limits(conn, user: dict, days: list[date]) -> dict:
    """The limits block of the week view. Numbers are hidden from plain employees when the visibility
    toggle is off (states stay); staff always see everything. «Сделано» and «Запросили» are separate.

    11.12: the personal «Показывать объём прошлых дней» toggle (users.limits_history) lets THIS person see the
    day's limit and accepted fact even when the global visibility is off — the schedule draws past days as
    «Сделано X из Y». The reserve/available numbers stay governed by the global toggle; booking is untouched."""
    s = app_settings.get_all(conn)
    staff = perms.is_staff(user)
    enabled = bool(s["team_limits_enabled"])
    # 19.12 (ТЗ индикации): staff see the day's figures even with the limits system off — «Сделано / Запрошено · %»
    # without the limit line; a plain employee with the system off sees nothing, as before
    if not enabled and not staff:
        return {"enabled": False}
    show = bool(s["team_limits_show_remaining"]) or staff
    history = bool(user.get("limits_history"))
    figures = show or history  # limit + done are visible to a history person regardless of the global toggle
    # 25.12 (ТЗ «Пешеходы» №12): точка в заявке сверх лимита обязательна, когда включена настройка
    point_required = bool(s["limit_request_point"])
    first, last = days[0].isoformat(), days[-1].isoformat()
    done = conn.execute(
        f"SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE shift_date BETWEEN ? AND ? AND training = 0 "
        f"AND report_state IN {ACCEPTED}", (first, last)
    ).fetchone()[0]
    requested = conn.execute(
        f"SELECT COALESCE(SUM(volume), 0) FROM shifts WHERE shift_date BETWEEN ? AND ? AND status IN {BUSY}",
        (first, last)
    ).fetchone()[0] + conn.execute(
        "SELECT COALESCE(SUM(volume), 0) FROM limit_requests WHERE shift_date BETWEEN ? AND ? AND status = 'pending'",
        (first, last)
    ).fetchone()[0]
    week_limit = sum(limit_for(conn, d) or 0 for d in days)
    mine: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT * FROM limit_requests WHERE user_id = ? AND shift_date BETWEEN ? AND ? ORDER BY id DESC",
        (user["id"], first, last)
    ):
        mine.setdefault(r["shift_date"], dict(r))  # the latest request of the date
    out = []
    for d in days:
        iso = d.isoformat()
        limit = (limit_for(conn, d) or 0) if enabled else 0
        reserved = reserved_on(conn, d)
        fact = done_on(conn, d)
        pf = pending_fact_on(conn, d)
        req = mine.get(iso)
        out.append({
            "date": iso, "weekday": d.weekday(),
            "limit": limit if (figures and enabled) else None,
            # 19.12 (ТЗ индикации): the history toggle gives the FULL indication (requested included),
            # like a manager's — acceptance §4 of the TZ
            "reserved": reserved if figures else None,
            "available": max(0, limit - reserved) if (figures and enabled) else None,
            "done": fact if figures else None,
            "over": max(0, reserved - limit) if (staff and enabled) else None,
            # 19.12 (ТЗ индикации): the percentages and the waiting fact come from the server — the client
            # does not recalculate them; visibility follows the same rules as the figures themselves
            "pct_done": round(fact * 100 / reserved) if (figures and reserved > 0) else None,
            "pct_fill": round(reserved * 100 / limit) if (figures and enabled and limit > 0) else None,
            "pending_fact": pf if figures else None,
            "people": people_on(conn, d) if figures else None,
            "state": _state(limit, reserved, fact, req) if enabled else "open",
            # 19.12 (ТЗ улучшения §7.3): качественная шкала заполненности объёма — видна и когда цифры скрыты,
            # чтобы у сотрудника была осмысленная индикация («мало/средний/много объёма», «лимит»), а не голое «Мало мест».
            "fill_level": (("full" if reserved >= limit else "high" if reserved >= limit * 0.7
                            else "mid" if reserved >= limit * 0.35 else "low")
                           if (enabled and limit > 0) else None),
            "my_request": public_request(req),
            "point_required": point_required,
        })
    return {"enabled": enabled, "show_numbers": show, "is_staff": staff, "show_history": history,
            "point_required": point_required,
            "week": {"done": done if show else None, "requested": requested if show else None,
                     "limit": week_limit if (show and enabled) else None,
                     "pct_done": round(done * 100 / requested) if (show and requested > 0) else None},
            "days": out}


# ---------------------------------------------------------------- the requests

def create_request(conn, user: dict, day: date, volume: int, comment: str | None, key: str,
                   point: str | None = None) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM event_logs WHERE idempotency_key = ?", (key,)).fetchone()
            made = (row["new_value"] or "{}") if row else "{}"
            import json

            rid = json.loads(made).get("request")
            existing = conn.execute("SELECT * FROM limit_requests WHERE id = ?", (rid,)).fetchone() if rid else None
            return (dict(existing) if existing else None), False
        user = _fresh_actor(conn, user)
        if user["status"] != "approved" or user["account_state"] == "blocked":
            raise ServiceError("Сотрудник не найден или заблокирован", 404, "not_found")
        svc.require_working(user)
        svc._require_bookable(day, today_local())
        if limit_for(conn, day) is None:
            raise ServiceError("Лимиты команды выключены", 409, "limits_off")
        if isinstance(volume, bool) or not isinstance(volume, int) or not 1 <= volume <= svc.MAX_VOLUME:
            raise ServiceError(f"Объём — от 1 до {svc.MAX_VOLUME}", 422, "bad_volume")
        comment = " ".join((comment or "").split())[:COMMENT_MAX] or None
        # 25.12 (ТЗ «Пешеходы» №12): точка обязательна, когда включена настройка; выключена — точка не участвует
        s = app_settings.get_all(conn)
        point = " ".join((point or "").split())[:svc.MAX_LOCATION] or None if s["limit_request_point"] else None
        if s["limit_request_point"] and point is None:
            raise ServiceError("Укажите точку", 422, "point_required")
        if conn.execute("SELECT 1 FROM limit_requests WHERE user_id = ? AND shift_date = ? AND status = 'pending'",
                        (user["id"], day.isoformat())).fetchone():
            raise ServiceError("На эту дату уже есть запрос на рассмотрении", 409, "already_pending")
        cur = conn.execute(
            """INSERT INTO limit_requests (user_id, shift_date, volume, comment, point, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?)""",
            (user["id"], day.isoformat(), volume, comment, point, now_iso()))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="LIMIT_REQUESTED", key=key,
                  new={"request": cur.lastrowid, "date": day.isoformat(), "volume": volume, "comment": comment,
                       "point": point})
    return dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (cur.lastrowid,)).fetchone()), True


def cancel_request(conn, user: dict, request_id: int, key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()), False
        row = conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None or row["user_id"] != user["id"]:
            raise ServiceError("Запрос не найден", 404, "not_found")
        if row["status"] != "pending":
            return dict(row), False
        conn.execute("UPDATE limit_requests SET status = 'cancelled', decided_at = ? WHERE id = ? AND status = 'pending'",
                     (now_iso(), request_id))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="LIMIT_REQUEST_CANCELLED",
                  key=key, new={"request": request_id})
    return dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()), True


def decide(conn, actor: dict, request_id: int, approve: bool, reason: str | None, key: str) -> tuple[dict, bool]:
    """Owner/admin (or a personal settings grant) — по всей команде; тренер/инструктор сети сотрудника —
    по своим людям (19.12, просьба владельца: запрос сверх лимита уходит руководителю сети). Одобрение
    одноразовое и истекает в конце даты. 25.12 (ТЗ «Пешеходы» №12): держатель личного права «График смен»
    получает заявку и решает её по всей команде — маршрут, счётчики и кнопки бота уже пускают его."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()), False
        actor = _fresh_actor(conn, actor)
        row = conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise ServiceError("Запрос не найден", 404, "not_found")
        requester = svc.get_user(conn, row["user_id"])
        if not (perms.can(actor, "settings") or perms.can(actor, "schedule", requester)):
            raise ServiceError("Решает владелец, администратор или руководитель сети сотрудника", 403, "forbidden")
        if row["status"] != "pending":
            return dict(row), False
        reason = " ".join((reason or "").split())[:COMMENT_MAX] or None
        expires = None
        if approve:
            expires = datetime.combine(date.fromisoformat(row["shift_date"]), time(23, 59),
                                       tzinfo=settings.tz).isoformat(timespec="seconds")
        conn.execute(
            """UPDATE limit_requests SET status = ?, decided_by = ?, decided_at = ?, decision_reason = ?, expires_at = ?
               WHERE id = ? AND status = 'pending'""",
            ("approved" if approve else "rejected", actor["telegram_id"], now_iso(), reason, expires, request_id))
        log_event(conn, user_id=row["user_id"], actor_id=actor["telegram_id"], event_type="LIMIT_REQUEST_DECIDED",
                  key=key, new={"request": request_id, "approve": approve, "reason": reason, "expires_at": expires})
    return dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (request_id,)).fetchone()), True


def expire_approved(conn, now: datetime | None = None) -> list[dict]:
    """The scheduler tick: approved but unused exceptions past their date become «expired» (once)."""
    stamp = (now or datetime.now(settings.tz)).isoformat(timespec="seconds")
    out = []
    with transaction(conn):
        for row in conn.execute(
            "SELECT * FROM limit_requests WHERE status = 'approved' AND used_at IS NULL AND expires_at < ?", (stamp,)
        ).fetchall():
            conn.execute("UPDATE limit_requests SET status = 'expired' WHERE id = ? AND status = 'approved'",
                         (row["id"],))
            log_event(conn, user_id=row["user_id"], actor_id=0, event_type="LIMIT_REQUEST_EXPIRED",
                      key=svc.new_key(), new={"request": row["id"]})
            out.append(dict(row))
    return out


def list_requests(conn, status: str | None = None, user_id: int | None = None,
                  ids: set[int] | None = None) -> list[dict]:
    sql = ("SELECT r.*, u.first_name, u.last_name, u.username, u.telegram_id FROM limit_requests r "
           "JOIN users u ON u.id = r.user_id")
    where, params = [], []
    if status:
        where.append("r.status = ?")
        params.append(status)
    if user_id is not None:
        where.append("r.user_id = ?")
        params.append(user_id)
    if ids is not None:
        if not ids:
            return []
        ph = ",".join("?" for _ in ids)
        where.append(f"r.user_id IN ({ph})")
        params.extend(sorted(ids))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY r.id DESC LIMIT 500"
    return [dict(r) for r in conn.execute(sql, params)]
