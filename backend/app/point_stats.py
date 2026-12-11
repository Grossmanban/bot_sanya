"""Points: statistics and ratings (11.12, the customer's request — stage 4 of the plan).

What was asked: to see how long ago a point was created and how many times people worked there, who works there
most often, the numbers for each weekday from Monday to Sunday — and to rate the points «хорошая / средняя /
плохая» and to say how many people may be put there, with limits for particular weekdays.

An outing is a shift at the point on a past day that stayed in the schedule (active or restored) and is not a
no-show — the rule the weekly norm check uses (violations.work_days). A confirmed report is one in the accepted
states (limits.ACCEPTED). Plan completion is the sum of facts ÷ the sum of plans over the outings with a
confirmed report.

The rating of each weekday is the manager's own (points.rating) — or the system's while the setting «Автоматическая
оценка точек» is on: by the last 90 days, plan completion of 90 % and above is «хорошая», of 70 % and above
«средняя», below — «плохая»; fewer than three outings on that weekday — too little data, no rating. The manager's
ratings are not lost meanwhile: they are not shown and come back when the setting goes off.
"""

import sqlite3
from datetime import date, timedelta

from . import app_settings, limits
from . import services as svc
from .notify import plural
from .services import ServiceError
from .timeutil import today_local

GOOD, AVG, BAD, NONE = "good", "avg", "bad", "none"
RATINGS = (GOOD, AVG, BAD)
AUTO_SETTING = "points_auto_rating"
AUTO_DAYS = 90          # the window the automatic rating looks at
MIN_OUTINGS = 3         # fewer outings on that weekday — too little data to rate it
GOOD_PCT, AVG_PCT = 90, 70
PERIODS = {"month": 30, "quarter": 90, "all": 0}
TOP_PEOPLE = 8          # «кто чаще всего работает» — the length of the list
WENT = ("active", "restored")  # a shift that stayed in the schedule: the person went
# «по …» — the weekdays in the case the hint needs
BY_DAY = ("понедельникам", "вторникам", "средам", "четвергам", "пятницам", "субботам", "воскресеньям")


def _went(s: str = "") -> str:
    """The outings among the past days from ? to ? not including; `s` — the shifts' alias when tables are joined."""
    return (f"{s}shift_date >= ? AND {s}shift_date < ? AND {s}status IN {WENT} "
            f"AND ({s}report_state IS NULL OR {s}report_state != 'no_show') "
            f"AND {s}location IS NOT NULL AND {s}location != ''")


def auto_mode(conn: sqlite3.Connection) -> bool:
    """The setting «Автоматическая оценка точек»: on — the system rates, off — the manager."""
    return bool(app_settings.get_all(conn)[AUTO_SETTING])


def _blank() -> dict:
    return {"outings": 0, "confirmed": 0, "fact": 0, "plan": 0}


def _days(by: dict) -> dict:
    return {d: by.get(d, _blank()) for d in range(7)}


def _totals(by: dict) -> dict:
    total = _blank()
    for st in by.values():
        for k in total:
            total[k] += st[k]
    return total


def pct(fact: int, plan: int) -> int | None:
    """Plan completion, a whole percent; None — there is no plan to compare with."""
    return round(fact / plan * 100) if plan > 0 else None


def by_weekday(conn: sqlite3.Connection, since: date, until: date) -> dict[str, dict]:
    """{point name casefolded: {weekday: outings, confirmed reports, the sums of facts and plans}} for the past
    days from `since` up to `until` not including."""
    out: dict[str, dict] = {}
    for r in conn.execute(
        f"""SELECT location, CAST(strftime('%w', shift_date) AS INTEGER) AS wd, COUNT(*) AS outings,
                   COALESCE(SUM(ok), 0) AS confirmed,
                   COALESCE(SUM(CASE WHEN ok AND fact_volume IS NOT NULL AND volume IS NOT NULL AND volume > 0
                                    THEN fact_volume ELSE 0 END), 0) AS fact,
                   COALESCE(SUM(CASE WHEN ok AND fact_volume IS NOT NULL AND volume IS NOT NULL AND volume > 0
                                    THEN volume ELSE 0 END), 0) AS plan
            FROM (SELECT shift_date, location, fact_volume, volume, report_state IN {limits.ACCEPTED} AS ok
                  FROM shifts WHERE {_went()})
            GROUP BY location, wd""", (since.isoformat(), until.isoformat())):
        st = out.setdefault((r["location"] or "").casefold(), {}).setdefault((r["wd"] + 6) % 7, _blank())
        # SQLite counts the week from Sunday — the app from Monday
        for k in st:
            st[k] += r[k]
    return out


def people_count(conn: sqlite3.Connection, since: date, until: date) -> dict[str, int]:
    """{point name casefolded: how many different people worked there} over the same days."""
    return {(r["location"] or "").casefold(): r["n"] for r in conn.execute(
        f"SELECT location, COUNT(DISTINCT user_id) AS n FROM shifts WHERE {_went()} GROUP BY location",
        (since.isoformat(), until.isoformat()))}


def auto_rating(st: dict) -> str:
    """The system's rating of one weekday by its outings; none — too little data."""
    if st["outings"] < MIN_OUTINGS or st["plan"] <= 0:
        return NONE
    done = st["fact"] / st["plan"] * 100
    return GOOD if done >= GOOD_PCT else AVG if done >= AVG_PCT else BAD


def hint(st: dict, weekday: int) -> str:
    """A line under a weekday for the manager: what the last 90 days say about it."""
    n = f"{st['outings']} {plural(st['outings'], 'выход', 'выхода', 'выходов')}"
    if not st["outings"]:
        return f"По {BY_DAY[weekday]} за 90 дней выходов не было."
    done = pct(st["fact"], st["plan"])
    if done is None:
        return f"По {BY_DAY[weekday]} за 90 дней {n} — плана нет, сравнить не с чем."
    return f"По {BY_DAY[weekday]} за 90 дней {n}, план на {done} %."


