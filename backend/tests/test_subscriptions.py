"""Подписки (11.12, ТЗ финансовой системы §14, этап 4 фонда): создание и валидация, доступ и очередь выдачи,
согласие и обязательство, приглашения, оплата из настоящей выплаты и вручную, льготное окно и льготный период,
продление и новая цена, отказ/отключение/возврат, прекращение работы, лимит, продукт, фонд (индивидуальный
процент), аннулирование в журнале денег, уведомления, выключатели, медиа."""

import json
import re
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import finance, fund, fund_subscriptions, products, services as svc
from app.api import create_app

from .conftest import requisites
from .test_collections import run_async
from .test_finance_fund import (OWNER, CapturingNotifier, commit_payout, enable, enable_auto, fund_sent,
                                headers, key, make_role_user, sync_now)
from .test_payouts_manual import world
from .test_rates import WEEK

FUTURE = WEEK[-1] + timedelta(days=30)
FUTURE2 = WEEK[-1] + timedelta(days=60)
FUTURE3 = WEEK[-1] + timedelta(days=90)


@pytest.fixture
def notifier(conn):
    return CapturingNotifier(conn)


@pytest.fixture
def client(conn, notifier):
    return TestClient(create_app(conn, notifier))


def enable_subs(client, notify=True):
    enable_auto(client, notify=notify)
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text


def make_sub(client, **kw):
    body = {"title": "Плюс", "price": 500, "period_days": 30, "idempotency_key": key(), **kw}
    r = client.post("/api/admin/finance/subscriptions", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()


def subscribe(client, sid, h, pay_method=None, version=1, k=None):
    body = {"version": version, "idempotency_key": k or key()}
    if pay_method:
        body["pay_method"] = pay_method
    return client.post(f"/api/subscriptions/{sid}/subscribe", json=body, headers=h)


def member_of(card, user_id):
    return next((m for m in card["members"] if m["user_id"] == user_id), None)


def flush(client, h=None):
    client.get("/api/subscriptions", headers=h or OWNER)


# ---------------------------------------------------------------- 1. создание


def test_create_and_validation(client, conn):
    enable_subs(client)
    s = make_sub(client, pay_manual=True, payment_note="СБП +7900...", delivery="manual", refund_days=14)
    assert s["status"] == "active" and s["version"] == 1 and s["fund_percent"] == 20
    assert s["history"][0]["text"] == "Подписка создана"
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'subscription_created'").fetchone()
    bad = [
        {"price": 0},
        {"currency": "USD"},
        {"period_days": 0},
        {"period_days": 366},
        {"pay_payout": False, "pay_manual": False},
        {"pay_payout": False, "pay_manual": True},                      # ручная без payment_note
    ]
    # продукт при выключенных продуктах
    products.PRODUCTS_ENABLED = False
    r = client.post("/api/admin/finance/subscriptions",
                    json={"title": "Х", "price": 100, "period_days": 30, "product": "alice", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "products_disabled"
    products.PRODUCTS_ENABLED = True
    for kw in bad:
        body = {"title": "Х", "price": 100, "period_days": 30, "idempotency_key": key(), **kw}
        r = client.post("/api/admin/finance/subscriptions", json=body, headers=OWNER)
        assert r.status_code == 422, f"{kw}: {r.status_code} {r.text}"


# ---------------------------------------------------------------- 2. доступ


def test_access_and_delivery_queue(client, conn):
    enable_subs(client)
    make_role_user(conn, 2001, role="admin")
    trainer = make_role_user(conn, 2002, role="trainer")
    make_role_user(conn, 2003, role="instructor")
    employee = make_role_user(conn, 2004)
    s = make_sub(client, delivery="manual")
    routes = [r for r in client.app.routes
              if isinstance(r, APIRoute) and r.path.startswith("/api/admin/finance/subscriptions")]
    assert len(routes) >= 12
    for route in routes:
        path = re.sub(r"\{([^}]+)\}", lambda m: "0" if m.group(1) == "index" else "1", route.path)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            kwargs = {}
            if method in ("POST", "PATCH"):
                if path.endswith("/media"):
                    kwargs.update(content=b"\xff\xd8\xff\xe0" + b"0" * 64, params={"idempotency_key": key()})
                else:
                    kwargs["json"] = {"idempotency_key": key()}
            if method == "DELETE":
                kwargs["params"] = {"idempotency_key": key()}
            r = client.request(method, path, headers=OWNER, **kwargs)
            assert r.status_code not in (401, 403), f"владелец не прошёл {method} {path}: {r.status_code}"
            for tg in (2001, 2002, 2003, 2004):
                r = client.request(method, path, headers=headers(tg), **kwargs)
                assert r.status_code in (401, 403), f"{method} {path} пустил не-владельца"
    # очередь выдачи: без тумблера 403, с тумблером — только имя, название, срок
    th = headers(trainer["telegram_id"])
    assert client.get("/api/admin/subscription-delivery", headers=th).status_code == 403
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, 'subscription_delivery', ?, 999)",
                 (trainer["id"], svc.now_iso()))
    # создадим период в ожидании выдачи
    ivan = make_role_user(conn, 2005)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    fund_subscriptions._activate_paid(conn, fund_subscriptions._get(conn, s["id"]),
                                      fund_subscriptions._member(conn, s["id"], ivan["id"]),
                                      fund_subscriptions._period(conn, pid), "payout", 999)
    q = client.get("/api/admin/subscription-delivery", headers=th).json()["items"]
    assert len(q) == 1
    assert set(q[0]) == {"period_id", "n", "starts_at", "ends_at", "user_id", "name", "subscription_title"}
    assert "price" not in q[0] and "fund_percent" not in q[0]
    # сотрудник без тумблера — 403 на активацию; с тумблером — можно (проверяется в test_delivery)
    assert client.post(f"/api/admin/subscription-delivery/periods/{pid}/activate",
                       json={"idempotency_key": key()}, headers=headers(ivan["telegram_id"])).status_code == 403
    # в ответах сотрудника нет полей фонда и статистики
    card = client.get(f"/api/subscriptions/{s['id']}", headers=headers(ivan["telegram_id"])).json()
    for forbidden in ("fund_percent", "stats", "versions", "history", "members"):
        assert forbidden not in card, forbidden
    assert "fund_percent" not in card["me"]["period"]


# ---------------------------------------------------------------- 3. подключение


def test_subscribe_creates_obligation(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client)
    h = headers(ivan["telegram_id"])
    k = key()
    r = subscribe(client, s["id"], h, k=k)
    assert r.status_code == 200, r.text
    me = r.json()["me"]
    assert me["status"] == "active" and me["accepted_at"] and me["period"]["n"] == 1
    p = me["period"]
    tx = finance.get(conn, p["tx_id"])
    assert tx["type"] == "deduction" and tx["status"] == "active" and tx["amount"] == 500
    assert tx["link_kind"] == "subscription" and tx["link_id"] == p["id"]
    assert tx["created_by"] == ivan["telegram_id"] and "Оплата подписки «Плюс»" in tx["reason"]
    before = conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0]
    assert subscribe(client, s["id"], h, k=k).status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == before
    r = subscribe(client, s["id"], h)
    assert r.status_code == 409 and r.json()["code"] == "already_subscribed"
    # устаревшая версия условий
    petya = make_role_user(conn, 3002)
    client.patch(f"/api/admin/finance/subscriptions/{s['id']}", json={"price": 600, "idempotency_key": key()},
                 headers=OWNER)
    r = subscribe(client, s["id"], headers(petya["telegram_id"]), version=1)
    assert r.status_code == 409 and r.json()["code"] == "terms_changed"
    assert subscribe(client, s["id"], headers(petya["telegram_id"]), version=2).status_code == 200


