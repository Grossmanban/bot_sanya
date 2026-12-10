"""09.12: аналитика сотрудников — считается из смен, отчётов и журнала финансов, без параллельного учёта.

Достоверность важнее количества: отсутствующие и некорректные данные помечаются, а не выдумываются.
% выполнения = сумма подтверждённого факта / сумма запроса (не среднее процентов).
Производительность ед/час = (время сдачи отчёта − начало смены) − административная погрешность, с защитами.
"""

import sqlite3
from datetime import date, datetime, timedelta

from . import finance, reports
from . import services as svc
from .config import settings
from .db import transaction
from .services import ACTIVE, LIVE, ServiceError, _check_key, _seen, log_event
from .timeutil import WEEKDAY_RU, now_iso, today_local, week_start

# «всё время» — история с первого дня хранения; диапазон не бесконечный, но покрывает всю историю проекта
MAX_DAYS = 3700

# Русские метки для экспорта/причин (исходные коды остаются в данных)
SOURCE_RU = {"manual": "Вручную", "final_cancel": "Отмена смены", "report": "Отчёт", "no_show": "Неявка",
             "payout": "Выплата", "attendance": "Дисциплина", "broadcast": "Рассылка", "review_fine": "При проверке"}
STATUS_RU = {"active": "Действует", "paid": "Оплачен", "offset": "Погашен", "cancelled": "Аннулирован",
             "pending_admin_approval": "На согласовании", "draft": "Черновик", "rejected": "Отклонён"}
SKIP_RU = {"no_start": "нет времени начала", "no_report": "нет отчёта", "before_start": "отчёт раньше начала",
           "non_positive": "≤0 после погрешности", "manual": "внесён вручную"}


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
        if u.get("hidden_at") or u.get("analytics_exempt"):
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


def _productivity(conn: sqlite3.Connection, s: dict, tolerance: float, skipped: dict, rep: dict | None = None) -> dict:
    """ед/час по одной подтверждённой смене; некорректные случаи помечаются, часы не выдумываются.
    rep можно передать готовым (массовый расчёт команды), иначе берётся последний отчёт смены."""
    base = {"shift_id": s["id"], "date": s["shift_date"], "fact": s["fact_volume"]}
    if not s["start_time"]:
        skipped["no_start"] += 1
        return {**base, "invalid": "no_start"}
    if rep is None:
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


MAX_QUALITY_WEEKS = 52


def _week_marks(conn: sqlite3.Connection, user_id: int, week: date) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM quality_marks WHERE user_id = ? AND week_start = ? ORDER BY id DESC",
        (user_id, week.isoformat()))]


def set_quality(conn: sqlite3.Connection, actor: dict, user_id: int, week: date, pct: int,
                comment: str | None, key: str) -> tuple[dict | None, bool]:
    """09.12: качество вручную за календарную неделю. Журнал дописывается — история кто/когда сохраняется;
    текущее значение недели — последняя оценка. Повтор с тем же ключом не двоит."""
    _check_key(key)
    if isinstance(pct, bool) or not isinstance(pct, int) or not 0 <= pct <= 100:
        raise ServiceError("Качество — целое число процентов от 0 до 100", 422, "bad_pct")
    week = week_start(week)
    comment = (comment or "").strip()[:500] or None
    with transaction(conn):
        if _seen(conn, key):
            marks = _week_marks(conn, user_id, week)
            return (marks[0] if marks else None), False
        if svc.get_user(conn, user_id) is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        prev = _week_marks(conn, user_id, week)
        cur = conn.execute(
            "INSERT INTO quality_marks (user_id, week_start, pct, comment, set_by, set_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, week.isoformat(), pct, comment, actor["telegram_id"], now_iso()))
        mark = dict(conn.execute("SELECT * FROM quality_marks WHERE id = ?", (cur.lastrowid,)).fetchone())
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="QUALITY_SET", key=key,
                  old={"pct": prev[0]["pct"] if prev else None},
                  new={"week_start": week.isoformat(), "pct": pct}, description=comment)
    return mark, True


