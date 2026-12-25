"""«Замеры» — intermediate results a supervisor takes from screenshots (ТЗ «Пешеходы» №10, §23 п. 10–11).

A manager loads a screenshot of a person's intermediate result; the bot recognizes «name → units» with the
same OCR the payout wizard and the career screenshots use, matches it to the person's shift of that day and
pre-fills a draft card: hours since the shift start (shift 14:00 → screenshot 16:00 → 2 h), units per hour
(20 units → 10 uph) and the growth over the previous confirmed measurement of the same shift (10 → 20 → 27:
+10, +10, +7, the result is 27, not 57). Nothing is recorded until the loader confirms (§23: сомнительное
распознавание подтверждает загрузивший) — a doubtful recognition (the name is not found or ambiguous, there
is no shift, the moment is before the shift start, the value is below the previous one) only returns the
draft with the reasons on it. A manual correction makes a NEW row (supersedes_id), the old one stays in the
history as `corrected`. A measurement is not a shift report: fact_volume, payouts and the schedule of the
shifts are untouched. Drafts live in the same table (status `draft`) and are cleaned after 24 h.
"""

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta

from . import day_actual, events, media, ocr, reports
from . import permissions as perms
from . import services as svc
from .config import settings
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, now_local

DRAFT_TTL = timedelta(hours=24)  # a draft nobody confirmed is cleaned by the next upload or day list
MAX_NOTE = 500
KINDS = ("cumulative", "increment")
MEASURED_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
# why the recognition is doubtful — the draft waits for a human either way (§23 п. 10)
REASONS = {
    "no_units": "Число на скриншоте не разобрано",
    "name_not_found": "Имя со скриншота не нашлось в команде",
    "name_ambiguous": "Имя со скриншота подходит нескольким людям",
    "no_shift": "У человека нет смены на этот день",
    "before_start": "Время замера раньше начала смены",
    "lower_than_prev": "Меньше предыдущего замера — исправление или другая смена?",
}


def parse_measured(value: str | None) -> datetime:
    """`measured_at` from the app («2026-12-25T16:00» or with seconds); absent — now."""
    if not value:
        return now_local()
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ServiceError("Некорректное время замера", 422, "bad_time") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=settings.tz)
    if dt > now_local() + timedelta(minutes=10):
        raise ServiceError("Время замера не может быть в будущем", 422, "bad_time")
    return dt


def _shift_of(conn: sqlite3.Connection, user_id: int | None, measured: datetime, shift_id: int | None) -> dict | None:
    """The shift behind the measurement: the explicit one, or the person's held shift of that day whose start
    is not after the moment (the last such — a person works one shift a day, but the day may be re-booked)."""
    if shift_id is not None:
        shift = svc.get_shift(conn, shift_id)
        if shift is None or (user_id is not None and shift["user_id"] != user_id):
            raise ServiceError("Смена не найдена у этого сотрудника", 404, "not_found")
        return shift
    if user_id is None:
        return None
    rows = [dict(r) for r in conn.execute(
        f"""SELECT * FROM shifts WHERE user_id = ? AND shift_date = ? AND status IN {svc.ACTIVE}
            AND start_time IS NOT NULL ORDER BY start_time DESC""", (user_id, measured.date().isoformat()))]
    for shift in rows:
        if reports.shift_start(shift) <= measured:
            return shift
    return rows[0] if rows else None


def _event_of(conn: sqlite3.Connection, measured: datetime) -> dict | None:
    """The team event running at the moment (visibility != hidden): the measurement is shown next to its
    statistics. A company-wide one (network_id IS NULL) wins over a network's."""
    stamp = measured.isoformat(timespec="seconds")
    rows = [dict(r) for r in conn.execute(
        """SELECT * FROM events WHERE status = 'active' AND deleted_at IS NULL AND visibility != 'hidden'
           AND starts_at <= ? AND ends_at >= ? ORDER BY (network_id IS NULL) DESC, id DESC""", (stamp, stamp))]
    return rows[0] if rows else None