# ---------------------------------------------------------------- 4. приглашение


def test_invite_accept_decline(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client, self_subscribe=False)
    r = client.post(f"/api/admin/finance/subscriptions/{s['id']}/members",
                    json={"user_id": ivan["id"], "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    m = member_of(r.json(), ivan["id"])
    assert m["status"] == "invited" and m["period"] is None
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == 0
    # сам не подключится (self_subscribe=0), примет приглашение
    h = headers(ivan["telegram_id"])
    assert subscribe(client, s["id"], h).status_code == 409
    r = client.post(f"/api/subscriptions/members/{m['id']}/accept", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["me"]["period"]["tx_id"]
    # отказ другого приглашённого
    petya = make_role_user(conn, 3002)
    r = client.post(f"/api/admin/finance/subscriptions/{s['id']}/members",
                    json={"user_id": petya["id"], "idempotency_key": key()}, headers=OWNER)
    m2 = member_of(r.json(), petya["id"])
    r = client.post(f"/api/subscriptions/members/{m2['id']}/decline", json={"idempotency_key": key()},
                    headers=headers(petya["telegram_id"]))
    assert r.status_code == 200 and r.json()["me"]["status"] == "declined"


# ---------------------------------------------------------------- 5. оплата из выплаты


def test_payout_payment_full_partial_grace(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_subs(client)
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    today = svc.now_local().date()
    # частично: заработок 240 (2 шт × 120), цена 500; период выплаты — текущий, чтобы льготный срок был впереди
    commit_payout(client, ivan, 300, today, today + timedelta(days=6))
    flush(client)
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "awaiting_payment" and p["paid_at"] is None and p["grace_until"]
    assert finance._taken(conn, finance.get(conn, p["tx_id"])) == 240
    assert fund_subscriptions.period_left(conn, p) == 260
    assert any("не покрыла оплату" in t and "240 ₽ из 500 ₽" in t for _, t, _ in notifier.sent)
    assert fund_subscriptions.service_works(conn, s, fund_subscriptions._member(conn, s["id"], ivan["id"]), p)
    # льготный период прошёл → unpaid, услуга выключена
    run_async(fund_subscriptions.grace_due(conn, notifier, svc.now_local() + timedelta(days=400)), notifier)
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "unpaid"
    assert not fund_subscriptions.service_works(conn, s, fund_subscriptions._member(conn, s["id"], ivan["id"]), p)
    # следующая выплата удержала остаток → снова active, отрицательной выплаты нет
    batch = commit_payout(client, ivan, 400, today + timedelta(days=30), today + timedelta(days=36))
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "active" and p["paid_by"] == "payout" and p["paid_at"]
    assert batch["total"] >= 0
    # полная оплата сразу
    me2 = subscribe(client, s["id"], headers(petya["telegram_id"])).json()["me"]
    commit_payout(client, petya, 600, FUTURE, FUTURE + timedelta(days=6))
    p2 = fund_subscriptions._period(conn, me2["period"]["id"])
    assert p2["status"] == "active" and p2["paid_by"] == "payout"


# ---------------------------------------------------------------- 6. аннулирование выплаты


def test_payout_annul_reverts_paid_period(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_subs(client)
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    batch = commit_payout(client, ivan, 600, FUTURE, FUTURE + timedelta(days=6))
    assert fund_subscriptions._period(conn, pid)["status"] == "active"
    r = client.post(f"/api/admin/payouts/{batch['id']}/annul",
                    json={"reason": "Отмена", "money_sent": False, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "awaiting_payment" and p["paid_at"] is None and p["grace_until"]
    flush(client)
    assert any(chat == ivan["telegram_id"] for chat, _, _ in notifier.sent)


# ---------------------------------------------------------------- 7. ручная оплата


def test_manual_payment_needs_owner_confirmation(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП +7900...", grace_minutes=None)
    h = headers(ivan["telegram_id"])
    me = subscribe(client, s["id"], h, pay_method="manual").json()["me"]
    pid = me["period"]["id"]
    p = fund_subscriptions._period(conn, pid)
    assert p["tx_id"] is None and p["status"] == "awaiting_payment" and p["grace_until"] is None
    assert not fund_subscriptions.service_works(conn, s, fund_subscriptions._member(conn, s["id"], ivan["id"]), p)
    r = client.post(f"/api/subscriptions/periods/{pid}/mark-paid", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200
    flush(client, h)
    assert any(chat == 999 and "Сообщение об оплате подписки" in t and "проверьте счёт" in t for chat, t, _ in notifier.sent)
    assert fund_subscriptions._period(conn, pid)["paid_at"] is None  # заявление — не оплата
    r = client.post(f"/api/admin/finance/subscriptions/periods/{pid}/confirm-payment",
                    json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "active" and p["paid_by"] == "manual" and p["paid_at"]


# ---------------------------------------------------------------- 8. льготное окно


def test_grace_window_once_and_timing(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП")
    h = headers(ivan["telegram_id"])
    me = subscribe(client, s["id"], h, pay_method="manual").json()["me"]
    pid = me["period"]["id"]
    p = fund_subscriptions._period(conn, pid)
    starts = p["starts_at"]
    assert p["grace_until"]  # окно 60 минут по умолчанию
    m = fund_subscriptions._member(conn, s["id"], ivan["id"])
    assert fund_subscriptions.service_works(conn, s, m, p)
    assert m["window_used"] == 1
    # оплата до конца окна — начало периода = момент согласия
    client.post(f"/api/admin/finance/subscriptions/periods/{pid}/confirm-payment",
                json={"idempotency_key": key()}, headers=OWNER)
    assert fund_subscriptions._period(conn, pid)["starts_at"] == starts
    # окно кончилось без оплаты → unpaid; оплата после — начало с момента подтверждения
    # (часы тестов заморожены на полудне — сдвигаем начало и окно в прошлое вручную)
    petya = make_role_user(conn, 3002)
    me2 = subscribe(client, s["id"], headers(petya["telegram_id"]), pay_method="manual").json()["me"]
    pid2 = me2["period"]["id"]
    past_start = (svc.now_local() - timedelta(hours=2)).isoformat(timespec="seconds")
    past_grace = (svc.now_local() - timedelta(hours=1)).isoformat(timespec="seconds")
    conn.execute("UPDATE subscription_periods SET starts_at = ?, grace_until = ? WHERE id = ?",
                 (past_start, past_grace, pid2))
    run_async(fund_subscriptions.grace_due(conn, None, svc.now_local()), None)
    assert fund_subscriptions._period(conn, pid2)["status"] == "unpaid"
    client.post(f"/api/admin/finance/subscriptions/periods/{pid2}/confirm-payment",
                json={"idempotency_key": key()}, headers=OWNER)
    p2 = fund_subscriptions._period(conn, pid2)
    assert p2["starts_at"] > past_start and p2["status"] == "active"
    # повторное подключение окно не запускает
    client.post(f"/api/subscriptions/periods/{pid2}/cancel", json={"idempotency_key": key()},
                headers=headers(petya["telegram_id"]))
    me3 = subscribe(client, s["id"], headers(petya["telegram_id"]), pay_method="manual").json()["me"]
    assert me3["period"]["grace_until"] is None
    # значения окна
    for minutes in (15, 30, 180, 1440, 45):
        sx = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП", grace_minutes=minutes)
        user = make_role_user(conn, 3100 + minutes)
        mx = subscribe(client, sx["id"], headers(user["telegram_id"]), pay_method="manual").json()["me"]
        px = fund_subscriptions._period(conn, mx["period"]["id"])
        delta = fund_subscriptions._dt(px["grace_until"]) - fund_subscriptions._dt(px["starts_at"])
        assert delta == timedelta(minutes=minutes)
    # выключенное окно — услуга не работает до подтверждения
    sx = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП", grace_minutes=None)
    user = make_role_user(conn, 3999)
    mx = subscribe(client, sx["id"], headers(user["telegram_id"]), pay_method="manual").json()["me"]
    px = fund_subscriptions._period(conn, mx["period"]["id"])
    assert px["grace_until"] is None
    assert not fund_subscriptions.service_works(conn, sx, fund_subscriptions._member(conn, sx["id"], user["id"]), px)


# ---------------------------------------------------------------- 9. выдача услуги


def test_delivery_right_activates(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    deliverer = make_role_user(conn, 3002, grants=["subscription_delivery"])
    s = make_sub(client, delivery="manual")
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    batch = commit_payout_direct(conn, ivan, 600)
    run_async(fund_subscriptions.after_payout(conn, None, batch["id"]), None)
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "awaiting_activation"
    r = client.post(f"/api/admin/subscription-delivery/periods/{pid}/activate",
                    json={"idempotency_key": key()}, headers=headers(deliverer["telegram_id"]))
    assert r.status_code == 200, r.text
    assert fund_subscriptions._period(conn, pid)["status"] == "active"
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'subscription_period_activated'").fetchone()


def commit_payout_direct(conn, user, amount):
    """Выплата напрямую (без API) для тестов, где мир не нужен."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    requisites(conn, user)
    from app import payouts
    return payouts.commit(conn, owner, "Зарплата", FUTURE, FUTURE + timedelta(days=6),
                          payouts.Rates.from_dict(None), None,
                          [{"user_id": user["id"], "amount": amount}], [], [], key())


# ---------------------------------------------------------------- 10. продление


def test_renewal_price_and_auto_renew(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client)
    h = headers(ivan["telegram_id"])
    me = subscribe(client, s["id"], h).json()["me"]
    pid = me["period"]["id"]
    p = fund_subscriptions._period(conn, pid)
    ends = fund_subscriptions._dt(p["ends_at"])
    # автопродление по той же цене
    done = run_async(fund_subscriptions.renew_due(conn, notifier, ends + timedelta(days=1)), notifier)
    assert any(d["action"] == "renewed" for d in done)
    m = fund_subscriptions._member(conn, s["id"], ivan["id"])
    np = fund_subscriptions._current_period(conn, m["id"])
    assert np["n"] == 2 and np["price"] == 500 and np["starts_at"] == p["ends_at"]
    assert any("продлена" in t for _, t, _ in notifier.sent)
    # выключенное автопродление — completed, доступ до конца оплаченного периода
    client.post(f"/api/subscriptions/members/{m['id']}/auto-renew", json={"on": False, "idempotency_key": key()},
                headers=h)
    run_async(fund_subscriptions.renew_due(conn, notifier, fund_subscriptions._dt(np["ends_at"]) + timedelta(days=1)),
              notifier)
    assert fund_subscriptions._period(conn, np["id"])["status"] == "completed"
    assert any("закончился, продления нет" in t for _, t, _ in notifier.sent)
    # цена выросла — продления нет, сообщение о цене; текущий период не тронут
    petya = make_role_user(conn, 3002)
    me2 = subscribe(client, s["id"], headers(petya["telegram_id"])).json()["me"]
    client.patch(f"/api/admin/finance/subscriptions/{s['id']}", json={"price": 600, "idempotency_key": key()},
                 headers=OWNER)
    assert fund_subscriptions._period(conn, me2["period"]["id"])["price"] == 500
    p2 = fund_subscriptions._period(conn, me2["period"]["id"])
    done = run_async(fund_subscriptions.renew_due(conn, notifier,
                                                  fund_subscriptions._dt(p2["ends_at"]) + timedelta(days=1)), notifier)
    assert any(d["action"] == "price_changed" for d in done)
    assert any("было 500 ₽, станет 600 ₽" in t for _, t, _ in notifier.sent)
    # цена снизилась — продлевается по новой (версия условий после двух правок цены — 3)
    vera = make_role_user(conn, 3003)
    client.patch(f"/api/admin/finance/subscriptions/{s['id']}", json={"price": 400, "idempotency_key": key()},
                 headers=OWNER)
    me3 = subscribe(client, s["id"], headers(vera["telegram_id"]), version=3).json()["me"]
    p3 = fund_subscriptions._period(conn, me3["period"]["id"])
    run_async(fund_subscriptions.renew_due(conn, notifier, fund_subscriptions._dt(p3["ends_at"]) + timedelta(days=1)),
              notifier)
    m3 = fund_subscriptions._member(conn, s["id"], vera["id"])
    assert fund_subscriptions._current_period(conn, m3["id"])["price"] == 400


# ---------------------------------------------------------------- 11. отказ, отключение, возврат


def test_cancel_disconnect_refund_and_close(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_subs(client)
    s = make_sub(client, refund_days=14, refund_mode="full")
    h = headers(ivan["telegram_id"])
    me = subscribe(client, s["id"], h).json()["me"]
    pid = me["period"]["id"]
    commit_payout(client, ivan, 600, FUTURE, FUTURE + timedelta(days=6))
    # отказ в пределах срока — вся оплаченная сумма бонусом со ссылкой
    r = client.post(f"/api/subscriptions/periods/{pid}/cancel", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200, r.text
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "cancelled" and p["refunded"] == 500
    tx = finance.get(conn, p["tx_id"])
    # полностью удержанная выплата строка — история (offset), возврат идёт бонусом; снимается только активная
    assert tx["status"] == "offset"
    bonus = conn.execute("SELECT * FROM financial_transactions WHERE linked_tx_id = ? AND type = 'bonus'",
                         (tx["id"],)).fetchone()
    assert bonus["amount"] == 500 and "Возврат оплаты подписки" in bonus["reason"]
    # prorated: 10 дней использовано из 30 → 500 × 20 // 30
    s2 = make_sub(client, refund_days=14, refund_mode="prorated")
    me2 = subscribe(client, s2["id"], headers(petya["telegram_id"])).json()["me"]
    pid2 = me2["period"]["id"]
    commit_payout(client, petya, 600, FUTURE, FUTURE + timedelta(days=6))
    past = (svc.now_local() - timedelta(days=10)).isoformat(timespec="seconds")
    conn.execute("UPDATE subscription_periods SET starts_at = ? WHERE id = ?", (past, pid2))
    client.post(f"/api/subscriptions/periods/{pid2}/cancel", json={"idempotency_key": key()},
                headers=headers(petya["telegram_id"]))
    assert fund_subscriptions._period(conn, pid2)["refunded"] == 500 * 20 // 30
    # после срока возврата — без возврата
    s3 = make_sub(client, refund_days=14)
    vera_h = headers(vera["telegram_id"])
    me3 = subscribe(client, s3["id"], vera_h).json()["me"]
    pid3 = me3["period"]["id"]
    commit_payout(client, vera, 600, FUTURE2, FUTURE2 + timedelta(days=6))
    past = (svc.now_local() - timedelta(days=20)).isoformat(timespec="seconds")
    conn.execute("UPDATE subscription_periods SET starts_at = ? WHERE id = ?", (past, pid3))
    client.post(f"/api/subscriptions/periods/{pid3}/cancel", json={"idempotency_key": key()}, headers=vera_h)
    assert fund_subscriptions._period(conn, pid3)["refunded"] == 0
    # возврат без отказа: не больше оплаченного минус возвращённого, комментарий обязателен
    s4 = make_sub(client, refund_days=0)
    extra = make_role_user(conn, 3010)
    requisites(conn, extra)
    me4 = subscribe(client, s4["id"], headers(extra["telegram_id"])).json()["me"]
    pid4 = me4["period"]["id"]
    commit_payout_direct2(conn, extra, 600)
    r = client.post(f"/api/admin/finance/subscriptions/periods/{pid4}/refund",
                    json={"amount": 600, "reason": "Ошибка", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "too_much"
    r = client.post(f"/api/admin/finance/subscriptions/periods/{pid4}/refund",
                    json={"amount": 200, "reason": "", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "reason_required"
    r = client.post(f"/api/admin/finance/subscriptions/periods/{pid4}/refund",
                    json={"amount": 200, "reason": "Договорились", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    assert fund_subscriptions._period(conn, pid4)["refunded"] == 200
    # отключение владельцем и закрытие подписки отменяют живые периоды
    m4 = fund_subscriptions._member(conn, s4["id"], extra["id"])
    r = client.post(f"/api/admin/finance/subscriptions/members/{m4['id']}/disconnect",
                    json={"reason": "Не работает", "refund": False, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    assert fund_subscriptions._period(conn, pid4)["status"] == "cancelled"
    s5 = make_sub(client, refund_days=14)
    u5 = make_role_user(conn, 3011)
    requisites(conn, u5)
    me5 = subscribe(client, s5["id"], headers(u5["telegram_id"])).json()["me"]
    commit_payout_direct2(conn, u5, 600)
    r = client.post(f"/api/admin/finance/subscriptions/{s5['id']}/close",
                    json={"reason": "Закрыли", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    assert fund_subscriptions._period(conn, me5["period"]["id"])["status"] == "cancelled"
    assert subscribe(client, s5["id"], headers(u5["telegram_id"])).status_code == 409


def commit_payout_direct2(conn, user, amount):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    from app import payouts
    return payouts.commit(conn, owner, "Зарплата", FUTURE3, FUTURE3 + timedelta(days=6),
                          payouts.Rates.from_dict(None), None,
                          [{"user_id": user["id"], "amount": amount}], [], [], key())


# ---------------------------------------------------------------- 12. прекращение работы


def test_work_status_pause_and_resume(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    conn.execute("UPDATE users SET work_status = 'working' WHERE id = ?", (ivan["id"],))
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    m = fund_subscriptions._member(conn, s["id"], ivan["id"])
    conn.execute("UPDATE users SET work_status = 'not_working' WHERE id = ?", (ivan["id"],))
    done = run_async(fund_subscriptions.sync_work_status(conn, notifier), notifier)
    assert any(d["action"] == "paused" for d in done)
    m = fund_subscriptions._member(conn, s["id"], ivan["id"])
    assert m["paused"] == 1
    assert any("не работаете" in t for _, t, _ in notifier.sent)
    # продления нет, пока приостановлено
    p = fund_subscriptions._period(conn, me["period"]["id"])
    done = run_async(fund_subscriptions.renew_due(conn, notifier,
                                                  fund_subscriptions._dt(p["ends_at"]) + timedelta(days=1)), notifier)
    assert any(d["action"] == "completed" for d in done)
    # вернулся к работе — автоприостановка снята (период ещё живой)
    me2 = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    conn.execute("UPDATE users SET work_status = 'working' WHERE id = ?", (ivan["id"],))
    run_async(fund_subscriptions.sync_work_status(conn, notifier), notifier)
    m = fund_subscriptions._member(conn, s["id"], ivan["id"])
    assert m["paused"] == 0
    # приостановка владельца планировщиком не снимается
    client.post(f"/api/admin/finance/subscriptions/members/{m['id']}/pause",
                json={"reason": "Отпуск", "idempotency_key": key()}, headers=OWNER)
    run_async(fund_subscriptions.sync_work_status(conn, notifier), notifier)
    assert fund_subscriptions._member(conn, s["id"], ivan["id"])["paused"] == 1


# ---------------------------------------------------------------- 13. лимит и самостоятельное подключение


def test_limit_and_self_subscribe(client, conn):
    enable_subs(client)
    ivan, petya = make_role_user(conn, 3001), make_role_user(conn, 3002)
    s = make_sub(client, limit=1)
    assert subscribe(client, s["id"], headers(ivan["telegram_id"])).status_code == 200
    r = subscribe(client, s["id"], headers(petya["telegram_id"]))
    assert r.status_code == 409 and r.json()["code"] == "subscription_full"
    s2 = make_sub(client, self_subscribe=False)
    r = subscribe(client, s2["id"], headers(ivan["telegram_id"]))
    assert r.status_code == 409


# ---------------------------------------------------------------- 14. продукт


def test_product_access_by_system(client, conn):
    enable_subs(client)
    assert products.PRODUCTS_ENABLED  # конftest включает продукты для тестов
    ivan = make_role_user(conn, 3001)
    s = make_sub(client, product="alice")
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    assert products.has(conn, svc.get_user(conn, ivan["id"]), "alice")
    row = conn.execute("SELECT granted_by FROM product_access WHERE user_id = ? AND product = 'alice' "
                       "AND revoked_at IS NULL", (ivan["id"],)).fetchone()
    assert row["granted_by"] == 0
    assert conn.execute("SELECT 1 FROM event_logs WHERE event_type = 'PRODUCT_GRANTED' AND actor_id = 0").fetchone()
    # услуга перестала работать (льготный срок ручной оплаты кончился) — доступ закрыт
    s2 = make_sub(client, product="plus", pay_payout=False, pay_manual=True, payment_note="СБП", grace_minutes=15)
    me2 = subscribe(client, s2["id"], headers(ivan["telegram_id"]), pay_method="manual").json()["me"]
    assert products.has(conn, svc.get_user(conn, ivan["id"]), "plus")
    run_async(fund_subscriptions.grace_due(conn, None, svc.now_local() + timedelta(minutes=16)), None)
    assert not products.has(conn, svc.get_user(conn, ivan["id"]), "plus")


# ---------------------------------------------------------------- 15. фонд


def test_fund_subscription_accrual_percent_and_check(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_subs(client)
    s = make_sub(client)  # 500 ₽, процент по умолчанию 20
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    batch = commit_payout(client, ivan, 600, FUTURE, FUTURE + timedelta(days=6))
    a = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"subscription:{pid}",)).fetchone()
    assert a["kind"] == "subscription" and a["source_amount"] == 500 and a["percent"] == 20 and a["amount"] == 100
    assert a["payout_id"] == batch["id"] and a["status"] == "in_task"
    av = fund.accrual_view(conn, dict(a))
    assert av["subscription_id"] == s["id"] and av["subscription_title"] == s["title"]
    # возврат после внесения в фонд — excess и задача check (ожидается 80, внесено 100)
    t = fund.task_view(conn, a["task_id"])
    client.post(f"/api/admin/finance/tasks/{t['id']}/pay", json={"amount": 100, "idempotency_key": key()},
                headers=OWNER)
    client.post(f"/api/admin/finance/subscriptions/periods/{pid}/refund",
                json={"amount": 100, "reason": "Возврат", "idempotency_key": key()}, headers=OWNER)
    t = fund.task_view(conn, t["id"])
    assert t["status"] == "check" and t["excess"] == 20
    # смена процента подписки не меняет созданные периоды и начисления
    client.patch(f"/api/admin/finance/subscriptions/{s['id']}", json={"fund_percent": 50, "idempotency_key": key()},
                 headers=OWNER)
    sync_now(conn, notifier, None)
    assert fund._accrual(conn, a["id"])["amount"] == 100
    assert fund_subscriptions._period(conn, pid)["fund_percent"] == 20
    # новый период другого человека — по новому проценту (сотруднику процент не показывается — смотрим в базе)
    me2 = subscribe(client, s["id"], headers(petya["telegram_id"])).json()["me"]
    assert "fund_percent" not in me2["period"]
    assert fund_subscriptions._period(conn, me2["period"]["id"])["fund_percent"] == 50
    # начисление нового периода — по проценту периода (50), а не источника «Подписки» (20)
    commit_payout(client, petya, 600, FUTURE2, FUTURE2 + timedelta(days=6))
    a2 = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?",
                      (f"subscription:{me2['period']['id']}",)).fetchone()
    assert a2["percent"] == 50 and a2["source_amount"] == 500 and a2["amount"] == 250
    # ручная оплата начисляется только после подтверждения
    s2 = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП", grace_minutes=None)
    me3 = subscribe(client, s2["id"], headers(vera["telegram_id"]), pay_method="manual").json()["me"]
    pid3 = me3["period"]["id"]
    assert conn.execute("SELECT 1 FROM fund_accruals WHERE event_key = ?", (f"subscription:{pid3}",)).fetchone() is None
    client.post(f"/api/admin/finance/subscriptions/periods/{pid3}/confirm-payment",
                json={"idempotency_key": key()}, headers=OWNER)
    a3 = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"subscription:{pid3}",)).fetchone()
    assert a3["amount"] == 100 and a3["payout_id"] is None and a3["status"] == "queued"
    # повторная сверка ничего не меняет
    before = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0]
              for tb in ("fund_accruals", "fund_tasks", "fund_ops", "fund_audit", "fund_accrual_changes")}
    assert sync_now(conn, notifier, None) == []
    assert {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in before} == before


def test_fund_switches_and_catchup(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable(client)
    client.patch("/api/admin/finance/settings", json={"finance_mod_calc": True, "finance_mod_payouts": True,
                                                      "idempotency_key": key()}, headers=OWNER)
    # модуль подписок выключен — включим на миг для создания, затем выключим
    client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": True, "idempotency_key": key()},
                 headers=OWNER)
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": False, "idempotency_key": key()},
                 headers=OWNER)
    commit_payout(client, ivan, 600, FUTURE, FUTURE + timedelta(days=6))
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals WHERE kind = 'subscription'").fetchone()[0] == 0
    assert fund_sent(notifier) == []
    # включение — догон
    client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": True, "idempotency_key": key()},
                 headers=OWNER)
    a = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"subscription:{me['period']['id']}",)).fetchone()
    assert a and a["amount"] == 100
    # выключенный finance_mod_payouts — оплата из выплаты не начисляется, ручная начисляется
    client.patch("/api/admin/finance/settings", json={"finance_mod_payouts": False, "idempotency_key": key()},
                 headers=OWNER)
    s2 = make_sub(client, pay_payout=False, pay_manual=True, payment_note="СБП", grace_minutes=None)
    me2 = subscribe(client, s2["id"], headers(petya["telegram_id"]), pay_method="manual").json()["me"]
    client.post(f"/api/admin/finance/subscriptions/periods/{me2['period']['id']}/confirm-payment",
                json={"idempotency_key": key()}, headers=OWNER)
    assert conn.execute("SELECT 1 FROM fund_accruals WHERE event_key = ?",
                        (f"subscription:{me2['period']['id']}",)).fetchone()


# ---------------------------------------------------------------- 16. аннулирование в журнале денег


def test_journal_cancel_returns_period_to_unpaid(client, conn):
    enable_subs(client)
    client.patch("/api/admin/finance/settings", json={"finance_mod_collections": True, "idempotency_key": key()},
                 headers=OWNER)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    tx_id = me["period"]["tx_id"]
    r = client.post(f"/api/admin/finances/{tx_id}/cancel",
                    json={"reason": "Ошибка", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = fund_subscriptions._period(conn, pid)
    assert p["status"] == "awaiting_payment" and p["grace_until"]
    card = client.get(f"/api/admin/finance/subscriptions/{s['id']}", headers=OWNER).json()
    assert any("аннулировано в журнале денег" in h["text"] for h in card["history"])
    # зацепка не задевает строки сборов
    from app import fund_collections
    c = fund_collections.create(conn, svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss"),
                                {"title": "Сбор", "mode": "voluntary", "kind": "fixed", "amount": 300}, key())
    from .test_finance_fund import enable as _enable
    r = client.post(f"/api/collections/{c['id']}/join", json={"amount": 300, "version": 1, "idempotency_key": key()},
                    headers=headers(ivan["telegram_id"]))
    assert r.status_code == 200, r.text
    assert r.json()["me"]["status"] == "joined"


# ---------------------------------------------------------------- 17. уведомления


def test_notifications_texts_and_links(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    s = make_sub(client, pay_manual=True, payment_note="СБП", delivery="manual")
    h = headers(ivan["telegram_id"])
    client.post(f"/api/admin/finance/subscriptions/{s['id']}/members",
                json={"user_id": ivan["id"], "idempotency_key": key()}, headers=OWNER)
    flush(client, h)
    assert any(chat == ivan["telegram_id"] and "Приглашение в подписку" in t for chat, t, _ in notifier.sent)
    url = next(m for chat, t, m in notifier.sent if chat == ivan["telegram_id"] and m).inline_keyboard[0][0].web_app.url
    assert "open=subscriptions" in url and f"entry={s['id']}" in url
    m = member_of(client.get(f"/api/admin/finance/subscriptions/{s['id']}", headers=OWNER).json(), ivan["id"])
    r = client.post(f"/api/subscriptions/members/{m['id']}/accept", json={"pay_method": "manual", "idempotency_key": key()},
                    headers=h)
    pid = r.json()["me"]["period"]["id"]
    flush(client, h)
    assert any(chat == ivan["telegram_id"] and "оформлена" in t and "Услуга работает до" in t for chat, t, _ in notifier.sent)
    # заявление об оплате — только владельцам
    before = len(notifier.sent)
    client.post(f"/api/subscriptions/periods/{pid}/mark-paid", json={"idempotency_key": key()}, headers=h)
    flush(client, h)
    new = notifier.sent[before:]
    assert any(chat == 999 and "Сообщение об оплате подписки" in t for chat, t, _ in new)
    assert all(chat == 999 for chat, t, _ in new if "Сообщение об оплате подписки" in t)
    # подтверждение и выдача
    client.post(f"/api/admin/finance/subscriptions/periods/{pid}/confirm-payment",
                json={"idempotency_key": key()}, headers=OWNER)
    flush(client, h)
    assert any(chat == ivan["telegram_id"] and "подтверждена владельцем" in t for chat, t, _ in notifier.sent)
    deliverer = make_role_user(conn, 3002, grants=["subscription_delivery"])
    q = client.get("/api/admin/subscription-delivery", headers=headers(deliverer["telegram_id"])).json()
    assert q["items"]
    client.post(f"/api/admin/subscription-delivery/periods/{pid}/activate",
                json={"idempotency_key": key()}, headers=headers(deliverer["telegram_id"]))
    flush(client, h)
    assert any(chat == ivan["telegram_id"] and "активирована" in t for chat, t, _ in notifier.sent)
    # выключенный notify — владельцу ничего
    client.patch("/api/admin/finance/settings", json={"finance_mod_notify": False, "idempotency_key": key()},
                 headers=OWNER)
    petya = make_role_user(conn, 3003)
    s2 = make_sub(client, pay_manual=True, payment_note="СБП", grace_minutes=None)
    me2 = subscribe(client, s2["id"], headers(petya["telegram_id"]), pay_method="manual").json()["me"]
    before = len(notifier.sent)
    client.post(f"/api/subscriptions/periods/{me2['period']['id']}/mark-paid",
                json={"idempotency_key": key()}, headers=headers(petya["telegram_id"]))
    flush(client, h)
    assert not any(chat == 999 for chat, t, _ in notifier.sent[before:])


# ---------------------------------------------------------------- 18. выключенный модуль


def test_disabled_module_reads_and_payout(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_subs(client, notify=False)
    s = make_sub(client)
    me = subscribe(client, s["id"], headers(ivan["telegram_id"])).json()["me"]
    pid = me["period"]["id"]
    commit_payout(client, ivan, 600, FUTURE, FUTURE + timedelta(days=6))
    assert fund_subscriptions._period(conn, pid)["status"] == "active"
    client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": False, "idempotency_key": key()},
                 headers=OWNER)
    assert client.get("/api/admin/finance/subscriptions", headers=OWNER).status_code == 200
    r = client.post(f"/api/admin/finance/subscriptions/{s['id']}/pause", json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "subscriptions_disabled"
    assert client.get("/api/subscriptions", headers=headers(ivan["telegram_id"])).status_code == 200
    r = subscribe(client, s["id"], headers(petya["telegram_id"]))
    assert r.status_code == 409 and r.json()["code"] == "subscriptions_disabled"
    # оплаченный период продолжает работать; продлений и уведомлений нет
    p = fund_subscriptions._period(conn, pid)
    assert fund_subscriptions.service_works(conn, s, fund_subscriptions._member(conn, s["id"], ivan["id"]), p)
    assert run_async(fund_subscriptions.renew_due(conn, notifier,
                                                  fund_subscriptions._dt(p["ends_at"]) + timedelta(days=1)), notifier) == []
    # обязательство выплата забирает как прежде (новый период другого человека, созданный до выключения)
    assert finance.get(conn, p["tx_id"])["status"] == "offset"


# ---------------------------------------------------------------- 19. медиа


def test_media_access_and_limit(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    stranger = make_role_user(conn, 3002)
    s = make_sub(client, audience=[ivan["id"]])
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    r = client.post(f"/api/admin/finance/subscriptions/{s['id']}/media", content=jpeg,
                    params={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    url = r.json()["media"][0]
    exp, sig = re.search(r"exp=(\d+)&sig=([0-9a-f]+)", url).groups()
    path = f"/api/media/subscription/{s['id']}/1"
    assert client.get(path, params={"exp": exp, "sig": sig}, headers=OWNER).status_code == 200
    assert client.get(path, params={"exp": exp, "sig": sig}, headers=headers(ivan["telegram_id"])).status_code == 200
    assert client.get(path, params={"exp": exp, "sig": sig},
                      headers=headers(stranger["telegram_id"])).status_code == 404
    assert client.get(path, params={"exp": exp, "sig": sig}).status_code == 401
    assert client.get(path, params={"exp": exp, "sig": "0" * 64}, headers=OWNER).status_code == 403
    for i in range(9):
        assert client.post(f"/api/admin/finance/subscriptions/{s['id']}/media", content=jpeg,
                           params={"idempotency_key": key()}, headers=OWNER).status_code == 200
    r = client.post(f"/api/admin/finance/subscriptions/{s['id']}/media", content=jpeg,
                    params={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422

def test_migration_84_on_populated_db(monkeypatch):
    from app import db

    full = list(db.MIGRATIONS)
    idx = full.index(db._fund_subscriptions)
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx])
    c = db.connect(":memory:")
    user, _ = svc.create_registration(c, 777, "old", "Иван", "Петров")
    c.execute("INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, event_date, "
              "created_by, created_at, link_kind, link_id) "
              "VALUES (?, 'deduction', 100, 'active', 'х', 'manual', '2026-12-01', 999, 't', 'collection', 1)",
              (user["id"],))
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx + 1])
    db.migrate(c)
    for t in ("subscriptions", "subscription_terms", "subscription_members", "subscription_periods",
              "subscription_history"):
        assert c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0
    row = c.execute("SELECT link_kind, link_id FROM financial_transactions").fetchone()
    assert row["link_kind"] == "collection" and row["link_id"] == 1
    with pytest.raises(Exception):
        c.execute("INSERT INTO subscriptions (title, price, period_days, pay_payout, pay_manual, created_by, "
                  "created_at, updated_at) VALUES ('х', 100, 30, 0, 0, 999, 't', 't')")
    cur = c.execute("INSERT INTO subscriptions (title, price, period_days, pay_payout, pay_manual, created_by, "
                    "created_at, updated_at) VALUES ('Плюс', 500, 30, 1, 0, 999, 't', 't')")
    sid = cur.lastrowid
    assert c.execute("SELECT currency, grace_days, fund_percent FROM subscriptions WHERE id = ?",
                     (sid,)).fetchone()[:] == ("RUB", 3, 20)
    cur = c.execute("INSERT INTO subscription_members (subscription_id, user_id, status, created_at, updated_at) "
                    "VALUES (?, ?, 'active', 't', 't')", (sid, user["id"]))
    mid = cur.lastrowid
    c.execute("INSERT INTO subscription_periods (member_id, n, status, starts_at, ends_at, price, fund_percent, "
              "terms_version, pay_method, created_at, updated_at) "
              "VALUES (?, 1, 'awaiting_payment', 't', 't', 500, 20, 1, 'payout', 't', 't')", (mid,))
    with pytest.raises(Exception):
        c.execute("INSERT INTO subscription_periods (member_id, n, status, starts_at, ends_at, price, fund_percent, "
                  "terms_version, pay_method, created_at, updated_at) "
                  "VALUES (?, 2, 'bogus', 't', 't', 500, 20, 1, 'payout', 't', 't')", (mid,))
    c.close()
