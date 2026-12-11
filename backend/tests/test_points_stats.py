"""11.12: точки — статистика (выходы, отчёты, люди, выполнение плана, дни недели, место среди точек), оценки по дням
недели (руки руководителя и автоматические — с тумблером), лимиты людей по дням недели в записи и «Распределении»."""

import json
from datetime import date, timedelta

import pytest

from app import app_settings, assign, point_stats
from app import services as svc
from app.timeutil import today_local

from .test_api import client, headers, key  # noqa: F401 — the fixture: the app with the base's connection
from .test_features import P
from .test_lifecycle import team  # noqa: F401 — the fixture: the owner, two networks, a trainer, people

T0 = date(2026, 10, 14)  # Wednesday — the «today» the statistics are counted to


def last(day: date, weekday: int, weeks_back: int = 0) -> date:
    """The last date before `day` that falls on the weekday (0 = Monday)."""
    return day - timedelta(days=(day.weekday() - weekday) % 7 or 7) - timedelta(weeks=weeks_back)


def outing(conn, user, day, point, fact=None, plan=20, state="approved", status="active"):
    """A shift at the point on a past day, straight into the table — the way the months before leave it."""
    stamp = f"{day.isoformat()}T10:00:00+03:00"
    conn.execute("""INSERT INTO shifts (user_id, shift_date, volume, location, status, created_at, updated_at,
                                        fact_volume, report_state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (user["id"], day.isoformat(), plan, point, status, stamp, stamp, fact, state))


# ---------------------------------------------------------------- what is counted


def test_outings_reports_people_and_plan_by_weekday(conn, team, make_user):
    europa = svc.create_point(conn, team["owner"], "Европа", 3)
    asia = svc.create_point(conn, team["owner"], "Азия", 3)
    a, b, c = team["a"], team["b"], make_user("Вера", "Сомова")
    fri1, fri2, mon = last(T0, 4), last(T0, 4, 1), last(T0, 0)
    # Fridays: four outings, three reports accepted — the plan is done at 58 % (35 of 60)
    outing(conn, a, fri1, "Европа", fact=10)
    outing(conn, b, fri1, "Европа", fact=9)
    outing(conn, c, fri1, "Европа", fact=16)
    outing(conn, a, fri2, "Европа", fact=10, state="pending_review")
    # Monday: one outing without a plan to compare with
    outing(conn, b, mon, "Европа", fact=None, plan=None)
    # not outings: a no-show, a cancelled shift, today's shift and a text point that is not in the list
    outing(conn, c, fri2, "Европа", fact=5, state="no_show")
    outing(conn, a, mon, "Европа", status="cancelled")
    outing(conn, b, T0, "Европа", fact=7)
    outing(conn, b, fri2, "Где угодно", fact=7)
    # another point — once: the place among the points
    outing(conn, team["trainer"], fri1, "Азия", fact=20)

    d = point_stats.detail(conn, europa, "month", today=T0)
    assert (d["outings"], d["confirmed"], d["people"]) == (5, 4, 3)
    assert (d["fact"], d["plan"], d["plan_pct"]) == (35, 60, 58)
    assert (d["days"], d["from"], d["to"]) == (30, "2026-09-14", "2026-10-13")
    assert [(w["weekday"], w["outings"], w["confirmed"], w["plan_pct"]) for w in d["weekdays"] if w["outings"]] == [
        (0, 1, 1, None), (4, 4, 3, 58)]
    assert [p["outings"] for p in d["people_top"]] == [2, 2, 1]  # Аня and Боря — twice each, Вера — once
    assert "Вера" not in d["people_top"][0]["name"] and d["rank"] == {"place": 1, "of": 2}
    assert d["created_days"] == 0
    assert point_stats.detail(conn, asia, "quarter", today=T0)["rank"] == {"place": 2, "of": 2}
    everything = point_stats.detail(conn, europa, "all", today=T0)
    assert (everything["days"], everything["from"], everything["outings"]) == (None, None, 5)
    with pytest.raises(svc.ServiceError) as e:
        point_stats.detail(conn, europa, "year", today=T0)
    assert e.value.code == "bad_period"

    auto, cards = point_stats.summary(conn, svc.list_points(conn), today=T0)
    assert not auto
    assert {k: cards[europa["id"]][k] for k in ("outings_30", "people_30", "rank_30", "created_days")} == {
        "outings_30": 5, "people_30": 3, "rank_30": {"place": 1, "of": 2}, "created_days": 0}


def test_the_place_among_points_and_the_age(conn, team):
    owner, a = team["owner"], team["a"]
    first = svc.create_point(conn, owner, "Первая", 2)
    second = svc.create_point(conn, owner, "Вторая", 2)
    third = svc.create_point(conn, owner, "Третья", 2)
    conn.execute("UPDATE points SET created_at = ? WHERE id = ?", ((T0 - timedelta(days=14)).isoformat() + "T12:00:00+03:00", first["id"]))
    outing(conn, a, last(T0, 1), "Первая")
    outing(conn, a, last(T0, 1, 1), "Первая")
    outing(conn, a, last(T0, 2), "Вторая")
    outing(conn, a, last(T0, 3), "Вторая")
    first = dict(conn.execute("SELECT * FROM points WHERE id = ?", (first["id"],)).fetchone())
    _, cards = point_stats.summary(conn, [first, second, third], today=T0)
    # equal numbers share a place; a point nobody worked at has none
    assert cards[first["id"]]["rank_30"] == cards[second["id"]]["rank_30"] == {"place": 1, "of": 3}
    assert cards[third["id"]]["rank_30"] is None and cards[third["id"]]["outings_30"] == 0
    assert cards[first["id"]]["created_days"] == 14
    # a hidden point is counted where it stands but is not among the places
    svc.update_point(conn, owner, third["id"], {"active": False})
    _, cards = point_stats.summary(conn, svc.list_points(conn, include_inactive=True), today=T0)
    assert cards[first["id"]]["rank_30"] == {"place": 1, "of": 2}


# ---------------------------------------------------------------- ratings and the switch


def test_automatic_rating_and_the_switch(conn, team, monkeypatch):
    europa = svc.create_point(conn, team["owner"], "Европа", 3, rating={"4": "bad", "0": "good"})
    a, b = team["a"], team["b"]
    # Fridays: 90 % and above — good; Saturdays: 70–89 — average; Sundays: below 70 — bad; Monday: too few outings
    for back in range(3):
        outing(conn, a, last(T0, 4, back), "Европа", fact=9, plan=10)
        outing(conn, a, last(T0, 5, back), "Европа", fact=7, plan=10)
        outing(conn, a, last(T0, 6, back), "Европа", fact=6, plan=10)
    outing(conn, b, last(T0, 0), "Европа", fact=10, plan=10)
    points = svc.list_points(conn)
    none = {str(d): "none" for d in range(7)}
    system = {**none, "4": "good", "5": "avg", "6": "bad"}
    manual = {**none, "0": "good", "4": "bad"}

    # off: the manager's ratings act — the system's stand by and the hints are here to help
    auto, cards = point_stats.summary(conn, points, today=T0)
    assert not auto
    assert cards[europa["id"]]["rating"] == manual and cards[europa["id"]]["effective"] == manual
    assert cards[europa["id"]]["auto"] == system
    assert cards[europa["id"]]["hints"]["4"] == "По пятницам за 90 дней 3 выхода, план на 90 %."
    assert cards[europa["id"]]["hints"]["0"] == "По понедельникам за 90 дней 1 выход, план на 100 %."
    assert cards[europa["id"]]["hints"]["1"] == "По вторникам за 90 дней выходов не было."
    # the same numbers as one short line — the list under the system's chips
    facts = cards[europa["id"]]["facts"]
    assert (facts["4"], facts["0"], facts["1"]) == ("3 выхода, план 90 %", "1 выход, план 100 %", "выходов не было")
    assert point_stats.fact({"outings": 4, "confirmed": 4, "fact": 0, "plan": 0}) == "4 выхода, плана нет"
    assert point_stats.hint({"outings": 4, "confirmed": 4, "fact": 0, "plan": 0}, 2) == \
        "По средам за 90 дней 4 выхода — плана нет, сравнить не с чем."

    # on: the system rates; the manager's ratings wait untouched
    app_settings.update(conn, {"points_auto_rating": True})
    auto, cards = point_stats.summary(conn, points, today=T0)
    assert auto and cards[europa["id"]]["effective"] == system and cards[europa["id"]]["rating"] == manual
    monkeypatch.setattr(point_stats, "today_local", lambda: T0)
    on, ratings = point_stats.ratings_on(conn, points, last(T0, 6) + timedelta(weeks=1))  # the next Sunday
    assert on and ratings == {europa["id"]: "bad"}

    # off again — the manager's ratings are back the way they were saved
    app_settings.update(conn, {"points_auto_rating": False})
    auto, cards = point_stats.summary(conn, points, today=T0)
    off, ratings = point_stats.ratings_on(conn, points, last(T0, 6) + timedelta(weeks=1))
    assert not auto and not off and cards[europa["id"]]["effective"] == manual
    assert ratings == {europa["id"]: "none"}  # Sunday has no rating of the manager's


def test_rating_thresholds():
    def st(outings, fact, plan=100):
        return {"outings": outings, "confirmed": outings, "fact": fact, "plan": plan}

    assert point_stats.auto_rating(st(2, 100)) == "none"      # too few outings
    assert point_stats.auto_rating(st(3, 0, 0)) == "none"     # nothing to compare with
    assert point_stats.auto_rating(st(3, 90)) == "good" and point_stats.auto_rating(st(3, 89)) == "avg"
    assert point_stats.auto_rating(st(3, 70)) == "avg" and point_stats.auto_rating(st(3, 69)) == "bad"
    # an outing older than 90 days doesn't count
    assert point_stats.pct(35, 60) == 58 and point_stats.pct(0, 0) is None


# ---------------------------------------------------------------- limits by weekday


def test_weekday_limits_in_booking_and_distribution(conn, team, make_user):
    owner = team["owner"]
    tmw = today_local() + timedelta(days=1)
    fifth = tmw + timedelta(days=3)  # a day of its own — five people
    europa = svc.create_point(conn, owner, "Европа", 3,
                              capacity_days={str(tmw.weekday()): 1, str(fifth.weekday()): 5})
    a, b, c = team["a"], team["b"], make_user("Вера", "Сомова")
    after = tmw + timedelta(days=1)
    assert [svc.capacity_on(europa, d) for d in (tmw, after, fifth)] == [1, 3, 5]

    # tomorrow — one person: the second doesn't fit, by «Назначить» and by the booking form alike
    assign.assign(conn, owner, a["id"], tmw, "Европа", key())
    with pytest.raises(svc.ServiceError) as e:
        assign.assign(conn, owner, b["id"], tmw, "Европа", key())
    assert e.value.code == "point_full" and "уже 1 из 1" in e.value.message
    with pytest.raises(svc.ServiceError) as e:
        svc.create_shift(conn, c, tmw, {**P, "location": "Европа"}, key(), today=today_local())
    assert e.value.code == "point_full"
    # the day after — the general three; the day with its own limit — five
    assign.assign(conn, owner, a["id"], after, "Европа", key())
    assign.assign(conn, owner, b["id"], after, "Европа", key())
    for who in (a, b, c, team["trainer"]):
        assign.assign(conn, owner, who["id"], fifth, "Европа", key())
    assign.assign(conn, owner, team["admin"]["id"], fifth, "Европа", key())
    with pytest.raises(svc.ServiceError) as e:
        assign.assign(conn, owner, make_user("Гоша")["id"], fifth, "Европа", key())
    assert "уже 5 из 5" in e.value.message

    # the week carries the limit of each of its days
    def day_view(day):
        return next(d for d in svc.week_view(conn, a, 0, today=day)["days"] if d["date"] == day.isoformat())

    assert day_view(tmw)["points_limit"] == {"Европа": 1} and day_view(tmw)["points_load"] == {"Европа": 1}
    assert day_view(after)["points_limit"] == {"Европа": 3}
    assert day_view(fifth)["points_limit"] == {"Европа": 5} and day_view(fifth)["points_load"] == {"Европа": 5}
    # so does «Распределение»
    assert [p["capacity_today"] for p in assign.day(conn, owner, tmw)["points"]] == [1]
    assert [p["capacity_today"] for p in assign.day(conn, owner, fifth)["points"]] == [5]
    assert assign.day(conn, owner, fifth)["auto_rating"] is False


def test_a_point_without_a_general_limit_may_have_a_weekday_one(conn, team):
    owner, a, b = team["owner"], team["a"], team["b"]
    tmw = today_local() + timedelta(days=1)
    free = svc.create_point(conn, owner, "Свободная", None, capacity_days={str(tmw.weekday()): 1})
    for who in (a, b):  # the day after — no limit at all
        assign.assign(conn, owner, who["id"], tmw + timedelta(days=1), "Свободная", key())
    assign.assign(conn, owner, a["id"], tmw, "Свободная", key())
    with pytest.raises(svc.ServiceError) as e:
        assign.assign(conn, owner, b["id"], tmw, "Свободная", key())  # tomorrow: one
    assert e.value.code == "point_full"


# ---------------------------------------------------------------- editing


def test_editing_ratings_and_limits(conn, team):
    owner = team["owner"]
    europa = svc.create_point(conn, owner, "Европа", 3, rating={"4": "bad"}, capacity_days={"0": 1})
    assert svc.parse_point_rating(europa["rating"]) == {4: "bad"} and svc.parse_capacity_days(europa["capacity_days"]) == {0: 1}
    assert svc.public_point(europa)["capacity_days"] == {"0": 1}
    # null clears a weekday; an empty map clears them all
    p = svc.update_point(conn, owner, europa["id"], {"rating": {"4": None, "5": "avg"}})
    assert svc.parse_point_rating(p["rating"]) == {5: "avg"}
    p = svc.update_point(conn, owner, europa["id"], {"name": "Европа-2"})  # another edit leaves them alone
    assert svc.parse_capacity_days(p["capacity_days"]) == {0: 1}
    p = svc.update_point(conn, owner, europa["id"], {"rating": {}})
    assert p["rating"] is None
    p = svc.update_point(conn, owner, europa["id"], {"capacity_days": {"2": 2, "0": None}})
    assert svc.parse_capacity_days(p["capacity_days"]) == {2: 2}
    p = svc.update_point(conn, owner, europa["id"], {"capacity_days": None})
    assert p["capacity_days"] is None
    assert svc.parse_point_rating("не json") == {} and svc.parse_capacity_days('{"9": 3, "0": "три"}') == {}
    for bad in ({"7": "good"}, {"0": "super"}, {"пн": "good"}, ["good"]):
        with pytest.raises(svc.ServiceError) as e:
            svc.update_point(conn, owner, europa["id"], {"rating": bad})
        assert e.value.code == "bad_rating"
    for bad in ({"0": 0}, {"1": True}, {"3": 1001}, {"вс": 2}, [2]):
        with pytest.raises(svc.ServiceError) as e:
            svc.update_point(conn, owner, europa["id"], {"capacity_days": bad})
        assert e.value.code == "bad_capacity_days"
    # the journal remembers what changed
    rows = [json.loads(r[0]) for r in conn.execute(
        "SELECT new_value FROM event_logs WHERE event_type = 'POINT_UPDATED' ORDER BY id")]
    assert rows[0]["rating"] == {"5": "avg"} and rows[0]["capacity_days"] == {"0": 1}
    assert rows[1]["name"] == "Европа-2" and rows[2]["rating"] == {}
    created = json.loads(conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'POINT_CREATED'").fetchone()[0])
    assert created["rating"] == {"4": "bad"} and created["capacity_days"] == {"0": 1}


# ---------------------------------------------------------------- HTTP


def test_http_cards_stats_and_the_switch(conn, team, client):
    owner, a, b = team["owner"], team["a"], team["b"]
    me = headers(999, "Саня", "Владелец", "boss")
    europa = svc.create_point(conn, owner, "Европа", 3, rating={"4": "bad"})
    asia = svc.create_point(conn, owner, "Азия", 3)
    today = today_local()
    for back in range(3):  # the last three Fridays: the plan done in full
        outing(conn, a, last(today, 4, back), "Европа", fact=20, plan=20)
    outing(conn, b, last(today, 1), "Азия", fact=10, plan=20)

    r = client.get("/api/admin/points", headers=me)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["auto_rating"] is False and [p["name"] for p in body["items"]] == ["Азия", "Европа"]
    europa_card = body["items"][1]
    assert (europa_card["outings_30"], europa_card["people_30"], europa_card["rank_30"]) == (3, 1, {"place": 1, "of": 2})
    assert europa_card["capacity_days"] == {} and europa_card["effective"]["4"] == "bad" and europa_card["auto"]["4"] == "good"
    assert europa_card["hints"]["4"] == "По пятницам за 90 дней 3 выхода, план на 100 %."
    assert europa_card["facts"]["4"] == "3 выхода, план 100 %"

    r = client.get(f"/api/admin/points/{europa['id']}/stats?period=month", headers=me)
    assert r.status_code == 200, r.text
    d = r.json()
    assert (d["period"], d["outings"], d["confirmed"], d["people"], d["plan_pct"]) == ("month", 3, 3, 1, 100)
    assert d["weekdays"][4]["outings"] == 3 and d["people_top"][0]["outings"] == 3
    assert client.get(f"/api/admin/points/{europa['id']}/stats?period=all", headers=me).json()["days"] is None
    assert client.get(f"/api/admin/points/{europa['id']}/stats?period=week", headers=me).status_code == 422
    assert client.get("/api/admin/points/9999/stats", headers=me).status_code == 404
    # an employee sees neither the cards' numbers nor the stats
    r = client.get("/api/points", headers=headers(a["telegram_id"]))
    assert r.status_code == 200 and set(r.json()["items"][0]) == {"id", "name", "capacity", "active", "bonus", "capacity_days"}
    assert client.get(f"/api/admin/points/{europa['id']}/stats", headers=headers(a["telegram_id"])).status_code == 403

    # the limits and the ratings are edited in place
    r = client.patch(f"/api/admin/points/{europa['id']}", json={"capacity_days": {"0": 1, "6": 5}}, headers=me)
    assert r.status_code == 200, r.text
    assert r.json()["point"]["capacity_days"] == {"0": 1, "6": 5}
    r = client.patch(f"/api/admin/points/{europa['id']}", json={"rating": {"4": None, "1": "avg"}}, headers=me)
    assert r.status_code == 200, r.text
    assert svc.parse_point_rating(conn.execute("SELECT rating FROM points WHERE id = ?", (europa["id"],)).fetchone()[0]) == {1: "avg"}
    assert client.patch(f"/api/admin/points/{europa['id']}", json={"rating": {"4": "fine"}}, headers=me).json()["code"] == "bad_rating"
    assert client.patch(f"/api/admin/points/{europa['id']}", json={"rating": {"4": "good"}}, headers=headers(a["telegram_id"])).status_code == 403
    r = client.post("/api/admin/points", json={"name": "Новая", "capacity": 2, "rating": {"2": "good"}, "capacity_days": {"2": 1}}, headers=me)
    assert r.status_code == 200 and r.json()["point"]["capacity_days"] == {"2": 1}

    # the switch lives with the other settings
    assert client.patch("/api/admin/settings", json={"points_auto_rating": True}, headers=me).status_code == 200
    assert client.get("/api/admin/settings", headers=me).json()["settings"]["points_auto_rating"] is True
    body = client.get("/api/admin/points", headers=me).json()
    cards = {p["id"]: p for p in body["items"]}
    assert body["auto_rating"] is True
    assert cards[europa["id"]]["effective"] == {**{str(d): "none" for d in range(7)}, "4": "good"}  # the system's now
    assert cards[asia["id"]]["effective"]["0"] == "none"  # too few outings to rate
    assert client.patch("/api/admin/settings", json={"points_auto_rating": "да"}, headers=me).status_code == 422
