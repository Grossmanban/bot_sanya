"""09.12: аналитика сотрудников — объёмы (% = сумма факт / сумма запрос), штрафы, производительность ед/час
с погрешностью и защитами; доступ по гранту analytics, тренер — своя сеть, заблокированные по тумблеру."""

import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import analytics, app_settings, export, finance, reports
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import week_start

from .test_api import headers, key
from .test_features import P, THU, TODAY, _staff, approved, at


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def owner(conn):
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def confirmed(conn, u, day, fact, submitted, volume=25, start="16:00", end="19:00"):
    """Смена с подтверждённым отчётом и контролируемым временем сдачи (submitted_at в тестах — реальное время)."""
    s = svc.create_shift(conn, u, day, {**P, "volume": volume, "start_time": start, "end_time": end},
                         svc.new_key(), today=day - timedelta(days=1)).shift
    approved(conn, u, s, fact, now=at(day, "19:30"))
    conn.execute("UPDATE reports SET submitted_at = ? WHERE shift_id = ?",
                 (at(day, submitted).isoformat(timespec="seconds"), s["id"]))
    return svc.get_shift(conn, s["id"])


def test_volumes_pct_confirmed_only(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    confirmed(conn, u, THU + timedelta(days=1), 20, "19:30")
    # сданный, но НЕ подтверждённый отчёт — в факт не идёт
    s3 = svc.create_shift(conn, u, THU + timedelta(days=2), dict(P), svc.new_key(),
                          today=THU + timedelta(days=1)).shift
    reports.submit(conn, u, s3["id"], 25, "photo", "app", svc.new_key(), now=at(THU + timedelta(days=2), "19:30"))
    v = analytics.person(conn, u["id"], THU, THU + timedelta(days=2), 0)["volumes"]
    assert v["requested"] == 75 and v["done"] == 40 and v["pct"] == 53.3
    assert v["confirmed_shifts"] == 2 and v["active_shifts"] == 3


def test_pct_none_when_no_shifts(conn, make_user):
    owner(conn)
    u = make_user()
    card = analytics.person(conn, u["id"], THU, THU, 0)
    assert card["volumes"]["requested"] == 0 and card["volumes"]["pct"] is None
    assert card["productivity"]["units_per_hour"] is None


def test_productivity_basic(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")  # 16:00 → 19:30 = 3.5 ч
    p = analytics.person(conn, u["id"], THU, THU, 0)["productivity"]
    assert p["units_per_hour"] == 5.71 and p["counted_shifts"] == 1
    assert p["items"][0]["hours"] == 3.5 and p["items"][0]["elapsed_hours"] == 3.5


def test_productivity_tolerance(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    p = analytics.person(conn, u["id"], THU, THU, 0.5)["productivity"]  # net 3.0
    assert p["units_per_hour"] == 6.67 and p["items"][0]["hours"] == 3.0 and p["tolerance_hours"] == 0.5


def test_productivity_aggregate_sum_over_sum(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")                    # 3.5 ч, 20 шт
    confirmed(conn, u, THU + timedelta(days=1), 30, "20:00")  # 4 ч, 30 шт
    p = analytics.person(conn, u["id"], THU, THU + timedelta(days=1), 0)["productivity"]
    assert p["units_per_hour"] == 6.67 and p["sum_fact"] == 50 and p["sum_hours"] == 7.5
    assert p["counted_shifts"] == 2  # не среднее процентов (5.71 и 7.5), а сумма/сумма


def test_productivity_before_start(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "15:00")  # отчёт раньше начала смены
    p = analytics.person(conn, u["id"], THU, THU, 0)["productivity"]
    assert p["units_per_hour"] is None and p["skipped"]["before_start"] == 1
    assert p["items"][0]["invalid"] == "before_start"


def test_productivity_non_positive(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "16:15")  # elapsed 0.25 − tolerance 0.5 ≤ 0
    p = analytics.person(conn, u["id"], THU, THU, 0.5)["productivity"]
    assert p["units_per_hour"] is None and p["skipped"]["non_positive"] == 1


def test_productivity_no_start(conn, make_user):
    owner(conn)
    u = make_user()
    s = confirmed(conn, u, THU, 20, "19:30")
    conn.execute("UPDATE shifts SET start_time = NULL WHERE id = ?", (s["id"],))
    p = analytics.person(conn, u["id"], THU, THU, 0)["productivity"]
    assert p["skipped"]["no_start"] == 1 and p["units_per_hour"] is None


def test_productivity_manual_excluded(conn, make_user):
    o = owner(conn)
    u = make_user()
    s = svc.create_shift(conn, u, THU, dict(P), svc.new_key(), today=TODAY).shift
    reports.manual_result(conn, o, s["id"], 20, svc.new_key())  # внёс админ — не время сотрудника
    card = analytics.person(conn, u["id"], THU, THU, 0)
    assert card["productivity"]["skipped"]["manual"] == 1
    assert card["productivity"]["units_per_hour"] is None
    assert card["volumes"]["done"] == 20  # факт подтверждён, но ед/час не выдумывается


def test_fines_breakdown(conn, make_user):
    o = owner(conn)
    u = make_user()
    finance.create(conn, o, u["id"], "fine", None, "Норма", key(), units=2, event_date=THU)
    finance.create(conn, o, u["id"], "fine", None, "Скрин", key(), units=3, event_date=THU)
    t3 = finance.create(conn, o, u["id"], "fine", None, "Отмена", key(), units=5, event_date=THU).tx
    finance.cancel(conn, o, t3["id"], "ошибка", key())
    f = analytics.person(conn, u["id"], THU, THU, 0)["fines"]
    assert f["total"] == 600 and f["units"] == 5 and f["count"] == 2
    assert f["by_source"]["manual"] == 600
    assert f["by_status"]["active"] == 2 and f["by_status"]["cancelled"] == 1


def test_people_blocked_and_hidden(conn, make_user):
    owner(conn)
    a = make_user(first="Аня")
    b = make_user(first="Боря")
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (b["id"],))
    c = make_user(first="Вера")
    conn.execute("UPDATE users SET hidden_at = ? WHERE id = ?", (svc.now_iso(), c["id"]))
    ids = {p["user_id"] for p in analytics.people(conn, None, False)}
    assert a["id"] in ids and b["id"] not in ids and c["id"] not in ids
    ids2 = {p["user_id"] for p in analytics.people(conn, None, True)}
    assert b["id"] in ids2 and c["id"] not in ids2  # скрытый исключён всегда


def test_http_analytics_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    r = client.get(f"/api/admin/analytics/person?user_id={u['id']}&from={THU}&to={THU}", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["volumes"]["done"] == 20
    assert client.get(f"/api/admin/analytics/person?user_id={u['id']}&from={THU}&to={THU}",
                      headers=headers(u["telegram_id"])).status_code == 403
    rp = client.get("/api/admin/analytics/people", headers=h)
    assert rp.status_code == 200 and any(p["user_id"] == u["id"] for p in rp.json()["items"])


def test_http_trainer_sees_own_network(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    trainer = _staff(conn, make_user, "trainer", "Тренер", network=1)
    inside = make_user(first="Внутри")
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (inside["id"],))
    outside = make_user(first="Снаружи")
    conn.execute("UPDATE users SET network_id = 2 WHERE id = ?", (outside["id"],))
    th = headers(trainer["telegram_id"], "Тренер")
    client.get("/api/me", headers=th)
    ids = {p["user_id"] for p in client.get("/api/admin/analytics/people", headers=th).json()["items"]}
    assert inside["id"] in ids and outside["id"] not in ids
    assert client.get(f"/api/admin/analytics/person?user_id={outside['id']}&from={THU}&to={THU}",
                      headers=th).status_code == 403
    assert client.get(f"/api/admin/analytics/person?user_id={inside['id']}&from={THU}&to={THU}",
                      headers=th).status_code == 200


def test_grant_analytics_opens_everyone(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    o = owner(conn)
    emp = make_user(first="Грант")
    other = make_user(first="Чужой")
    svc.set_grants(conn, o, emp["id"], {"analytics": True}, key())
    eh = headers(emp["telegram_id"], "Грант")
    client.get("/api/me", headers=eh)
    ids = {p["user_id"] for p in client.get("/api/admin/analytics/people", headers=eh).json()["items"]}
    assert other["id"] in ids
    assert client.get(f"/api/admin/analytics/person?user_id={other['id']}&from={THU}&to={THU}",
                      headers=eh).status_code == 200


def test_analytics_in_grant_catalog(client, conn):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    caps = {i["capability"] for i in client.get("/api/admin/grants-catalog", headers=h).json()["items"]}
    assert "analytics" in caps


def test_tolerance_setting_and_card(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    assert app_settings.get_all(conn)["analytics_tolerance_hours"] == 0.0
    assert client.patch("/api/admin/settings", json={"analytics_tolerance_hours": 1.5}, headers=h).status_code == 200
    assert app_settings.get_all(conn)["analytics_tolerance_hours"] == 1.5
    p = client.get(f"/api/admin/analytics/person?user_id={u['id']}&from={THU}&to={THU}", headers=h).json()["productivity"]
    assert p["tolerance_hours"] == 1.5 and p["items"][0]["hours"] == 2.0  # 3.5 − 1.5
    assert client.patch("/api/admin/settings", json={"analytics_tolerance_hours": 99}, headers=h).status_code == 422


# ---------------------------------------------------------------- качество по неделям (этап 3b)


def qweek(card, day=THU):
    ws = week_start(day).isoformat()
    return next(w for w in card["quality"]["weeks"] if w["week_start"] == ws)


def test_quality_set_and_card(conn, make_user):
    o = owner(conn)
    u = make_user()
    mark, changed = analytics.set_quality(conn, o, u["id"], THU, 80, "Хорошо", key())
    assert changed and mark["pct"] == 80 and mark["week_start"] == week_start(THU).isoformat()
    w = qweek(analytics.person(conn, u["id"], THU, THU, 0))
    assert w["pct"] == 80 and w["marks"] == 1 and "Саня" in w["set_by"] and w["set_at"]
    assert w["history"][0]["pct"] == 80 and w["history"][0]["comment"] == "Хорошо"


def test_quality_no_marks_is_none(conn, make_user):
    owner(conn)
    u = make_user()
    w = qweek(analytics.person(conn, u["id"], THU, THU, 0))
    assert w["pct"] is None and w["marks"] == 0 and w["history"] == []  # нет оценки — не 100%


def test_quality_history_and_replace(conn, make_user):
    o = owner(conn)
    u = make_user()
    analytics.set_quality(conn, o, u["id"], THU, 80, None, key())
    analytics.set_quality(conn, o, u["id"], THU, 60, "Исправлено", key())
    w = qweek(analytics.person(conn, u["id"], THU, THU, 0))
    assert w["pct"] == 60 and w["marks"] == 2
    assert [h["pct"] for h in w["history"]] == [60, 80]  # новые первыми, история сохранена


def test_quality_repeat_key_no_duplicate(conn, make_user):
    o = owner(conn)
    u = make_user()
    k = key()
    analytics.set_quality(conn, o, u["id"], THU, 80, None, k)
    again, changed = analytics.set_quality(conn, o, u["id"], THU, 80, None, k)
    assert not changed and again["pct"] == 80
    assert qweek(analytics.person(conn, u["id"], THU, THU, 0))["marks"] == 1


def test_quality_week_normalized_to_monday(conn, make_user):
    o = owner(conn)
    u = make_user()
    mark, _ = analytics.set_quality(conn, o, u["id"], THU, 70, None, key())  # четверг
    assert mark["week_start"] == date(2026, 10, 12).isoformat()  # понедельник той недели


def test_quality_bad_pct(conn, make_user):
    o = owner(conn)
    u = make_user()
    for bad in (101, -1, True):
        with pytest.raises(svc.ServiceError) as e:
            analytics.set_quality(conn, o, u["id"], THU, bad, None, key())
        assert e.value.code == "bad_pct"


def test_quality_truncated_long_period(conn, make_user):
    owner(conn)
    u = make_user()
    q = analytics.person(conn, u["id"], date(2020, 1, 1), THU, 0)["quality"]
    assert q["truncated"] and len(q["weeks"]) == 52


def test_quality_http_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    body = {"user_id": u["id"], "week_start": str(THU), "pct": 90, "comment": "Отлично", "idempotency_key": key()}
    r = client.post("/api/admin/analytics/quality", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] and r.json()["mark"]["pct"] == 90
    # сотрудник не может оценивать сам себя
    assert client.post("/api/admin/analytics/quality", json={**body, "idempotency_key": key()},
                       headers=headers(u["telegram_id"])).status_code == 403
    # тренер — только своя сеть
    trainer = _staff(conn, make_user, "trainer", "Тренер", network=1)
    inside = make_user(first="Внутри")
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (inside["id"],))
    outside = make_user(first="Снаружи")
    conn.execute("UPDATE users SET network_id = 2 WHERE id = ?", (outside["id"],))
    th = headers(trainer["telegram_id"], "Тренер")
    client.get("/api/me", headers=th)
    assert client.post("/api/admin/analytics/quality",
                       json={"user_id": inside["id"], "week_start": str(THU), "pct": 50, "idempotency_key": key()},
                       headers=th).status_code == 200
    assert client.post("/api/admin/analytics/quality",
                       json={"user_id": outside["id"], "week_start": str(THU), "pct": 50, "idempotency_key": key()},
                       headers=th).status_code == 403


# ---------------------------------------------------------------- динамика (этап 4)


def test_series_day_buckets(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    confirmed(conn, u, THU + timedelta(days=1), 30, "20:00")
    s = analytics.series(conn, u["id"], THU, THU + timedelta(days=1), 0, "day")
    assert s["granularity"] == "day" and not s["truncated"] and len(s["buckets"]) == 2
    b0, b1 = s["buckets"]
    assert b0["start"] == str(THU) and b0["requested"] == 25 and b0["done"] == 20 and b0["pct"] == 80.0
    assert b0["units_per_hour"] == 5.71
    assert b1["done"] == 30 and b1["pct"] == 120.0 and b1["units_per_hour"] == 7.5


def test_series_week_aggregates(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    confirmed(conn, u, THU + timedelta(days=1), 30, "20:00")
    s = analytics.series(conn, u["id"], THU, THU + timedelta(days=1), 0, "week")
    assert len(s["buckets"]) == 1
    b = s["buckets"][0]
    assert b["start"] == week_start(THU).isoformat()
    assert b["requested"] == 50 and b["done"] == 50 and b["pct"] == 100.0 and b["units_per_hour"] == 6.67


def test_series_empty_bucket_null_not_zero(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    s = analytics.series(conn, u["id"], THU, THU + timedelta(days=2), 0, "day")
    empty = s["buckets"][-1]  # день без смен
    assert empty["requested"] == 0 and empty["done"] == 0
    assert empty["pct"] is None and empty["units_per_hour"] is None  # не выдуманные 0%/100%


def test_series_fines_per_bucket(conn, make_user):
    o = owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    finance.create(conn, o, u["id"], "fine", None, "Норма", key(), units=2, event_date=THU)
    s = analytics.series(conn, u["id"], THU, THU, 0, "day")
    assert s["buckets"][0]["fines"] == 240


def test_series_truncated(conn, make_user):
    owner(conn)
    u = make_user()
    s = analytics.series(conn, u["id"], date(2020, 1, 1), THU, 0, "day")
    assert s["truncated"] and len(s["buckets"]) == 120
    sw = analytics.series(conn, u["id"], date(2020, 1, 1), THU, 0, "week")
    assert sw["truncated"] and len(sw["buckets"]) == 104


def test_series_bad_granularity(conn, make_user):
    owner(conn)
    u = make_user()
    with pytest.raises(svc.ServiceError) as e:
        analytics.series(conn, u["id"], THU, THU, 0, "month")
    assert e.value.code == "bad_granularity"


def test_series_http_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    r = client.get(f"/api/admin/analytics/series?user_id={u['id']}&from={THU}&to={THU}&granularity=day", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["buckets"][0]["done"] == 20
    assert client.get(f"/api/admin/analytics/series?user_id={u['id']}&from={THU}&to={THU}",
                      headers=headers(u["telegram_id"])).status_code == 403


# ---------------------------------------------------------------- команда (этап 5)


def test_team_totals_and_people(conn, make_user):
    owner(conn)
    a = make_user(first="Аня")
    b = make_user(first="Боря")
    confirmed(conn, a, THU, 20, "19:30")
    confirmed(conn, b, THU, 30, "19:30")
    t = analytics.team(conn, None, THU, THU, 0)
    assert t["totals"]["requested"] == 50 and t["totals"]["done"] == 50 and t["totals"]["pct"] == 100.0
    row_a = next(p for p in t["people"] if p["user_id"] == a["id"])
    assert row_a["done"] == 20 and row_a["pct"] == 80.0 and row_a["units_per_hour"] == 5.71
    assert t["totals"]["people"] == len(t["people"])


def test_team_weekdays(conn, make_user):
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")  # четверг = weekday 3
    t = analytics.team(conn, None, THU, THU, 0)
    wd = t["weekdays"][3]
    assert wd["done"] == 20 and wd["requested"] == 25 and wd["shifts"] == 1 and wd["pct"] == 80.0
    assert t["weekdays"][0]["done"] == 0  # понедельник пуст


def test_team_problems(conn, make_user):
    o = owner(conn)
    low = make_user(first="Низкий")
    confirmed(conn, low, THU, 10, "19:30")  # 10/25 = 40% < 70
    fined = make_user(first="Штрафной")
    finance.create(conn, o, fined["id"], "fine", None, "Норма", key(), units=9, event_date=THU)  # 1080 ₽
    t = analytics.team(conn, None, THU, THU, 0)
    pl = next(p for p in t["problems"] if p["user_id"] == low["id"])
    assert any("выполнение" in r and "40" in r for r in pl["reasons"])
    pf = next(p for p in t["problems"] if p["user_id"] == fined["id"])
    assert any("штрафы" in r for r in pf["reasons"])


def test_team_blocked_filter(conn, make_user):
    owner(conn)
    a = make_user(first="Аня")
    b = make_user(first="Боря")
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (b["id"],))
    ids = {p["user_id"] for p in analytics.team(conn, None, THU, THU, 0)["people"]}
    assert a["id"] in ids and b["id"] not in ids
    ids2 = {p["user_id"] for p in analytics.team(conn, None, THU, THU, 0, show_blocked=True)["people"]}
    assert b["id"] in ids2


def test_team_http_scope_and_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    r = client.get(f"/api/admin/analytics/team?from={THU}&to={THU}", headers=h)
    assert r.status_code == 200, r.text
    assert any(p["user_id"] == u["id"] for p in r.json()["people"])
    assert client.get(f"/api/admin/analytics/team?from={THU}&to={THU}",
                      headers=headers(u["telegram_id"])).status_code == 403
    # тренер видит только свою сеть
    trainer = _staff(conn, make_user, "trainer", "Тренер", network=1)
    inside = make_user(first="Внутри")
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (inside["id"],))
    outside = make_user(first="Снаружи")
    conn.execute("UPDATE users SET network_id = 2 WHERE id = ?", (outside["id"],))
    th = headers(trainer["telegram_id"], "Тренер")
    client.get("/api/me", headers=th)
    ids = {p["user_id"] for p in client.get(f"/api/admin/analytics/team?from={THU}&to={THU}", headers=th).json()["people"]}
    assert inside["id"] in ids and outside["id"] not in ids


# ---------------------------------------------------------------- границы истории (этап 6)


def test_bounds_first_date(conn, make_user):
    owner(conn)
    u = make_user()
    assert analytics.bounds(conn, None)["first_date"] is None  # данных ещё нет
    confirmed(conn, u, THU, 20, "19:30")
    b = analytics.bounds(conn, None)
    assert b["first_shift"] == str(THU) and b["first_date"] == str(THU)


def test_bounds_scope(conn, make_user):
    owner(conn)
    inside = make_user(first="Внутри")
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (inside["id"],))
    outside = make_user(first="Снаружи")
    conn.execute("UPDATE users SET network_id = 2 WHERE id = ?", (outside["id"],))
    confirmed(conn, outside, THU, 20, "19:30")  # раньше данных в сети 1 нет
    assert analytics.bounds(conn, {inside["id"]})["first_date"] is None
    assert analytics.bounds(conn, {inside["id"], outside["id"]})["first_date"] == str(THU)


def test_bounds_http_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    confirmed(conn, u, THU, 20, "19:30")
    r = client.get("/api/admin/analytics/bounds", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["first_date"] == str(THU)
    assert client.get("/api/admin/analytics/bounds", headers=headers(u["telegram_id"])).status_code == 403


# ---------------------------------------------------------------- Excel-экспорт (этап 7)


def test_analytics_xlsx_sheets(conn, make_user):
    o = owner(conn)
    u = make_user(first="Иван")
    confirmed(conn, u, THU, 20, "19:30")
    finance.create(conn, o, u["id"], "fine", None, "Норма", key(), units=2, event_date=THU)
    analytics.set_quality(conn, o, u["id"], THU, 80, "Хорошо", key())
    wb = load_workbook(io.BytesIO(export.analytics_xlsx(conn, None, THU, THU, 0, compare=(THU, THU))))
    assert {"Команда", "Сотрудники", "Дни", "Штрафы", "Качество", "Производительность", "Сравнение"} <= set(wb.sheetnames)
    rows = list(wb["Сотрудники"].values)
    ivan = next(r for r in rows[1:] if r[0] == "Петров Иван")
    assert ivan[3] == 25 and ivan[4] == 20 and ivan[5] == 80.0  # запрос/факт/% (расчётный рядом с исходными)
    assert any(r[2] == 80 for r in list(wb["Качество"].values)[1:])
    assert any(r[8] == 5.71 for r in list(wb["Производительность"].values)[1:])
    assert any(r[3] == 240 for r in list(wb["Штрафы"].values)[1:])  # 2 ед. × 120


def test_analytics_xlsx_scope(conn, make_user):
    owner(conn)
    inside = make_user(first="Внутри")
    outside = make_user(first="Снаружи")
    confirmed(conn, inside, THU, 20, "19:30")
    confirmed(conn, outside, THU, 20, "19:30")
    wb = load_workbook(io.BytesIO(export.analytics_xlsx(conn, {inside["id"]}, THU, THU, 0)))
    names = [r[0] for r in list(wb["Сотрудники"].values)[1:]]
    assert "Петров Внутри" in names and "Петров Снаружи" not in names


def test_analytics_export_http_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    body = {"date_from": str(THU), "date_to": str(THU)}
    # бот не запущен в тестовом клиенте — 503 (файл некуда отправить), но право проверено
    assert client.post("/api/admin/analytics/export", json=body, headers=h).status_code == 503
    assert client.post("/api/admin/analytics/export", json=body, headers=headers(u["telegram_id"])).status_code == 403


# ---------------------------------------------------------------- тренды (этап 8)


def test_trends_direction_up(conn, make_user, monkeypatch):
    owner(conn)
    u = make_user()
    monkeypatch.setattr(analytics, "today_local", lambda: date(2026, 10, 19))  # понедельник
    confirmed(conn, u, date(2026, 10, 8), 10, "19:30")  # неделя 05.10: 40%
    confirmed(conn, u, THU, 25, "19:30")                # неделя 12.10: 100%
    tr = analytics.trends(conn, u["id"], 0, weeks=8)
    assert [w["pct"] for w in tr["weeks"] if w["pct"] is not None] == [40.0, 100.0]
    assert tr["direction"]["pct"] == "up"
    assert tr["to"] == date(2026, 10, 18).isoformat()  # последняя завершённая неделя, не текущая


def test_trends_insufficient_data(conn, make_user, monkeypatch):
    owner(conn)
    u = make_user()
    monkeypatch.setattr(analytics, "today_local", lambda: date(2026, 10, 19))
    confirmed(conn, u, THU, 20, "19:30")  # только одна неделя с данными
    tr = analytics.trends(conn, u["id"], 0)
    assert tr["direction"]["pct"] is None  # не выдуманный тренд


def test_trends_http_access(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner(conn)
    u = make_user()
    r = client.get(f"/api/admin/analytics/trends?user_id={u['id']}", headers=h)
    assert r.status_code == 200, r.text
    assert "direction" in r.json() and "weeks" in r.json()
    assert client.get(f"/api/admin/analytics/trends?user_id={u['id']}",
                      headers=headers(u["telegram_id"])).status_code == 403
