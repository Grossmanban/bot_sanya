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


# ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №2): оценка эффективности

# The efficiency layer reads only what the rest of the module reads — shifts, reports, day_actuals and quality
# marks. It computes, compares and recommends; a status (LADDER) and money are never touched here (§23 п.16).
EFF_LOW, EFF_NORM, EFF_HIGH = "low", "norm", "high"
ZONE_RU = {EFF_LOW: "ниже нормы", EFF_NORM: "в норме", EFF_HIGH: "выше нормы"}
RECOMMEND_RU = {EFF_LOW: "Разобрать точку и условия, обучить", EFF_NORM: "Сохранять статус",
                EFF_HIGH: "Кандидат на повышение: рассмотреть заявку на инструкторство"}
EFF_NO_DATA_RU = "Мало данных для оценки"


def _eff_zone(share: float | None, low: int, high: int) -> str | None:
    """Зона статуса по доле от нормы/цели. Границы включительные, как в правиле налога (§23 п.1):
    ровно low — уже «в норме», ровно high — уже «выше»."""
    if share is None:
        return None
    if share < low:
        return EFF_LOW
    if share >= high:
        return EFF_HIGH
    return EFF_NORM


def _eff_direction(cur: float | None, prev: float | None) -> str | None:
    """▲/▼/— к предыдущему периоду той же длины; относительный порог 2% — как в trends. Нет данных — None."""
    if cur is None or prev is None:
        return None
    base = max(abs(cur), abs(prev), 1e-9)
    if abs(cur - prev) / base < 0.02:
        return "flat"
    return "up" if cur > prev else "down"


def _eff_score(parts: dict[str, float | None], weights: dict[str, int]) -> float | None:
    """Балльная оценка 0–100: каждая часть (выполнение, ед/час к норме, качество) — не больше 100, вес
    отсутствующей части (нет данных — выдумывать нельзя) перераспределяется между присутствующими."""
    have = {k: min(v, 100.0) for k, v in parts.items() if v is not None}
    total_w = sum(weights[k] for k in have)
    if not have or total_w <= 0:
        return None
    return round(sum(weights[k] * v for k, v in have.items()) / total_w, 1)


def _eff_quality_avg(conn: sqlite3.Connection, ids: list[int], date_from: date, date_to: date) -> dict[int, float]:
    """Качество по человеку — среднее последних оценок недель периода (последняя оценка недели побеждает,
    как в quality()). Нет оценок — человека в ответе нет, None не выдумывается."""
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    latest: dict[tuple[int, str], int] = {}
    for r in conn.execute(
            f"SELECT user_id, week_start, pct FROM quality_marks WHERE user_id IN ({marks}) "
            f"AND week_start BETWEEN ? AND ? ORDER BY id",
            (*ids, week_start(date_from).isoformat(), week_start(date_to).isoformat())):
        latest[(r["user_id"], r["week_start"])] = r["pct"]
    acc: dict[int, list[int]] = {}
    for (uid, _week), pct in latest.items():
        acc.setdefault(uid, []).append(pct)
    return {uid: round(sum(v) / len(v), 1) for uid, v in acc.items()}