def quality(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date) -> dict:
    """Качество по календарным неделям периода: последняя оценка недели или None («нет оценки», не 100%),
    история изменений кто/когда. Длинный период — последние 52 недели (truncated)."""
    first, last = week_start(date_from), week_start(date_to)
    weeks, w = [], first
    while w <= last:
        weeks.append(w)
        w += timedelta(days=7)
    truncated = len(weeks) > MAX_QUALITY_WEEKS
    if truncated:
        weeks = weeks[-MAX_QUALITY_WEEKS:]
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM quality_marks WHERE user_id = ? AND week_start BETWEEN ? AND ? ORDER BY week_start, id",
        (user_id, weeks[0].isoformat(), weeks[-1].isoformat()))]
    names: dict[int, str] = {}

    def who(tg: int) -> str:
        if tg not in names:
            u = svc.get_user_by_tg(conn, tg)
            names[tg] = svc.full_name(u) if u else str(tg)
        return names[tg]

    by_week: dict[str, list[dict]] = {}
    for r in rows:
        by_week.setdefault(r["week_start"], []).append(r)
    out = []
    for w in weeks:
        marks = by_week.get(w.isoformat(), [])
        latest = marks[-1] if marks else None
        out.append({
            "week_start": w.isoformat(),
            "pct": latest["pct"] if latest else None,
            "marks": len(marks),
            "set_by": who(latest["set_by"]) if latest else None,
            "set_at": latest["set_at"] if latest else None,
            "history": [{"pct": m["pct"], "comment": m["comment"], "set_by": who(m["set_by"]), "set_at": m["set_at"]}
                        for m in reversed(marks)],
        })
    return {"weeks": out, "truncated": truncated}


def underwork(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date, limit: int = 60) -> dict:
    """09.12: «недоработки при полном объёме» — дни, когда команде выдали не меньше запрошенного, а человек
    сделал меньше своего запроса (без порога налога на лень). Для анализа владельца и будущих решений."""
    rows = conn.execute(
        f"""SELECT s.shift_date, s.volume AS plan, s.fact_volume AS fact,
                   (SELECT COALESCE(SUM(s2.volume), 0) FROM shifts s2 WHERE s2.shift_date = s.shift_date
                    AND s2.status IN {ACTIVE} AND s2.start_time IS NOT NULL AND s2.volume IS NOT NULL) AS team_plan,
                   (SELECT da.actual FROM day_actuals da WHERE da.day = s.shift_date) AS issued
            FROM shifts s WHERE s.user_id = ? AND s.shift_date BETWEEN ? AND ? AND {LIVE}
              AND s.report_state = 'approved' AND s.training = 0 AND s.fact_volume IS NOT NULL
              AND s.volume IS NOT NULL AND s.fact_volume < s.volume
            ORDER BY s.shift_date DESC""",
        (user_id, date_from.isoformat(), date_to.isoformat())).fetchall()
    items = []
    for r in rows:
        r = dict(r)
        if r["issued"] is None or r["issued"] < r["team_plan"]:
            continue
        r["shortfall"] = r["plan"] - r["fact"]
        items.append(r)
    return {"days": len(items), "shortfall": sum(i["shortfall"] for i in items), "items": items[:limit]}


def _underwork_bulk(conn: sqlite3.Connection, ids: list[int], date_from: date, date_to: date) -> dict[int, dict]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out: dict[int, dict] = {}
    for r in conn.execute(
            f"""SELECT s.user_id, COUNT(*) AS days, SUM(s.volume - s.fact_volume) AS shortfall
                FROM shifts s WHERE s.user_id IN ({marks}) AND s.shift_date BETWEEN ? AND ? AND {LIVE}
                  AND s.report_state = 'approved' AND s.training = 0 AND s.fact_volume IS NOT NULL
                  AND s.volume IS NOT NULL AND s.fact_volume < s.volume
                  AND EXISTS (SELECT 1 FROM day_actuals da WHERE da.day = s.shift_date AND da.actual >=
                      (SELECT COALESCE(SUM(s2.volume), 0) FROM shifts s2 WHERE s2.shift_date = s.shift_date
                       AND s2.status IN {ACTIVE} AND s2.start_time IS NOT NULL AND s2.volume IS NOT NULL))
                GROUP BY s.user_id""",
            [*ids, date_from.isoformat(), date_to.isoformat()]):
        out[r["user_id"]] = {"days": r["days"], "shortfall": r["shortfall"]}
    return out


