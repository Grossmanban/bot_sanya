"""16.12 (ТЗ заказчика): суммарные отзывы точки и количество у имени в «Распределении»; справка всех статусов
в «Карьере»; заявка на инструкторство с порога ladder_instructor_from (по умолчанию CHAMP), решает владелец."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import assign, ladder, services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import today_local

from .test_api import headers, key


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


@pytest.fixture
def world(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    svc.create_point(conn, owner, "ТЦ Афимолл", None)
    svc.create_point(conn, owner, "ТЦ Павелецкая", None)
    return {"owner": owner, "ivan": make_user("Иван", "Северов"), "petya": make_user("Петя", "Южин")}


def shift(conn, user, day, volume, fact=None, location="ТЦ Афимолл", state=None, status="active"):
    conn.execute("""INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status,
                    fact_volume, report_state, created_at, updated_at) VALUES (?, ?, '10:00', '18:00', ?, ?, ?,
                    ?, ?, 't', 't')""", (user["id"], day.isoformat(), volume, location, status, fact, state))


def test_assign_point_requested_and_person_volume(conn, world, make_user):
    """Уточнение владельца 16.12: чип точки — сумма ЗАПРОШЕННЫХ объёмов (план), не принятый факт."""
    day = today_local() + timedelta(days=1)
    shift(conn, world["ivan"], day, 30, fact=25, state="approved")
    shift(conn, world["petya"], day, None)  # назначен точкой, объём ещё не задан
    masha = make_user("Маша", "Третья")
    shift(conn, masha, day, 10, status="awaiting_approval")
    shift(conn, world["petya"], day + timedelta(days=1), 40, fact=40, state="approved", location="ТЦ Павелецкая")
    view = assign.day(conn, world["owner"], day)
    afim = next(p for p in view["points"] if p["name"] == "ТЦ Афимолл")
    assert afim["taken"] == 3 and afim["requested"] == 40  # 30 + 0 (не задан) + 10, факт не важен
    pavel = next(p for p in view["points"] if p["name"] == "ТЦ Павелецкая")
    assert pavel["requested"] == 0  # завтрашний запрос в сегодня не попадает
    ivan = next(i for i in view["items"] if i["user_id"] == world["ivan"]["id"])
    petya = next(i for i in view["items"] if i["user_id"] == world["petya"]["id"])
    assert ivan["volume"] == 30
    assert petya["volume"] is None  # «Не задано» рисует фронт, не ноль


def test_requested_ignores_fact_and_dead_statuses(conn, world):
    day = today_local() + timedelta(days=1)
    shift(conn, world["ivan"], day, 20, fact=99, state="pending_review")
    shift(conn, world["petya"], day, 50)
    conn.execute("UPDATE shifts SET status = 'cancelled' WHERE user_id = ? AND shift_date = ?",
                 (world["petya"]["id"], day.isoformat()))
    view = assign.day(conn, world["owner"], day)
    afim = next(p for p in view["points"] if p["name"] == "ТЦ Афимолл")
    assert afim["requested"] == 20  # отменённая смена с объёмом 50 не считается


def test_statuses_catalog_in_me(client, world):
    r = client.get("/api/ladder/me", headers=headers(world["ivan"]["telegram_id"]))
    assert r.status_code == 200
    me = r.json()
    assert [s["status"] for s in me["statuses"]] == list(ladder.STATUSES)
    champ = next(s for s in me["statuses"] if s["status"] == "CHAMP")
    assert champ["norm"] == 300 and champ["min_total"] == 350 and champ["protected"] == 300
    assert champ["quality_max"] == 30 and champ["opens_instructor"] is True
    assert next(s for s in me["statuses"] if s["status"] == "GRINDER")["opens_instructor"] is False
    assert me["instructor_from"] == "CHAMP" and me["can_apply_instructor"] is False
    assert me["instructor_request"] is None


def test_request_gate_flow_and_decide(client, conn, world):
    ih, ph = headers(world["ivan"]["telegram_id"]), headers(world["petya"]["telegram_id"])
    oh = headers(999, "Саня", "Владелец", "boss")
    conn.execute("UPDATE users SET ladder_status = 'GRINDER' WHERE id = ?", (world["ivan"]["id"],))
    r = client.post("/api/ladder/instructor-request", json={"idempotency_key": key()}, headers=ih)
    assert r.status_code == 409 and r.json()["code"] == "status_low"
    conn.execute("UPDATE users SET ladder_status = 'CHAMP' WHERE id = ?", (world["ivan"]["id"],))
    k = key()
    r = client.post("/api/ladder/instructor-request", json={"idempotency_key": k}, headers=ih)
    assert r.status_code == 200 and r.json()["request"]["status"] == "pending"
    again = client.post("/api/ladder/instructor-request", json={"idempotency_key": k}, headers=ih)
    assert again.json()["changed"] is False
    dup = client.post("/api/ladder/instructor-request", json={"idempotency_key": key()}, headers=ih)
    assert dup.status_code == 409 and dup.json()["code"] == "pending"
    assert client.get("/api/admin/pending", headers=oh).json()["instructor_requests"] == 1
    items = client.get("/api/admin/instructor-requests", headers=oh).json()["items"]
    req = next(i for i in items if i["user_id"] == world["ivan"]["id"])
    assert req["status"] == "pending" and req["ladder_status"] == "CHAMP"
    ok = client.post(f"/api/admin/instructor-requests/{req['id']}/decide",
                     json={"approve": True, "idempotency_key": key()}, headers=oh)
    assert ok.status_code == 200
    assert svc.get_user(conn, world["ivan"]["id"])["role"] == "instructor"
    twice = client.post(f"/api/admin/instructor-requests/{req['id']}/decide",
                        json={"approve": False, "idempotency_key": key()}, headers=oh)
    assert twice.status_code == 409 and twice.json()["code"] == "already_decided"
    me = client.get("/api/ladder/me", headers=ih).json()
    assert me["instructor_request"]["status"] == "accepted" and me["can_apply_instructor"] is False
    # второй сотрудник: отклонение с причиной и право подать снова
    conn.execute("UPDATE users SET ladder_status = 'HUSTLER' WHERE id = ?", (world["petya"]["id"],))
    r = client.post("/api/ladder/instructor-request", json={"idempotency_key": key()}, headers=ph)
    rid = r.json()["request"]["id"]
    no = client.post(f"/api/admin/instructor-requests/{rid}/decide",
                     json={"approve": False, "reason": "пока рано", "idempotency_key": key()}, headers=oh)
    assert no.status_code == 200
    me = client.get("/api/ladder/me", headers=ph).json()
    assert me["instructor_request"]["status"] == "rejected" and me["instructor_request"]["reason"] == "пока рано"
    assert me["can_apply_instructor"] is True
    assert client.post("/api/ladder/instructor-request", json={"idempotency_key": key()}, headers=ph).status_code == 200


def test_cancel_and_roles_guard(client, conn, world, make_user):
    ih = headers(world["ivan"]["telegram_id"])
    oh = headers(999, "Саня", "Владелец", "boss")
    conn.execute("UPDATE users SET ladder_status = 'PRIME' WHERE id = ?", (world["ivan"]["id"],))
    client.post("/api/ladder/instructor-request", json={"idempotency_key": key()}, headers=ih)
    r = client.post("/api/ladder/instructor-request/cancel", json={"idempotency_key": key()}, headers=ih)
    assert r.status_code == 200 and r.json()["request"]["status"] == "cancelled"
    assert client.post("/api/ladder/instructor-request/cancel", json={"idempotency_key": key()},
                       headers=ih).status_code == 409
    # руководитель не подаёт заявку; админ не решает и не видит список
    conn.execute("UPDATE users SET role = 'trainer', ladder_status = 'PRIME' WHERE id = ?", (world["petya"]["id"],))
    assert client.post("/api/ladder/instructor-request", json={"idempotency_key": key()},
                       headers=headers(world["petya"]["telegram_id"])).status_code == 409
    admin = make_user("Админ", "Админов")
    svc.set_role(conn, world["owner"], admin["id"], "admin", key())
    ah = headers(admin["telegram_id"], "Админ", "Админов", "adm")
    assert client.get("/api/admin/instructor-requests", headers=ah).status_code == 403
    assert client.get("/api/admin/pending", headers=ah).json()["instructor_requests"] == 0


def test_instructor_from_setting(client, conn, world):
    oh = headers(999, "Саня", "Владелец", "boss")
    ih = headers(world["ivan"]["telegram_id"])
    conn.execute("UPDATE users SET ladder_status = 'CHAMP' WHERE id = ?", (world["ivan"]["id"],))
    assert client.patch("/api/admin/settings", json={"ladder_instructor_from": "FOO"}, headers=oh).status_code == 422
    assert client.patch("/api/admin/settings", json={"ladder_instructor_from": "HUSTLER"}, headers=oh).status_code == 200
    me = client.get("/api/ladder/me", headers=ih).json()
    assert me["instructor_from"] == "HUSTLER" and me["can_apply_instructor"] is False
    assert next(s for s in me["statuses"] if s["status"] == "CHAMP")["opens_instructor"] is False
    conn.execute("UPDATE users SET ladder_status = 'HUSTLER' WHERE id = ?", (world["ivan"]["id"],))
    assert client.get("/api/ladder/me", headers=ih).json()["can_apply_instructor"] is True
