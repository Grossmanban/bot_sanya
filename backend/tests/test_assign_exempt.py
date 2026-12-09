"""09.12: «Не показывать в распределении» (users.assign_exempt, миграция 63) — человек исчезает из
«Смены → Распределение» у всех, включая себя; назначить его через распределение нельзя (403).
Смены человека, «День» и история не затрагиваются. Включает руководитель (право work_status) или сам себя."""

import pytest
from fastapi.testclient import TestClient

from app import assign
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_points_assign import europa, shift, tomorrow, world


def ids(items):
    return {it["user_id"] for it in items}


def test_guards_idempotency_and_http(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вольн", last="Распредов")
    pend = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_assign_exempt(conn, owner, pend["id"], True, key())
    assert e.value.code == "not_approved"

    user = svc.set_assign_exempt(conn, owner, u["id"], True, key())
    assert user["assign_exempt"] == 1
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'ASSIGN_EXEMPT_SET'").fetchone()
    assert ev["user_id"] == u["id"]
    k = key()
    svc.set_assign_exempt(conn, owner, u["id"], False, k)
    user = svc.set_assign_exempt(conn, owner, u["id"], False, k)  # идемпотентно
    assert user["assign_exempt"] == 0

    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post(f"/api/admin/team/{u['id']}/assign-exempt", json={"on": True, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["assign_exempt"] is True
    # сам сотрудник (без прав) не может
    r = client.post(f"/api/admin/team/{u['id']}/assign-exempt", json={"on": False, "idempotency_key": key()},
                    headers=headers(u["telegram_id"], "Вольн", "Распредов", "ivan"))
    assert r.status_code == 403


def test_exempt_disappears_for_everyone_and_cannot_be_assigned(conn, make_user):
    w = world(conn, make_user)
    owner, vera, ivan = w["owner"], w["vera"], w["ivan"]
    day = tomorrow()
    assert ivan["id"] in ids(assign.day(conn, owner, day)["items"])
    assert ivan["id"] in ids(assign.day(conn, vera, day)["items"])

    svc.set_assign_exempt(conn, owner, ivan["id"], True, key())
    assert ivan["id"] not in ids(assign.day(conn, owner, day)["items"])
    assert ivan["id"] not in ids(assign.day(conn, vera, day)["items"])
    with pytest.raises(svc.ServiceError) as e:
        assign.assign(conn, owner, ivan["id"], day, "Европа", key())
    assert e.value.code == "forbidden"

    svc.set_assign_exempt(conn, owner, ivan["id"], False, key())  # выключение возвращает в список
    assert ivan["id"] in ids(assign.day(conn, owner, day)["items"])


def test_self_exclusion(conn, make_user):
    w = world(conn, make_user)
    owner, vera = w["owner"], w["vera"]
    day = tomorrow()
    assert owner["id"] in ids(assign.day(conn, owner, day)["items"])
    svc.set_assign_exempt(conn, owner, owner["id"], True, key())  # владелец убирает себя сам
    assert owner["id"] not in ids(assign.day(conn, owner, day)["items"])
    assert vera["id"] in ids(assign.day(conn, owner, day)["items"])  # остальные на месте
    svc.set_assign_exempt(conn, vera, vera["id"], True, key())  # тренер тоже может убрать себя
    assert vera["id"] not in ids(assign.day(conn, vera, day)["items"])
    assert vera["id"] not in ids(assign.day(conn, owner, day)["items"])


def test_trainer_scope(conn, make_user):
    w = world(conn, make_user)
    vera, ivan, gosha = w["vera"], w["ivan"], w["gosha"]
    user = svc.set_assign_exempt(conn, vera, ivan["id"], True, key())  # своя сеть — можно
    assert user["assign_exempt"] == 1
    with pytest.raises(svc.ServiceError) as e:  # чужая сеть — нельзя
        svc.set_assign_exempt(conn, vera, gosha["id"], True, key())
    assert e.value.code == "forbidden"


def test_shifts_untouched(conn, make_user):
    w = world(conn, make_user)
    owner, ivan = w["owner"], w["ivan"]
    day = tomorrow()
    europa(conn, owner)
    s = shift(conn, ivan, day)
    svc.set_assign_exempt(conn, owner, ivan["id"], True, key())
    assert svc.get_user_shift_on(conn, ivan["id"], day)["id"] == s["id"]  # смена жива
    assert ivan["id"] not in ids(assign.day(conn, owner, day)["items"])  # но в распределении его нет
    assert s["status"] == "active"