def person(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date, tolerance: float) -> dict:
    """Индивидуальная карточка: объёмы (запрос/факт/%), штрафы, производительность, качество по неделям."""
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
        "quality": quality(conn, user_id, date_from, date_to),
        "underwork": underwork(conn, user_id, date_from, date_to),
    }


MAX_SERIES_DAYS = 120
MAX_SERIES_WEEKS = 104


def series(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date, tolerance: float,
           granularity: str = "day") -> dict:
    """09.12: динамика по дням/неделям для графика — запрос/факт/%/штрафы/ед-час в каждом бакете.
    Длинный период — последние бакеты (truncated). Нет данных — объёмы 0, но % и ед/час null (не выдумываются)."""
    _check_range(date_from, date_to)
    if granularity not in ("day", "week"):
        raise ServiceError("Шаг — day или week", 422, "bad_granularity")
    if svc.get_user(conn, user_id) is None:
        raise ServiceError("Сотрудник не найден", 404, "not_found")
    step = 1 if granularity == "day" else 7
    start = date_from if granularity == "day" else week_start(date_from)
    end = date_to if granularity == "day" else week_start(date_to)
    keys, d = [], start
    while d <= end:
        keys.append(d.isoformat())
        d += timedelta(days=step)
    cap = MAX_SERIES_DAYS if granularity == "day" else MAX_SERIES_WEEKS
    truncated = len(keys) > cap
    if truncated:
        keys = keys[-cap:]

    def bucket(iso: str) -> str:
        return iso if granularity == "day" else week_start(date.fromisoformat(iso)).isoformat()

    agg = {k: {"requested": 0, "done": 0, "confirmed": 0, "fines": 0, "sum_fact": 0, "sum_hours": 0.0} for k in keys}
    skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
    for s in conn.execute(
            f"SELECT * FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {LIVE}",
            (user_id, date_from.isoformat(), date_to.isoformat())):
        s = dict(s)
        b = agg.get(bucket(s["shift_date"]))
        if b is None or s["status"] not in ACTIVE:
            continue
        b["requested"] += s["volume"] or 0
        if s["report_state"] == "approved" and s["fact_volume"] is not None:
            b["confirmed"] += 1
            b["done"] += s["fact_volume"]
            p = _productivity(conn, s, tolerance, skipped)
            if p.get("units_per_hour") is not None:
                b["sum_fact"] += s["fact_volume"]
                b["sum_hours"] += p["hours"]
    marks = ",".join("?" * len(finance.HAPPENED))
    for f in conn.execute(
            f"SELECT event_date, amount FROM financial_transactions WHERE user_id = ? AND type = 'fine' "
            f"AND status IN ({marks}) AND event_date BETWEEN ? AND ?",
            (user_id, *finance.HAPPENED, date_from.isoformat(), date_to.isoformat())):
        b = agg.get(bucket(f["event_date"]))
        if b is not None:
            b["fines"] += f["amount"] or 0
    out = []
    for k in keys:
        b = agg[k]
        kd = date.fromisoformat(k)
        out.append({
            "start": k, "end": (kd + timedelta(days=step - 1)).isoformat(),
            "requested": b["requested"], "done": b["done"],
            "pct": round(b["done"] / b["requested"] * 100, 1) if b["requested"] > 0 else None,
            "fines": b["fines"], "confirmed_shifts": b["confirmed"],
            "units_per_hour": round(b["sum_fact"] / b["sum_hours"], 2) if b["sum_hours"] > 0 else None,
        })
    return {"granularity": granularity, "buckets": out, "truncated": truncated}


