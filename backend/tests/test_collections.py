"""Командные сборы (11.12, ТЗ финансовой системы §13, этап 3 фонда): создание и типы, доступ, согласие и
обязательство, лимит, одобрение, приглашения, настоящие выплаты через API, выход/исключение/отмена, версии
условий, связь с фондом (источник «Сборы», целевой бюджет), выключатели, уведомления, медиа, анонимность,
миграция на базе с данными."""

import asyncio
import json
import re
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import finance, fund, fund_collections, media, payouts, services as svc
from app.api import create_app
from app.timeutil import now_local

from .conftest import requisites
from .test_finance_fund import (OWNER, CapturingNotifier, annul_payout, commit_payout, enable, enable_auto,
                                fund_sent, headers, key, make_role_user, sync_now)
from .test_payouts_manual import world
from .test_rates import WEEK, did


@pytest.fixture
def notifier(conn):
    return CapturingNotifier(conn)


@pytest.fixture
def client(conn, notifier):
    return TestClient(create_app(conn, notifier))


def enable_collections(client, notify=True):
    enable_auto(client, notify=notify)
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_collections": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text


def make_collection(client, **kw):
    body = {"title": "Поездка", "mode": "voluntary", "kind": "target", "idempotency_key": key()}
    if kw.get("kind", "target") == "target" and "goal" not in kw:
        body["goal"] = 30000
    body.update(kw)
    r = client.post("/api/admin/finance/collections", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()


def join(client, cid, h, amount=None, version=1, k=None):
    body = {"version": version, "idempotency_key": k or key()}
    if amount is not None:
        body["amount"] = amount
    return client.post(f"/api/collections/{cid}/join", json=body, headers=h)


def participant(card, user_id):
    return next((p for p in card["participants"] if p["user_id"] == user_id), None)


def run_async(coro, notifier):
    async def go():
        result = await coro
        if notifier is not None and notifier._tasks:
            await asyncio.gather(*notifier._tasks)
        return result
    return asyncio.run(go())


# ---------------------------------------------------------------- 1. создание


def test_create_all_types_and_validation(client, conn):
    enable_collections(client)
    for mode in ("voluntary", "paid_event"):
        for kind in ("target", "fixed", "free"):
            if mode == "paid_event" and kind == "free":
                continue
            kw = {"mode": mode, "kind": kind}
            if kind == "target":
                kw["goal"] = 30000
            elif kind == "fixed":
                kw["amount"] = 1000
                kw["recommended"] = True
            c = make_collection(client, **kw)
            assert c["status"] == "open" and c["version"] == 1
            assert c["versions"][0]["version"] == 1 and c["history"][0]["text"] == "Сбор создан"
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'collection_created'").fetchone()
    # неверные поля — 422
    bad = [
        {"kind": "free", "goal": 100},                                   # цель у свободного
        {"kind": "target", "goal": 100, "amount": 500},                  # взнос у целевого
        {"kind": "target", "goal": 100, "min_amount": 500, "max_amount": 100},
        {"kind": "fixed", "amount": 1000, "max_amount": 2000},           # максимум без allow_more
        {"mode": "paid_event", "kind": "free"},                          # нулевой взнос у платного
        {"kind": "target", "goal": 100, "links": [{"title": "x", "url": "ftp://x"}]},  # ссылка не http
        {"kind": "fixed", "amount": 0},
        {"kind": "target"},                                              # цель обязательна
    ]
    for kw in bad:
        body = {"title": "Х", "mode": "voluntary", "idempotency_key": key(), **kw}
        r = client.post("/api/admin/finance/collections", json=body, headers=OWNER)
        assert r.status_code == 422, f"{kw}: {r.status_code} {r.text}"
    # фиксированный с allow_more и границами — можно
    c = make_collection(client, kind="fixed", amount=1000, allow_more=True, max_amount=2000)
    assert c["allow_more"] == 1


# ---------------------------------------------------------------- 2. доступ


def test_access_owner_routes_and_employee_visibility(client, conn):
    enable_collections(client)
    make_role_user(conn, 2001, role="admin")
    make_role_user(conn, 2002, role="trainer")
    make_role_user(conn, 2003, role="instructor")
    outsider = make_role_user(conn, 2004)
    c = make_collection(client, audience=[outsider["id"]])
    routes = [r for r in client.app.routes
              if isinstance(r, APIRoute) and r.path.startswith("/api/admin/finance/collections")]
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
    # сотрудник не из состава — 404 на чтение чужого сбора
    stranger = make_role_user(conn, 2005)
    assert client.get(f"/api/collections/{c['id']}", headers=headers(stranger["telegram_id"])).status_code == 404
    # в ответах сотрудника нет полей фонда
    card = client.get(f"/api/collections/{c['id']}", headers=headers(outsider["telegram_id"])).json()
    for forbidden in ("category", "percent", "source", "task_id", "fund_percent", "versions", "history"):
        assert forbidden not in card, forbidden
    assert "totals" in card and "rules" in card and "can" in card


# ---------------------------------------------------------------- 3. самостоятельная запись


def test_join_creates_obligation_only_by_consent(client, conn):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    c = make_collection(client, kind="fixed", amount=1000)
    k = key()
    r = join(client, c["id"], headers(ivan["telegram_id"]), 1000, k=k)
    assert r.status_code == 200, r.text
    me = r.json()["me"]
    assert me["status"] == "joined" and me["consent_at"] and me["promised"] == 1000
    tx = finance.get(conn, me["tx_id"])
    assert tx["type"] == "deduction" and tx["status"] == "active" and tx["amount"] == 1000
    assert tx["link_kind"] == "collection" and tx["link_id"] == c["id"]
    assert tx["created_by"] == ivan["telegram_id"] and tx["source"] == "manual"
    assert f"Взнос в сбор «{c['title']}»" in tx["reason"]
    before = conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0]
    r2 = join(client, c["id"], headers(ivan["telegram_id"]), 1000, k=k)
    assert r2.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == before
    # вторая запись — already_participant; устаревшая версия — terms_changed
    assert join(client, c["id"], headers(ivan["telegram_id"]), 1000, k=key()).status_code == 409
    petya = make_role_user(conn, 3002)
    r = client.patch(f"/api/admin/finance/collections/{c['id']}", json={"goal": 40000, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["version"] == 2
    r = join(client, c["id"], headers(petya["telegram_id"]), 1000, version=1)
    assert r.status_code == 409 and r.json()["code"] == "terms_changed"
    assert join(client, c["id"], headers(petya["telegram_id"]), 1000, version=2).status_code == 200


# ---------------------------------------------------------------- 4. лимит


def test_limit_and_free_slot(client, conn):
    enable_collections(client)
    ivan, petya = make_role_user(conn, 3001), make_role_user(conn, 3002)
    c = make_collection(client, kind="free", limit=1)
    assert join(client, c["id"], headers(ivan["telegram_id"]), 0).status_code == 200
    r = join(client, c["id"], headers(petya["telegram_id"]), 0)
    assert r.status_code == 409 and r.json()["code"] == "collection_full"
    # выход освобождает место
    r = client.post(f"/api/collections/{c['id']}/leave", json={"idempotency_key": key()},
                    headers=headers(ivan["telegram_id"]))
    assert r.status_code == 200, r.text
    assert join(client, c["id"], headers(petya["telegram_id"]), 0).status_code == 200


# ---------------------------------------------------------------- 5. одобрение


def test_approval_creates_obligation_on_requested_terms(client, conn):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    c = make_collection(client, kind="fixed", amount=1000, approval=True)
    r = join(client, c["id"], headers(ivan["telegram_id"]), 1000)
    me = r.json()["me"]
    assert me["status"] == "requested" and me["tx_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == 0
    # условия изменились после заявки — одобрение на версии заявки
    client.patch(f"/api/admin/finance/collections/{c['id']}", json={"amount": 2000, "idempotency_key": key()},
                 headers=OWNER)
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants/{me['id']}/approve",
                    json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = participant(r.json(), ivan["id"])
    assert p["status"] == "joined" and p["promised"] == 1000 and p["terms_version"] == 1
    assert finance.get(conn, p["tx_id"])["amount"] == 1000
    # отклонение заявки
    petya = make_role_user(conn, 3002)
    me2 = join(client, c["id"], headers(petya["telegram_id"]), 2000, version=2).json()["me"]
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants/{me2['id']}/decline",
                    json={"idempotency_key": key()}, headers=OWNER)
    assert participant(r.json(), petya["id"])["status"] == "declined"


# ---------------------------------------------------------------- 6. приглашение владельцем


def test_invite_no_obligation_until_consent(client, conn):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    c = make_collection(client)
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants",
                    json={"user_id": ivan["id"], "amount": 1000, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = participant(r.json(), ivan["id"])
    assert p["status"] == "invited" and p["tx_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == 0
    # согласие приглашённого — сумма необязательна, берётся предложенная
    r = join(client, c["id"], headers(ivan["telegram_id"]))
    assert r.status_code == 200, r.text
    assert r.json()["me"]["promised"] == 1000 and r.json()["me"]["status"] == "joined"
    # отказ и повторное приглашение
    petya = make_role_user(conn, 3002)
    client.post(f"/api/admin/finance/collections/{c['id']}/participants",
                json={"user_id": petya["id"], "amount": 500, "idempotency_key": key()}, headers=OWNER)
    r = client.post(f"/api/collections/{c['id']}/decline", json={"idempotency_key": key()},
                    headers=headers(petya["telegram_id"]))
    assert r.status_code == 200 and r.json()["me"]["status"] == "declined"
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants",
                    json={"user_id": petya["id"], "amount": 700, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and participant(r.json(), petya["id"])["status"] == "invited"


# ---------------------------------------------------------------- 7. выплата берёт взнос


def test_payout_withholds_contribution_full_and_partial(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    c = make_collection(client, kind="fixed", amount=1000)
    assert join(client, c["id"], headers(ivan["telegram_id"]), 1000).status_code == 200
    # частично: обещано 1000, внесено 600, остаток 400
    batch = commit_payout(client, ivan, 600)
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    p = participant(card, ivan["id"])
    assert (p["promised"], p["paid"], p["left"]) == (1000, 600, 400)
    assert card["totals"]["confirmed"] == 1000 and card["totals"]["received"] == 600
    assert card["totals"]["expected"] == 400
    tx = finance.get(conn, p["tx_id"])
    assert tx["status"] == "active" and tx["amount"] == 400
    assert finance._taken(conn, tx) == p["paid"]
    # open_debts несёт ссылку; выплата не уходит в минус
    rows = payouts.calculate(conn, WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), None,
                             {ivan["id"]: 600}, {ivan["id"]})
    row = next(r for r in rows if r["user_id"] == ivan["id"])
    debt = next(d for d in row["open_debts"] if d["id"] == tx["id"])
    assert debt["link_kind"] == "collection" and debt["link_id"] == c["id"]
    assert batch["total"] >= 0
    # повторная фиксация с тем же ключом не удваивает
    k = key()
    b1 = commit_payout(client, petya, 1200, k=k)
    b2 = commit_payout(client, petya, 1200, k=k)
    assert b1["id"] == b2["id"]
    # полная выплата закрывает обязательство
    future = WEEK[-1] + timedelta(days=30)
    did(conn, ivan, future, 10)
    batch2 = commit_payout(client, ivan, 1600, future, future + timedelta(days=6))
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    p = participant(card, ivan["id"])
    assert p["paid"] == 1000 and p["left"] == 0
    tx = finance.get(conn, p["tx_id"])
    assert tx["status"] == "offset" and finance._taken(conn, tx) == 1000
    assert batch2["total"] == 1160  # 13 шт × 120 = 1560 − 400 остатка взноса


# ---------------------------------------------------------------- 8. аннулирование выплаты


def test_payout_annul_returns_withheld(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    c = make_collection(client, kind="fixed", amount=1000)
    join(client, c["id"], headers(ivan["telegram_id"]), 1000)
    batch = commit_payout(client, ivan, 1600)
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    p = participant(card, ivan["id"])
    assert p["paid"] == 1000 and finance.get(conn, p["tx_id"])["status"] == "offset"
    annul_payout(client, batch["id"])
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    p = participant(card, ivan["id"])
    assert p["left"] == 1000 and p["paid"] == 0
    assert finance.get(conn, p["tx_id"])["status"] == "active"
    a = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"collection:{p['tx_id']}",)).fetchone()
    assert a["status"] == "void"


# ---------------------------------------------------------------- 9. выход


def _joined_with_partial(client, conn, ivan, **kw):
    c = make_collection(client, kind="fixed", amount=1000, **kw)
    join(client, c["id"], headers(ivan["telegram_id"]), 1000)
    return c


def test_leave_before_and_after_free_cancel(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    future = (now_local() + timedelta(days=7)).isoformat(timespec="seconds")
    past = (now_local() - timedelta(days=1)).isoformat(timespec="seconds")
    # до срока бесплатной отмены: строка cancelled, участник left, удержанное возвращено бонусом
    c = _joined_with_partial(client, conn, ivan, free_cancel_until=future)
    commit_payout(client, ivan, 600)
    r = client.post(f"/api/collections/{c['id']}/leave", json={"idempotency_key": key()},
                    headers=headers(ivan["telegram_id"]))
    assert r.status_code == 200, r.text
    me = r.json()["me"]
    assert me["status"] == "left" and me["refunded"] == 600
    tx = finance.get(conn, me["tx_id"])
    assert tx["status"] == "cancelled"
    bonus = conn.execute("SELECT * FROM financial_transactions WHERE linked_tx_id = ? AND type = 'bonus'",
                         (tx["id"],)).fetchone()
    assert bonus["amount"] == 600 and "Возврат взноса в сбор" in bonus["reason"]
    # после срока без late_cancel — 409
    c2 = _joined_with_partial(client, conn, petya, free_cancel_until=past)
    r = client.post(f"/api/collections/{c2['id']}/leave", json={"idempotency_key": key()},
                    headers=headers(petya["telegram_id"]))
    assert r.status_code == 409 and r.json()["code"] == "cancel_closed"
    # с late_cancel — по late_refund
    vera2 = make_role_user(conn, 3010)
    requisites(conn, vera2)
    c3 = _joined_with_partial(client, conn, vera2, free_cancel_until=past, late_cancel=True, late_refund=False)
    commit_payout(client, vera2, 600, WEEK[0] + timedelta(days=40), WEEK[0] + timedelta(days=46))
    r = client.post(f"/api/collections/{c3['id']}/leave", json={"idempotency_key": key()},
                    headers=headers(vera2["telegram_id"]))
    assert r.status_code == 200 and r.json()["me"]["refunded"] == 0
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE type = 'bonus' AND linked_tx_id = ?",
                        (r.json()["me"]["tx_id"],)).fetchone()[0] == 0
    # из закрытого сбора выйти нельзя
    client.post(f"/api/admin/finance/collections/{c3['id']}/close", json={"idempotency_key": key()}, headers=OWNER)
    extra = make_role_user(conn, 3011)
    c4 = make_collection(client, kind="free")
    join(client, c4["id"], headers(extra["telegram_id"]), 0)
    client.post(f"/api/admin/finance/collections/{c4['id']}/close", json={"idempotency_key": key()}, headers=OWNER)
    r = client.post(f"/api/collections/{c4['id']}/leave", json={"idempotency_key": key()},
                    headers=headers(extra["telegram_id"]))
    assert r.status_code == 409 and r.json()["code"] == "cancel_closed"


# ---------------------------------------------------------------- 10. исключение и отмена сбора


def test_remove_and_annul_refunds_and_declines(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    c = make_collection(client, kind="fixed", amount=1000)
    join(client, c["id"], headers(ivan["telegram_id"]), 1000)
    join(client, c["id"], headers(petya["telegram_id"]), 1000)
    commit_payout(client, ivan, 600)
    # исключение с возвратом (по умолчанию)
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    pid = participant(card, ivan["id"])["id"]
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants/{pid}/remove",
                    json={"reason": "Не едет", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    p = participant(r.json(), ivan["id"])
    assert p["status"] == "removed" and p["refunded"] == 600
    assert finance.get(conn, p["tx_id"])["status"] == "cancelled"
    # исключение без возврата
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    pid = participant(card, petya["id"])["id"]
    r = client.post(f"/api/admin/finance/collections/{c['id']}/participants/{pid}/remove",
                    json={"reason": "Не едет", "refund": False, "idempotency_key": key()}, headers=OWNER)
    assert participant(r.json(), petya["id"])["refunded"] == 0
    # отмена сбора: обязательства снимаются, возвраты по cancel_refund, нерешённые отклонены
    c2 = make_collection(client, kind="fixed", amount=500, cancel_refund=False)
    join(client, c2["id"], headers(vera["telegram_id"]), 500)
    client.post(f"/api/admin/finance/collections/{c2['id']}/participants",
                json={"user_id": petya["id"], "amount": 500, "idempotency_key": key()}, headers=OWNER)
    commit_payout(client, vera, 300, WEEK[0] + timedelta(days=40), WEEK[0] + timedelta(days=46))
    r = client.post(f"/api/admin/finance/collections/{c2['id']}/annul",
                    json={"reason": "Отменили", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    card = r.json()
    assert card["status"] == "cancelled"
    p = participant(card, vera["id"])
    assert p["status"] == "removed" and p["refunded"] == 0  # cancel_refund = 0
    assert finance.get(conn, p["tx_id"])["status"] == "cancelled"
    assert participant(card, petya["id"])["status"] == "declined"
    # новые участия запрещены; поступления и возвраты — отдельные строки журнала
    assert join(client, c2["id"], headers(petya["telegram_id"]), 500, version=1).status_code == 409
    c3 = make_collection(client, kind="fixed", amount=500)
    join(client, c3["id"], headers(petya["telegram_id"]), 500)
    commit_payout(client, petya, 300, WEEK[0] + timedelta(days=60), WEEK[0] + timedelta(days=66))
    client.post(f"/api/admin/finance/collections/{c3['id']}/annul",
                json={"reason": "Отменили", "idempotency_key": key()}, headers=OWNER)
    kinds = [r["type"] for r in conn.execute(
        "SELECT type FROM financial_transactions WHERE link_id = ? OR linked_tx_id IN "
        "(SELECT id FROM financial_transactions WHERE link_id = ?)", (c3["id"], c3["id"]))]
    assert "deduction" in kinds and "bonus" in kinds


# ---------------------------------------------------------------- 11. аннулирование в журнале денег


def test_cancel_in_money_journal_removes_participant(client, conn):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    c = make_collection(client, kind="fixed", amount=1000)
    me = join(client, c["id"], headers(ivan["telegram_id"]), 1000).json()["me"]
    r = client.post(f"/api/admin/finances/{me['tx_id']}/cancel",
                    json={"reason": "Ошибка", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    card = client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json()
    p = participant(card, ivan["id"])
    assert p["status"] == "removed" and "Аннулировано в журнале денег" in p["reason"]
    assert any("аннулировано в журнале денег" in h["text"] for h in card["history"])
    # finance.release на обычный вычет — not_an_obligation
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "deduction", "amount": 100,
                                                 "reason": "Обычный", "idempotency_key": key()}, headers=OWNER)
    plain = r.json()["tx"]
    with pytest.raises(svc.ServiceError) as e:
        finance.release(conn, plain["id"], actor_tg=999, reason="тест")
    assert e.value.code == "not_an_obligation"


# ---------------------------------------------------------------- 12. условия и жизненный цикл


def test_terms_versions_and_lifecycle(client, conn, notifier):
    enable_collections(client)
    ivan, petya = make_role_user(conn, 3001), make_role_user(conn, 3002)
    c = make_collection(client, kind="fixed", amount=1000)
    join(client, c["id"], headers(ivan["telegram_id"]), 1000)
    r = client.patch(f"/api/admin/finance/collections/{c['id']}",
                     json={"amount": 2000, "title": "Новое название", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["version"] == 2
    # прежний участник при своей версии, новый — при новой
    card = client.get(f"/api/collections/{c['id']}", headers=headers(ivan["telegram_id"])).json()
    assert card["terms"]["amount"] == 1000 and card["terms_version"] == 1
    me = join(client, c["id"], headers(petya["telegram_id"]), 2000, version=2).json()["me"]
    assert me["promised"] == 2000 and me["terms_version"] == 2
    # организационные поля версию не поднимают
    r = client.patch(f"/api/admin/finance/collections/{c['id']}",
                     json={"description": "Описание", "idempotency_key": key()}, headers=OWNER)
    assert r.json()["version"] == 2
    # пауза/возобновление/досрочное закрытие
    for action in ("pause", "resume"):
        r = client.post(f"/api/admin/finance/collections/{c['id']}/{action}", json={"idempotency_key": key()},
                        headers=OWNER)
        assert r.status_code == 200
    r = client.post(f"/api/admin/finance/collections/{c['id']}/close",
                    json={"comment": "Собрали", "idempotency_key": key()}, headers=OWNER)
    assert r.json()["status"] == "closed" and r.json()["close_reason"] == "Собрали"
    # в закрытом и отменённом ничего не меняется
    r = client.patch(f"/api/admin/finance/collections/{c['id']}", json={"title": "Ещё", "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "bad_status"
    # закрытие по сроку — шагом планировщика, с уведомлением тем, у кого остаток
    future = (now_local() + timedelta(days=2)).isoformat(timespec="seconds")
    c2 = make_collection(client, kind="fixed", amount=1000, deadline_at=future)
    join(client, c2["id"], headers(ivan["telegram_id"]), 1000)
    closed = run_async(fund_collections.close_due(conn, notifier, now_local() + timedelta(days=3)), notifier)
    assert [x["id"] for x in closed] == [c2["id"]]
    card = client.get(f"/api/admin/finance/collections/{c2['id']}", headers=OWNER).json()
    assert card["status"] == "closed" and any("Закрыт по сроку" in h["text"] for h in card["history"])
    assert any("Остаток взноса 1000 ₽" in t for _, t, _ in notifier.sent)


# ---------------------------------------------------------------- 13. фонд


def test_fund_collection_accrual_category_and_check(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    src = next(s for s in client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
               if s["kind"] == "collection")
    assert src["title"] == "Сборы" and src["percent"] == 100
    # целевой сбор с бюджетом: задача с category, взнос одной строкой
    c = make_collection(client, kind="fixed", amount=1000, category="team")
    me = join(client, c["id"], headers(ivan["telegram_id"]), 1000).json()["me"]
    batch = commit_payout(client, ivan, 1600)
    a = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"collection:{me['tx_id']}",)).fetchone()
    assert a["kind"] == "collection" and a["amount"] == 1000 and a["source_amount"] == 1000
    assert a["payout_id"] == batch["id"] and a["status"] == "in_task"
    t = fund.task_view(conn, a["task_id"])
    assert t["category"] == "team" and t["detail"][0]["category"] == "team"
    av = fund.accrual_view(conn, dict(a))
    assert av["collection_id"] == c["id"] and av["collection_title"] == c["title"]
    r = client.post(f"/api/admin/finance/tasks/{t['id']}/pay", json={"amount": 1000, "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 200, r.text
    ops = [dict(x) for x in conn.execute("SELECT * FROM fund_ops WHERE task_id = ?", (t["id"],))]
    assert len(ops) == 1 and ops[0]["category"] == "team" and ops[0]["delta"] == 1000
    # возврат после внесения в фонд — excess и задача check
    pid = participant(client.get(f"/api/admin/finance/collections/{c['id']}", headers=OWNER).json(), ivan["id"])["id"]
    client.post(f"/api/admin/finance/collections/{c['id']}/participants/{pid}/remove",
                json={"reason": "Вышел", "idempotency_key": key()}, headers=OWNER)
    t = fund.task_view(conn, t["id"])
    assert t["status"] == "check" and t["excess"] == 1000
    # сбор без бюджета — по процентам; смешанная очередь даёт две задачи
    c2 = make_collection(client, kind="fixed", amount=500)
    me2 = join(client, c2["id"], headers(petya["telegram_id"]), 500).json()["me"]
    future = WEEK[0] + timedelta(days=40)
    b2 = commit_payout(client, petya, 600, future, future + timedelta(days=6))
    a2 = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"collection:{me2['tx_id']}",)).fetchone()
    t2 = fund.task_view(conn, a2["task_id"])
    assert t2["category"] is None
    client.post(f"/api/admin/finance/tasks/{t2['id']}/pay", json={"amount": 500, "idempotency_key": key()},
                headers=OWNER)
    cats = sorted(x["category"] for x in conn.execute("SELECT * FROM fund_ops WHERE task_id = ?", (t2["id"],)))
    assert cats == ["ops", "reserve", "team"]
    # повторная сверка ничего не меняет; смена процента не трогает созданные
    before = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0]
              for tb in ("fund_accruals", "fund_tasks", "fund_ops", "fund_audit", "fund_accrual_changes")}
    assert sync_now(conn, notifier, None) == []
    assert {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in before} == before
    client.patch(f"/api/admin/finance/sources/{src['id']}", json={"percent": 50, "idempotency_key": key()},
                 headers=OWNER)
    sync_now(conn, notifier, None)
    assert fund._accrual(conn, a2["id"])["amount"] == 500


def test_fund_mixed_queue_two_tasks(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    ca = make_collection(client, kind="fixed", amount=1000, category="team")
    cb = make_collection(client, kind="fixed", amount=500)
    join(client, ca["id"], headers(ivan["telegram_id"]), 1000)
    join(client, cb["id"], headers(petya["telegram_id"]), 500)
    future = WEEK[0] + timedelta(days=40)
    commit_payout(client, ivan, 1000, future, future + timedelta(days=6))
    commit_payout(client, petya, 500, future, future + timedelta(days=6))
    tasks = [dict(r) for r in conn.execute("SELECT * FROM fund_tasks ORDER BY id")]
    assert len(tasks) == 2
    assert sorted(t["category"] or "" for t in tasks) == ["", "team"]


# ---------------------------------------------------------------- 14. выключатели


def test_switches_read_write_and_catchup(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable(client)
    client.patch("/api/admin/finance/settings", json={"finance_mod_calc": True, "finance_mod_payouts": True,
                                                      "idempotency_key": key()}, headers=OWNER)
    # модуль выключен: владелец читает (200), меняет с 409; сотрудник читает (200), действует с 409
    assert client.get("/api/admin/finance/collections", headers=OWNER).status_code == 200
    r = client.post("/api/admin/finance/collections", json={"title": "Х", "mode": "voluntary", "kind": "free",
                                                            "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "collections_disabled"
    assert client.get("/api/collections", headers=headers(ivan["telegram_id"])).status_code == 200
    r = join(client, 1, headers(ivan["telegram_id"]), 0)
    assert r.status_code == 409 and r.json()["code"] == "collections_disabled"
    # включили — создали сбор, обязательство; выключили модуль — выплата всё равно забирает
    enable_collections(client, notify=False)
    c = make_collection(client, kind="fixed", amount=1000)
    me = join(client, c["id"], headers(ivan["telegram_id"]), 1000).json()["me"]
    client.patch("/api/admin/finance/settings", json={"finance_mod_collections": False, "idempotency_key": key()},
                 headers=OWNER)
    batch = commit_payout(client, ivan, 1600)
    assert finance.get(conn, me["tx_id"])["status"] == "offset"
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals WHERE kind = 'collection'").fetchone()[0] == 0
    assert fund_sent(notifier) == []
    # включение — догон начислил
    client.patch("/api/admin/finance/settings", json={"finance_mod_collections": True, "idempotency_key": key()},
                 headers=OWNER)
    a = conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (f"collection:{me['tx_id']}",)).fetchone()
    assert a and a["amount"] == 1000
    # выключенная система — то же поведение чтения
    client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()},
                 headers=OWNER)
    assert client.get("/api/admin/finance/collections", headers=OWNER).status_code == 200
    r = client.post(f"/api/admin/finance/collections/{c['id']}/pause", json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "finance_disabled"


# ---------------------------------------------------------------- 15. уведомления


def test_notifications_texts_links_and_owner_gate(client, conn, notifier):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    c = make_collection(client, kind="fixed", amount=1000, approval=True)
    h = headers(ivan["telegram_id"])

    def flush():
        client.get("/api/collections", headers=h)  # даёт фоновым задачам дойти до заглушки

    # приглашение
    client.post(f"/api/admin/finance/collections/{c['id']}/participants",
                json={"user_id": ivan["id"], "amount": 1000, "idempotency_key": key()}, headers=OWNER)
    flush()
    assert any(chat == ivan["telegram_id"] and "Приглашение в сбор" in t for chat, t, _ in notifier.sent)
    url = next(m for chat, t, m in notifier.sent if chat == ivan["telegram_id"] and m).inline_keyboard[0][0].web_app.url
    assert "open=collections" in url and f"entry={c['id']}" in url
    # приглашённый соглашается сразу (повторное одобрение не нужно); заявка не приглашённого — владельцу
    petya = make_role_user(conn, 3002)
    me = join(client, c["id"], headers(petya["telegram_id"]), 1000).json()["me"]
    assert me["status"] == "requested"
    flush()
    assert any(chat == 999 and "Заявка ждёт одобрения" in t for chat, t, _ in notifier.sent)
    assert all(chat == 999 for chat, t, _ in notifier.sent if "Заявка ждёт одобрения" in t)
    client.post(f"/api/admin/finance/collections/{c['id']}/participants/{me['id']}/approve",
                json={"idempotency_key": key()}, headers=OWNER)
    flush()
    assert any(chat == petya["telegram_id"] and "Заявка одобрена" in t and "1000 ₽" in t for chat, t, _ in notifier.sent)
    # исключение
    client.post(f"/api/admin/finance/collections/{c['id']}/participants/{me['id']}/remove",
                json={"reason": "Тест", "idempotency_key": key()}, headers=OWNER)
    flush()
    assert any(chat == petya["telegram_id"] and "исключены" in t and "Тест" in t for chat, t, _ in notifier.sent)
    # отмена сбора — уведомление участнику с действующим обязательством (приглашённый ivan согласился)
    join(client, c["id"], h)
    client.post(f"/api/admin/finance/collections/{c['id']}/annul",
                json={"reason": "Отмена", "idempotency_key": key()}, headers=OWNER)
    flush()
    assert any(chat == ivan["telegram_id"] and "отменён" in t for chat, t, _ in notifier.sent)
    # выключенный notify — владельцу ничего, сотруднику уходит
    client.patch("/api/admin/finance/settings", json={"finance_mod_notify": False, "idempotency_key": key()},
                 headers=OWNER)
    c2 = make_collection(client, kind="fixed", amount=500, approval=True)
    vera = make_role_user(conn, 3003)
    before = len(notifier.sent)
    me2 = join(client, c2["id"], headers(vera["telegram_id"]), 500).json()["me"]
    flush()
    new = notifier.sent[before:]
    assert not any(chat == 999 for chat, t, _ in new)
    client.post(f"/api/admin/finance/collections/{c2['id']}/participants/{me2['id']}/approve",
                json={"idempotency_key": key()}, headers=OWNER)
    flush()
    assert any(chat == vera["telegram_id"] and "одобрена" in t for chat, t, _ in notifier.sent)


# ---------------------------------------------------------------- 16. медиа и ссылки


def test_media_access_and_limit(client, conn):
    enable_collections(client)
    ivan = make_role_user(conn, 3001)
    stranger = make_role_user(conn, 3002)
    c = make_collection(client, audience=[ivan["id"]])
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    r = client.post(f"/api/admin/finance/collections/{c['id']}/media", content=jpeg,
                    params={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    url = r.json()["media"][0]
    exp, sig = re.search(r"exp=(\d+)&sig=([0-9a-f]+)", url).groups()
    path = f"/api/media/collection/{c['id']}/1"
    assert client.get(path, params={"exp": exp, "sig": sig}, headers=OWNER).status_code == 200
    assert client.get(path, params={"exp": exp, "sig": sig}, headers=headers(ivan["telegram_id"])).status_code == 200
    assert client.get(path, params={"exp": exp, "sig": sig},
                      headers=headers(stranger["telegram_id"])).status_code == 404
    assert client.get(path, params={"exp": exp, "sig": sig}).status_code == 401
    assert client.get(path, params={"exp": exp, "sig": "0" * 64}, headers=OWNER).status_code == 403
    # больше 10 фото — 422
    for i in range(9):
        assert client.post(f"/api/admin/finance/collections/{c['id']}/media", content=jpeg,
                           params={"idempotency_key": key()}, headers=OWNER).status_code == 200
    r = client.post(f"/api/admin/finance/collections/{c['id']}/media", content=jpeg,
                    params={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422
    # убрать фото
    r = client.delete(f"/api/admin/finance/collections/{c['id']}/media/1", params={"idempotency_key": key()},
                      headers=OWNER)
    assert r.status_code == 200 and len(r.json()["media"]) == 9


# ---------------------------------------------------------------- 17. анонимность


def test_anonymous_and_colleague_names(client, conn):
    enable_collections(client)
    ivan, petya = make_role_user(conn, 3001), make_role_user(conn, 3002)
    c = make_collection(client, kind="free", anonymous=True)
    join(client, c["id"], headers(ivan["telegram_id"]), 100)
    join(client, c["id"], headers(petya["telegram_id"]), 200)
    card = client.get(f"/api/collections/{c['id']}", headers=headers(ivan["telegram_id"])).json()
    assert "participants" not in card
    c2 = make_collection(client, kind="free", show_participants=False)
    join(client, c2["id"], headers(ivan["telegram_id"]), 100)
    card = client.get(f"/api/collections/{c2['id']}", headers=headers(ivan["telegram_id"])).json()
    assert "participants" not in card
    c3 = make_collection(client, kind="free")
    join(client, c3["id"], headers(ivan["telegram_id"]), 100)
    join(client, c3["id"], headers(petya["telegram_id"]), 200)
    card = client.get(f"/api/collections/{c3['id']}", headers=headers(ivan["telegram_id"])).json()
    assert len(card["participants"]) == 2
    client.patch("/api/admin/settings", json={"show_colleague_names": False}, headers=OWNER)
    card = client.get(f"/api/collections/{c3['id']}", headers=headers(ivan["telegram_id"])).json()
    assert all(p["name"] == "Участник" for p in card["participants"])


# ---------------------------------------------------------------- 18. миграция на базе с данными


def test_migration_83_rebuilds_sources_with_data(monkeypatch):
    from app import db

    full = list(db.MIGRATIONS)
    idx = full.index(db._fund_collections)
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx])
    c = db.connect(":memory:")
    cur = c.execute("INSERT INTO fund_sources (kind, title, percent, builtin, created_at) "
                    "VALUES ('custom', 'Свой', NULL, 0, 't')")
    c.execute("INSERT INTO fund_source_rules (source_id, percent, fixed_amount, created_at, created_by) "
              "VALUES (?, NULL, NULL, 't', 999)", (cur.lastrowid,))
    user, _ = svc.create_registration(c, 777, "old", "Иван", "Петров")
    c.execute("INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, event_date, "
              "created_by, created_at) VALUES (?, 'deduction', 100, 'active', 'х', 'manual', '2026-12-01', 999, 't')",
              (user["id"],))
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx + 1])
    db.migrate(c)
    kinds = [r["kind"] for r in c.execute("SELECT kind FROM fund_sources ORDER BY id")]
    assert kinds == ["subscription", "referral", "lazy_tax", "company_fine", "manual", "custom", "collection"]
    assert c.execute("SELECT percent FROM fund_sources WHERE kind = 'collection'").fetchone()[0] == 100
    assert c.execute("SELECT COUNT(*) FROM fund_source_rules").fetchone()[0] == 7
    assert c.execute("SELECT link_kind, link_id FROM financial_transactions").fetchone()[:] == (None, None)
    with pytest.raises(Exception):
        c.execute("INSERT INTO fund_sources (kind, title, builtin, created_at) VALUES ('bogus', 'х', 0, 't')")
    c.close()