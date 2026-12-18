"""18.12 (аудит визуала и багов, пункт 19): «Не требовать факт раньше даты…» — граница общего факта дня.
Счётчик «Просрочено» копил все дни с первого введённого факта без ограничения (на стенде 53 дня); владелец
отсекает старый хвост одной кнопкой — по образцу сброса копилок: граница, а не удаление, введённые факты живут."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import day_actual, pending
from app import services as svc
from app.api import create_app
from app.timeutil import today_local
from .test_api import headers, key
from .test_features import FakeNotifier, TODAY


def shift_on(conn, user, day):
    """A held shift on a past day — created directly: the booking API does not take past days."""
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', 25, 'Европа', 'active', ?, ?)""",
        (user["id"], day.isoformat(), svc.now_iso(), svc.now_iso()))


def test_boundary_cuts_the_overdue_tail(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    old1, old2, mid, recent = (TODAY - timedelta(days=n) for n in (40, 30, 20, 3))
    for d in (old1, old2, mid, recent):
        shift_on(conn, u, d)
    # the first actual ever entered is the oldest day: only days after it can be overdue
    day_actual.set_actual(conn, owner, old1, 25, key(), today=TODAY)
    assert pending.overdue_actual_days(conn, TODAY) == [mid, old2]
    assert day_actual.missing_days(conn, TODAY) == [recent]

    # the boundary is older than the two-week window: it cuts the tail, not the recent missing days
    since = day_actual.set_since(conn, owner, TODAY - timedelta(days=25), key())
    assert since == (TODAY - timedelta(days=25)).isoformat()
    assert day_actual.since(conn) == since
    # the days before the boundary are gone from the counter; the ones after it stay
    assert pending.overdue_actual_days(conn, TODAY) == [mid]
    assert day_actual.missing_days(conn, TODAY) == [recent]
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE event_type = 'DAY_ACTUAL_SINCE_SET'").fetchone()[0] == 1
    # nothing is deleted: the entered actual stays and an old day can still be filled in by hand
    assert day_actual.get(conn, old1)["actual"] == 25
    day_actual.set_actual(conn, owner, old2, 30, key(), today=TODAY)
    assert day_actual.get(conn, old2)["actual"] == 30
    assert pending.overdue_actual_days(conn, TODAY) == [mid]


def test_missing_days_respect_the_boundary(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    d5, d1 = TODAY - timedelta(days=5), TODAY - timedelta(days=1)
    shift_on(conn, u, d5)
    shift_on(conn, u, d1)
    assert day_actual.missing_days(conn, TODAY) == [d1, d5]
    day_actual.set_since(conn, owner, TODAY - timedelta(days=2), key())
    assert day_actual.missing_days(conn, TODAY) == [d1]


def test_idempotent_owner_only_and_no_actuals(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    admin = make_user(first="Адм")
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (admin["id"],))
    u = make_user()
    shift_on(conn, u, TODAY - timedelta(days=40))
    # no actual ever entered — nothing is overdue, and the boundary does not change that
    assert pending.overdue_actual_days(conn, TODAY) == []
    k = key()
    assert day_actual.set_since(conn, owner, TODAY, k) == TODAY.isoformat()
    assert day_actual.set_since(conn, owner, TODAY - timedelta(days=5), k) == TODAY.isoformat()  # same key — no rewrite
    assert day_actual.since(conn) == TODAY.isoformat()
    assert pending.overdue_actual_days(conn, TODAY) == []
    with pytest.raises(svc.ServiceError) as e:
        day_actual.set_since(conn, svc.get_user(conn, admin["id"]), TODAY, key())
    assert e.value.status == 403 and e.value.code == "owner_only"


def test_http_route_and_overview(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user()
    shift_on(conn, u, TODAY - timedelta(days=3))
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        h = headers(999)
        r = client.post("/api/admin/day-actuals/since", json={"since": TODAY.isoformat(), "idempotency_key": key()}, headers=h)
        assert r.status_code == 200 and r.json()["since"] == TODAY.isoformat(), r.text
        g = client.get("/api/admin/day-actuals", headers=h)
        assert g.status_code == 200 and g.json()["since"] == TODAY.isoformat()
        # None — today
        r2 = client.post("/api/admin/day-actuals/since", json={"idempotency_key": key()}, headers=h)
        assert r2.status_code == 200 and r2.json()["since"] == today_local().isoformat()
        # a future boundary is a mistake
        bad = client.post("/api/admin/day-actuals/since",
                          json={"since": (today_local() + timedelta(days=1)).isoformat(), "idempotency_key": key()}, headers=h)
        assert bad.status_code == 422 and bad.json()["code"] == "bad_date"
        # an employee has no say
        assert client.post("/api/admin/day-actuals/since", json={"idempotency_key": key()},
                           headers=headers(u["telegram_id"])).status_code == 403
