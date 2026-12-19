"""11.12: «Показывать объём прошлых дней» (users.limits_history, миграция 72) — личный тумблер руководителя
(право work_status, себе — можно): в «Графике» прошедшие дни несут принятый факт против лимита («Сделано 430 из
400»), тумблер открывает цифры лимита/факта даже при выключенной общей видимости (резерв/остаток скрыты).
Только отображение — резерв, блокировка записи и исключения не меняются."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, limits
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier, P


def setup(conn, limit=400):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app_settings.update(conn, {"team_limits_enabled": True, "team_daily_limit": limit})
    return owner


def fact_on(conn, user, day, value):
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, fact_volume, location,
                               status, report_state, training, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', ?, ?, 'Европа', 'active', 'approved', 0, 't', 't')""",
        (user["id"], day.isoformat(), value, value))


def day_of(info, day):
    return next(d for d in info["days"] if d["date"] == day.isoformat())


def test_guards_idempotency_self_and_http(conn, make_user):
    owner = setup(conn)
    u = make_user(first="Вольн", last="Объёмов")
    pend = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_limits_history(conn, owner, pend["id"], True, key())
    assert e.value.code == "not_approved"

    user = svc.set_limits_history(conn, owner, u["id"], True, key())
    assert user["limits_history"] == 1
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'LIMITS_HISTORY_SET'").fetchone()
    assert ev["user_id"] == u["id"]
    k = key()
    svc.set_limits_history(conn, owner, u["id"], False, k)
    user = svc.set_limits_history(conn, owner, u["id"], False, k)  # идемпотентно
    assert user["limits_history"] == 0
    assert len(conn.execute("SELECT * FROM event_logs WHERE event_type = 'LIMITS_HISTORY_SET'").fetchall()) == 2

    # себе — можно: владелец включает себе сам
    me = svc.set_limits_history(conn, owner, owner["id"], True, key())
    assert me["limits_history"] == 1

    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post(f"/api/admin/team/{u['id']}/limits-history", json={"on": True, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["limits_history"] is True
    # сам сотрудник (без прав) не может
    r = client.post(f"/api/admin/team/{u['id']}/limits-history", json={"on": False, "idempotency_key": key()},
                    headers=headers(u["telegram_id"], "Вольн", "Объёмов", "ivan"))
    assert r.status_code == 403


def test_past_day_fact_and_visibility(conn, make_user):
    owner = setup(conn, 400)
    u = make_user(first="Иван")
    today = svc.now_local().date()
    past = today - timedelta(days=1)
    fact_on(conn, u, past, 430)
    days = [past, today, today + timedelta(days=1)]

    info = limits.week_limits(conn, u, days)
    assert info["show_history"] is False  # тумблер выключен

    u = svc.set_limits_history(conn, owner, u["id"], True, key())
    info = limits.week_limits(conn, u, days)
    assert info["show_history"] is True
    d = day_of(info, past)
    assert d["done"] == 430 and d["limit"] == 400 and d["state"] == "done"

    # общая видимость выключена, но личный тумблер открывает полную индикацию (19.12, ТЗ индикации §4:
    # «видит ту же полную индикацию, что и руководитель» — запрошено/остаток тоже)
    app_settings.update(conn, {"team_limits_show_remaining": False})
    info = limits.week_limits(conn, u, days)
    assert info["show_numbers"] is False and info["show_history"] is True
    d = day_of(info, past)
    assert d["limit"] == 400 and d["done"] == 430
    assert d["reserved"] is not None and d["available"] is not None

    # без тумблера обычный сотрудник не видит цифр
    u = svc.set_limits_history(conn, owner, u["id"], False, key())
    d = day_of(limits.week_limits(conn, u, days), past)
    assert d["limit"] is None and d["done"] is None and d["reserved"] is None


def test_display_only_booking_still_blocked(conn, make_user):
    owner = setup(conn, 100)
    ivan = make_user(first="Иван")
    petya = make_user(first="Петя")
    today = svc.now_local().date()
    day = today + timedelta(days=1)
    ivan = svc.set_limits_history(conn, owner, ivan["id"], True, key())
    svc.create_shift(conn, petya, day, {**P, "volume": 100}, svc.new_key(), today=today)
    with pytest.raises(svc.ServiceError) as e:
        svc.create_shift(conn, ivan, day, {**P, "volume": 1}, svc.new_key(), today=today)
    assert e.value.code == "limit_full"
