"""08.12: уведомление о выплате после фиксации — текст с периодом, два независимых переключателя,
повтор только недоставленным без дублей. Механизм — существующие рассылки (квитанции доставки)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import payouts
from app import services as svc
from app.api import create_app
from app.notify import ADMIN_SIGNATURE, Notifier

from .test_api import headers, key
from .test_features import FakeNotifier, run
from .test_grants import grant
from .test_payouts_manual import world
from .test_rates import WEEK, did


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def owner_h(client):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    return h


def committed(conn, owner, north, ivan, day_from=WEEK[0], day_to=WEEK[-1]):
    did(conn, ivan, day_from, 10)
    return payouts.commit(conn, owner, "Зарплата", day_from, day_to, payouts.Rates.from_dict(None), north["id"],
                          [{"user_id": ivan["id"], "amount": 1200}], [], [], svc.new_key())


def send(n, row, recipients):
    return run(n.broadcast(row["id"], recipients, row["html"], row["signature"], row["media_file_id"],
                           bool(row["require_ack"]), row["media_kind"], bool(row["allow_reply"]),
                           row["ack_deadline_min"], row["ack_fine_units"]))


def test_notice_text_period_and_everyone(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = committed(conn, owner, north, ivan)
    row, recipients = payouts.commit_notice(conn, owner, batch, True)
    d1, d2 = WEEK[0].strftime("%d.%m"), WEEK[-1].strftime("%d.%m")
    assert row["signature"] == ADMIN_SIGNATURE
    assert f"За период с {d1}–{d2} выплатил за вычетом стажировочных, штрафов, вычетов и налогов на лень!" in row["html"]
    ids = {u["id"] for u in recipients}
    assert {ivan["id"], petya["id"], vera["id"]} <= ids  # все сотрудники, не только участники
    saved = conn.execute("SELECT notify_broadcast_id, notify_all FROM payout_batches WHERE id = ?",
                         (batch["id"],)).fetchone()
    assert saved["notify_broadcast_id"] == row["id"] and saved["notify_all"] == 1
    n = FakeNotifier(conn)
    assert send(n, row, recipients) == len(recipients)
    assert all(ADMIN_SIGNATURE in text and d1 in text for chat, text in n.sent)
    assert conn.execute("SELECT COUNT(*) FROM broadcast_deliveries WHERE broadcast_id = ? AND delivered = 1",
                        (row["id"],)).fetchone()[0] == len(recipients)


def test_blocked_not_notified(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = committed(conn, owner, north, ivan)
    svc.set_account_state(conn, owner, petya["id"], "blocked", "Уволен", svc.new_key())
    row, recipients = payouts.commit_notice(conn, owner, batch, True)
    assert petya["id"] not in {u["id"] for u in recipients}


def test_notice_only_participants(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = committed(conn, owner, north, ivan)
    row, recipients = payouts.commit_notice(conn, owner, batch, False)
    assert {u["id"] for u in recipients} == {ivan["id"]}
    assert conn.execute("SELECT notify_all FROM payout_batches WHERE id = ?", (batch["id"],)).fetchone()[0] == 0


def test_retry_reaches_only_undelivered(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = committed(conn, owner, north, ivan)
    row, recipients = payouts.commit_notice(conn, owner, batch, True)

    class Flaky(FakeNotifier):
        async def _deliver(self, chat_id, body, media, markup, kind="photo"):
            if chat_id == petya["telegram_id"]:
                return None  # Telegram временно не принял
            return await super()._deliver(chat_id, body, media, markup, kind)

    flaky = Flaky(conn)
    send(flaky, row, recipients)
    assert conn.execute("SELECT delivered FROM broadcast_deliveries WHERE broadcast_id = ? AND user_id = ?",
                        (row["id"], petya["id"])).fetchone()[0] == 0

    n = FakeNotifier(conn)
    assert run(n.broadcast_retry(row["id"])) == 1
    assert [chat for chat, text in n.sent] == [petya["telegram_id"]]  # доставленные дубль не получили
    assert ADMIN_SIGNATURE in n.sent[0][1] and "Напоминание" not in n.sent[0][1]  # исходный текст, не напоминание
    assert conn.execute("SELECT COUNT(*) FROM broadcast_deliveries WHERE broadcast_id = ? AND delivered = 0",
                        (row["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT delivered FROM broadcasts WHERE id = ?", (row["id"],)).fetchone()[0] == len(recipients)
    before = len(n.sent)
    assert run(n.broadcast_retry(row["id"])) == 0 and len(n.sent) == before  # повтор безопасен


def test_http_defaults_repeat_and_off(client, conn, make_user):
    oh = owner_h(client)
    owner, north, vera, ivan, petya = world(conn, make_user)
    did(conn, ivan, WEEK[0], 10)
    body = {"title": "Зарплата", "date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(),
            "network_id": north["id"], "choices": [{"user_id": ivan["id"], "include": True, "amount": 1200}],
            "proof": [], "deduction_proof": [], "idempotency_key": key()}
    r = client.post("/api/admin/payouts", json=body, headers=oh)
    assert r.status_code == 200, r.text
    rows = conn.execute("SELECT * FROM broadcasts").fetchall()
    assert len(rows) == 1 and rows[0]["signature"] == ADMIN_SIGNATURE
    assert conn.execute("SELECT notify_broadcast_id FROM payout_batches WHERE id = ?",
                        (r.json()["batch"]["id"],)).fetchone()[0] == rows[0]["id"]
    # повторный тап с тем же ключом — та же выплата, второго уведомления нет
    r2 = client.post("/api/admin/payouts", json=body, headers=oh)
    assert r2.status_code == 200 and r2.json()["batch"]["id"] == r.json()["batch"]["id"]
    assert conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0] == 1
    # выключенное уведомление — рассылки нет (другой период, чтобы не было пересечения)
    future = WEEK[-1] + timedelta(days=30)
    did(conn, petya, future, 10)
    body2 = {**body, "date_from": future.isoformat(), "date_to": (future + timedelta(days=6)).isoformat(),
             "choices": [{"user_id": petya["id"], "include": True, "amount": 1200}],
             "idempotency_key": key(), "notify": False}
    assert client.post("/api/admin/payouts", json=body2, headers=oh).status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0] == 1


def test_money_grant_holder_notifies_everyone(conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    grant(conn, owner, ivan["id"], money=True)
    ivan = svc.get_user(conn, ivan["id"])
    batch = committed(conn, ivan, north, petya)
    row, recipients = payouts.commit_notice(conn, ivan, batch, True)
    assert row["author_id"] == owner["telegram_id"]  # сообщение от администрации
    assert {u["id"] for u in recipients} >= {ivan["id"], petya["id"], vera["id"]}


def test_retry_endpoint_permissions(client, conn, make_user):
    oh = owner_h(client)
    owner, north, vera, ivan, petya = world(conn, make_user)
    batch = committed(conn, owner, north, ivan)
    row, recipients = payouts.commit_notice(conn, owner, batch, True)
    n = FakeNotifier(conn)
    send(n, row, recipients)
    # владелец может повторить (бот в тесте None → 503 после проверки прав)
    assert client.post(f"/api/admin/broadcasts/{row['id']}/retry", headers=oh).status_code == 503
    # посторонний сотрудник — 404
    assert client.post(f"/api/admin/broadcasts/{row['id']}/retry",
                       headers=headers(petya["telegram_id"])).status_code in (403, 404)