def bounds(conn: sqlite3.Connection, only: set[int] | None) -> dict:
    """09.12: первые дни фактического хранения данных в сфере актёра — для «всё время» и честных границ.
    Нет данных — null (не выдуманная дата)."""
    def minq(sql: str, params: tuple = ()):
        return conn.execute(sql, params).fetchone()[0]

    if only is None:
        fs = minq("SELECT MIN(shift_date) FROM shifts")
        ff = minq("SELECT MIN(event_date) FROM financial_transactions")
        fq = minq("SELECT MIN(week_start) FROM quality_marks")
    elif not only:
        fs = ff = fq = None
    else:
        ids = tuple(only)
        marks = ",".join("?" * len(ids))
        fs = minq(f"SELECT MIN(shift_date) FROM shifts WHERE user_id IN ({marks})", ids)
        ff = minq(f"SELECT MIN(event_date) FROM financial_transactions WHERE user_id IN ({marks})", ids)
        fq = minq(f"SELECT MIN(week_start) FROM quality_marks WHERE user_id IN ({marks})", ids)
    dates = [d for d in (fs, ff, fq) if d]
    return {"first_shift": fs, "first_fine": ff, "first_quality": fq, "first_date": min(dates) if dates else None}


# Пороги «проблемного сотрудника» — прозрачные, видны в причинах; меняются осознанно (дока 25)
PROBLEM_PCT = 70        # выполнение ниже 70%
PROBLEM_FINES = 1000    # штрафов за период ≥ 1000 ₽
PROBLEM_UPH = 3         # производительность ниже 3 шт/ч (но посчитанная)


def requests_summary(conn: sqlite3.Connection, only: set[int] | None, date_from: date, date_to: date,
                     network_id: int = 0) -> dict:
    """10.12: «Запрошено / Выдано / Недобор» за период — запрос считается автоматом (объёмы живых смен,
    как в итогах команды), выдачу вводит руководитель вручную и она хранится (`period_actuals`).
    network_id 0 — вся команда, иначе сеть актёра: у каждой сферы своя сохранённая выдача."""
    _check_range(date_from, date_to)
    users = [u for u in svc.list_users(conn)
             if (only is None or u["id"] in only) and not u.get("hidden_at") and not u.get("analytics_exempt")
             and u["account_state"] != "blocked"]
    ids = [u["id"] for u in users]
    requested = 0
    if ids:
        marks = ",".join("?" * len(ids))
        requested = conn.execute(
            f"""SELECT COALESCE(SUM(volume), 0) FROM shifts WHERE user_id IN ({marks})
                AND shift_date BETWEEN ? AND ? AND status IN {ACTIVE}""",
            (*ids, date_from.isoformat(), date_to.isoformat())).fetchone()[0]
    row = conn.execute("SELECT * FROM period_actuals WHERE date_from = ? AND date_to = ? AND network_id = ?",
                       (date_from.isoformat(), date_to.isoformat(), network_id)).fetchone()
    issued = row["issued"] if row else None
    pct = round(max(0, requested - issued) / requested * 100, 1) if issued is not None and requested > 0 else None
    return {"requested": requested, "issued": issued, "shortfall_pct": pct,
            "set_by": row["set_by"] if row else None, "set_at": row["set_at"] if row else None}


def set_period_issued(conn: sqlite3.Connection, actor: dict, date_from: date, date_to: date, issued: int,
                      network_id: int, key: str) -> dict:
    """10.12: сохранить вручную введённую выдачу за период (исправление перезаписывает)."""
    if isinstance(issued, bool) or not isinstance(issued, int) or not 0 <= issued <= 1_000_000:
        raise ServiceError("Выдано — целое число штук от 0", 422, "bad_issued")
    _check_range(date_from, date_to)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return requests_summary(conn, None, date_from, date_to, network_id)
        conn.execute("""INSERT INTO period_actuals (date_from, date_to, network_id, issued, set_by, set_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(date_from, date_to, network_id) DO UPDATE SET
                          issued = excluded.issued, set_by = excluded.set_by, set_at = excluded.set_at""",
                     (date_from.isoformat(), date_to.isoformat(), network_id, issued,
                      actor["telegram_id"], now_iso()))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="PERIOD_ISSUED_SET", key=key,
                  new={"from": date_from.isoformat(), "to": date_to.isoformat(), "issued": issued,
                       "network_id": network_id})
    return requests_summary(conn, None, date_from, date_to, network_id)