def efficiency(conn: sqlite3.Connection, only: set[int] | None, date_from: date, date_to: date,
               tolerance: float, cfg: dict, show_blocked: bool = False) -> dict:
    """25.12 (ТЗ «Пешеходы» №2): слой оценки эффективности поверх обычной аналитики — команда, люди, точки,
    тренеры/инструкторы, кандидаты в инструкторы; считает и рекомендует, статусы не меняет.
    Личная цель = запрос × min(1, выдано команде ÷ план команды) за день (как в правиле налога, §23 п.3):
    за объём, который не выдали, не наказываем. Дня без внесённой выдачи поправки нет — недостачу не выдумываем."""
    _check_range(date_from, date_to)
    norm = float(cfg["norm_uph"] or 0)
    low, high = int(cfg["low_pct"]), int(cfg["high_pct"])
    weights = {"fulfillment": int(cfg["weight_fulfillment"]), "uph": int(cfg["weight_uph"]),
               "quality": int(cfg["weight_quality"])}
    users = [u for u in svc.list_users(conn)
             if (only is None or u["id"] in only) and not u.get("hidden_at") and not u.get("analytics_exempt")
             and (show_blocked or u["account_state"] != "blocked")]
    ids = [u["id"] for u in users]
    meta = {u["id"]: u for u in users}
    days = (date_to - date_from).days + 1
    prev_from, prev_to = date_from - timedelta(days=days), date_from - timedelta(days=1)

    # Смены, отчёты и выдача читаются одним разом за оба периода (текущий + предыдущий той же длины)
    all_shifts: list[dict] = []
    reps: dict[int, dict] = {}
    if ids:
        marks = ",".join("?" * len(ids))
        all_shifts = [dict(r) for r in conn.execute(
            f"SELECT * FROM shifts WHERE user_id IN ({marks}) AND shift_date BETWEEN ? AND ? AND {LIVE}",
            (*ids, prev_from.isoformat(), date_to.isoformat()))]
        csids = [s["id"] for s in all_shifts
                 if s["status"] in ACTIVE and s["report_state"] == "approved" and s["fact_volume"] is not None]
        if csids:
            cm = ",".join("?" * len(csids))
            for r in conn.execute(f"SELECT * FROM reports WHERE shift_id IN ({cm}) ORDER BY shift_id, attempt", csids):
                reps[r["shift_id"]] = dict(r)  # последний attempt побеждает
    actuals = {r["day"]: r["actual"] for r in conn.execute(
        "SELECT day, actual FROM day_actuals WHERE day BETWEEN ? AND ?",
        (prev_from.isoformat(), date_to.isoformat()))}

    def aggregate(a_from: date, a_to: date) -> dict:
        """Тот же расчёт, что в team(): объёмы, часы через _productivity с защитами; плюс раскладка запроса
        по дням (для поправки на выдачу), план команды по дням и срез по точкам."""
        per = {uid: {"requested": 0, "done": 0, "confirmed": 0, "active": 0, "sum_fact": 0, "sum_hours": 0.0,
                     "req_by_day": {}} for uid in ids}
        locs: dict[str, dict] = {}
        plan_day: dict[str, int] = {}
        skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
        for s in all_shifts:
            if not (a_from.isoformat() <= s["shift_date"] <= a_to.isoformat()) or s["status"] not in ACTIVE:
                continue
            uid, vol = s["user_id"], s["volume"] or 0
            b = per[uid]
            b["active"] += 1
            b["requested"] += vol
            b["req_by_day"][s["shift_date"]] = b["req_by_day"].get(s["shift_date"], 0) + vol
            # план команды дня — как в underwork(): только живые смены с началом и объёмом
            if s["start_time"] and s["volume"]:
                plan_day[s["shift_date"]] = plan_day.get(s["shift_date"], 0) + s["volume"]
            if s["report_state"] == "approved" and s["fact_volume"] is not None:
                fact = s["fact_volume"]
                b["done"] += fact
                b["confirmed"] += 1
                p = _productivity(conn, s, tolerance, skipped, reps.get(s["id"]))
                counted = p.get("units_per_hour") is not None
                if counted:
                    b["sum_fact"] += fact
                    b["sum_hours"] += p["hours"]
                loc = s["location"]
                if loc:
                    lb = locs.setdefault(loc, {"requested": 0, "done": 0, "confirmed": 0, "people": set(),
                                               "sum_fact": 0, "sum_hours": 0.0})
                    lb["requested"] += vol
                    lb["done"] += fact
                    lb["confirmed"] += 1
                    lb["people"].add(uid)
                    if counted:
                        lb["sum_fact"] += fact
                        lb["sum_hours"] += p["hours"]
        return {"per": per, "locs": locs, "plan_day": plan_day, "skipped": skipped}

    def goal_of(b: dict, plan_day: dict[str, int]) -> float:
        """Личная цель с поправкой на выданное: за каждый день запрос × min(1, выдано ÷ план команды).
        Нет внесённой выдачи за день (или план дня 0) — день считается выданным полностью: недостачу
        без данных не выдумываем."""
        return sum(vol * (min(1.0, actuals[day] / plan_day[day])
                          if day in actuals and plan_day.get(day, 0) > 0 else 1.0)
                   for day, vol in b["req_by_day"].items())

    cur, prev = aggregate(date_from, date_to), aggregate(prev_from, prev_to)
    q_cur = _eff_quality_avg(conn, ids, date_from, date_to)
    q_prev = _eff_quality_avg(conn, ids, prev_from, prev_to)
    pending_req = {r["user_id"]: dict(r) for r in conn.execute(
        "SELECT * FROM instructor_requests WHERE status = 'pending'")}

    def row_of(uid: int) -> dict:
        b, u = cur["per"][uid], meta[uid]
        pb = prev["per"][uid]
        goal, prev_goal = goal_of(b, cur["plan_day"]), goal_of(pb, prev["plan_day"])
        pct = round(b["done"] / goal * 100, 1) if goal > 0 else None
        prev_pct = round(pb["done"] / prev_goal * 100, 1) if prev_goal > 0 else None
        raw_pct = round(b["done"] / b["requested"] * 100, 1) if b["requested"] > 0 else None
        uph = round(b["sum_fact"] / b["sum_hours"], 2) if b["sum_hours"] > 0 else None
        prev_uph = round(pb["sum_fact"] / pb["sum_hours"], 2) if pb["sum_hours"] > 0 else None
        uph_share = round(uph / norm * 100, 1) if uph is not None and norm > 0 else None
        zone = _eff_zone(pct, low, high)
        flags = []
        if pct is not None and pct < 100:
            flags.append("underfulfilled")   # недовыполнение личной цели (с поправкой на выданное)
        if uph is not None and norm > 0 and uph < norm * low / 100:
            flags.append("low_uph")          # производительность ниже нижней границы нормы
        if b["sum_hours"] > 0 and b["done"] == 0:
            flags.append("idle_possible")    # возможное бездействие: часы есть, результата нет
        return {"user_id": uid, "name": svc.full_name(u), "username": u["username"],
                "telegram_id": u["telegram_id"], "blocked": u["account_state"] == "blocked",
                "ladder_status": u["ladder_status"],
                "requested": b["requested"], "goal": round(goal), "done": b["done"],
                "accepted": b["done"],  # принятые к оплате = подтверждённый факт смены
                "confirmed_shifts": b["confirmed"], "active_shifts": b["active"],
                "hours": round(b["sum_hours"], 2), "fulfillment_pct": pct, "raw_pct": raw_pct,
                "units_per_hour": uph, "quality_pct": q_cur.get(uid),
                "score": _eff_score({"fulfillment": pct, "uph": uph_share, "quality": q_cur.get(uid)}, weights),
                "zone": zone, "zone_ru": ZONE_RU.get(zone), "flags": flags,
                "dynamics": {"fulfillment": _eff_direction(pct, prev_pct),
                             "units_per_hour": _eff_direction(uph, prev_uph)},
                "recommendation": RECOMMEND_RU.get(zone, EFF_NO_DATA_RU)}

    people = [row_of(uid) for uid in ids]
    people.sort(key=lambda r: (r["score"] is None, -(r["score"] or 0), r["name"]))

    # Команда: итоги, выдача периода, среднее по PRIME (сравнение норматива с реальным), текст-резюме
    tot_done = sum(b["done"] for b in cur["per"].values())
    tot_req = sum(b["requested"] for b in cur["per"].values())
    tot_fact = sum(b["sum_fact"] for b in cur["per"].values())
    tot_hours = sum(b["sum_hours"] for b in cur["per"].values())
    prev_done = sum(b["done"] for b in prev["per"].values())
    prev_fact = sum(b["sum_fact"] for b in prev["per"].values())
    prev_hours = sum(b["sum_hours"] for b in prev["per"].values())
    issued = sum(v for d, v in actuals.items() if date_from.isoformat() <= d <= date_to.isoformat())
    prev_issued = sum(v for d, v in actuals.items() if prev_from.isoformat() <= d <= prev_to.isoformat())
    issued_days = sum(1 for d in actuals if date_from.isoformat() <= d <= date_to.isoformat())
    team_uph = round(tot_fact / tot_hours, 2) if tot_hours > 0 else None
    prev_team_uph = round(prev_fact / prev_hours, 2) if prev_hours > 0 else None
    team_share = round(team_uph / norm * 100, 1) if team_uph is not None and norm > 0 else None
    team_zone = _eff_zone(team_share, low, high)
    team_pct = round(tot_done / issued * 100, 1) if issued and issued > 0 else None
    prev_team_pct = round(prev_done / prev_issued * 100, 1) if prev_issued and prev_issued > 0 else None
    prime = [b for uid, b in cur["per"].items() if meta[uid]["ladder_status"] == "PRIME"]
    prime_uph = round(sum(b["sum_fact"] for b in prime) / sum(b["sum_hours"] for b in prime), 2) \
        if prime and sum(b["sum_hours"] for b in prime) > 0 else None
    parts = []
    if issued and tot_done == issued:
        parts.append(f"Закрыли выданный объём ({issued} шт.) за {round(tot_hours, 1)} ч")
    elif issued:
        parts.append(f"Выдано {issued} шт., сделано {tot_done} шт. за {round(tot_hours, 1)} ч")
    elif tot_done or tot_hours:
        parts.append(f"Сделали {tot_done} шт. за {round(tot_hours, 1)} ч")
    if team_uph is not None and norm > 0:
        parts.append(f"{team_uph} ед/час на человека — {ZONE_RU[team_zone]} "
                     f"(норма {int(norm) if norm.is_integer() else norm})")
    elif team_uph is not None:
        parts.append(f"{team_uph} ед/час на человека")
    team_summary = " — ".join(parts) if parts else "Нет данных за период"

    # Точки: запрос/факт/люди/часы/ед-час + надбавка точки (единственный существующий признак сложности)
    point_rows = []
    points_by_name = {p["name"].casefold(): dict(p) for p in conn.execute(
        "SELECT id, name, bonus, created_at, active FROM points")}
    for name, lb in sorted(cur["locs"].items(), key=lambda kv: (-kv[1]["done"], kv[0])):
        p = points_by_name.get(name.casefold())
        l_uph = round(lb["sum_fact"] / lb["sum_hours"], 2) if lb["sum_hours"] > 0 else None
        l_share = round(l_uph / norm * 100, 1) if l_uph is not None and norm > 0 else None
        bonus = svc.parse_point_bonus(p["bonus"]) if p else {"tiers": [], "days": []}
        point_rows.append({
            "name": name, "registered": p is not None, "point_id": p["id"] if p else None,
            "requested": lb["requested"], "done": lb["done"], "confirmed_shifts": lb["confirmed"],
            "people": len(lb["people"]), "hours": round(lb["sum_hours"], 2),
            "units_per_hour": l_uph, "norm_share": l_share,
            "zone": _eff_zone(l_share, low, high), "zone_ru": ZONE_RU.get(_eff_zone(l_share, low, high)),
            "bonus_tiers": len(bonus["tiers"]), "bonus_days": bonus["days"],
            "bonus_max": max((t["amount"] for t in bonus["tiers"]), default=None),
            "created_at": p["created_at"] if p else None,
        })

    # Тренеры и инструкторы: сводные показатели их людей; динамика команды против предыдущего периода
    networks = [dict(r) for r in conn.execute(
        "SELECT * FROM networks WHERE status = 'active' AND trainer_id IS NOT NULL")]
    row_by_id = {r["user_id"]: r for r in people}

    def leader_groups(kind: str) -> dict[int, list[int]]:
        if kind == "trainer":
            return {n["trainer_id"]: [u["id"] for u in users
                                      if u["network_id"] == n["id"] and u["id"] != n["trainer_id"]]
                    for n in networks}
        return {u["id"]: [p["id"] for p in users if p["instructor_id"] == u["id"]]
                for u in users if u["role"] == "instructor"}

    def leader_rows(kind: str) -> list[dict]:
        def avg(vals: list[float | None]) -> float | None:
            have = [v for v in vals if v is not None]
            return round(sum(have) / len(have), 1) if have else None

        out = []
        for lead, pids in leader_groups(kind).items():
            pids = [i for i in pids if i in row_by_id]
            if not pids:
                continue  # за руководителем в сфере актёра никого нет — оценивать нечего
            lu = meta.get(lead) or svc.get_user(conn, lead)
            pct_list = [row_by_id[i]["fulfillment_pct"] for i in pids]
            prev_pcts = []
            for i in pids:
                g = goal_of(prev["per"][i], prev["plan_day"])
                if g > 0:
                    prev_pcts.append(round(prev["per"][i]["done"] / g * 100, 1))
            cur_p = [cur["per"][i] for i in pids]
            prev_p = [prev["per"][i] for i in pids]
            f_uph = sum(b["sum_fact"] for b in cur_p) / sum(b["sum_hours"] for b in cur_p) \
                if sum(b["sum_hours"] for b in cur_p) > 0 else None
            p_uph = sum(b["sum_fact"] for b in prev_p) / sum(b["sum_hours"] for b in prev_p) \
                if sum(b["sum_hours"] for b in prev_p) > 0 else None
            out.append({
                "leader_id": lead,
                "name": svc.full_name(lu) if lu else str(lead),
                "people": len(pids),
                "requested": sum(b["requested"] for b in cur_p),
                "done": sum(b["done"] for b in cur_p),
                "hours": round(sum(b["sum_hours"] for b in cur_p), 2),
                "avg_fulfillment_pct": avg(pct_list),
                "units_per_hour": round(f_uph, 2) if f_uph is not None else None,
                "avg_quality_pct": avg([q_cur.get(i) for i in pids]),
                "dynamics": {"fulfillment": _eff_direction(avg(pct_list), avg(prev_pcts)),
                             "units_per_hour": _eff_direction(round(f_uph, 2) if f_uph is not None else None,
                                                              round(p_uph, 2) if p_uph is not None else None)},
            })
        out.sort(key=lambda r: (r["units_per_hour"] is None, -(r["units_per_hour"] or 0), r["name"]))
        return out

    trainers = leader_rows("trainer")
    instructors = leader_rows("instructor")

    # Кандидаты в инструкторы (живая заявка): неделя на конец периода — своя работа и обучение кандидатов
    candidates = []
    for uid, req in pending_req.items():
        if uid not in meta:
            continue
        c_from, c_to = max(date_from, date_to - timedelta(days=6)), date_to
        c_skipped = {"no_start": 0, "no_report": 0, "before_start": 0, "non_positive": 0, "manual": 0}
        b = {"requested": 0, "done": 0, "sum_fact": 0, "sum_hours": 0.0}
        for s in all_shifts:
            if s["user_id"] != uid or s["status"] not in ACTIVE \
                    or not (c_from.isoformat() <= s["shift_date"] <= c_to.isoformat()):
                continue
            b["requested"] += s["volume"] or 0
            if s["report_state"] == "approved" and s["fact_volume"] is not None:
                b["done"] += s["fact_volume"]
                p = _productivity(conn, s, tolerance, c_skipped, reps.get(s["id"]))
                if p.get("units_per_hour") is not None:
                    b["sum_fact"] += s["fact_volume"]
                    b["sum_hours"] += p["hours"]
        statuses: dict[str, int] = {}
        for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM applications WHERE trainer_id = ? AND training_date BETWEEN ? AND ? "
                "GROUP BY status", (uid, c_from.isoformat(), c_to.isoformat())):
            statuses[r["status"]] = r["n"]
        candidates.append({
            "user_id": uid, "name": svc.full_name(meta[uid]), "requested_at": req["created_at"],
            "window": {"from": c_from.isoformat(), "to": c_to.isoformat()},
            "own": {"requested": b["requested"], "done": b["done"], "hours": round(b["sum_hours"], 2),
                    "units_per_hour": round(b["sum_fact"] / b["sum_hours"], 2) if b["sum_hours"] > 0 else None},
            "training": {"count": sum(statuses.values()), "statuses": statuses},
            "assigned_people": sum(1 for u in users if u["instructor_id"] == uid),
        })
    candidates.sort(key=lambda r: r["name"])

    return {
        "from": date_from.isoformat(), "to": date_to.isoformat(),
        "prev_from": prev_from.isoformat(), "prev_to": prev_to.isoformat(),
        "settings": {"norm_uph": cfg["norm_uph"], "low_pct": low, "high_pct": high,
                     "weight_fulfillment": weights["fulfillment"], "weight_uph": weights["uph"],
                     "weight_quality": weights["quality"], "tolerance_hours": tolerance},
        "team": {"people": len(ids), "requested": tot_req, "done": tot_done,
                 "hours": round(tot_hours, 2), "units_per_hour": team_uph, "norm_share": team_share,
                 "zone": team_zone, "zone_ru": ZONE_RU.get(team_zone),
                 "issued": issued, "issued_days": issued_days, "days": days,
                 "fulfillment_pct": team_pct, "prime_uph": prime_uph, "prime_count": len(prime),
                 "summary": team_summary, "skipped": cur["skipped"],
                 "dynamics": {"fulfillment": _eff_direction(team_pct, prev_team_pct),
                              "units_per_hour": _eff_direction(team_uph, prev_team_uph)}},
        "people": people,
        "points": point_rows,
        "trainers": trainers,
        "instructors": instructors,
        "candidates": candidates,
    }
