"""01.12: «Не требовать график» (users.schedule_exempt, миграция 55) — система отметок графика человека
не трогает: нет в «Дне» и счётчиках, без напоминаний, без нарушений за неотмеченные дни и норму; висящие
неотмеченные дни прощаются при включении. Включает только руководитель (право work_status), не сам сотрудник."""

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import jobs, pending, violations
from app import services as svc
from app.api import create_app
from app.timeutil import today_local

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_points_assign import world
from .test_violations import person


def test_exempt_guards_idempotency_and_http(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вольн", last="Графиков")
    with pytest.raises(svc.ServiceError) as e:  # себе нельзя
        svc.set_schedule_exempt(conn, owner, owner["id"], True, key())
    assert e.value.code == "self"
    pend = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_schedule_exempt(conn, owner, pend["id"], True, key())
    assert e.value.code == "not_approved"

    user, cleared = svc.set_schedule_exempt(conn, owner, u["id"], True, key())
    assert user["schedule_exempt"] == 1 and cleared == 0
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'SCHEDULE_EXEMPT_SET'").fetchone()
    assert ev["user_id"] == u["id"]
    k = key()
    svc.set_schedule_exempt(conn, owner, u["id"], False, k)
    user, _ = svc.set_schedule_exempt(conn, owner, u["id"], False, k)  # идемпотентно
    assert user["schedule_exempt"] == 0

    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post(f"/api/admin/team/{u['id']}/schedule-exempt", json={"on": True, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["schedule_exempt"] is True and r.json()["cleared"] == 0
    # сам сотрудник (без прав) не может
    r = client.post(f"/api/admin/team/{u['id']}/schedule-exempt", json={"on": False, "idempotency_key": key()},
                    headers=headers(u["telegram_id"], "Вольн", "Графиков", "ivan"))
    assert r.status_code == 403


def test_trainer_scope(conn, make_user):
    w = world(conn, make_user)
    vera, ivan, gosha = w["vera"], w["ivan"], w["gosha"]
    user, _ = svc.set_schedule_exempt(conn, vera, ivan["id"], True, key())  # своя сеть — можно
    assert user["schedule_exempt"] == 1
    with pytest.raises(svc.ServiceError) as e:  # чужая сеть — нельзя
        svc.set_schedule_exempt(conn, vera, gosha["id"], True, key())
    assert e.value.code == "forbidden"


def test_exempt_person_is_out_of_the_marking_system(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Вольн")
    mate = person(conn, make_user, "Обычн")
    today = today_local()
    assert u["id"] in {x["id"] for x in violations.unmarked(conn, today)}
    before = pending.counts(conn, owner)["unmarked"]

    svc.set_schedule_exempt(conn, owner, u["id"], True, key())
    assert u["id"] not in {x["id"] for x in violations.unmarked(conn, today)}
    assert mate["id"] in {x["id"] for x in violations.unmarked(conn, today)}
    assert pending.counts(conn, owner)["unmarked"] == before - 2  # сегодня и завтра

    created = violations.scan_unmarked(conn, today)  # автоштрафной проход его не касается
    assert u["id"] not in {v["user_id"] for v in created}
    assert mate["id"] in {v["user_id"] for v in created}
    norm = violations.scan(conn, 3)  # недельная норма — тоже
    assert u["id"] not in {v["user_id"] for v in norm}
    assert mate["id"] in {v["user_id"] for v in norm}

    n = FakeNotifier(conn)  # «отметь следующую неделю» ему не приходит
    asyncio.run(jobs.week_reminders(conn, n, today))
    chats = {c for c, _ in n.sent}
    assert u["telegram_id"] not in chats and mate["telegram_id"] in chats

    with pytest.raises(svc.ServiceError) as e:  # ручной штраф за день — отказ
        violations.fine_unmarked(conn, owner, u["id"], today, 1, "тест", None, key())
    assert e.value.code == "exempt"

    svc.set_schedule_exempt(conn, owner, u["id"], False, key())  # выключение возвращает в «День»
    assert u["id"] in {x["id"] for x in violations.unmarked(conn, today)}


def test_enabling_waives_pending_unmarked_days_only(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = person(conn, make_user, "Вольн")
    today = today_local()
    violations.scan_unmarked(conn, today)
    conn.execute("""INSERT INTO attendance_violations (user_id, kind, week_start_date, week_end_date, required_days,
                       actual_days, absent_dates, status, created_at)
                    VALUES (?, 'weekly', ?, ?, 3, 0, '[]', 'pending', ?)""",
                 (u["id"], (today - timedelta(days=7)).isoformat(), today.isoformat(), svc.now_iso()))
    user, cleared = svc.set_schedule_exempt(conn, owner, u["id"], True, key())
    assert cleared == 1
    rows = {r["kind"]: r["status"] for r in conn.execute(
        "SELECT kind, status FROM attendance_violations WHERE user_id = ?", (u["id"],))}
    assert rows["unmarked"] == "waived"  # висящий неотмеченный день прощён
    assert rows["weekly"] == "pending"  # недельное нарушение не трогаем
