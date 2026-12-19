"""19.12 (просьба владельца): запрос на выход сверх лимита уходит руководителю сети сотрудника
(тренеру/инструктору) и решается им — по своим людям; владелец/админ решают по всей команде.
Раньше запрос получали и решали только владелец/админ (право settings), руководителю «не улетало»."""

import asyncio
from datetime import timedelta

import pytest

from app import limits, networks, pending
from app import services as svc

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_team_limits import book, client_of, setup
from .test_violations import person


def test_manager_decides_notified_and_scoped(conn, make_user):
    owner = setup(conn, make_user)
    net_a = networks.create(conn, owner, "Сеть А", key())
    vera = person(conn, make_user, "Вера", network=net_a["id"], role="trainer")
    networks.set_trainer(conn, owner, net_a["id"], vera["id"], key())
    vera = svc.get_user(conn, vera["id"])
    ivan = person(conn, make_user, "Иван", network=net_a["id"])
    net_b = networks.create(conn, owner, "Сеть Б", key())
    oleg = person(conn, make_user, "Олег", network=net_b["id"], role="trainer")
    networks.set_trainer(conn, owner, net_b["id"], oleg["id"], key())
    oleg = svc.get_user(conn, oleg["id"])

    today = svc.now_local().date()
    day = today + timedelta(days=1)
    book(conn, ivan, day, 100)                                     # день заполнен
    req, _ = limits.create_request(conn, ivan, day, 30, None, key())

    # счётчики: тренер сети видит запрос своего человека, чужой тренер — нет, владелец — все
    assert pending.counts(conn, vera)["limit_requests"] == 1
    assert pending.counts(conn, oleg)["limit_requests"] == 0
    assert pending.counts(conn, owner)["limit_requests"] == 1

    # уведомление с кнопками уходит руководителю сети и владельцу, но не чужому тренеру
    n = FakeNotifier(conn)
    asyncio.run(n.limit_request_new(dict(req)))
    assert any(chat == vera["telegram_id"] and "дополнительный выход" in t for chat, t in n.sent)
    assert any(chat == 999 for chat, t in n.sent)
    assert not any(chat == oleg["telegram_id"] for chat, t in n.sent)

    # HTTP-список: тренер видит только своих людей; чужой тренер — пусто
    client = client_of(conn)
    lv = client.get("/api/admin/limit-requests", headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"))
    assert lv.status_code == 200 and len(lv.json()["items"]) == 1
    lo = client.get("/api/admin/limit-requests", headers=headers(oleg["telegram_id"], "Олег", "Тренер", "oleg"))
    assert lo.status_code == 200 and lo.json()["items"] == []

    # чужой тренер не решает (403), тренер сети сотрудника — решает
    denied = client.post(f"/api/admin/limit-requests/{req['id']}/decide",
                         headers=headers(oleg["telegram_id"], "Олег", "Тренер", "oleg"),
                         json={"approve": True, "idempotency_key": key()})
    assert denied.status_code == 403
    ok = client.post(f"/api/admin/limit-requests/{req['id']}/decide",
                     headers=headers(vera["telegram_id"], "Вера", "Тренер", "vera"),
                     json={"approve": True, "idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["request"]["status"] == "approved"


def test_plain_employee_still_cannot_decide(conn, make_user):
    owner = setup(conn, make_user)
    ivan, petya = person(conn, make_user, "Иван"), person(conn, make_user, "Петя")
    today = svc.now_local().date()
    day = today + timedelta(days=1)
    book(conn, petya, day, 100)
    req, _ = limits.create_request(conn, ivan, day, 20, None, key())
    with pytest.raises(svc.ServiceError) as e:
        limits.decide(conn, petya, req["id"], True, None, key())
    assert e.value.status == 403