"""09.12: аналитика сотрудников — считается из смен, отчётов и журнала финансов, без параллельного учёта.

Достоверность важнее количества: отсутствующие и некорректные данные помечаются, а не выдумываются.
% выполнения = сумма подтверждённого факта / сумма запроса (не среднее процентов).
Производительность ед/час = (время сдачи отчёта − начало смены) − административная погрешность, с защитами.
"""

import sqlite3
from datetime import date, datetime

from . import finance, reports
from . import services as svc
from .config import settings
from .services import ACTIVE, LIVE, ServiceError

# «всё время» — история с первого дня хранения; диапазон не бесконечный, но покрывает всю историю проекта
MAX_DAYS = 3700


def _check_range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise ServiceError("Дата «по» раньше даты «с»", 422, "bad_range")
    if (date_to - date_from).days > MAX_DAYS:
        raise ServiceError("Слишком большой период", 422, "bad_range")


def people(conn: sqlite3.Connection, only: set[int] | None, show_blocked: bool = False) -> list[dict]:
    """Люди в сфере аналитики актёра. Заблокированные — только по тумблеру; скрытые из команды исключены всегда."""
    out = []
    for u in svc.list_users(conn):
        if only is not None and u["id"] not in only:
            continue
        if u.get("hidden_at"):
            continue
        blocked = u["account_state"] == "blocked"
        if blocked and not show_blocked:
            continue
        out.append({"user_id": u["id"], "name": svc.full_name(u), "username": u["username"],
                    "telegram_id": u["telegram_id"], "blocked": blocked, "network_id": u.get("network_id")})
    return out


def _fines(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date) -> dict:
    rows = [dict(r) for r in conn.execute(
        """SELECT source, status, amount, pieces FROM financial_transactions
           WHERE user_id = ? AND type = 'fine' AND event_date BETWEEN ? AND ?""",
        (user_id, date_from.isoformat(), date_to.isoformat()))]
    happened = [r for r in rows if r["status"] in finance.HAPPENED]
    by_source: dict[str, int] = {}
    for r in happened:
        by_source[r["source"]] = by_source.get(r["source"], 0) + (r["amount"] or 0)
    by_status: dict[str, int] = {}
    for r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {
        "total": sum(r["amount"] or 0 for r in happened),
        "units": sum(r["pieces"] or 0 for r in happened),
        "count": len(happened),
        "by_source": by_source,
        "by_status": by_status,
    }


def _productivity(conn: sqlite3.Connection, s: dict, tolerance: float, skipped: dict) -> dict:
    """ед/час по одной подтверждённой смене; некорректные случаи помечаются, часы не выдумываются."""
    base = {"shift_id": s["id"], "date": s["shift_date"], "fact": s["fact_volume"]}
    if not s["start_time"]:
        skipped["no_start"] += 1
        return {**base, "invalid": "no_start"}
    rep = reports.latest(conn, s["id"])
    if rep is None or not rep["submitted_at"]:
        skipped["no_report"] += 1
        return {**base, "invalid": "no_report"}
    if rep["source"] in ("admin", "legacy"):
        skipped["manual"] += 1
        return {**base, "invalid": "manual"}
    start = reports.shift_start(s)
    submitted = datetime.fromisoformat(rep["submitted_at"])
    if submitted.tzinfo is None:
        submitted = submitted.replace(tzinfo=settings.tz)
    if submitted < start:
        skipped["before_start"] += 1
        return {**base, "invalid": "before_start"}
    elapsed = (submitted - start).total_seconds() / 3600
    net = elapsed - tolerance
    if net <= 0:
        skipped["non_positive"] += 1
        return {**base, "invalid": "non_positive", "elapsed_hours": round(elapsed, 2)}
    return {**base, "elapsed_hours": round(elapsed, 2), "hours": round(net, 2),
            "units_per_hour": round(s["fact_volume"] / net, 2)}


def person(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date, tolerance: float) -> dict:
    """Индивидуальная карточка: объёмы (запрос/факт/%), штрафы, производительность. Качество — отдельно (этап 3b)."""
    _check_range(date_from, date_to)
    user = svc.get_user(conn, user_id)
    if user is None:
        raise ServiceError("Сотрудник не найден", 404, "not_found")
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {LIVE} ORDER BY shift_date",
        (user_id, date_from.isoformat(), date_to.isoformat()))]

    requested = done = cancelled = confirmed = active_shifts = 0
    prod: list[dict] = []
    skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
    sum_fact, sum_hours = 0, 0.0
    for s in rows:
        if s["status"] in ACTIVE:
            active_shifts += 1
            requested += s["volume"] or 0
            if s["report_state"] == "approved" and s["fact_volume"] is not None:
                confirmed += 1
                done += s["fact_volume"]
                p = _productivity(conn, s, tolerance, skipped)
                prod.append(p)
                if p.get("units_per_hour") is not None:
                    sum_fact += s["fact_volume"]
                    sum_hours += p["hours"]
        elif s["status"] in ("cancelled", "finally_cancelled") and s["volume"]:
            cancelled += s["volume"]

    counted = sum(1 for p in prod if p.get("units_per_hour") is not None)
    return {
        "user": {"id": user["id"], "name": svc.full_name(user), "username": user["username"],
                 "telegram_id": user["telegram_id"], "blocked": user["account_state"] == "blocked"},
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "volumes": {"requested": requested, "done": done,
                    "pct": round(done / requested * 100, 1) if requested > 0 else None,
                    "confirmed_shifts": confirmed, "active_shifts": active_shifts,
                    "shifts": len(rows), "cancelled": cancelled},
        "fines": _fines(conn, user_id, date_from, date_to),
        "productivity": {"units_per_hour": round(sum_fact / sum_hours, 2) if sum_hours > 0 else None,
                         "tolerance_hours": tolerance, "counted_shifts": counted,
                         "sum_fact": sum_fact, "sum_hours": round(sum_hours, 2),
                         "skipped": skipped, "items": prod},
    }