def team(conn: sqlite3.Connection, only: set[int] | None, date_from: date, date_to: date, tolerance: float,
         show_blocked: bool = False) -> dict:
    """09.12: аналитика команды — сводка по людям, итоги, дни недели, проблемные сотрудники.
    Массовые запросы (смены/отчёты/штрафы одним разом), без N обращений к карточке. Заблокированные — по тумблеру."""
    _check_range(date_from, date_to)
    users = [u for u in svc.list_users(conn)
             if (only is None or u["id"] in only) and not u.get("hidden_at") and not u.get("analytics_exempt")
             and (show_blocked or u["account_state"] != "blocked")]
    ids = [u["id"] for u in users]
    meta = {u["id"]: u for u in users}

    def blank() -> dict:
        return {"requested": 0, "done": 0, "fines": 0, "shifts": 0, "sum_fact": 0, "sum_hours": 0.0}

    weekdays = {i: blank() for i in range(7)}
    per = {uid: {**blank(), "confirmed": 0, "active_shifts": 0} for uid in ids}
    totals = {**blank(), "confirmed_shifts": 0, "active_shifts": 0, "people": len(ids)}
    skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
    if ids:
        marks = ",".join("?" * len(ids))
        shifts = [dict(r) for r in conn.execute(
            f"SELECT * FROM shifts WHERE user_id IN ({marks}) AND shift_date BETWEEN ? AND ? AND {LIVE}",
            (*ids, date_from.isoformat(), date_to.isoformat()))]
        csids = [s["id"] for s in shifts
                 if s["status"] in ACTIVE and s["report_state"] == "approved" and s["fact_volume"] is not None]
        reps: dict[int, dict] = {}
        if csids:
            cm = ",".join("?" * len(csids))
            for r in conn.execute(f"SELECT * FROM reports WHERE shift_id IN ({cm}) ORDER BY shift_id, attempt", csids):
                reps[r["shift_id"]] = dict(r)  # последний attempt побеждает
        hm = ",".join("?" * len(finance.HAPPENED))
        for f in conn.execute(
                f"SELECT user_id, event_date, amount FROM financial_transactions WHERE user_id IN ({marks}) "
                f"AND type = 'fine' AND status IN ({hm}) AND event_date BETWEEN ? AND ?",
                (*ids, *finance.HAPPENED, date_from.isoformat(), date_to.isoformat())):
            amt = f["amount"] or 0
            per[f["user_id"]]["fines"] += amt
            totals["fines"] += amt
            weekdays[date.fromisoformat(f["event_date"]).weekday()]["fines"] += amt
        for s in shifts:
            if s["status"] not in ACTIVE:
                continue
            uid, wd = s["user_id"], date.fromisoformat(s["shift_date"]).weekday()
            vol = s["volume"] or 0
            per[uid]["active_shifts"] += 1
            totals["active_shifts"] += 1
            per[uid]["requested"] += vol
            totals["requested"] += vol
            weekdays[wd]["requested"] += vol
            weekdays[wd]["shifts"] += 1
            if s["report_state"] == "approved" and s["fact_volume"] is not None:
                fact = s["fact_volume"]
                per[uid]["done"] += fact
                per[uid]["confirmed"] += 1
                totals["done"] += fact
                totals["confirmed_shifts"] += 1
                weekdays[wd]["done"] += fact
                p = _productivity(conn, s, tolerance, skipped, reps.get(s["id"]))
                if p.get("units_per_hour") is not None:
                    per[uid]["sum_fact"] += fact
                    per[uid]["sum_hours"] += p["hours"]
                    totals["sum_fact"] += fact
                    totals["sum_hours"] += p["hours"]
                    weekdays[wd]["sum_fact"] += fact
                    weekdays[wd]["sum_hours"] += p["hours"]

    def pct(done: int, req: int):
        return round(done / req * 100, 1) if req > 0 else None

    def uph(b: dict):
        return round(b["sum_fact"] / b["sum_hours"], 2) if b["sum_hours"] > 0 else None

    people, problems = [], []
    uw = _underwork_bulk(conn, ids, date_from, date_to)
    for uid in ids:
        b, u = per[uid], meta[uid]
        p, rate = pct(b["done"], b["requested"]), uph(b)
        people.append({"user_id": uid, "name": svc.full_name(u), "username": u["username"],
                       "telegram_id": u["telegram_id"], "blocked": u["account_state"] == "blocked",
                       "requested": b["requested"], "done": b["done"], "pct": p, "fines": b["fines"],
                       "units_per_hour": rate, "confirmed_shifts": b["confirmed"], "active_shifts": b["active_shifts"],
                       "underwork_days": uw.get(uid, {}).get("days", 0)})
        reasons = []
        if p is not None and p < PROBLEM_PCT:
            reasons.append(f"выполнение {p}% (ниже {PROBLEM_PCT}%)")
        if b["fines"] >= PROBLEM_FINES:
            reasons.append(f"штрафы {b['fines']} ₽")
        if rate is not None and rate < PROBLEM_UPH:
            reasons.append(f"производительность {rate} шт/ч (ниже {PROBLEM_UPH})")
        if b["active_shifts"] > 0 and b["confirmed"] == 0:
            reasons.append("нет подтверждённых отчётов")
        if reasons:
            problems.append({"user_id": uid, "name": svc.full_name(u), "reasons": reasons})
    people.sort(key=lambda r: (r["pct"] is None, r["pct"] if r["pct"] is not None else 0, r["name"]))
    wd_out = [{"weekday": i, "requested": weekdays[i]["requested"], "done": weekdays[i]["done"],
               "pct": pct(weekdays[i]["done"], weekdays[i]["requested"]), "fines": weekdays[i]["fines"],
               "shifts": weekdays[i]["shifts"], "units_per_hour": uph(weekdays[i])} for i in range(7)]
    totals["pct"] = pct(totals["done"], totals["requested"])
    totals["units_per_hour"] = uph(totals)
    return {"people": people, "totals": totals, "weekdays": wd_out, "problems": problems}


