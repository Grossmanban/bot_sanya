"""Внутренний магазин (25.12, ТЗ «Пешеходы» №11): динамическая цена по личной ставке и округление 0,5 вверх,
фиксированная цена, начисление единиц (≤ принятых к оплате, корректировки, не ниже нуля), покупка со снимком
цены/ставки/формулы, нехватка баланса, автопродление за единицы (успех, нехватка, рост цены), идемпотентность,
права (владелец и «money» — начисляют, сотрудник — нет), удаление аккаунта. Рублёвый путь подписок не менялся —
его держит зелёным tests/test_subscriptions.py."""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import fund, fund_subscriptions, rates, services as svc, shop
from app.api import create_app

from .test_collections import run_async
from .test_finance_fund import OWNER, CapturingNotifier, enable_auto, headers, key, make_role_user
from .test_rates import WEEK


@pytest.fixture
def notifier(conn):
    return CapturingNotifier(conn)


@pytest.fixture
def client(conn, notifier):
    return TestClient(create_app(conn, notifier))


def enable_subs(client):
    enable_auto(client)
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_subscriptions": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text


def make_item(client, **kw):
    body = {"title": "Тройка", "price": 3600, "period_days": 30, "price_kind": "dynamic", "shop": True,
            "market_price": 3800, "idempotency_key": key(), **kw}
    r = client.post("/api/admin/finance/subscriptions", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()


def did(conn, user, day, fact, plan=20):
    """Одобренная смена с фактом — принятые к оплате единицы для начисления."""
    conn.execute("""INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status,
                    fact_volume, report_state, created_at, updated_at)
                    VALUES (?, ?, '10:00', '18:00', ?, 'Европа', 'active', ?, 'approved', 't', 't')""",
                 (user["id"], day.isoformat(), plan, fact))


def accrue(client, items, d_from=WEEK[0].isoformat(), d_to=WEEK[-1].isoformat(), k=None, proof=None, note=None):
    return client.post("/api/admin/shop/accrual",
                       json={"date_from": d_from, "date_to": d_to, "items": items, "proof_media": proof or [],
                             "note": note, "idempotency_key": k or key()}, headers=OWNER)


def buy(client, sid, h, k=None):
    return client.post(f"/api/shop/{sid}/buy", json={"idempotency_key": k or key()}, headers=h)


def period_of(conn, s_id, user_id):
    return fund._row(conn.execute(
        """SELECT p.* FROM subscription_periods p JOIN subscription_members m ON m.id = p.member_id
           WHERE m.subscription_id = ? AND m.user_id = ? AND p.pay_method = 'units'
           ORDER BY p.id DESC LIMIT 1""", (s_id, user_id)).fetchone())


# ---------------------------------------------------------------- 1. цены


def test_dynamic_price_personal_rate_and_rounding(client, conn):
    enable_subs(client)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ivan = make_role_user(conn, 3001)
    petya = make_role_user(conn, 3002)
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 150}, key())
    s = make_item(client)  # 3600 ₽, рынок 3800 ₽
    cat = client.get("/api/shop", headers=headers(ivan["telegram_id"])).json()
    item = next(i for i in cat["items"] if i["id"] == s["id"])
    assert item["price_units_now"] == 24           # 3600 ÷ 150
    assert item["economy"] == 200 and item["market_price"] == 3800
    assert item["formula"] == "3600 ₽ ÷ 150 ₽ = 24 ед. (0,5 — вверх)"
    # у Пети общей ставки 120 — его цена 30
    item_p = next(i for i in client.get("/api/shop", headers=headers(petya["telegram_id"])).json()["items"]
                  if i["id"] == s["id"])
    assert item_p["price_units_now"] == 30 and item_p["rate_snapshot"] == 120
    # округление 0,5 — вверх: 45 ÷ 30 = 1,5 → 2; 44 ÷ 30 = 1,47 → 1
    half = make_item(client, title="Обед", price=45)
    below = make_item(client, title="Чай", price=44)
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 30}, key())
    cat = client.get("/api/shop", headers=headers(ivan["telegram_id"])).json()
    units = {i["id"]: i["price_units_now"] for i in cat["items"]}
    assert units[half["id"]] == 2 and units[below["id"]] == 1
    # фиксированная цена не зависит от ставки
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 150}, key())
    fixed = make_item(client, title="VPN", price=1, price_kind="units", price_units=24, market_price=None)
    card = client.get(f"/api/shop/{fixed['id']}", headers=headers(ivan["telegram_id"])).json()
    assert card["price_units_now"] == 24 and card["rate_snapshot"] is None and card["economy"] is None
    # обычные подписки в каталоге магазина не показываются, рублёвый валидатор цел
    rub = client.post("/api/admin/finance/subscriptions",
                      json={"title": "Плюс", "price": 500, "period_days": 30, "idempotency_key": key()}, headers=OWNER).json()
    assert rub["price_kind"] == "rub" and rub["shop"] == 0
    for bad in ({"price_kind": "gold"}, {"price_kind": "units"}, {"price_kind": "units", "price_units": 0},
                {"market_price": -1}):
        r = client.post("/api/admin/finance/subscriptions",
                        json={"title": "Х", "price": 100, "period_days": 30, "shop": True, "idempotency_key": key(),
                              **bad}, headers=OWNER)
        assert r.status_code == 422, f"{bad}: {r.status_code}"
    cat = client.get("/api/shop", headers=headers(ivan["telegram_id"])).json()
    assert all(i["id"] != rub["id"] for i in cat["items"])