def _prev_before(conn: sqlite3.Connection, user_id: int, check: dict) -> dict | None:
    """The confirmed measurement of the same shift taken before this one (chains of `increment` walk it)."""
    rows = [dict(r) for r in conn.execute(
        """SELECT * FROM work_checks WHERE user_id = ? AND shift_id IS ? AND status = 'confirmed'
           AND (COALESCE(measured_at, '') < COALESCE(?, '')
                OR (COALESCE(measured_at, '') = COALESCE(?, '') AND id < ?))
           ORDER BY COALESCE(measured_at, '') DESC, id DESC LIMIT 1""",
        (user_id, check["shift_id"], check["measured_at"], check["measured_at"], check["id"]))]
    return rows[0] if rows else None


def _total(conn: sqlite3.Connection, user_id: int, check: dict) -> int | None:
    """The cumulative result a check carries: for an `increment` row — the previous total plus the delta."""
    if check["kind"] == "cumulative":
        return check["units"]
    prev = _prev_before(conn, user_id, check)
    prev_total = _total(conn, user_id, prev) if prev is not None else 0
    return None if check["units"] is None else (prev_total or 0) + check["units"]


def _prev_confirmed(conn: sqlite3.Connection, user_id: int, shift_id: int | None) -> dict | None:
    """The latest confirmed measurement of this shift — growth counts against its total."""
    rows = [dict(r) for r in conn.execute(
        """SELECT * FROM work_checks WHERE user_id = ? AND shift_id IS ? AND status = 'confirmed'
           ORDER BY COALESCE(measured_at, '') DESC, id DESC LIMIT 1""", (user_id, shift_id))]
    return rows[0] if rows else None


def _clean(conn: sqlite3.Connection) -> None:
    cutoff = (now_local() - DRAFT_TTL).isoformat(timespec="seconds")
    conn.execute("DELETE FROM work_checks WHERE status = 'draft' AND created_at < ?", (cutoff,))


def _pick_row(rows: list[dict], user_id: int | None) -> tuple[dict | None, list[str]]:
    """The recognized row to pre-fill the draft with, and the reasons it is doubtful."""
    reasons: list[str] = []
    matched = [r for r in rows if r["matched"]]
    if user_id is not None:  # the loader named the person — trust them, take their row (or the first one)
        row = next((r for r in rows if r["user_id"] == user_id), rows[0] if rows else None)
        return row, reasons
    if len(rows) == 1:
        row = rows[0]
    elif len(matched) == 1:
        row = matched[0]
    elif len(matched) > 1:
        return None, ["name_ambiguous"]
    else:  # several unrecognized rows: either one ambiguous surname or nothing found at all
        return None, ["name_ambiguous" if any(r.get("ambiguous") for r in rows) or len(rows) > 1 else "name_not_found"]
    if not row["matched"]:
        reasons.append("name_ambiguous" if row.get("ambiguous") else "name_not_found")
    return row, reasons


def _prepare(conn: sqlite3.Connection, user_id: int, shift: dict | None, units: int | None, kind: str,
             measured: datetime) -> dict:
    """hours (since the shift start), uph and the growth — the same math for a draft and a confirmation."""
    out: dict = {"hours": None, "uph": None, "growth": None, "total": units, "reasons": []}
    if shift is None or not shift.get("start_time"):
        # смены нет вовсе (или записана без времени — «время уточняется»): часы честно не считаем
        out["reasons"].append("no_shift")
    else:
        start = reports.shift_start(shift)
        if measured < start:
            out["reasons"].append("before_start")
        else:
            hours = (measured - start).total_seconds() / 3600
            out["hours"] = round(hours, 2) if hours > 0 else None
            if out["hours"] and units is not None:
                out["uph"] = round(units / out["hours"], 2)
    prev = _prev_confirmed(conn, user_id, shift["id"] if shift else None)
    prev_total = _total(conn, user_id, prev) if prev is not None else 0
    if kind == "cumulative":
        if units is None:
            out["reasons"].append("no_units")
        elif units >= (prev_total or 0):  # первый замер смены: прирост = весь распознанный объём (10 → +10)
            out["growth"] = units - (prev_total or 0)
        else:
            out["reasons"].append("lower_than_prev")  # исправление или другая смена — решает загрузивший
        out["total"] = units
    else:  # the screenshot shows the delta itself: the total is the previous total plus it
        out["growth"] = units
        out["total"] = (prev_total or 0) + units if units is not None else None
        if units is None:
            out["reasons"].append("no_units")
    return out


