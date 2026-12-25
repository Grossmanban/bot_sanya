"""09.12: the demo data of the local stand (scripts/stand.py). The «График» screens are checked against it, so the
seed must keep giving the same picture — whatever the weekday and whatever changes in the schedule rules."""

from datetime import date, datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, assign, calllist, duels, events, ladder, limits, networks, pending, permissions as perms, point_stats
from app import profiles, reports, training
from app import services as svc
from app.api import create_app
from app.auth import validate_init_data
from app.config import settings
from app.notify import Notifier
from app.timeutil import ddmm
from scripts import stand

DAY = timedelta(days=1)
WEEK = 7 * DAY
LIMIT = 120
# the day limit of the stand by the days counted from today: the reserved volume, the day's state, the accepted fact
DAYS = {-2: (120, "full", 15), -1: (115, "low", 24), 0: (115, "low", 0), 1: (50, "open", 0), 2: (25, "open", 0),
        3: (135, "requested", 0), 4: (30, "open", 0), 7: (15, "open", 0), 9: (20, "open", 0)}
REQUEST_DAY = 3      # the full day the employee asks to go out on
REPORT_DUE = 0       # the shift of today — the report is not sent yet


def freeze(monkeypatch, day: date) -> None:
    """Noon of `day` everywhere the clock is bound by name — the seed and the rules see one «today».
    18.12: every app module, not just three — training/waves/events bind now_local by name too, and the
    [mon] variant failed on Sat/Sun when the real clock ran past the seeded training date."""
    import importlib
    import pkgutil

    import app as app_pkg
    from app import timeutil

    moment = datetime.combine(day, time(12), tzinfo=settings.tz)
    iso = moment.isoformat(timespec="seconds")
    modules = [svc, limits, reports, stand, timeutil]
    modules += [importlib.import_module(f"app.{m.name}") for m in pkgutil.iter_modules(app_pkg.__path__)]
    for module in modules:
        for name, value in (("now_local", moment), ("today_local", day), ("now_iso", iso)):
            if hasattr(module, name):
                monkeypatch.setattr(module, name, lambda v=value: v)


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def limit_day(conn, user: dict, day: date) -> dict:
    """The limits entry for `day` from the week it belongs to."""
    offset = (monday_of(day) - monday_of(svc.today_local())).days // 7
    return [d for d in svc.week_view(conn, user, offset)["limits"]["days"] if d["date"] == day.isoformat()][0]


def test_demo_week(conn, monkeypatch):
    """The picture the «График» screens are checked against (a Wednesday, as on the 09.12 screenshots): two worked
    days, a shift today with the report due, one tomorrow, a day off, a full Saturday with a pending request."""
    monday = monday_of(svc.today_local())
    freeze(monkeypatch, monday + 2 * DAY)
    people = stand.seed(conn)

    week = svc.week_view(conn, people["employee"], 0)
    assert [d["date"] for d in week["days"]] == [(monday + i * DAY).isoformat() for i in range(7)]
    assert [d["is_today"] for d in week["days"]] == [False, False, True, False, False, False, False]
    mine = [d["my_shift"] for d in week["days"]]
    assert [(s["status"], s["volume"]) if s else None for s in mine] == [
        ("active", 15), ("active", 20), ("active", 15), ("active", 20), ("pre_declared_off", None), None, None]
    assert [s["fact_volume"] for s in mine[:2]] == [15, 24]
    assert [s["report"]["state"] for s in mine[:2]] == ["approved", "approved"]
    due = [d["date"] for d in week["days"] if d["my_shift"] and d["my_shift"]["report"] and d["my_shift"]["report"]["can_submit"]]
    assert due == [(monday + 2 * DAY).isoformat()]

    info = week["limits"]
    assert info["enabled"] and info["show_numbers"] and not info["is_staff"]
    assert info["week"] == {"done": 39, "requested": 590, "limit": 840, "pct_done": 7}
    assert [(d["state"], d["available"]) for d in info["days"]] == [
        ("full", 0), ("low", 5), ("low", 5), ("open", 70), ("open", 95), ("requested", 0), ("open", 90)]
    assert all(d["over"] is None for d in info["days"])
    assert (info["days"][5]["my_request"]["status"], info["days"][5]["my_request"]["volume"]) == ("pending", 15)

    # the staff see the same week, plus the overshoot of the request
    staff = svc.week_view(conn, people["owner"], 0)["limits"]
    assert staff["is_staff"] and [d["over"] for d in staff["days"]] == [0, 0, 0, 0, 0, 15, 0]

    # 10.12: «Норма выходов» — the employee's personal norm of two is met by four shifts of the week (the
    # pre-declared day off doesn't count), the trainer has the common norm of three with two days booked, and the
    # owner isn't checked against any
    assert week["norm"] == {"required": 2, "done": 4, "left": 0, "days_left": 5, "state": "ok", "personal": True}
    assert svc.week_view(conn, people["trainer"], 0)["norm"] == {
        "required": 3, "done": 2, "left": 1, "days_left": 5, "state": "progress", "personal": False}
    assert svc.week_view(conn, people["owner"], 0)["norm"] is None

    # the days after Sunday are seen next week
    nxt = svc.week_view(conn, people["employee"], 1)
    assert [(d["date"], d["my_shift"]["volume"]) for d in nxt["days"] if d["my_shift"]] == [
        ((monday + 9 * DAY).isoformat(), 15), ((monday + 11 * DAY).isoformat(), 20)]
    assert nxt["limits"]["week"] == {"done": 0, "requested": 35, "limit": 840, "pct_done": 0}