def fact(st: dict) -> str:
    """The same numbers as one short line — for the list under the system's chips, whose caption already names
    the last 90 days, so the weekday and the window are not repeated seven times."""
    if not st["outings"]:
        return "выходов не было"
    n = f"{st['outings']} {plural(st['outings'], 'выход', 'выхода', 'выходов')}"
    done = pct(st["fact"], st["plan"])
    return f"{n}, плана нет" if done is None else f"{n}, план {done} %"


def created_days(point: dict, today: date) -> int | None:
    """How many days ago the point was created; None — the date is not readable."""
    try:
        return max(0, (today - date.fromisoformat((point.get("created_at") or "")[:10])).days)
    except ValueError:
        return None


def _place(outings: int, totals: dict[int, int], live: list[dict]) -> dict | None:
    """«3-я из 12» — the point's place among the working points by the outings; equal numbers share a place."""
    if not outings:
        return None
    return {"place": 1 + sum(1 for p in live if totals[p["id"]] > outings), "of": len(live)}


def ratings_on(conn: sqlite3.Connection, points: list[dict], day: date) -> tuple[bool, dict[int, str]]:
    """(the automatic rating is on, {point id: the rating in force on this day}) — for «Распределение»."""
    auto = auto_mode(conn)
    today = today_local()
    quarter = by_weekday(conn, today - timedelta(days=AUTO_DAYS), today) if auto else {}
    ratings = {}
    for p in points:
        if auto:
            st = quarter.get(p["name"].casefold(), {}).get(day.weekday(), _blank())
            ratings[p["id"]] = auto_rating(st)
        else:
            ratings[p["id"]] = svc.parse_point_rating(p.get("rating")).get(day.weekday(), NONE)
    return auto, ratings


def summary(conn: sqlite3.Connection, points: list[dict], today: date | None = None) -> tuple[bool, dict[int, dict]]:
    """(the automatic rating is on, {point id: what its card shows}) — the age, the month's outings and people,
    the place among the points, the ratings of the weekdays."""
    today = today or today_local()
    auto = auto_mode(conn)
    month = by_weekday(conn, today - timedelta(days=PERIODS["month"]), today)
    quarter = by_weekday(conn, today - timedelta(days=AUTO_DAYS), today)
    people = people_count(conn, today - timedelta(days=PERIODS["month"]), today)
    totals = {p["id"]: _totals(month.get(p["name"].casefold(), {}))["outings"] for p in points}
    live = [p for p in points if p["active"]]
    cards: dict[int, dict] = {}
    for p in points:
        key = p["name"].casefold()
        manual = svc.parse_point_rating(p.get("rating"))
        days = _days(quarter.get(key, {}))
        system = {d: auto_rating(st) for d, st in days.items()}
        cards[p["id"]] = {
            "created_days": created_days(p, today),
            "outings_30": totals[p["id"]],
            "people_30": people.get(key, 0),
            "rank_30": _place(totals[p["id"]], totals, live),
            "rating": {str(d): manual.get(d, NONE) for d in range(7)},
            "auto": {str(d): system[d] for d in range(7)},
            "effective": {str(d): system[d] if auto else manual.get(d, NONE) for d in range(7)},
            "hints": {str(d): hint(st, d) for d, st in days.items()},
            "facts": {str(d): fact(st) for d, st in days.items()},
        }
    return auto, cards


def detail(conn: sqlite3.Connection, point: dict, period: str, today: date | None = None) -> dict:
    """The point's statistics screen: a period («месяц», «3 месяца», «всё время»), the totals, every weekday,
    who works there most often, the place among the points."""
    days = PERIODS.get(period)
    if days is None:
        raise ServiceError("Период — месяц, 3 месяца или всё время", 422, "bad_period")
    today = today or today_local()
    since = today - timedelta(days=days) if days else date(2000, 1, 1)  # «всё время» — from the very beginning
    everything = by_weekday(conn, since, today)
    key = point["name"].casefold()
    by = _days(everything.get(key, {}))
    total = _totals(by)
    top = [{"name": svc.full_name(dict(r)), "outings": r["n"]} for r in conn.execute(
        f"""SELECT u.*, COUNT(*) AS n FROM shifts s JOIN users u ON u.id = s.user_id
            WHERE {_went("s.")} AND s.location = ? COLLATE NOCASE
            GROUP BY s.user_id ORDER BY n DESC, u.first_name, u.last_name LIMIT ?""",
        (since.isoformat(), today.isoformat(), point["name"], TOP_PEOPLE))]
    live = svc.list_points(conn)
    totals = {p["id"]: _totals(everything.get(p["name"].casefold(), {}))["outings"] for p in live}
    return {
        "point": {"id": point["id"], "name": point["name"]},
        "period": period, "days": days or None, "from": since.isoformat() if days else None,
        "to": (today - timedelta(days=1)).isoformat(),
        "created_days": created_days(point, today),
        "outings": total["outings"], "confirmed": total["confirmed"],
        "people": people_count(conn, since, today).get(key, 0),
        "fact": total["fact"], "plan": total["plan"], "plan_pct": pct(total["fact"], total["plan"]),
        "weekdays": [{"weekday": d, "outings": st["outings"], "confirmed": st["confirmed"],
                      "plan_pct": pct(st["fact"], st["plan"])} for d, st in by.items()],
        "people_top": top,
        "rank": _place(total["outings"], totals, live),
    }