def public_check(conn: sqlite3.Connection, check: dict) -> dict:
    """One row for the app: the totals and, for a draft, «what was recognized»."""
    raw: dict = {}
    if check.get("ocr_raw"):
        try:
            raw = json.loads(check["ocr_raw"])
        except ValueError:
            raw = {}
    user = svc.get_user(conn, check["user_id"]) if check["user_id"] else None
    reasons = [r for r in (raw.get("reasons") or []) if r in REASONS] if check["status"] == "draft" else []
    total = _total(conn, check["user_id"], check) if check["status"] in ("confirmed", "corrected") else raw.get("total")
    return {
        "id": check["id"],
        "user_id": check["user_id"],
        "user_name": svc.full_name(user) if user else raw.get("ocr_name"),
        "shift_id": check["shift_id"],
        "point": check["point"],
        "kind": check["kind"],
        "units": check["units"],
        "total": total,
        "growth": check["growth"],
        "hours": check["hours"],
        "uph": check["uph"],
        "plan_units": check["plan_units"],
        "issued_team": check["issued_team"],
        "done_team": check["done_team"],
        "event_id": check["event_id"],
        "note": check["note"],
        "status": check["status"],
        "supersedes_id": check["supersedes_id"],
        "measured_at": check["measured_at"],
        "created_at": check["created_at"],
        "confirmed_at": check["confirmed_at"],
        "photo_url": media.photo_url(check["id"], kind="workcheck") if check["photo_media_id"] else None,
        "reasons": reasons,
        "reason_texts": [REASONS[r] for r in reasons],
        "ocr_name": raw.get("ocr_name"),
        "ocr_rows": raw.get("rows") or [],
    }


# ---------------------------------------------------------------- the upload → draft → confirm flow