# ---------------------------------------------------------------- 2. начисление единиц


def test_accrual_preview_limit_correction(client, conn, notifier):
    enable_subs(client)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ivan = make_role_user(conn, 3001)
    did(conn, ivan, WEEK[0], 25)
    did(conn, ivan, WEEK[1], 15)  # принято к оплате 40 за неделю
    r = client.get(f"/api/admin/shop/accrual/preview?date_from={WEEK[0].isoformat()}&date_to={WEEK[-1].isoformat()}",
                   headers=OWNER)
    assert r.status_code == 200, r.text
    row = next(i for i in r.json()["items"] if i["user_id"] == ivan["id"])
    assert row["proposed_units"] == 40 and row["balance"] == 0
    # больше принятых к оплате нельзя — 422 over_proposed, ничего не записано
    r = accrue(client, [{"user_id": ivan["id"], "units": 41}], note="неделя")
    assert r.status_code == 422 and r.json()["code"] == "over_proposed"
    assert conn.execute("SELECT COUNT(*) FROM shop_accruals").fetchone()[0] == 0
    r = accrue(client, [{"user_id": ivan["id"], "units": -5}])
    assert r.status_code == 422 and r.json()["code"] == "bad_units"
    # подтверждение: 30 из 40, скриншоты, журнал, уведомление
    k = key()
    r = accrue(client, [{"user_id": ivan["id"], "units": 30}], k=k, proof=["file1", "file2"], note="неделя 1")
    assert r.status_code == 200, r.text
    batch = r.json()["batch_id"]
    row = conn.execute("SELECT * FROM shop_accruals WHERE user_id = ?", (ivan["id"],)).fetchone()
    assert row["units"] == 30 and row["proposed_units"] == 40 and row["kind"] == "accrual"
    assert row["batch_id"] == batch and row["created_by"] == 999
    assert conn.execute("SELECT 1 FROM event_logs WHERE event_type = 'SHOP_ACCRUED' AND user_id = ?",
                        (ivan["id"],)).fetchone()
    assert any("Начислены рабочие единицы: +30" in t for _, t, _ in notifier.sent)
    assert shop.balance(conn, ivan["id"]) == 30
    # повтор того же ключа — тот же batch, двойного начисления нет
    r2 = accrue(client, [{"user_id": ivan["id"], "units": 30}], k=k)
    assert r2.status_code == 200 and r2.json()["batch_id"] == batch
    assert conn.execute("SELECT COUNT(*) FROM shop_accruals").fetchone()[0] == 1
    # корректировка вниз и вверх — новой записью, старая не стирается, уведомление
    acc_id = row["id"]
    r = client.post(f"/api/admin/shop/accruals/{acc_id}/correct",
                    json={"units": -10, "note": "пересчёт", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    rows = conn.execute("SELECT * FROM shop_accruals ORDER BY id").fetchall()
    assert len(rows) == 2 and rows[1]["kind"] == "correction" and rows[1]["units"] == -10
    assert rows[1]["parent_id"] == acc_id and rows[0]["units"] == 30
    assert shop.balance(conn, ivan["id"]) == 20
    assert any("−10 ед." in t or "-10 ед." in t for _, t, _ in notifier.sent)
    # корректировка без причины и ниже нуля
    r = client.post(f"/api/admin/shop/accruals/{acc_id}/correct", json={"units": 5, "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422
    r = client.post(f"/api/admin/shop/accruals/{acc_id}/correct",
                    json={"units": -1000, "note": "списать всё", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "negative_balance"
    assert shop.balance(conn, ivan["id"]) == 20
    # история начислений для вкладки админа
    h = client.get("/api/admin/shop/accruals", headers=OWNER).json()
    assert h["total"] == 2 and {i["kind"] for i in h["items"]} == {"accrual", "correction"}
    assert h["items"][0]["proof_media"] == []  # у корректировки медиа нет
    assert next(i for i in h["items"] if i["kind"] == "accrual")["proof_media"] == ["file1", "file2"]


# ---------------------------------------------------------------- 3. покупка


def test_buy_deducts_snapshot_and_idempotency(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 150}, key())
    did(conn, ivan, WEEK[0], 40)
    accrue(client, [{"user_id": ivan["id"], "units": 40}])
    s = make_item(client, market_price=3800)
    h = headers(ivan["telegram_id"])
    tx_before = conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0]
    k = key()
    r = buy(client, s["id"], h, k=k)
    assert r.status_code == 200, r.text
    p = period_of(conn, s["id"], ivan["id"])
    assert p["units_price"] == 24 and p["rate_snapshot"] == 150 and p["pay_method"] == "units"
    assert p["paid_by"] == "units" and p["status"] == "active"          # выдача auto — работает сразу
    assert p["market_price"] == 3800 and p["balance_after"] == 16
    assert "3600 ₽ ÷ 150 ₽" in p["formula"]
    assert shop.balance(conn, ivan["id"]) == 16
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == tx_before  # без рублёвых обязательств
    assert any("Тройка»: списано 24 ед." in t for _, t, _ in notifier.sent)
    # повтор того же ключа — та же покупка, списаний больше нет
    r2 = buy(client, s["id"], h, k=k)
    assert r2.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM shop_accruals").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM subscription_periods WHERE pay_method = 'units'").fetchone()[0] == 1
    assert shop.balance(conn, ivan["id"]) == 16
    # снимок не переписывается: цена выросла — старый период держит 24 ед.
    client.patch(f"/api/admin/finance/subscriptions/{s['id']}", json={"price": 4500, "idempotency_key": key()},
                 headers=OWNER)
    assert period_of(conn, s["id"], ivan["id"])["units_price"] == 24
    card = client.get(f"/api/shop/{s['id']}", headers=h).json()
    assert card["price_units_now"] == 30 and card["me"]["connected"] is True
    # история покупок со снимками
    my = client.get("/api/shop/my", headers=h).json()
    assert my["balance"] == 16 and len(my["purchases"]) == 1
    assert my["purchases"][0]["units_price"] == 24 and my["purchases"][0]["formula"].startswith("3600")


def test_buy_manual_delivery_and_insufficient(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    petya = make_role_user(conn, 3002)
    did(conn, ivan, WEEK[0], 10)
    accrue(client, [{"user_id": ivan["id"], "units": 10}])
    s = make_item(client, price=3600, delivery="manual")  # Ивану (ставка 120) — 30 ед.
    h = headers(ivan["telegram_id"])
    r = buy(client, s["id"], h)
    assert r.status_code == 409 and r.json()["code"] == "insufficient_units"
    assert shop.balance(conn, ivan["id"]) == 10                       # ничего не списано
    assert period_of(conn, s["id"], ivan["id"]) is None
    assert conn.execute("SELECT COUNT(*) FROM subscription_members").fetchone()[0] == 0
    # добираем и покупаем: manual — ждёт выдачи, попадает в существующую очередь выдачи
    did(conn, ivan, WEEK[1], 25)
    accrue(client, [{"user_id": ivan["id"], "units": 25}])
    r = buy(client, s["id"], h)
    assert r.status_code == 200, r.text
    p = period_of(conn, s["id"], ivan["id"])
    assert p["status"] == "awaiting_activation" and p["balance_after"] == 5
    queue = client.get("/api/admin/subscription-delivery", headers=OWNER).json()["items"]
    assert any(q["period_id"] == p["id"] and q["subscription_title"] == "Тройка" for q in queue)
    assert any("ждёт выдачу услуги «Тройка»" in t for _, t, _ in notifier.sent)
    # старый путь согласия для позиций магазина закрыт
    assert client.post(f"/api/subscriptions/{s['id']}/subscribe", json={"version": 1, "idempotency_key": key()},
                       headers=h).status_code == 409
    assert client.post(f"/api/admin/finance/subscriptions/{s['id']}/members",
                       json={"user_id": petya["id"], "idempotency_key": key()}, headers=OWNER).status_code == 409
    # позиции магазина не видны чужому без аудитории? — видны всем сотрудникам по умолчанию
    assert client.get("/api/shop", headers=headers(petya["telegram_id"])).status_code == 200
    # отказ от периода единиц — без рублёвого возврата
    client.post(f"/api/subscriptions/periods/{p['id']}/cancel", json={"idempotency_key": key()}, headers=h)
    assert fund_subscriptions._period(conn, p["id"])["status"] == "cancelled"
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions").fetchone()[0] == 0
    assert shop.balance(conn, ivan["id"]) == 5  # единицы не возвращаются — возврат делает владелец корректировкой


# ---------------------------------------------------------------- 4. автопродление за единицы


def test_units_auto_renew(client, conn, notifier):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 150}, key())
    did(conn, ivan, WEEK[0], 60)
    accrue(client, [{"user_id": ivan["id"], "units": 60}])
    s = make_item(client)  # 24 ед. за период
    h = headers(ivan["telegram_id"])
    buy(client, s["id"], h)
    p1 = period_of(conn, s["id"], ivan["id"])
    assert shop.balance(conn, ivan["id"]) == 36
    ends = fund_subscriptions._dt(p1["ends_at"])
    # продление по текущей цене и ставке, свой снимок; старый период не тронут (ставка 180 → 3600/180 = 20 ед.)
    rates.set_user_rates(conn, owner, ivan["id"], {"personal_rate": 180}, key())
    done = run_async(fund_subscriptions.renew_due(conn, notifier, ends + timedelta(days=1)), notifier)
    assert any(d["action"] == "units_renewed" for d in done)
    p2 = period_of(conn, s["id"], ivan["id"])
    assert p2["n"] == 2 and p2["units_price"] == 20 and p2["rate_snapshot"] == 180
    assert p2["starts_at"] == p1["ends_at"] and p2["balance_after"] == 16
    assert p1["units_price"] == 24 and p1["rate_snapshot"] == 150    # снимок покупки не переписан
    assert shop.balance(conn, ivan["id"]) == 16
    assert any("продлена за 20 ед." in t for _, t, _ in notifier.sent)
    # не хватает единиц — не продлевается, неуспех в истории, уведомление, списаний нет
    client.post(f"/api/admin/shop/accruals/{conn.execute('SELECT MIN(id) FROM shop_accruals').fetchone()[0]}/correct",
                json={"units": -16, "note": "сняли всё", "idempotency_key": key()}, headers=OWNER)
    assert shop.balance(conn, ivan["id"]) == 0
    done = run_async(fund_subscriptions.renew_due(conn, notifier, fund_subscriptions._dt(p2["ends_at"]) + timedelta(days=1)),
                     notifier)
    assert any(d["action"] == "units_shortfall" for d in done)
    assert period_of(conn, s["id"], ivan["id"])["status"] == "completed"
    assert shop.balance(conn, ivan["id"]) == 0
    card = client.get(f"/api/admin/finance/subscriptions/{s['id']}", headers=OWNER).json()
    assert any("не состоялось: нужно 20 ед." in h2["text"] for h2 in card["history"])
    assert any("не продлена: нужно 20 ед." in t for _, t, _ in notifier.sent)
    # цена в единицах выросла — продления нет, сообщение о цене
    petya = make_role_user(conn, 3002)
    fixed = make_item(client, title="VPN", price=1, price_kind="units", price_units=10)
    did(conn, petya, WEEK[0], 20)
    accrue(client, [{"user_id": petya["id"], "units": 20}])
    buy(client, fixed["id"], headers(petya["telegram_id"]))
    pf = period_of(conn, fixed["id"], petya["id"])
    client.patch(f"/api/admin/finance/subscriptions/{fixed['id']}", json={"price_units": 15, "idempotency_key": key()},
                 headers=OWNER)
    done = run_async(fund_subscriptions.renew_due(conn, notifier, fund_subscriptions._dt(pf["ends_at"]) + timedelta(days=1)),
                     notifier)
    assert any(d["action"] == "units_price_changed" for d in done)
    assert any("было 10 ед., стало 15 ед." in t for _, t, _ in notifier.sent)
    assert period_of(conn, fixed["id"], petya["id"])["n"] == 1  # нового периода нет


# ---------------------------------------------------------------- 5. права


def test_rights(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    money_man = make_role_user(conn, 3002, grants=["money"])
    trainer = make_role_user(conn, 3003, role="trainer")
    did(conn, ivan, WEEK[0], 40)
    h_ivan = headers(ivan["telegram_id"])
    for path in (f"/api/admin/shop/accrual/preview?date_from={WEEK[0].isoformat()}&date_to={WEEK[-1].isoformat()}",
                 "/api/admin/shop/accruals"):
        assert client.get(path, headers=h_ivan).status_code == 403
        assert client.get(path, headers=headers(trainer["telegram_id"])).status_code == 403
    assert client.post("/api/admin/shop/accrual",
                       json={"date_from": WEEK[0].isoformat(), "date_to": WEEK[-1].isoformat(),
                             "items": [{"user_id": ivan["id"], "units": 1}], "idempotency_key": key()},
                       headers=h_ivan).status_code == 403
    # владелец и держатель «money» начисляют; держатель корректирует
    assert accrue(client, [{"user_id": ivan["id"], "units": 40}]).status_code == 200
    acc_id = conn.execute("SELECT MIN(id) FROM shop_accruals").fetchone()[0]
    r = client.post(f"/api/admin/shop/accruals/{acc_id}/correct",
                    json={"units": 10, "note": "премия", "idempotency_key": key()},
                    headers=headers(money_man["telegram_id"]))
    assert r.status_code == 200, r.text
    assert client.post(f"/api/admin/shop/accruals/{acc_id}/correct",
                       json={"units": 1, "note": "нет прав", "idempotency_key": key()},
                       headers=h_ivan).status_code == 403
    assert shop.balance(conn, ivan["id"]) == 50


# ---------------------------------------------------------------- 6. удаление аккаунта


def test_account_delete_removes_shop_rows(client, conn):
    enable_subs(client)
    ivan = make_role_user(conn, 3001)
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    did(conn, ivan, WEEK[0], 40)
    accrue(client, [{"user_id": ivan["id"], "units": 40}])
    s = make_item(client)
    buy(client, s["id"], headers(ivan["telegram_id"]))
    assert conn.execute("SELECT COUNT(*) FROM shop_accruals WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 1
    assert svc.delete_account(conn, owner, ivan["id"], key()) == (True, True)
    assert conn.execute("SELECT COUNT(*) FROM shop_accruals WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM subscription_members WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