def trends(conn: sqlite3.Connection, user_id: int, tolerance: float, weeks: int = 8) -> dict:
    """09.12: тренд по последним завершённым неделям (пн–вс, до текущей). Направление — прозрачное сравнение
    средней второй половины недель с первой (относительный порог 2%); меньше 2 точек с данными — null
    («недостаточно данных», не выдуманный тренд). Сами недели — факт из series."""
    weeks = max(2, min(int(weeks), 26))
    last_complete = week_start(today_local()) - timedelta(days=7)
    start = last_complete - timedelta(days=7 * (weeks - 1))
    end = last_complete + timedelta(days=6)
    buckets = series(conn, user_id, start, end, tolerance, "week")["buckets"]

    def direction(key: str):
        vals = [b[key] for b in buckets if b[key] is not None]
        if len(vals) < 2:
            return None
        half = len(vals) // 2
        a = sum(vals[:half]) / half
        b = sum(vals[half:]) / len(vals[half:])
        base = max(abs(a), abs(b), 1e-9)
        if abs(b - a) / base < 0.02:
            return "flat"
        return "up" if b > a else "down"

    return {"from": start.isoformat(), "to": end.isoformat(), "weeks": buckets,
            "direction": {"pct": direction("pct"), "units_per_hour": direction("units_per_hour"),
                          "done": direction("done")}}
