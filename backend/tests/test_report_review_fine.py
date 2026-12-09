"""09.12: «Оштрафовать» при проверке отчёта — штраф не закрывает отчёт, принять можно после;
повтор не двоит штраф, принятие его не снимает."""

import pytest
from fastapi.testclient import TestClient

from app import day_actual, finance, reports
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_features import P, THU, _staff, report, shift


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def world(conn, make_user, fact=20):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Иван")
    s = shift(conn, u, payload={**P, "volume": 20})
    report(conn, u, s, fact)
    return owner, u, s


def test_fine_keeps_report_open_then_approve(conn, make_user):
    owner, u, s = world(conn, make_user)
    tx, changed = reports.review_fine(conn, owner, s["id"], 3, "Не выполнена норма", key())
    assert changed and tx["status"] == "active" and tx["pieces"] == 3 and tx["source"] == "review_fine"
    assert svc.get_shift(conn, s["id"])["report_state"] == "pending_review"  # отчёт не закрыт
    res = reports.review(conn, owner, s["id"], "approve", key())
    assert res.shift["report_state"] == "approved"
    assert finance.get(conn, tx["id"])["status"] == "active"  # принятие не снимает штраф
    assert finance.balance(conn, u["id"])["fines"] == 3 * 120
    assert tx["created_by"] == owner["telegram_id"] and tx["reason"] == "Не выполнена норма"


def test_repeat_key_no_duplicate_and_replace(conn, make_user):
    owner, u, s = world(conn, make_user)
    k = key()
    tx, changed = reports.review_fine(conn, owner, s["id"], 3, "Норма", k)
    again, changed2 = reports.review_fine(conn, owner, s["id"], 3, "Норма", k)
    assert not changed2 and again["id"] == tx["id"]
    tx2, changed3 = reports.review_fine(conn, owner, s["id"], 5, "Другая причина", key())
    assert changed3 and tx2["id"] != tx["id"]
    assert finance.get(conn, tx["id"])["status"] == "cancelled"  # заменён, не задвоен
    live = [t for t in finance.linked(conn, s["id"], ("review_fine",))]
    assert len(live) == 1 and live[0]["pieces"] == 5


def test_trainer_fine_waits_for_owner(conn, make_user):
    owner, u, s = world(conn, make_user)
    trainer = _staff(conn, make_user, "trainer", "Тренер", network=1)
    conn.execute("UPDATE users SET network_id = 1 WHERE id = ?", (u["id"],))
    tx, _ = reports.review_fine(conn, trainer, s["id"], 2, "Норма", key())
    assert tx["status"] == "pending_admin_approval"
    assert finance.balance(conn, u["id"])["fines"] == 0  # баланс не меняется до одобрения


def test_shortfall_waits_for_day_actual(conn, make_user):
    owner, u, s = world(conn, make_user, fact=10)  # недобор
    with pytest.raises(svc.ServiceError) as e:
        reports.review_fine(conn, owner, s["id"], 2, "Недобор", key())
    assert e.value.code == "shortfall_fine_blocked"
    day_actual.set_actual(conn, owner, THU, 5, svc.new_key(), today=THU)
    tx, changed = reports.review_fine(conn, owner, s["id"], 2, "Недобор", key())
    assert changed and tx["status"] == "active"


def test_no_report_refused(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Иван")
    s = shift(conn, u, payload={**P, "volume": 20})
    with pytest.raises(svc.ServiceError) as e:
        reports.review_fine(conn, owner, s["id"], 2, "Норма", key())
    assert e.value.code == "no_report"


def test_http_fine_then_approve(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner, u, s = world(conn, make_user)
    r = client.post(f"/api/admin/shifts/{s['id']}/review-fine",
                    json={"units": 3, "comment": "Не выполнена норма", "idempotency_key": key()}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] and r.json()["tx"]["pieces"] == 3
    assert client.get("/api/admin/pending", headers=h).json()["review"] >= 1  # отчёт всё ещё ждёт проверки
    r2 = client.post(f"/api/admin/shifts/{s['id']}/review",
                     json={"action": "approve", "idempotency_key": key()}, headers=h)
    assert r2.status_code == 200 and r2.json()["shift"]["report_state"] == "approved"
    items = client.get(f"/api/admin/finances?user_id={u['id']}", headers=h).json()["items"]
    assert any(t["source"] == "review_fine" and t["status"] == "active" for t in items)
    # сотрудник не может штрафовать сам себя через этот эндпоинт
    assert client.post(f"/api/admin/shifts/{s['id']}/review-fine",
                       json={"units": 1, "comment": "x", "idempotency_key": key()},
                       headers=headers(u["telegram_id"])).status_code == 403