@pytest.mark.parametrize("weekday", range(7), ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_demo_week_on_any_weekday(conn, monkeypatch, weekday):
    """The seed is counted from today, so the stand starts the same on Monday evening and Sunday morning: the days
    before Monday lie in the previous week, the days after Sunday — in the next one."""
    today = monday_of(svc.today_local()) + weekday * DAY
    freeze(monkeypatch, today)
    people = stand.seed(conn)
    artem = people["employee"]

    for back, (reserved, state, fact) in DAYS.items():
        s = svc.get_user_shift_on(conn, artem["id"], today + back * DAY) if fact else None
        if s:
            assert (s["report_state"], s["fact_volume"]) == ("approved", fact)
        d = limit_day(conn, artem, today + back * DAY)
        assert (d["reserved"], d["state"], d["available"], d["done"]) == (reserved, state, max(0, LIMIT - reserved), fact)

    shift = svc.get_user_shift_on(conn, artem["id"], today)
    assert (shift["status"], shift["volume"], shift["report_state"]) == ("active", 15, None)
    assert svc.get_user_shift_on(conn, artem["id"], today + 2 * DAY)["status"] == "pre_declared_off"
    request = limit_day(conn, artem, today + REQUEST_DAY * DAY)
    assert (request["state"], request["my_request"]["status"], request["my_request"]["volume"]) == ("requested", "pending", 15)

    for offset in (-1, 0, 1):
        start = monday_of(today) + offset * WEEK
        inside = [n for n in DAYS if start <= today + n * DAY < start + WEEK]
        wk_done = sum(DAYS[n][2] for n in inside)
        wk_req = sum(DAYS[n][0] for n in inside)
        assert svc.week_view(conn, artem, offset)["limits"]["week"] == {
            "done": wk_done,
            "requested": wk_req,
            "limit": 7 * LIMIT,
            "pct_done": round(wk_done * 100 / wk_req) if wk_req else None,
        }
    week = svc.week_view(conn, artem, 0)
    assert [d["date"] for d in week["days"] if d["is_today"]] == [today.isoformat()]
    due = [d["date"] for d in week["days"] if d["my_shift"] and d["my_shift"]["report"] and d["my_shift"]["report"]["can_submit"]]
    assert due == [(today + REPORT_DUE * DAY).isoformat()]

    # 10.12: «Норма выходов» — on any weekday the employee meets his personal norm of two; the trainer keeps the
    # common norm of three — two shifts of the week on weekdays, one on the weekend, and on Sunday two exits are
    # short with one day left: the «can't be met» red
    assert (week["norm"]["required"], week["norm"]["state"], week["norm"]["personal"]) == (2, "ok", True)
    weekend = weekday >= 5
    assert svc.week_view(conn, people["trainer"], 0)["norm"] == {
        "required": 3, "done": 1 if weekend else 2, "left": 2 if weekend else 1, "days_left": 7 - weekday,
        "state": "risk" if weekday == 6 else "progress", "personal": False}


def test_demo_events(conn, monkeypatch):
    """10.12: the stand's events — a live «who makes more» (results, time and pace, two entries waiting for a
    review), one for three chosen people, a wheel of fortune waiting to be called up and one already turned: the
    demo employee is its winner and has got his bonus (the «События» screens are checked against it)."""
    freeze(monkeypatch, svc.today_local())
    people = stand.seed(conn)
    artem, owner = people["employee"], people["owner"]
    now = svc.now_local()
    feed = events.visible(conn, artem, now)
    assert [(e["title"], e["mode"]) for e in feed] == [
        ("Колесо удачи: вечерняя смена", "raffle"), ("Колесо удачи: дневная смена", "raffle"),
        ("Дневной марафон", "accumulative"), ("Смена лидеров", "first_to_reach")]
    turned, waiting, live, chosen = feed

    # the live one: the employee has been in it for 2 h 10 min, his result is 24 pieces in two hours — 12 шт./час;
    # the board lists everyone who takes part, with a result or without one
    view = events.view(conn, live, artem, now)
    assert view["phase"] == "live" and view["participants"] == len(events.joiners(conn, live)) and view["with_result"] == 5
    assert (view["my"]["participating"], view["my"]["elapsed_min"], view["my"]["pace"], view["my"]["score"]) == (True, 130, 12.0, 24)
    board = [(r["short_name"], r["score"], r["elapsed_min"], r["pace"], r["has_result"]) for r in view["leaderboard"]]
    assert board[:5] == [("Пётр И.", 40, 90, 26.7, True), ("Артём С.", 24, 120, 12.0, True), ("Ольга М.", 18, 125, 8.6, True),
                         ("Дмитрий К.", 14, None, None, True), ("Мария Л.", 9, None, None, True)]
    assert len(board) == 9 and all(row[4] is False for row in board[5:]) and view["summary"] is None
    cards = sorted(events.pending_entries(conn, owner), key=lambda c: -c["value"])
    assert [(c["name"].split()[1], c["value"], c["elapsed_min"], c["pace"]) for c in cards] == [
        ("Дмитрий", 14, 128, 6.6), ("Мария", 9, 125, 4.3)]

    # for three chosen people: they and their manager see it, another network's person doesn't
    view = events.view(conn, chosen, artem, now)
    assert view["phase"] == "upcoming" and view["audience"] == {"kind": "people", "count": 3}
    nikita = svc.get_user_by_tg(conn, 1007)  # of the other network — not chosen: doesn't see the event
    assert chosen["id"] not in {e["id"] for e in events.visible(conn, nikita, now)}
    assert chosen["id"] in {e["id"] for e in events.visible(conn, people["trainer"], now)}

    # the wheel that waits to be called up: three reached the threshold, the rejected screenshot is out
    r = events.view(conn, waiting, artem, now)["raffle"]
    assert (r["state"], r["wheel"], r["auto_min"], r["can_invite"], r["can_spin"]) == ("ready", 3, 3, True, False)

    # the wheel that has turned: former winners were left out turn after turn, the last one is the demo employee
    view = events.view(conn, turned, artem, now)
    r = view["raffle"]
    assert (r["state"], r["winner"]["short_name"], r["prize_paid"], r["prize_amount"]) == ("done", "Артём С.", True, 1000)
    assert [h["user_id"] for h in r["history"]] == list(dict.fromkeys(h["user_id"] for h in r["history"]))
    assert r["history"][-1]["user_id"] == artem["id"] and all(h["by_hand"] for h in r["history"])
    assert [row["short_name"] for row in view["leaderboard"] if row["winner"]] == ["Артём С."]
    paid = conn.execute("SELECT type, amount, status FROM financial_transactions WHERE user_id = ? AND reason LIKE ?",
                        (artem["id"], "Победа в колесе%")).fetchall()
    assert [tuple(row) for row in paid] == [("bonus", 1000, "active")]

    # the staff list names the chosen people and carries the review cards with the time and the pace
    client = TestClient(create_app(conn, Notifier(None, conn)))
    staff = client.get("/api/admin/events", headers={"X-Telegram-Init-Data": stand.init_data()["owner"]}).json()
    assert len(staff["items"]) == 4
    item = next(i for i in staff["items"] if i["id"] == chosen["id"])
    assert item["audience_people"] == [
        {"id": u["id"], "name": name} for u, name in zip(
            (artem, svc.get_user_by_tg(conn, 1002), svc.get_user_by_tg(conn, 1003)),
            ("Соколов Артём", "Ильин Пётр", "Морозова Ольга"))]
    assert sorted((c["value"], c["elapsed_min"], c["pace"]) for c in staff["pending"]) == [(9, 125, 4.3), (14, 128, 6.6)]


@pytest.mark.parametrize("weekday", range(7), ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_demo_events_on_any_weekday(conn, monkeypatch, weekday):
    """The events are counted from the clock too: two wheels are over, one is running, one is tomorrow."""
    freeze(monkeypatch, monday_of(svc.today_local()) + weekday * DAY)
    people = stand.seed(conn)
    now = svc.now_local()
    feed = events.visible(conn, people["employee"], now)
    assert [(e["mode"], events.view(conn, e, people["employee"], now)["phase"]) for e in feed] == [
        ("raffle", "finished"), ("raffle", "finished"), ("accumulative", "live"), ("first_to_reach", "upcoming")]


def test_demo_duels(conn, monkeypatch):
    """10.12: the stand's duels — the demo employee is in six: a race that waits for his own answer, one by entries
    where he can send a result right now, one by yesterday's report (he leads), one by entries with a fine at stake
    (his last result is on check), one tied to the live event (he is behind) and one he won the day before
    yesterday; the staff list holds all six and one card."""
    freeze(monkeypatch, svc.today_local())
    people = stand.seed(conn)
    artem, owner = people["employee"], people["owner"]
    now = svc.now_local()
    views = [duels.view(conn, d, artem, now) for d in duels.mine(conn, artem, now)]
    assert [(v["title"], v["phase"], v["my"]["score"], v["my"]["rival_score"], v["my"]["pending"]) for v in views] == [
        ("Гонка до 30", "offered", 0, 0, False), ("Утренний спурт", "live", 10, 13, False),
        ("Вчерашний отчёт", "live", 24, 0, False), ("Вечерний спарринг", "live", 18, 14, True),
        ("Дуэль на марафоне", "live", 24, 40, False), ("Дуэль дня", "finished", 23, 19, False)]
    # the race is first — it waits for the employee himself; the rival said yes and is «Имя Ф.»
    assert (views[0]["my"]["can_answer"], views[0]["my"]["rival_accepted"], views[0]["a"]["name"]) == (True, True, "Мария Л.")
    assert views[1]["my"]["can_submit"] and views[1]["a"]["name"] == "Ольга М."  # Olga challenges — she is first
    assert views[2]["rule"] == ("Кто больше сделает за период — по отчёту за "
                                + ddmm(date.fromisoformat(views[2]["report_date"])))
    # the fine is at stake; the result on check keeps a new one from being sent
    assert (views[3]["stake"]["line"], views[3]["my"]["can_submit"]) == (f"Проигравший — штраф 5\u00a0шт.", False)
    assert views[4]["source"] == "event" and views[4]["event"]["title"] == "Дневной марафон"
    assert (views[5]["result"], views[5]["my"]["won"], views[5]["stake_outcome"]) == ("win", True, "Приз: энергетик")
    # a rival sees the duel without the manager's rights and only their own results
    assert all(not v["can_manage"] for v in views) and [len(v["entries"]) for v in views] == [0, 1, 0, 3, 0, 2]

    staff = duels.managed(conn, owner)
    assert [(d["title"], d["status"]) for d in staff] == [
        ("Утренний спурт", "active"), ("Вчерашний отчёт", "active"), ("Гонка до 30", "offered"),
        ("Вечерний спарринг", "active"), ("Дуэль на марафоне", "active"), ("Дуэль дня", "finished")]
    cards = duels.pending_entries(conn, owner)
    assert [(c["name"], c["value"], c["elapsed_min"], c["duel"]) for c in cards] == [
        ("Соколов Артём", 7, 125, "Вечерний спарринг")]
    assert [d["id"] for d in duels.managed(conn, people["trainer"])] == [d["id"] for d in staff]  # her network

    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    as_role = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    assert len(client.get("/api/duels", headers=as_role("employee")).json()["items"]) == 6
    assert client.get("/api/me", headers=as_role("employee")).json()["duels"] == 6
    board = client.get("/api/admin/duels", headers=as_role("owner")).json()
    assert len(board["items"]) == 6 and len(board["pending"]) == 1
    # a new duel can be tied to the live marathon and to tomorrow's race (by the frozen clock — not the real one)
    assert {e["title"] for e in duels.event_options(conn, owner, now)} == {"Дневной марафон", "Смена лидеров"}


@pytest.mark.parametrize("weekday", range(7), ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_demo_duels_on_any_weekday(conn, monkeypatch, weekday):
    """The duels are counted from the clock too: one waits for the answer, four run, one is won."""
    freeze(monkeypatch, monday_of(svc.today_local()) + weekday * DAY)
    people = stand.seed(conn)
    now = svc.now_local()
    assert [duels.view(conn, d, people["employee"], now)["phase"] for d in duels.mine(conn, people["employee"], now)] == [
        "offered", "live", "live", "live", "live", "finished"]


def test_demo_points(conn, monkeypatch):
    """11.12: the stand's points — eight weeks of outings: «Азия» is strong on Fridays, so-so on Tuesdays and weak
    on Sundays (the system's rating), «Галерея» is the next most popular, «Европа» is rated by hand and lets one
    person in on Sundays."""
    freeze(monkeypatch, monday_of(svc.today_local()) + 2 * DAY)
    monkeypatch.setattr(point_stats, "today_local", svc.today_local)
    people = stand.seed(conn)
    owner = people["owner"]
    asia, gallery, europa = sorted(svc.list_points(conn), key=lambda p: p["id"])
    d = point_stats.detail(conn, asia, "all")
    assert (d["outings"], d["confirmed"], d["people"], d["rank"]) == (84, 83, 6, {"place": 1, "of": 3})
    # the stand's own two past days fall on Monday (the employee worked) and Tuesday (Olga, no report yet)
    assert [(w["weekday"], w["outings"], w["plan_pct"]) for w in d["weekdays"] if w["outings"]] == [
        (0, 3, 100), (1, 25, 80), (4, 32, 98), (6, 24, 55)]
    assert [p["outings"] for p in d["people_top"]] == [25, 24, 17, 16, 1, 1]  # Olga, Dmitry, Maria, Pyotr, two singles
    assert point_stats.detail(conn, gallery, "all")["rank"] == {"place": 2, "of": 3}
    assert point_stats.detail(conn, europa, "all")["outings"] == 26
    assert point_stats.detail(conn, gallery, "quarter")["outings"] == 60  # all eight weeks are inside the quarter

    none = {str(day): "none" for day in range(7)}
    auto, cards = point_stats.summary(conn, svc.list_points(conn))
    assert not auto
    assert {day: r for day, r in cards[asia["id"]]["auto"].items() if r != "none"} == {
        "0": "good", "1": "avg", "4": "good", "6": "bad"}
    assert cards[asia["id"]]["effective"] == none and cards[asia["id"]]["rank_30"] == {"place": 1, "of": 3}
    assert cards[europa["id"]]["rating"] == {**none, "0": "good", "3": "avg", "6": "bad"}
    assert cards[europa["id"]]["hints"]["3"] == "По четвергам за 90 дней 24 выхода, план на 90 %."
    assert cards[asia["id"]]["hints"]["2"] == "По средам за 90 дней выходов не было."

    # «Распределение»: the Sunday limit of «Европа» is one, the general — three
    sunday = monday_of(svc.today_local()) + 6 * DAY
    row = {p["name"]: p for p in assign.day(conn, owner, sunday)["points"]}
    assert (row["Европа"]["capacity_today"], row["Европа"]["capacity"], row["Европа"]["rating"]) == (1, 3, "bad")
    assert (row["Азия"]["capacity_today"], row["Азия"]["rating"]) == (None, "none")
    monday = {p["name"]: p for p in assign.day(conn, owner, sunday - 6 * DAY)["points"]}
    assert (monday["Европа"]["capacity_today"], monday["Европа"]["rating"]) == (3, "good")  # the general limit

    # the switch on: the system rates, the hand's ratings wait
    app_settings.update(conn, {"points_auto_rating": True})
    on, ratings = point_stats.ratings_on(conn, svc.list_points(conn), sunday)
    assert on and ratings == {asia["id"]: "bad", gallery["id"]: "none", europa["id"]: "none"}  # the system's only
    auto, cards = point_stats.summary(conn, svc.list_points(conn))
    assert auto and cards[europa["id"]]["effective"] == {**none, "3": "good"}  # the system's, the hand's wait
    assert cards[europa["id"]]["rating"] == {**none, "0": "good", "3": "avg", "6": "bad"}

    client = TestClient(create_app(conn, Notifier(None, conn)))
    as_owner = {"X-Telegram-Init-Data": stand.init_data()["owner"]}
    body = client.get("/api/admin/points", headers=as_owner).json()
    assert body["auto_rating"] is True and [p["outings_30"] > 0 for p in body["items"]] == [True, True, True]
    stats = client.get(f"/api/admin/points/{asia['id']}/stats?period=all", headers=as_owner).json()
    assert (stats["outings"], stats["plan_pct"], len(stats["people_top"])) == (84, 80, 6)


@pytest.mark.parametrize("weekday", range(7), ids=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
def test_demo_points_on_any_weekday(conn, monkeypatch, weekday):
    """The outings are counted from the clock too: 84, 60 and 26 — with the stand's own two past days — whatever the day."""
    freeze(monkeypatch, monday_of(svc.today_local()) + weekday * DAY)
    monkeypatch.setattr(point_stats, "today_local", svc.today_local)
    stand.seed(conn)
    assert [point_stats.detail(conn, p, "all")["outings"] for p in sorted(svc.list_points(conn), key=lambda p: p["id"])] == [
        84, 60, 26]


def test_stand_opens_as_each_person(conn):
    """The init data the stub hands to the app is signed the way the app checks it: owner, trainer and employee."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    for role, person in stand.PEOPLE.items():
        assert validate_init_data(init[role], settings.bot_token, 3600)["id"] == person["id"]
        me = client.get("/api/me", headers=header(role)).json()
        assert me["registered"] and me["user"]["telegram_id"] == person["id"]
        assert (me["user"]["role"], me["role_title"]) == (role, perms.ROLE_TITLES[role])
        # everyone is in one network — the header shows its name beside the wordmark, as for real people
        assert me["network"] == "Москва"
    # the trainer has five tabs in the bottom menu (График, Обучение, Карьера, Профиль, Тренер): BUG-9 is checked on the stand
    trainer = client.get("/api/me", headers=header("trainer")).json()
    assert trainer["training"] is True and trainer["ladder_enabled"] is True
    week = client.get("/api/schedule/week", headers=header("employee")).json()
    assert week["limits"]["enabled"] and not week["limits"]["is_staff"] and len(week["days"]) == 7
    assert client.get("/api/schedule/week", headers=header("owner")).json()["limits"]["is_staff"]
    # the New Year theme and the snow reach the app; both are off until the owner turns them on, independently
    me = client.get("/api/me", headers=header("employee")).json()
    assert me["festive_theme"] is False and me["snow_enabled"] is False
    app_settings.update(conn, {"festive_theme": True})
    me = client.get("/api/me", headers=header("employee")).json()
    assert me["festive_theme"] is True and me["snow_enabled"] is False
    app_settings.update(conn, {"snow_enabled": True})
    assert client.get("/api/me", headers=header("employee")).json()["snow_enabled"] is True
    # «моё место» in the rating: one own row for everyone, under the anonymity protections too
    app_settings.update(conn, {"ladder_hide_names": True, "ladder_block_profiles": True})
    for role in stand.PEOPLE:
        items = client.get("/api/ladder/leaderboard", headers=header(role)).json()
        assert items["protected"] == (role == "employee")
        mine = [r for r in items["items"] if r["mine"]]
        assert len(mine) == 1
        assert "user_id" in mine[0]  # хотфикс 10.12: user_id есть и при защите — по нему открывается шторка достижений
        assert ("telegram_id" in mine[0]) == (role != "employee")  # Telegram-идентификаторы — только стаффу
        assert (mine[0]["name"].startswith("Сотрудник №")) == (role == "employee")
    # посев начисляет LP вручную — рейтинг и лестница стоят на ненулевых числах (призёры 860/610/470, у Артёма есть списание)
    board = client.get("/api/ladder/leaderboard", headers=header("owner")).json()["items"]
    assert [r["lp"]["total"] for r in board[:3]] == [860, 610, 470]
    artem = [r for r in board if r["mine"] is False and r["lp"]["total"] == 265]
    assert artem and artem[0]["week"]["deducted"] == 10


def test_stand_admin_person(conn, monkeypatch):
    """STAND_ADMIN=1 (11.12): the fourth person — an administrator. He has «Настройки» (the trainer has none at all),
    but not the owner's parts of it: the rates he only reads and cannot change, «Фонд» is closed."""
    people = stand.seed(conn, admin=True)
    monkeypatch.setitem(stand.PEOPLE, "admin", stand.ADMIN)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    as_role = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    assert people["admin"]["role"] == "admin" and validate_init_data(init["admin"], settings.bot_token, 3600)["id"] == 1010
    me = client.get("/api/me", headers=as_role("admin")).json()
    assert (me["user"]["role"], me["role_title"]) == ("admin", perms.ROLE_TITLES["admin"])
    assert {"settings"} <= set(me["capabilities"]) and not {"money", "finance"} & set(me["capabilities"])
    assert client.get("/api/admin/settings", headers=as_role("trainer")).status_code == 403
    got = client.get("/api/admin/settings", headers=as_role("admin"))
    assert got.status_code == 200 and got.json()["settings"]["feed_hide_after_days"] == 7
    changed = client.patch("/api/admin/settings", headers=as_role("admin"), json={"feed_hide_after_days": 14})
    assert changed.status_code == 200 and changed.json()["settings"]["feed_hide_after_days"] == 14
    # the rates are the owner's: an administrator does not even see them and cannot change them
    assert "rate_base" not in got.json()["settings"] and "rate_base" in client.get(
        "/api/admin/settings", headers=as_role("owner")).json()["settings"]
    assert client.patch("/api/admin/settings", headers=as_role("admin"), json={"rate_base": 125}).status_code == 403
    assert client.get("/api/admin/finance", headers=as_role("admin")).status_code == 403


def test_demo_rating(conn):
    """The stand's rating has something to look at: different statuses, balances and achievements (09.12)."""
    people = stand.seed(conn)
    rows = ladder.leaderboard(conn, people["employee"])["items"]
    assert [(r["place"], r["status"], r["lp"]["total"]) for r in rows] == [
        (1, "PRIME", 860), (2, "HUSTLER", 610), (3, "CHAMP", 470), (4, "GRINDER", 310),
        (5, "GRINDER", 265), (6, "BROKE", 90), (7, "BROKE", 0)]
    assert [len(r["achievements"]) for r in rows] == [3, 2, 2, 1, 1, 0, 0]
    assert [r["place"] for r in rows if r["mine"]] == [5]
    # the moves against last week's snapshot (10.12): the owner passed two, Olga passed Artyom, he lost a place
    assert [r["week_delta"] for r in rows] == [2, -1, -1, 1, -1, 0, 0]
    # the second network (10.12) is here for the call list only — out of the rating
    assert {r["name"] for r in rows} == {"Саня В.", "Вера К.", "Артём С.", "Пётр И.", "Ольга М.", "Дмитрий К.", "Мария Л."}


def test_demo_fund(conn):
    """11.12: «Фонд» on the stand — switched on, for the owner only; tasks in every state, expenses of every status,
    two checks and a correction. The demo is made by the real logic, so the sums are true, not painted."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    s = client.get("/api/admin/finance", headers=header("owner")).json()
    assert s["enabled"] is True
    assert (s["split"]["ops_pct"], s["split"]["team_pct"], s["split"]["reserve_pct"]) == (50, 20, 30)
    total = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM fund_ops").fetchone()[0]
    assert total > 0 and s["balances"]["total"] == total
    assert sum(s["balances"][c] for c in ("ops", "team", "reserve")) == total
    # the manual story: 2 300 in the queue and 16 700 in three open tasks; 11.12 (этап 2): the automatic sources
    # add a referral of 1 500 to the queue and the second payout's task of 310 (the first payout's task of 310
    # was paid before the payout was annulled — it waits for a check, nothing is left to bring in)
    assert (s["expected"]["queued"], s["expected"]["tasks"], s["expected"]["count"]) == (3_800, 17_010, 5)
    assert s["reserve_target"] == 150_000 and s["big_expense"] == 30_000 and 0 < s["reserve_progress"] < 100
    tasks = client.get("/api/admin/finance/tasks", headers=header("owner")).json()["items"]
    by = {}
    for t in tasks:
        by[t["status"]] = by.get(t["status"], 0) + 1
    assert by == {"full": 2, "pending": 3, "partial": 1, "check": 1, "annulled": 1}
    # the fund's own work: the task of the annulled payout needs a check, the task of the new one waits for the
    # money, the referral stage waits in the queue; the check is closed by the owner's confirmation
    check = next(t for t in tasks if t["status"] == "check")
    assert (check["paid"], check["excess"], check["left"]) == (310, 310, 0)
    waiting = [t for t in tasks if t["status"] == "pending" and t["payout_ids"]]
    assert len(waiting) == 1 and waiting[0]["left"] == 310
    assert [d["title"] for d in waiting[0]["detail"]] == ["Дополнительные штрафы компании", "Налог на лень"]
    queued = client.get("/api/admin/finance/accruals?status=queued", headers=header("owner")).json()["items"]
    assert sorted(a["kind"] for a in queued) == ["manual", "referral"]
    r = client.post(f"/api/admin/finance/tasks/{check['id']}/check", json={"idempotency_key": svc.new_key()},
                    headers=header("owner"))
    assert r.status_code == 200 and r.json()["task"]["status"] == "full" and r.json()["task"]["excess"] == 0
    expenses = client.get("/api/admin/finance/expenses", headers=header("owner")).json()["items"]
    # what the screen asks by default: hidden=false leaves the hidden ones out
    assert [e["title"] for e in client.get("/api/admin/finance/expenses?hidden=false", headers=header("owner")).json()["items"]
            if e["hidden"] == 1] == []
    by = {}
    for e in expenses:
        by[e["status"]] = by.get(e["status"], 0) + 1
    assert by == {"posted": 7, "partial_refund": 1, "planned": 1, "draft": 1, "annulled": 1}
    assert {e["title"] for e in expenses if e["big"]} == {"Аренда офиса", "Корпоратив", "Ноутбук для стажёра", "Поездка в Петербург"}
    assert [e["title"] for e in expenses if e["hidden"] == 1] == ["Канцелярия"]
    assert [e["title"] for e in expenses if e["refunds"]] == ["Оборудование для точки"]
    # two expenses carry receipts; on the stand a receipt is a real picture through the real route — the owner's only
    with_receipts = [e for e in expenses if e["media"]]
    assert {e["title"] for e in with_receipts} == {"Аренда офиса", "Оборудование для точки"}
    assert [len(e["media"]) for e in with_receipts] == [2, 1]
    photo = client.get(with_receipts[0]["media"][1], headers=header("owner"))
    assert photo.status_code == 200 and photo.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get(with_receipts[0]["media"][0], headers=header("trainer")).status_code == 403
    # the list contract of the screens: the whole filter is counted, the system's state is in every answer
    page = client.get("/api/admin/finance/expenses?limit=3", headers=header("owner")).json()
    assert len(page["items"]) == 3 and page["total"] == 11 and page["enabled"] is True
    assert page["sums"]["posted"]["count"] == 7
    tasks = client.get("/api/admin/finance/tasks?status=open", headers=header("owner")).json()
    assert tasks["total"] == 4  # the check of the annulled payout's task is closed above
    assert all(t["left"] > 0 for t in tasks["items"])
    recs = client.get("/api/admin/finance/reconciliations", headers=header("owner")).json()["items"]
    assert len(recs) == 2 and recs[0]["difference"] == -350 and recs[1]["difference"] == 0
    assert conn.execute("SELECT COUNT(*) FROM fund_audit").fetchone()[0] > 30
    assert conn.execute("SELECT COUNT(*) FROM fund_ops WHERE kind = 'correction'").fetchone()[0] == 1
    # the history is spread over two months, not made in one second
    oldest = conn.execute("SELECT MIN(created_at) FROM fund_ops").fetchone()[0]
    assert (datetime.now(settings.tz) - datetime.fromisoformat(oldest)).days > 30
    # …and reads as one story: down the audit the dates never go forward, the money never comes back before the
    # expense was paid, a check that found a shortage is not older than the correction it follows
    stamps = [r[0] for r in conn.execute("SELECT created_at FROM fund_audit ORDER BY id DESC")]
    assert stamps == sorted(stamps, reverse=True)
    assert conn.execute("""SELECT COUNT(*) FROM fund_refunds r JOIN fund_expenses e ON e.id = r.expense_id
                           WHERE r.created_at < e.created_at""").fetchone()[0] == 0
    assert conn.execute("""SELECT COUNT(*) FROM fund_reconciliations rec, fund_ops o
                           WHERE o.kind = 'correction' AND rec.id = 2 AND rec.created_at < o.created_at""").fetchone()[0] == 0
    # the section is the owner's alone: the capability is in his list and in nobody else's
    for role in stand.PEOPLE:
        caps = client.get("/api/me", headers=header(role)).json()["capabilities"]
        assert ("finance" in caps) == (role == "owner")
        assert client.get("/api/admin/finance", headers=header(role)).status_code == (200 if role == "owner" else 403)


def test_demo_calls(conn):
    """10.12: the stand has someone to call — numbers of most people, two without a number, one request waiting
    for a call and tomorrow's list called through halfway (the «Обзвон» screens are checked against it)."""
    people = stand.seed(conn)
    tomorrow = svc.today_local() + DAY
    view = calllist.day_view(conn, people["owner"], tomorrow)
    names = {u["id"]: f"{u['first_name']} {u['last_name']}" for u in view["users"]}
    # everyone but the caller: the team and the five of the onboarding demo (18.12), without numbers
    assert len(view["users"]) == 14 and people["owner"]["id"] not in names
    called = {names[uid]: calllist.TITLES[c["result"]] for uid, c in view["calls"].items()}
    assert called == {"Артём Соколов": "Выйдет", "Мария Лебедева": "Не выйдет", "Пётр Ильин": "Перезвонить",
                      "Ольга Морозова": "Не берёт", "Вера Кузнецова": "Выйдет", "Никита Орлов": "Не берёт"}
    with_number = {names[uid] for uid in view["contacts"]}
    assert with_number == {"Артём Соколов", "Пётр Ильин", "Ольга Морозова", "Дмитрий Ковалёв", "Никита Орлов",
                           "Полина Захарова", "Семён Волков"}
    artem = next(uid for uid, n in names.items() if n == "Артём Соколов")
    assert [(c["primary"], c["label"]) for c in view["contacts"][artem]] == [(True, None), (False, "Запасной")]
    # Dmitry asks for a second number — the request waits in «Изменения профилей» until someone calls
    waiting = profiles.pending_list(conn, people["owner"])
    assert [(r["kind"], [c["phone"] for c in r["data"]["contacts"]]) for r in waiting if r["kind"] == "contacts"] == [
        ("contacts", ["+79093334455", "+79850001122"])]
    # networks give the filter something to divide: three networks in the list (18.12: «Север» of the staffing demo);
    # Лев of that demo is in the list without a network
    nets = networks.names(conn)
    assert sorted(n for n in {nets.get(u["network_id"]) for u in view["users"]} if n) == ["Москва", "Питер", "Север"]


def test_demo_candidates(conn):
    """18.12 (анкета кандидата): two more people on the stand. «candidate» — Ольга Приорова: the block of experience is
    filled, the application is a priority one and waits for a training day with Вера assigned; she may rewrite the
    questionnaire. «newbie» opened the app by Вера's live link — the questionnaire with the list of directions waits
    for him. Семён Волков's questionnaire is from before the update: his card says «не заполнено»."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    for role, person in stand.CANDIDATES.items():
        assert validate_init_data(init[role], settings.bot_token, 3600)["id"] == person["id"]
    me = client.get("/api/me", headers=header("candidate")).json()
    assert me["registered"] and me["user"]["status"] == "pending"
    pri = me["application"]
    assert (pri["status"], pri["editable"], pri["updated"], pri["priority"]) == ("scheduled", True, False, True)
    assert (pri["form"]["exp_kind"], pri["form"]["exp_people"]) == ("people", ["Продажи", "Промоутер"])
    assert me["experience_directions"] == ["Промоутер", "Продажи", "Обзвон по телефону"]
    new = client.get("/api/me", headers=header("newbie")).json()
    assert (new["registered"], new["entry"]) == (False, "ref")
    assert new["experience_directions"] == me["experience_directions"]
    vera = svc.get_user_by_tg(conn, 1006)
    (card,) = [a for a in client.get("/api/admin/onboarding?tab=scheduled", headers=header("owner")).json()["items"] if a["id"] == pri["id"]]
    experience = "Работал с людьми — Продажи, Промоутер · 6 месяцев"
    assert (card["id"], card["experience"], card["trainer"]["id"]) == (pri["id"], experience, vera["id"])
    new_tab = client.get("/api/admin/onboarding?tab=new", headers=header("owner")).json()
    (old,) = [a for a in new_tab["items"] if a["full_name"].startswith("Волков")]
    assert old["experience"] is None and old["exp_kind"] is None and old["refresh"] is None
    (mine,) = [a for a in client.get("/api/training", headers=header("trainer")).json()["items"] if a["id"] == pri["id"]]
    assert mine["experience"] == experience
    # «Обновить анкету»: the same application with a new time of saving; the training assignment stays
    saved = client.post("/api/me/application", headers=header("candidate"),
                        json={**pri["form"], "communication": 9, "truthful": True, "consent": True,
                              "application_id": pri["id"]}).json()["application"]
    assert (saved["status"], saved["form"]["communication"]) == ("scheduled", 9)
    again = client.get("/api/me", headers=header("candidate")).json()["application"]
    assert (again["id"], again["updated"]) == (pri["id"], True)
    assert again["form"]["communication"] == 9 and again["form"]["exp_people"] == ["Продажи", "Промоутер"]
    (card,) = [a for a in client.get("/api/admin/onboarding?tab=scheduled", headers=header("owner")).json()["items"] if a["id"] == pri["id"]]
    assert (card["communication"], card["trainer"]["id"], card["experience"]) == (9, vera["id"], experience)
    assert conn.execute("SELECT COUNT(*) FROM applications WHERE user_id = (SELECT id FROM users WHERE telegram_id = 1021)"
                        ).fetchone()[0] == 1


def test_demo_refresh(conn):
    """18.12 (актуализация анкет): the stand's «Актуализация» — Семён Волков waits in the pool; Ева Жданова was asked
    three hours ago, Глеб Поздняков — three days ago (reminded, «Просрочено»), Дина Романова updated her questionnaire,
    Тимофей Ершов refused the onboarding. The pill counts the overdue ones; the cards carry their marks in the common
    tabs; Вера, who invited them all, sees the refusal in her referrals — and nothing more about it."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    listed = client.get("/api/admin/onboarding/refresh", headers=header("owner")).json()
    assert [a["full_name"].split()[0] for a in listed["pool"]] == ["Волков"]
    assert listed["counts"] == {"pool": 1, "pending": 1, "overdue": 1, "done": 1, "declined": 1, "undelivered": 0}
    asked = {a["full_name"].split()[0]: a for a in listed["items"]}
    assert set(asked) == {"Жданова", "Поздняков", "Романова", "Ершов"}
    eva = asked["Жданова"]["refresh"]
    assert (eva["state"], eva["reminded"], eva["overdue_at"], eva["sent_text"], eva["wait"]) == ("pending", False, None, eva["sent_text"], eva["wait"])
    gleb = asked["Поздняков"]["refresh"]
    assert gleb["state"] == "overdue" and gleb["reminded"] and gleb["overdue_text"] and gleb["overdue_wait"] and gleb["wait"]
    assert (asked["Романова"]["refresh"]["state"], asked["Романова"]["refresh"]["refreshed_text"] is not None) == ("done", True)
    assert asked["Романова"]["experience"] == "Работал с людьми — Продажи · 4 месяца"
    assert asked["Ершов"]["refresh"]["state"] == "declined" and asked["Ершов"]["reject_side"] == "candidate"
    # the pill on the tab is the number of those past the time limit; the cards in the common tabs carry the marks
    # (Глеб has his trainer — he is in «На обучении», the others wait for consideration)
    cards = {a["full_name"].split()[0]: a for tab in ("new", "scheduled")
             for a in client.get(f"/api/admin/onboarding?tab={tab}", headers=header("owner")).json()["items"]}
    assert client.get("/api/admin/onboarding?tab=new", headers=header("owner")).json()["counts"]["refresh"] == 1
    assert (cards["Поздняков"]["refresh"]["state"], cards["Романова"]["refresh"]["state"]) == ("overdue", "done")
    assert (cards["Жданова"]["refresh"]["state"], cards["Волков"]["refresh"]) == ("pending", None)
    # the trainer's «Обучение» card carries the same mark — Глеб is Вера's candidate
    (taught,) = [a for a in client.get("/api/training", headers=header("trainer")).json()["items"]
                 if a["full_name"].startswith("Поздняков")]
    assert taught["refresh"]["state"] == "overdue" and taught["trainer"]["id"] == svc.get_user_by_tg(conn, 1006)["id"]
    (refused,) = client.get("/api/admin/onboarding?tab=rejected", headers=header("owner")).json()["items"]
    assert refused["reject_side"] == "candidate" and refused["decided_at"] < svc.now_iso()
    # what the candidates themselves see
    late = client.get("/api/me", headers=header("late")).json()["application"]
    assert late["status"] == "scheduled" and late["refresh"]["state"] == "overdue" and late["editable"] is True
    mine = client.get("/api/me", headers=header("refused")).json()
    assert mine["user"]["status"] == "rejected" and mine["application"]["reject_side"] == "candidate"
    # the inviter's «Мои рефералы»: the refusal is seen, the reason and the dates are not told
    mine = client.get("/api/me/referrals", headers=header("trainer")).json()["items"]
    (card,) = [r for r in mine if r["name"] == "Тимофей Е."]            # the list names people «Имя Ф.»
    assert card["status"] == "rejected" and card["declined"] is True and "decided_at" not in card
    assert [r["declined"] for r in mine if r["name"] in ("Ева Ж.", "Глеб П.", "Дина Р.")] == [False, False, False]


def test_demo_training_day(conn):
    """18.12 (обучающие на дату): the stand's «Обучающие» — the day after tomorrow Вера is ready for one and has two
    assigned (past the recommended), the owner is ready for two; under the list — Глеб and Ольга with the time and
    the place. A third candidate for Вера on that date gets the server's warning from the assignment form and goes
    through with «Всё равно назначить»; Вера reads the same list through «Обучение», a plain employee may not."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    vera = svc.get_user_by_tg(conn, 1006)
    owner = svc.get_user_by_tg(conn, 999)
    day = (svc.today_local() + timedelta(days=2)).isoformat()
    view = client.get(f"/api/training-day?day={day}", headers=header("owner")).json()
    ready = {t["name"]: t for t in view["trainers"] if t["ready"]}
    assert (ready["Кузнецова Вера"]["recommended"], ready["Кузнецова Вера"]["current"]) == (1, 2)
    assert (ready["Владелец Саня"]["recommended"], ready["Владелец Саня"]["current"]) == (2, 0)
    assert [(a["full_name"].split()[0], a["time"], a["location"], a["trainer_name"], a["confirmed"]) for a in view["assigned"]] == [
        ("Поздняков", "11:00", "Азия", "Кузнецова Вера", False), ("Приорова", "12:00", "Азия", "Кузнецова Вера", False)]
    assert (view["current"], view["recommended"]) == (2, 3)
    assert client.get(f"/api/training-day?day={day}", headers=header("trainer")).status_code == 200
    assert client.get("/api/training-day", headers=header("employee")).status_code == 403
    # the third one for Вера on that date: the form gets the warning first, then «Всё равно назначить»
    volkov = conn.execute("SELECT id FROM applications WHERE user_id = (SELECT id FROM users WHERE telegram_id = 1023)"
                          ).fetchone()[0]
    training.assign_trainer(conn, owner, volkov, vera["id"], svc.new_key())
    body = {"date": day, "time": "13:00", "location": "Азия", "trainer_id": vera["id"]}
    r = client.post(f"/api/admin/onboarding/{volkov}/training", json={**body, "idempotency_key": svc.new_key()}, headers=header("owner"))
    assert r.status_code == 409 and r.json()["code"] == "trainer_overloaded" and "Кузнецова Вера" in r.json()["detail"]
    r = client.post(f"/api/admin/onboarding/{volkov}/training", json={**body, "force": True, "idempotency_key": svc.new_key()},
                    headers=header("owner"))
    assert r.status_code == 200 and r.json()["application"]["training_date"] == day
    view = client.get(f"/api/training-day?day={day}", headers=header("owner")).json()
    assert (view["current"], [a["time"] for a in view["assigned"]]) == (3, ["11:00", "12:00", "13:00"])


def test_demo_wave(conn):
    """18.12 (приглашения на дату): the stand's «Приглашения» — a fresh wave: Дина answered «могу» twenty minutes after
    the message, Ева — five, Семён — «не могу», the message to Глеб was not delivered («Повторить недоставленным» goes
    to him alone); an older wave: Глеб has not answered for three days («Просрочено», reminded). The trainers of the
    fresh wave are the ready list of its date; the wizard of that date says who is invited there already; the pill of
    the tab counts those who said «могу». 18.12 (ТЗ онбординга §6): those who can go by the rating — Дина above Евы
    whatever the answer time; the wizard's list is by the rating too, each with the explanation. 18.12 (окончательный
    выбор, ТЗ онбординга §5): the third wave — the choice is made: Кира is taken with Вера and confirmed by her «могу»,
    Нина is taken without an answer and waits for her confirmation, Марк agreed and is not taken."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    header = lambda role: {"X-Telegram-Init-Data": init[role]}  # noqa: E731
    h = header("owner")
    listed = client.get("/api/admin/training-waves", headers=h).json()["items"]
    assert [w["status"] for w in listed] == ["selected", "sent", "sent"]  # the latest first: with the choice, fresh, older
    final_id, fresh_id, older_id = [w["id"] for w in listed]
    fresh = client.get(f"/api/admin/training-waves/{fresh_id}", headers=h).json()
    first = lambda items: [i["full_name"].split()[0] for i in items]  # noqa: E731
    assert first(fresh["can"]) == ["Романова", "Жданова"] and first(fresh["cannot"]) == ["Волков"]  # by the rating
    assert [i["rating"]["score"] for i in fresh["can"]] == [71, 34] and [p["title"] for p in fresh["can"][0]["rating"]["parts"]] == [
        "Опыт с людьми", "Продажи", "Общение 7/10", "2 дня", "Ждёт 5 дней"]
    assert (fresh["can"][0]["answer_minutes"], fresh["can"][1]["answer_minutes"], fresh["cannot"][0]["answer_minutes"]) == (20.0, 5.0, 40.0)
    assert (fresh["counts"]["total"], fresh["counts"]["delivered"], fresh["counts"]["undelivered"], fresh["counts"]["can"]) == (4, 3, 1, 2)
    assert [(t["name"], t["recommended"]) for t in fresh["trainers"]] == [("Владелец Саня", 2), ("Кузнецова Вера", 1)]
    assert (fresh["time"], fresh["location"], fresh["weekday"] in ("вторник", "четверг")) == ("12:00", "Азия", True)
    older = client.get(f"/api/admin/training-waves/{older_id}", headers=h).json()
    gleb = older["waiting"][0]
    assert first(older["waiting"]) == ["Поздняков"] and older["counts"]["overdue"] == 1
    assert gleb["state"] == "overdue" and gleb["reminded"] and gleb["overdue_text"] and gleb["answer"] is None
    # the ready list of the date is the fresh wave's trainers
    ready = client.get(f"/api/training-day?day={fresh['date']}", headers=h).json()
    assert {t["name"]: t["recommended"] for t in ready["trainers"] if t["ready"]} == {"Владелец Саня": 2, "Кузнецова Вера": 1}
    # the wizard of that date: who fits, with the note that they are invited already — by the rating
    material = client.get(f"/api/admin/training-waves/new?date={fresh['date']}", headers=h).json()
    by_name = {c["full_name"].split()[0]: c for c in material["candidates"]}
    assert set(by_name) == {"Романова", "Жданова", "Волков", "Поздняков"} and by_name["Романова"]["invited"]["answer"] == "can"
    assert [c["full_name"].split()[0] for c in material["candidates"]] == ["Романова", "Поздняков", "Жданова", "Волков"]
    assert [c["rating"]["score"] for c in material["candidates"]] == [71, 34, 34, 25] and material["sales"] is True
    assert (material["time"], material["location"]) == ("14:00", "Азия")  # of the last wave
    assert client.get("/api/admin/onboarding?tab=new", headers=h).json()["counts"]["waves"] == 2  # «могу» of the open waves only
    assert client.get("/api/admin/training-waves", headers=header("trainer")).status_code == 403
    assert client.get("/api/admin/training-waves", headers=header("employee")).status_code == 403
    # the candidate's card says where they were invited and how they answered
    board = client.get("/api/admin/onboarding?tab=new", headers=h).json()
    (dina,) = [a for a in board["items"] if a["full_name"].startswith("Романова")]
    assert [(x["date"], x["time"], x["status"]) for x in dina["invitations"]] == [(fresh["date"], "12:00", "can")]
    # the wave with the choice made: the taken with their trainer and the one agreed but not taken; the trainers of
    # the choice with their seats and the load of the date
    final = client.get(f"/api/admin/training-waves/{final_id}", headers=h).json()
    assert (final["time"], final["location"], final["weekday"], final["counts"]["selected"]) == ("14:00", "Азия", "понедельник", 2)
    rest = {i["full_name"].split()[0]: (i["status"], i["trainer"] and i["trainer"]["name"], i["ended"]) for i in final["rest"]}
    assert rest == {"Орлова": ("selected", "Кузнецова Вера", None), "Сухов": ("not_selected", None, None),
                    "Белова": ("selected", "Владелец Саня", None)}
    assert first(final["cannot"]) == ["Фролов"] and (final["can"], final["waiting"]) == ([], [])
    # after the choice Нина answered «не могу» — the history only; the staff decide whether to cancel the training
    nina = next(i for i in final["rest"] if i["full_name"].startswith("Белова"))
    assert (nina["late_answer"], nina["late_answer_title"]) == ("cannot", "Я не могу") and nina["status"] == "selected"
    # what the taken see themselves: Кира's record is confirmed — by her answer
    mine = client.get("/api/me", headers=header("chosen")).json()["application"]
    assert (mine["status"], mine["training"]["training_date"], mine["training"]["training_confirmed_at"] is not None) == (
        "scheduled", final["date"], True)
    assert [(o["name"], o["recommended"], o["current"]) for o in final["options"]] == [
        ("Владелец Саня", 2, 1), ("Кузнецова Вера", 1, 1)] and final["seats"] == 3
    # the taken are «На обучении» as after the usual assignment: Кира confirmed by her answer, Нина — not yet;
    # Марк is back among those waiting for consideration
    board = {a["full_name"].split()[0]: a for a in client.get("/api/admin/onboarding?tab=scheduled", headers=h).json()["items"]}
    assert (board["Орлова"]["trainer"]["name"], board["Орлова"]["training_confirmed_at"] is not None) == ("Кузнецова Вера", True)
    assert (board["Белова"]["trainer"]["name"], board["Белова"]["training_confirmed_at"]) == ("Владелец Саня", None)
    assert [(x["date"], x["time"], x["status"]) for x in board["Орлова"]["invitations"]] == [(final["date"], "14:00", "selected")]
    (mark,) = [a for a in client.get("/api/admin/onboarding?tab=new", headers=h).json()["items"] if a["full_name"].startswith("Сухов")]
    assert (mark["status"], mark["invitations"][0]["status"], mark["invitations"][0]["answer_title"]) == ("new", "not_selected", "Я могу")


def test_demo_placement(conn):
    """18.12 (переход в штат и история, ТЗ онбординга §11–12, §15): the stand's staffing — the network «Север» of
    Максим with the instructor Ира is what «Выдать доступ» and «Принять в команду» offer; Лев got the access without a
    network (the owner's «Не распределены по сети» counts him), Алиса — at once in «Север» under Ира, though it was Вера
    who taught her. Through the routes: the access with the network, the acceptance with the network; the history
    tells the whole path, newest first."""
    stand.seed(conn)
    client = TestClient(create_app(conn, Notifier(None, conn)))
    init = stand.init_data()
    h = {"X-Telegram-Init-Data": init["owner"]}
    name = lambda tg: svc.full_name(svc.get_user_by_tg(conn, tg))  # noqa: E731
    owner = svc.get_user_by_tg(conn, 999)
    board = client.get("/api/admin/onboarding?tab=internship", headers=h).json()
    assert [n["name"] for n in board["networks"]] == ["Москва", "Питер", "Север"]  # by name; «Москва» has neither a head nor instructors
    north = board["networks"][2]
    assert north == {"id": north["id"], "name": "Север", "trainer": {"id": svc.get_user_by_tg(conn, 1034)["id"], "name": name(1034)},
                     "instructors": [{"id": svc.get_user_by_tg(conn, 1035)["id"], "name": name(1035)}]}
    assert (board["networks"][0]["trainer"], board["networks"][0]["instructors"]) == (None, [])
    cards = {a["full_name"].split()[0]: a for a in board["items"]}
    lev = cards["Тихонов"]
    assert (lev["status"], lev["network"], lev["instructor"], lev["manager"]) == ("internship", None, None, None)
    assert lev["trainer"]["name"] == name(1002)  # Пётр taught him — he is not the manager
    alisa = cards["Горева"]
    assert (alisa["network"], alisa["instructor"], alisa["manager"], alisa["trainer"]["name"]) == (
        "Север", name(1035), name(1035), name(1006))
    assert pending.counts(conn, owner)["no_network"] == 1
    # what they see themselves: both are in the team, Алиса's header names «Север», Лев has no network yet
    for role in ("hired", "placed"):
        assert validate_init_data(init[role], settings.bot_token, 3600)["id"] == stand.CANDIDATES[role]["id"]
    me = client.get("/api/me", headers={"X-Telegram-Init-Data": init["placed"]}).json()
    assert me["registered"] and me["user"]["status"] == "approved" and me["network"] == "Север"
    assert client.get("/api/me", headers={"X-Telegram-Init-Data": init["hired"]}).json()["network"] is None
    # «Выдать доступ» with the network: Глеб, who is still «На обучении», goes into «Север» under Ира in one request
    gleb = conn.execute("SELECT id FROM applications WHERE user_id = (SELECT id FROM users WHERE telegram_id = 1025)"
                        ).fetchone()[0]
    body = {"network_id": north["id"], "instructor_id": north["instructors"][0]["id"], "idempotency_key": svc.new_key()}
    r = client.post(f"/api/admin/onboarding/{gleb}/start-training", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["application"]["network"], r.json()["application"]["manager"]) == ("Север", name(1035))
    # «Принять в команду»: Лев — into «Север» without an instructor, directly under its trainer
    client.get("/healthz")
    r = client.post(f"/api/admin/onboarding/{lev['id']}/stage", headers=h,
                    json={"stage": 1, "counted": 5, "bonus": 0, "network_id": north["id"], "idempotency_key": svc.new_key()})
    assert r.status_code == 200, r.text
    done = r.json()["application"]
    assert (done["status"], done["network"], done["instructor"], done["manager"]) == ("done", "Север", None, name(1034))
    assert pending.counts(conn, owner)["no_network"] == 0
    # the history of Лев: everything in one list, newest first
    titles = [x["title"] for x in client.get(f"/api/admin/onboarding/{lev['id']}/history", headers=h).json()["items"]]
    assert titles[:2] == ["Принят в команду", "Сеть: «Север»"] and titles[-1] == "Анкета отправлена"
    assert {"Выдан доступ к приложению — стажировка начата", "Стажировка начата", f"Обучающий: {name(1002)}"} <= set(titles)
    # …of Кира, who came through a wave: the invitation, her answer, the choice, and the training with Вера in one line
    kira = conn.execute("SELECT id FROM applications WHERE user_id = (SELECT id FROM users WHERE telegram_id = 1028)"
                        ).fetchone()[0]
    items = client.get(f"/api/admin/onboarding/{kira}/history", headers=h).json()["items"]
    titles = [x["title"] for x in items]
    assert {"Приглашение на обучение доставлено", "Выбран на обучение по приглашению", "Анкета отправлена"} <= set(titles)
    assert any(t.startswith("Ответ на приглашение") and t.endswith(": Я могу") for t in titles)
    assert titles.index("Выбран на обучение по приглашению") < titles.index("Приглашение на обучение доставлено")
    (assigned,) = [x for x in items if x["title"].startswith("Назначены дата и время")]
    assert assigned["text"] == f"Азия · обучающий: {name(1006)}"
    assert client.get(f"/api/admin/onboarding/{kira}/history", headers={"X-Telegram-Init-Data": init["chosen"]}).status_code == 403
    # 18.12 (ТЗ онбординга §16): Олег Помощников держит только «Подтверждение обучения и выхода» —
    # «Онбординг» открывается ему на чтение + подтверждение, без назначения обучения, волн и актуализации
    hh = {"X-Telegram-Init-Data": init["helper"]}
    assert validate_init_data(init["helper"], settings.bot_token, 3600)["id"] == stand.CANDIDATES["helper"]["id"]
    caps = set(client.get("/api/me", headers=hh).json()["capabilities"])
    assert {"candidates_view", "training_confirm"} <= caps and not {"registrations", "training_assign", "training_waves"} & caps
    assert client.get("/api/admin/onboarding?tab=new", headers=hh).status_code == 200
    assert client.get("/api/admin/training-waves", headers=hh).status_code == 200
    assert client.post("/api/admin/onboarding/refresh", headers=hh, json={"ids": None, "idempotency_key": svc.new_key()}).status_code == 403
    assert client.put("/api/admin/training-day", headers=hh,
                      json={"date": (svc.today_local() + timedelta(days=2)).isoformat(), "trainers": [], "idempotency_key": svc.new_key()}).status_code == 403


async def page(scope, receive, send):
    """The smallest «app» behind the stand: an HTML page, JSON under /api/, a file elsewhere."""
    if scope["path"] == "/":
        kind, body = b"text/html", b"<html><head><script src='telegram-web-app.js'></script></head><body></body></html>"
    else:
        kind, body = b"application/json" if scope["path"].startswith("/api/") else b"application/javascript", b"</head>"
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", kind), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def test_stub_lands_in_html_only():
    """The Telegram stub goes into HTML pages only, right before </head>; API answers and files stay as they are."""
    client = TestClient(stand.StandApp(page, "<script>var stub = 1</script>"))
    html = client.get("/").text
    assert html.index("telegram-web-app.js") < html.index("var stub = 1") < html.index("</head>")
    assert client.get("/").headers["content-length"] == str(len(html))
    assert "var stub" not in client.get("/api/me").text and "var stub" not in client.get("/app.js").text


def test_vision_model_stub_answers_a_sheet(conn, monkeypatch):
    """18.12: «Заполнить по фото» on the stand talks to the stub inside the stand — through the real route
    (stand.main mounts it on the app), with the request the app really sends (the prompt and the photo). Its reply
    is read by the app's own parsers: the payout sheet matches the stand's team («Итого» is dropped, a name
    without a sum keeps its line), the quality screenshots get their own table."""
    import json

    from fastapi import FastAPI
    from app import ocr
    monkeypatch.setattr(stand, "STAND_OCR_SECONDS", 0)
    stand.seed(conn)
    stub = FastAPI()
    stub.post("/stand-ocr/chat/completions")(stand.stand_ocr)

    def ask(prompt: str) -> str:
        body = {"model": "stand/vision", "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA=="}}]}]}
        r = TestClient(stub).post("/stand-ocr/chat/completions", content=json.dumps(body),
                                  headers={"Content-Type": "application/json"})
        assert r.status_code == 200, r.text
        return r.json()["choices"][0]["message"]["content"]

    rows, dropped = ocr.parse_report(ask(ocr.PROMPT))
    assert dropped == ["Итого"]
    out = {r["text"]: r for r in ocr.match_rows(conn, rows, None)}
    assert out["Соколов Артём"]["matched"] and out["Орлов Никита"]["amount"] == 7650
    assert out["Морозова Ольга"]["no_amount"] and out["Морозова Ольга"]["matched"]
    assert out["Незнакомец Кто"]["matched"] is False  # the stand shows an unmatched line too
    career, dropped = ocr.parse_career_report(ask(ocr.CAREER_PROMPT))
    assert dropped == ["Итого"] and [(c["name"], c["published"], c["quality"]) for c in career] == [
        ("Соколов А.", 28, 96.5), ("Кузнецова В.", 25, None), ("Орлов Н.", 33, 81.0)]
