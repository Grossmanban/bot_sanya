"""25.12 (ТЗ «Пешеходы» №15, §23 п. 12–13): «Переводы» внутри Mini App — группы по банкам с суммами,
ручные отметки «Выплачено» (полная и частичная), 422 overpay, снятие отметки с историей (кто/когда/
комментарий), права и идемпотентность. Отметки не меняют расчёт и не создают финансовых операций."""

import pytest
from fastapi.testclient import TestClient

from app import payouts
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_grants import grant
from .test_payout_notify import owner_h
from .test_payouts_manual import world
from .test_rates import WEEK, did


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


@pytest.fixture
def paid(conn, make_user):
    """Выплата на Ивана (1200) и Петю (2400), у Пети — другой банк."""
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    did(conn, petya, WEEK[0], 20)
    conn.execute("UPDATE payment_profiles SET bank = 'Т-Банк' WHERE user_id = ?", (petya["id"],))
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1200}, {"user_id": petya["id"], "amount": 2400}],
                           [], [], svc.new_key())
    items = {it["user_id"]: it for it in batch["items"]}
    return owner, north, vera, ivan, petya, batch, items


def test_transfers_group_by_banks_with_progress(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    h = owner_h(client)
    r = client.get(f"/api/admin/payouts/{batch['id']}/transfers", headers=h)
    assert r.status_code == 200, r.text
    t = r.json()
    assert [g["bank"] for g in t["banks"]] == ["Сбербанк", "Т-Банк"]  # «Реквизиты не указаны» ушёл бы в конец
    sber = next(g for g in t["banks"] if g["bank"] == "Сбербанк")
    tbank = next(g for g in t["banks"] if g["bank"] == "Т-Банк")
    assert sber["people"] == 1 and sber["total"] == 1200 and sber["paid"] == 0 and sber["closed"] is False
    assert tbank["total"] == 2400
    assert t["progress"] == {"people": 2, "paid_people": 0, "total": 3600, "paid": 0, "left_transfers": 2}
    row = next(i for i in t["items"] if i["user_id"] == ivan["id"])
    assert row["amount"] == 1200 and row["status"] == "unpaid" and row["phone"].startswith("+7")
    # после полной отметки банк закрыт
    client.post(f"/api/admin/payouts/{batch['id']}/mark", json={"item_id": items[ivan["id"]]["id"],
                                                                "idempotency_key": "k-mark-g1"}, headers=h)
    t2 = client.get(f"/api/admin/payouts/{batch['id']}/transfers", headers=h).json()
    sber2 = next(g for g in t2["banks"] if g["bank"] == "Сбербанк")
    assert sber2["closed"] is True and sber2["paid_people"] == 1


def test_mark_full_partial_overpay(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    h = owner_h(client)
    # полная отметка: amount не указан — вся строка
    r = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                    json={"item_id": items[ivan["id"]]["id"], "comment": "перевёл утром",
                          "idempotency_key": "k-mark-m1"}, headers=h)
    assert r.status_code == 200, r.text
    row = next(i for i in r.json()["items"] if i["user_id"] == ivan["id"])
    assert row["status"] == "paid" and row["paid"] == 1200 and row["remaining"] == 0
    # частичная отметка Пети
    r2 = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                     json={"item_id": items[petya["id"]]["id"], "amount": 1000, "idempotency_key": "k-mark-m2"}, headers=h)
    assert r2.status_code == 200
    prow = next(i for i in r2.json()["items"] if i["user_id"] == petya["id"])
    assert prow["status"] == "partial" and prow["paid"] == 1000 and prow["remaining"] == 1400
    assert r2.json()["progress"]["paid"] == 2200 and r2.json()["progress"]["left_transfers"] == 1
    # перебор — 422 overpay: и поверх частичной, и больше строки
    for amount in (1401, 2000):
        r3 = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                         json={"item_id": items[petya["id"]]["id"], "amount": amount,
                               "idempotency_key": svc.new_key()}, headers=h)
        assert r3.status_code == 422 and r3.json()["code"] == "overpay", r3.text
    # нулевая/отрицательная сумма и чужая строка — ошибка
    r4 = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                     json={"item_id": items[petya["id"]]["id"], "amount": 0, "idempotency_key": svc.new_key()},
                     headers=h)
    assert r4.status_code == 422 and r4.json()["code"] == "bad_amount"
    r5 = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                     json={"item_id": 999999, "idempotency_key": svc.new_key()}, headers=h)
    assert r5.status_code == 404
    # идемпотентность: тот же ключ не добавляет вторую отметку
    r6 = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                     json={"item_id": items[ivan["id"]]["id"], "idempotency_key": "k-mark-m1"}, headers=h)
    assert r6.status_code == 200
    assert next(i for i in r6.json()["items"] if i["user_id"] == ivan["id"])["paid"] == 1200


