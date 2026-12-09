"""09.12: аналитика сотрудников — объёмы (% = сумма факт / сумма запрос), штрафы, производительность ед/час
с погрешностью и защитами; доступ по гранту analytics, тренер — своя сеть, заблокированные по тумблеру."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import analytics, app_settings, finance, reports
from app import services as svc
from app.api import create_app
from app.notify import Notifier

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