async def upload(conn: sqlite3.Connection, actor: dict, data: bytes, mime: str, file_id: str,
                 user_id: int | None = None, shift_id: int | None = None, measured_at: str | None = None,
                 confirm: bool = False) -> dict:
    """The screenshot → a draft row (status draft) with the recognition and the math on it. A doubtful
    recognition writes the draft only — nothing is recorded until POST /{id}/confirm (§23 п. 10)."""
    measured = parse_measured(measured_at)
    target = svc.get_user(conn, user_id) if user_id is not None else None
    if user_id is not None and target is None:
        raise ServiceError("Пользователь не найден", 404, "not_found")
    if user_id is not None and not perms.can(actor, "work_checks", target):
        raise ServiceError("Недостаточно прав", 403, "forbidden")
    photo_hash = hashlib.sha256(data).hexdigest()
    with transaction(conn):
        _clean(conn)
        day = measured.date().isoformat()
        dup = conn.execute(
            """SELECT id FROM work_checks WHERE photo_hash = ? AND status IN ('draft','confirmed') AND (
                 shift_id = ? OR (user_id IS ? AND substr(COALESCE(measured_at, ?), 1, 10) = ?)
                 OR (user_id IS NULL AND created_by = ? AND substr(created_at, 1, 10) = ?)) LIMIT 1""",
            (photo_hash, shift_id if shift_id is not None else -1, user_id, day, day,
             actor["telegram_id"], day)).fetchone()
        if dup:
            raise ServiceError("Этот скриншот уже загружен по этой смене", 409, "duplicate")
    out = await ocr.parse_workcheck_photo(conn, data, mime, target["network_id"] if target else None,
                                          actor["id"], confirm)
    rows = out["rows"]
    row, reasons = _pick_row(rows, user_id)
    units = row["value"] if row else None
    picked = user_id or (row["user_id"] if row else None)
    if picked is not None and picked != user_id and not perms.can(actor, "work_checks", svc.get_user(conn, picked)):
        raise ServiceError("Недостаточно прав", 403, "forbidden")
    if picked is None:
        reasons.append("name_not_found")
    shift = _shift_of(conn, picked, measured, shift_id)
    prep = _prepare(conn, picked, shift, units, "cumulative", measured) if picked is not None else {
        "hours": None, "uph": None, "growth": None, "total": units, "reasons": ["no_shift"] if shift is None else []}
    reasons = list(dict.fromkeys(reasons + prep["reasons"]))
    event = _event_of(conn, measured)
    raw = {
        "rows": [{k: r.get(k) for k in ("text", "matched", "user_id", "value", "alternatives")} for r in rows],
        "dropped": out["dropped"],
        "ocr_name": row["text"] if row else None,
        "ocr_value": units,
        "total": prep["total"],
        "reasons": reasons,
    }
    with transaction(conn):
        _clean(conn)
        cur = conn.execute(
            """INSERT INTO work_checks (user_id, shift_id, point, photo_media_id, photo_hash, ocr_raw, kind, units,
                                        measured_at, growth, hours, uph, plan_units, event_id, status, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, 'cumulative', ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
            (picked, shift["id"] if shift else None, shift["location"] if shift else None, file_id, photo_hash,
             json.dumps(raw, ensure_ascii=False), units, measured.isoformat(timespec="seconds"), prep["growth"],
             prep["hours"], prep["uph"], shift["volume"] if shift else None, event["id"] if event else None,
             actor["telegram_id"], now_iso()))
        check = dict(conn.execute("SELECT * FROM work_checks WHERE id = ?", (cur.lastrowid,)).fetchone())
    return {"check": public_check(conn, check), "ocr_budget": out.get("ocr_budget")}


def confirm(conn: sqlite3.Connection, actor: dict, check_id: int, user_id: int | None, units: int | None,
            kind: str | None, note: str | None, key: str) -> dict:
    """The loader confirms the draft: from here the measurement counts — the day totals, the growth and the
    history are computed from confirmed rows only. hours/uph/growth are re-derived from the shift and the
    previous confirmed measurement, so a correction of the person or the number stays consistent."""
    _check_key(key)
    if kind is not None and kind not in KINDS:
        raise ServiceError("Вид замера: накопительный или прирост", 422, "bad_kind")
    if units is not None and (isinstance(units, bool) or not isinstance(units, int) or not 0 <= units <= svc.MAX_VOLUME):
        raise ServiceError("Единицы — целое число от 0", 422, "bad_units")
    note = (note or "").strip()[:MAX_NOTE] or None
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM work_checks WHERE id = ?", (check_id,)).fetchone()
            return {"check": public_check(conn, dict(row)) if row else None, "changed": False}
        actor = _fresh_actor(conn, actor)
        check = conn.execute("SELECT * FROM work_checks WHERE id = ?", (check_id,)).fetchone()
        if check is None:
            raise ServiceError("Замер не найден", 404, "not_found")
        check = dict(check)
        if check["status"] != "draft":
            raise ServiceError("Этот замер уже записан — правка делается новой строкой", 409, "already_confirmed")
        user_id = user_id or check["user_id"]
        target = svc.get_user(conn, user_id) if user_id else None
        if target is None:
            raise ServiceError("Укажите сотрудника — имя со скриншота не распознано", 422, "user_required")
        if not perms.can(actor, "work_checks", target):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        measured = parse_measured(check["measured_at"])
        shift = _shift_of(conn, user_id, measured, check["shift_id"])
        units = check["units"] if units is None else units
        kind = kind or check["kind"] or "cumulative"
        prep = _prepare(conn, user_id, shift, units, kind, measured)
        event = _event_of(conn, measured)
        day = day_actual.get(conn, measured.date())
        conn.execute(
            """UPDATE work_checks SET user_id = ?, shift_id = ?, point = ?, kind = ?, units = ?, growth = ?,
                                      hours = ?, uph = ?, plan_units = ?, issued_team = ?, done_team = ?,
                                      event_id = COALESCE(?, event_id), note = ?, status = 'confirmed',
                                      confirmed_at = ?
               WHERE id = ?""",
            (user_id, shift["id"] if shift else None, shift["location"] if shift else None, kind, units,
             prep["growth"], prep["hours"], prep["uph"], shift["volume"] if shift else None,
             day["plan"] if day else None, day["actual"] if day else None,
             event["id"] if event else None, note, now_iso(), check_id))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="WORKCHECK_CONFIRMED", key=key,
                  new={"units": units, "kind": kind, "growth": prep["growth"],
                       "shift_id": shift["id"] if shift else None},
                  description=measured.date().isoformat())
        check = dict(conn.execute("SELECT * FROM work_checks WHERE id = ?", (check_id,)).fetchone())
    return {"check": public_check(conn, check), "changed": True}


def correct(conn: sqlite3.Connection, actor: dict, check_id: int, units: int, kind: str | None,
            note: str | None, key: str) -> dict:
    """§23 п. 10: правка — новой записью в истории замеров; старая строка остаётся со статусом corrected."""
    _check_key(key)
    if isinstance(units, bool) or not isinstance(units, int) or not 0 <= units <= svc.MAX_VOLUME:
        raise ServiceError("Единицы — целое число от 0", 422, "bad_units")
    if kind is not None and kind not in KINDS:
        raise ServiceError("Вид замера: накопительный или прирост", 422, "bad_kind")
    note = (note or "").strip()[:MAX_NOTE] or None
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM work_checks WHERE supersedes_id = ? ORDER BY id DESC", (check_id,)).fetchone()
            return {"check": public_check(conn, dict(row)) if row else None, "changed": False}
        actor = _fresh_actor(conn, actor)
        old = conn.execute("SELECT * FROM work_checks WHERE id = ?", (check_id,)).fetchone()
        if old is None:
            raise ServiceError("Замер не найден", 404, "not_found")
        old = dict(old)
        if old["status"] != "confirmed":
            raise ServiceError("Править можно только записанный замер", 409, "not_confirmed")
        if not perms.can(actor, "work_checks", svc.get_user(conn, old["user_id"])):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        measured = parse_measured(old["measured_at"])
        shift = svc.get_shift(conn, old["shift_id"]) if old["shift_id"] else None
        event = _event_of(conn, measured)
        day = day_actual.get(conn, measured.date())
        final_kind = kind or old["kind"]
        cur = conn.execute(
            """INSERT INTO work_checks (user_id, shift_id, point, photo_media_id, photo_hash, ocr_raw, kind, units,
                                        measured_at, hours, plan_units, issued_team, done_team, event_id, note,
                                        status, created_by, supersedes_id, created_at, confirmed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?)""",
            (old["user_id"], old["shift_id"], old["point"], old["photo_media_id"], old["photo_hash"], old["ocr_raw"],
             final_kind, units, old["measured_at"], old["hours"], old["plan_units"],
             day["plan"] if day else None, day["actual"] if day else None,
             event["id"] if event else old["event_id"], note or old["note"],
             actor["telegram_id"], check_id, now_iso(), now_iso()))
        new_id = cur.lastrowid
        conn.execute("UPDATE work_checks SET status = 'corrected' WHERE id = ?", (check_id,))
        new = dict(conn.execute("SELECT * FROM work_checks WHERE id = ?", (new_id,)).fetchone())
        prev = _prev_before(conn, old["user_id"], new)
        total = _total(conn, old["user_id"], new)
        growth = None
        if final_kind == "cumulative":
            prev_total = _total(conn, old["user_id"], prev) if prev is not None else 0
            if prev_total is not None and total is not None and total >= prev_total:
                growth = total - prev_total  # первый замер смены: прирост = весь объём
        uph = round(total / old["hours"], 2) if old["hours"] and total is not None and old["hours"] > 0 else None
        conn.execute("UPDATE work_checks SET growth = ?, uph = ? WHERE id = ?", (growth, uph, new_id))
        log_event(conn, user_id=old["user_id"], actor_id=actor["telegram_id"], event_type="WORKCHECK_CORRECTED",
                  key=key, old={"units": old["units"]}, new={"units": units, "supersedes_id": check_id},
                  description=old["measured_at"] or "")
        new = dict(conn.execute("SELECT * FROM work_checks WHERE id = ?", (new_id,)).fetchone())
    return {"check": public_check(conn, new), "changed": True}


def discard(conn: sqlite3.Connection, actor: dict, check_id: int, key: str) -> dict:
    """A draft nobody wants is removed at once (a confirmed row is history — it goes through correct)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return {"changed": False}
        actor = _fresh_actor(conn, actor)
        check = conn.execute("SELECT * FROM work_checks WHERE id = ?", (check_id,)).fetchone()
        if check is None:
            raise ServiceError("Замер не найден", 404, "not_found")
        check = dict(check)
        target = svc.get_user(conn, check["user_id"]) if check["user_id"] else None
        if not perms.can(actor, "work_checks", target) and check["created_by"] != actor["telegram_id"]:
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if check["status"] != "draft":
            raise ServiceError("Черновик уже подтверждён", 409, "already_confirmed")
        conn.execute("DELETE FROM work_checks WHERE id = ?", (check_id,))
        log_event(conn, user_id=check["user_id"], actor_id=actor["telegram_id"], event_type="WORKCHECK_DISCARDED",
                  key=key, old={"units": check["units"]}, description=check["measured_at"] or "")
    return {"changed": True}


# ---------------------------------------------------------------- reads


def day_list(conn: sqlite3.Connection, day, allowed_ids: set[int] | None, user_id: int | None = None) -> dict:
    """Замеры за день + текущая статистика по людям: итог, прирост, ед/час, % запроса; командный результат —
    из day_actuals (Σ сделано ÷ выдано). Черновики возвращаются рядом — их подтверждение ещё впереди."""
    _clean(conn)
    where, args = ["substr(COALESCE(measured_at, created_at), 1, 10) = ?"], [day.isoformat()]
    if user_id is not None:
        where.append("user_id = ?")
        args.append(user_id)
    if allowed_ids is not None:
        if not allowed_ids:
            where.append("0")
        else:
            marks = ",".join("?" * len(allowed_ids))
            where.append(f"(user_id IN ({marks}) OR (user_id IS NULL AND created_by IN "
                         f"(SELECT telegram_id FROM users WHERE id IN ({marks}))))")
            args += [*allowed_ids, *allowed_ids]
    checks = [dict(r) for r in conn.execute(
        f"SELECT * FROM work_checks WHERE {' AND '.join(where)} ORDER BY measured_at, id", args)]
    people: dict[int, dict] = {}
    for check in checks:
        if check["status"] != "confirmed" or check["user_id"] is None:
            continue  # corrected rows are the superseded old values — they don't count into the day
        total = _total(conn, check["user_id"], check)
        slot = people.setdefault(check["user_id"], {"user_id": check["user_id"], "total": None, "growth": 0,
                                                    "hours": None, "uph": None, "plan_units": None, "checks": 0})
        slot["checks"] += 1
        if total is not None:
            slot["total"], slot["hours"], slot["uph"] = total, check["hours"], check["uph"]
        slot["growth"] += check["growth"] or 0
        slot["plan_units"] = check["plan_units"] or slot["plan_units"]
    for uid, slot in people.items():
        user = svc.get_user(conn, uid)
        slot["user_name"] = svc.full_name(user) if user else None
        slot["pct_request"] = (round(slot["total"] * 100 / slot["plan_units"])
                               if slot["total"] is not None and slot["plan_units"] else None)
    actual = day_actual.get(conn, day)
    team = None
    if actual:
        team = {"plan": actual["plan"], "actual": actual["actual"], "met": bool(actual["met"]),
                "pct": round(actual["actual"] * 100 / actual["plan"]) if actual["plan"] else None}
    return {"day": day.isoformat(), "items": [public_check(conn, c) for c in checks],
            "people": sorted(people.values(), key=lambda s: -(s["total"] or 0)), "team": team}


def history(conn: sqlite3.Connection, user_id: int, limit: int = 100) -> dict:
    """Вся история замеров человека (confirmed + corrected) — новыми сверху."""
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM work_checks WHERE user_id = ? AND status IN ('confirmed','corrected') "
        "ORDER BY COALESCE(measured_at, '') DESC, id DESC LIMIT ?", (user_id, limit))]
    return {"items": [public_check(conn, r) for r in rows]}


def event_checks(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    """Confirmed measurements tied to the event — shown next to its statistics."""
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM work_checks WHERE event_id = ? AND status = 'confirmed' ORDER BY measured_at, id", (event_id,))]
    return [public_check(conn, r) for r in rows]