def test_unmark_keeps_history(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    h = owner_h(client)
    mark = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                       json={"item_id": items[ivan["id"]]["id"], "comment": "СБП", "idempotency_key": "k-mark-u1"},
                       headers=h).json()
    mark_id = mark["items"][0]["marks"][0]["id"]
    # снятие с комментарием: кто, когда — в истории строки
    r = client.post(f"/api/admin/payouts/{batch['id']}/unmark",
                    json={"item_id": items[ivan["id"]]["id"], "comment": "ошибся, перевод не прошёл",
                          "idempotency_key": "k-mark-u2"}, headers=h)
    assert r.status_code == 200, r.text
    row = next(i for i in r.json()["items"] if i["user_id"] == ivan["id"])
    assert row["status"] == "unpaid" and row["paid"] == 0
    (m,) = row["marks"]
    assert m["id"] == mark_id and m["undone_at"] and m["comment"] == "СБП"
    assert m["marked_by_name"] and "Саня" in m["marked_by_name"] and m["undone_by_name"] == m["marked_by_name"]
    # история снятия — в журнале
    event = conn.execute("SELECT * FROM event_logs WHERE event_type = 'PAYOUT_UNMARKED' ORDER BY id DESC LIMIT 1").fetchone()
    assert event and "перевод не прошёл" in (event["description"] or "")
    assert conn.execute("SELECT COUNT(*) FROM payout_marks WHERE undone_at IS NULL").fetchone()[0] == 0
    # снимать нечего — 404; повтор того же ключа — идемпотентно
    r2 = client.post(f"/api/admin/payouts/{batch['id']}/unmark",
                     json={"item_id": items[ivan["id"]]["id"], "idempotency_key": svc.new_key()}, headers=h)
    assert r2.status_code == 404
    r3 = client.post(f"/api/admin/payouts/{batch['id']}/unmark",
                     json={"item_id": items[ivan["id"]]["id"], "idempotency_key": "k-mark-u2"}, headers=h)
    assert r3.status_code == 200 and r3.json()["progress"]["paid"] == 0


def test_marks_do_not_touch_money(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    h = owner_h(client)
    txs_before = conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0]
    client.post(f"/api/admin/payouts/{batch['id']}/mark",
                json={"item_id": items[petya["id"]]["id"], "idempotency_key": svc.new_key()}, headers=h)
    t = client.get(f"/api/admin/payouts/{batch['id']}/transfers", headers=h).json()
    assert all(i["amount"] == i["paid"] + i["remaining"] for i in t["items"])
    b = payouts.batch(conn, batch["id"])
    assert b["total"] == 3600  # расчёт не изменился
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == txs_before


def test_mark_rights(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    grant(conn, owner, vera["id"], review=True)  # не money
    from .test_payout_draft import user_h
    h_vera = user_h(vera)
    assert client.get(f"/api/admin/payouts/{batch['id']}/transfers", headers=h_vera).status_code == 403
    r = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                    json={"item_id": items[ivan["id"]]["id"], "idempotency_key": svc.new_key()}, headers=h_vera)
    assert r.status_code == 403
    r2 = client.post(f"/api/admin/payouts/{batch['id']}/unmark",
                     json={"item_id": items[ivan["id"]]["id"], "idempotency_key": svc.new_key()}, headers=h_vera)
    assert r2.status_code == 403


def test_mark_on_annulled_batch_is_refused(conn, client, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    h = owner_h(client)
    # отметка до аннулирования, аннулирование, потом: отметить нельзя, снять — можно (историю не запираем)
    payouts.mark_paid(conn, owner, batch["id"], items[ivan["id"]]["id"], None, None, svc.new_key())
    payouts.annul(conn, owner, batch["id"], "условия изменились", False, svc.new_key())
    r = client.post(f"/api/admin/payouts/{batch['id']}/mark",
                    json={"item_id": items[ivan["id"]]["id"], "idempotency_key": svc.new_key()}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "annulled"
    r2 = client.post(f"/api/admin/payouts/{batch['id']}/unmark",
                     json={"item_id": items[ivan["id"]]["id"], "idempotency_key": "k-mark-a2"}, headers=h)
    assert r2.status_code == 200 and r2.json()["progress"]["paid"] == 0


def test_marks_go_with_the_account(conn, paid):
    owner, north, vera, ivan, petya, batch, items = paid
    item_id = items[ivan["id"]]["id"]
    conn.execute("INSERT INTO payout_marks (payout_item_id, user_id, amount, marked_by, marked_at) "
                 "VALUES (?, ?, 500, 999, 't')", (item_id, ivan["id"]))
    deleted, changed = svc.delete_account(conn, owner, ivan["id"], svc.new_key())
    assert deleted and changed
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM payout_marks WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0
