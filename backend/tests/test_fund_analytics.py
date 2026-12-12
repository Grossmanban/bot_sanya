"""Аналитика фонда (11.12, ТЗ финансовой системы §16, этап 5): доступ, части взносов и их неизменность,
поступления по источникам, ряды и шаг, динамика, расходы, распределение, резерв, ожидаемое, сравнение и сверка,
выключатели, период, выгрузка report (те же числа, что на экране), миграция 85, summary.month.refunds."""

import io
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import fund, fund_collections, fund_subscriptions, permissions as perms, services as svc
from app.api import create_app

from .test_collections import enable_collections, join, make_collection
from .test_finance_fund import (OWNER, CapturingNotifier, add_accrual, enable, enable_auto, expense, headers, key,
                                make_role_user, make_task, manual_source, ops_rows, pay)
from .test_payouts_manual import world
from .test_subscriptions import enable_subs, make_sub, subscribe

TODAY = svc.now_local().date()


@pytest.fixture
def notifier(conn):
    return CapturingNotifier(conn)


@pytest.fixture
def client(conn, notifier):
    return TestClient(create_app(conn, notifier))


def enable_analytics(client):
    enable_auto(client)
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_analytics": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text


def ana(client, d1, d2):
    return client.get("/api/admin/finance/analytics",
                      params={"date_from": d1.isoformat(), "date_to": d2.isoformat()}, headers=OWNER)


def period(days=31):
    return TODAY - timedelta(days=15), TODAY + timedelta(days=15)


def custom_source(client, title="Донаты"):
    client.post("/api/admin/finance/sources", json={"title": title, "idempotency_key": key()}, headers=OWNER)
    items = client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
    return next(s["id"] for s in items if s["title"] == title)


def parts_rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM fund_payment_parts ORDER BY id")]


# ---------------------------------------------------------------- 1. доступ


def test_access_all_roles(client, conn):
    enable_analytics(client)
    d1, d2 = period()
    users = [make_role_user(conn, 3001, "admin"), make_role_user(conn, 3002, "trainer"),
             make_role_user(conn, 3003, "instructor"), make_role_user(conn, 3004),
             make_role_user(conn, 3005, grants=list(perms.GRANTABLE)),
             make_role_user(conn, 3006, blocked=True)]
    for u in users:
        h = headers(u["telegram_id"])
        assert ana(client, d1, d2).status_code == 200  # владелец проходит
        r = client.get("/api/admin/finance/analytics",
                       params={"date_from": d1.isoformat(), "date_to": d2.isoformat()}, headers=h)
        assert r.status_code == 403, (u["telegram_id"], r.text)
        r = client.post("/api/admin/finance/export",
                        json={"kind": "report", "from": d1.isoformat(), "to": d2.isoformat(),
                              "idempotency_key": key()}, headers=h)
        assert r.status_code == 403
    assert client.get("/api/admin/finance/analytics",
                      params={"date_from": d1.isoformat(), "date_to": d2.isoformat()}).status_code == 401


# ---------------------------------------------------------------- 2. части взносов


def test_payment_parts_sum_and_immutable(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    enable_analytics(client)
    s2 = custom_source(client)
    a1 = add_accrual(client, 500)["accrual"]
    a2 = add_accrual(client, 300, source_id=s2)["accrual"]
    t = make_task(client, [a1["id"], a2["id"]])
    assert pay(client, t["id"], 400).status_code == 200
    assert pay(client, t["id"], 400).status_code == 200
    parts = parts_rows(conn)
    assert sum(p["amount"] for p in parts) == 800
    by_accrual = {}
    for p in parts:
        by_accrual[p["accrual_id"]] = by_accrual.get(p["accrual_id"], 0) + p["amount"]
    assert by_accrual == {a1["id"]: 500, a2["id"]: 300}
    for pid in (1, 2):
        pay_sum = conn.execute("SELECT amount FROM fund_payments WHERE id = ?", (pid,)).fetchone()[0]
        assert sum(p["amount"] for p in parts if p["payment_id"] == pid) == pay_sum
    # начисление сбора оплачено настоящей выплатой и внесено в фонд; выплата аннулирована —
    # сверка пересчитывает начисление (excess, задача check), а части взноса не переписываются
    from .test_finance_fund import FUTURE, annul_payout, commit_payout
    c = make_collection(client)
    assert join(client, c["id"], headers(ivan["telegram_id"]), amount=1000).status_code == 200
    b = commit_payout(client, ivan, 2000, FUTURE, FUTURE + timedelta(days=6))
    a = conn.execute("SELECT * FROM fund_accruals WHERE payout_id = ? AND kind = 'collection'",
                     (b["id"],)).fetchone()
    assert pay(client, a["task_id"], 1000).status_code == 200
    before = parts_rows(conn)
    annul_payout(client, b["id"])
    assert parts_rows(conn) == before
    assert conn.execute("SELECT excess FROM fund_accruals WHERE id = ?", (a["id"],)).fetchone()[0] == 1000


# ---------------------------------------------------------------- 3. по источникам


def test_by_source_shares_categories_entities(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    enable_subs(client)
    enable_analytics(client)
    s2 = custom_source(client)
    a1 = add_accrual(client, 500)["accrual"]
    a2 = add_accrual(client, 300, source_id=s2)["accrual"]
    t = make_task(client, [a1["id"], a2["id"]])
    pay(client, t["id"], 800)
    c = make_collection(client)
    assert join(client, c["id"], headers(ivan["telegram_id"]), amount=1000).status_code == 200
    s = make_sub(client)
    assert subscribe(client, s["id"], headers(petya["telegram_id"])).status_code == 200
    from .test_finance_fund import commit_payout, FUTURE
    b1 = commit_payout(client, ivan, 2000, FUTURE, FUTURE + timedelta(days=6))
    b2 = commit_payout(client, petya, 1200, FUTURE + timedelta(days=30), FUTURE + timedelta(days=36))
    for b in (b1, b2):
        for a in conn.execute("SELECT * FROM fund_accruals WHERE payout_id = ? AND status = 'in_task'", (b["id"],)):
            pay(client, a["task_id"], a["amount"] - a["paid"])
    d1, d2 = period()
    r = ana(client, d1, d2)
    assert r.status_code == 200, r.text
    data = r.json()
    inflow = data["inflow"]
    assert inflow["total"] == sum(o["delta"] for o in ops_rows(conn) if o["kind"] == "inflow")
    assert inflow["count"] == conn.execute("SELECT COUNT(*) FROM fund_payments").fetchone()[0]
    # by_source сходится с частями и с журналом
    assert sum(x["amount"] for x in inflow["by_source"]) == inflow["total"]
    assert all(isinstance(x["share"], int) for x in inflow["by_source"])
    assert sum(x["share"] for x in inflow["by_source"]) == 100
    cat = inflow["by_category"]
    assert cat == {c2: sum(o["delta"] for o in ops_rows(conn) if o["kind"] == "inflow" and o["category"] == c2)
                   for c2 in ("ops", "team", "reserve")}
    crow = next(x for x in inflow["by_source"] if x["kind"] == "collection")
    srow = next(x for x in inflow["by_source"] if x["kind"] == "subscription")
    assert crow["collection_id"] == c["id"] and crow["title"] == c["title"] and crow["amount"] == 1000
    assert srow["subscription_id"] == s["id"] and srow["title"] == s["title"] and srow["amount"] == 100
    assert data["collections"] == [{"id": c["id"], "title": c["title"], "amount": 1000}]
    assert data["subscriptions"] == [{"id": s["id"], "title": s["title"], "amount": 100}]
    # нулевые поступления — доли null, а не «ноль процентов»
    r2 = ana(client, TODAY + timedelta(days=100), TODAY + timedelta(days=110))
    assert r2.json()["inflow"]["total"] == 0
    assert r2.json()["inflow"]["by_source"] == []
    assert r2.json()["split"]["actual"] == {"ops": None, "team": None, "reserve": None}


# ---------------------------------------------------------------- 4. ряды и шаг


def test_series_steps_cover_period(client, conn):
    enable_analytics(client)
    add_accrual(client, 100)
    t = make_task(client)
    pay(client, t["id"], 100)
    for days, step in ((30, "day"), (200, "week"), (1500, "month")):
        d1 = TODAY - timedelta(days=days // 2)
        d2 = d1 + timedelta(days=days - 1)
        data = ana(client, d1, d2).json()
        assert data["range"]["step"] == step and data["range"]["days"] == days
        series = data["inflow"]["series"]
        assert len(series) == len(data["dynamics"]) == len(data["expenses"]["series"])
        prev_to = None
        for x in series:
            assert x["from"] <= x["to"]
            if prev_to is not None:
                assert x["from"] == (date.fromisoformat(prev_to) + timedelta(days=1)).isoformat()
            prev_to = x["to"]
        assert series[0]["from"] == d1.isoformat() and series[-1]["to"] == d2.isoformat()
        assert sum(x["amount"] for x in series) == data["inflow"]["total"]
        empty = [x for x in series if x["amount"] == 0]
        assert empty  # шаги без движения присутствуют с нулём


# ---------------------------------------------------------------- 5. динамика


def test_dynamics_matches_journal(client, conn):
    enable_analytics(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    expense(client, status="posted", amount=200)
    d1, d2 = period()
    data = ana(client, d1, d2).json()
    opening, closing = data["balances"]["opening"], data["balances"]["closing"]
    ops = [o for o in ops_rows(conn) if d1.isoformat() <= o["created_at"][:10] <= d2.isoformat()]
    for c in ("ops", "team", "reserve"):
        assert closing[c] - opening[c] == sum(o["delta"] for o in ops if o["category"] == c)
    last = data["dynamics"][-1]
    for c in ("ops", "team", "reserve", "total"):
        assert last[c] == closing[c]
    assert data["balances"]["current"] == fund.balances(conn)


# ---------------------------------------------------------------- 6. расходы


def test_expenses_blocks(client, conn):
    enable_analytics(client)
    subs = []
    for i in range(16):
        r = client.post("/api/admin/finance/subcategories",
                        json={"category": "ops", "title": f"Подкат {i}", "idempotency_key": key()}, headers=OWNER)
        subs.append(r.json()["subcategory"]["id"])
    for i in range(16):
        expense(client, status="posted", amount=100 + i, subcategory_id=subs[i], title=f"Расход {i}")
    expense(client, status="posted", amount=500, category="team", title="Без подкатегории")
    e = expense(client, status="posted", amount=1000, title="С возвратом")
    client.post(f"/api/admin/finance/expenses/{e['id']}/refund",
                json={"amount": 400, "comment": "Вернули", "idempotency_key": key()}, headers=OWNER)
    expense(client, status="draft", amount=70)
    expense(client, status="planned", amount=30)
    d1, d2 = period()
    ex = ana(client, d1, d2).json()["expenses"]
    assert ex["total"] == sum(100 + i for i in range(16)) + 500 + 1000
    assert ex["refunds"] == 400 and ex["net"] == ex["total"] - 400
    assert ex["planned"] == 100
    assert {x["category"]: x["amount"] for x in ex["by_category"]} == {
        "ops": sum(100 + i for i in range(16)) + 1000, "team": 500}
    assert len(ex["by_subcategory"]) == 15  # 18 групп (16 подкатегорий + 2 «Прочее»), top-15 по убыванию
    prochee = {x["category"]: x["amount"] for x in ex["by_subcategory"] if x["subcategory"] == "Прочее"}
    assert prochee == {"ops": 1000, "team": 500}
    assert sum(x["amount"] for x in ex["series"]) == ex["total"]  # возвраты в ряде не вычитаются


def test_expenses_no_subcategory_is_prochee(client, conn):
    enable_analytics(client)
    expense(client, status="posted", amount=300, title="Без подкатегории")
    d1, d2 = period()
    ex = ana(client, d1, d2).json()["expenses"]
    assert ex["by_subcategory"] == [{"category": "ops", "subcategory": "Прочее", "amount": 300}]


# ---------------------------------------------------------------- 7. распределение


def test_split_actual_and_targeted(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    enable_analytics(client)
    add_accrual(client, 100)
    t = make_task(client)
    pay(client, t["id"], 100)  # 50/20/30
    d1, d2 = period()
    actual = ana(client, d1, d2).json()["split"]["actual"]
    assert actual == {"ops": 50, "team": 20, "reserve": 30}
    assert sum(actual.values()) == 100
    # целевой сбор с бюджетом — взнос целиком в свой бюджет
    c = make_collection(client, category="team")
    assert join(client, c["id"], headers(ivan["telegram_id"]), amount=1000).status_code == 200
    from .test_finance_fund import commit_payout, FUTURE
    b = commit_payout(client, ivan, 2000, FUTURE, FUTURE + timedelta(days=6))
    a = conn.execute("SELECT * FROM fund_accruals WHERE payout_id = ? AND kind = 'collection'", (b["id"],)).fetchone()
    pay(client, a["task_id"], a["amount"])
    data = ana(client, d1, d2).json()
    assert data["inflow"]["by_category"]["team"] == 20 + 1000
    assert sum(data["split"]["actual"].values()) == 100


# ---------------------------------------------------------------- 8. резерв


def test_reserve_progress_and_average(client, conn):
    enable_analytics(client)
    d1, d2 = period()
    res = ana(client, d1, d2).json()["reserve"]
    assert res["target"] == 0 and res["progress"] is None and res["avg_monthly_expense"] is None
    client.patch("/api/admin/finance/settings",
                 json={"finance_reserve_target": 1000, "idempotency_key": key()}, headers=OWNER)
    add_accrual(client, 100)
    t = make_task(client)
    pay(client, t["id"], 100)  # резерв 30
    res = ana(client, d1, d2).json()["reserve"]
    assert res["progress"] == 3 and res["balance"] == 30
    assert res["avg_monthly_expense"] is None  # расходов нет
    expense(client, status="posted", amount=200)
    assert ana(client, d1, d2).json()["reserve"]["avg_monthly_expense"] is None  # данных меньше месяца
    # расход сорокадневной давности — история больше месяца, среднее считается
    conn.execute("UPDATE fund_ops SET created_at = ? WHERE kind = 'expense'",
                 ((TODAY - timedelta(days=40)).isoformat() + "T12:00:00+03:00",))
    expense(client, status="posted", amount=100)
    res = ana(client, d1, d2).json()["reserve"]
    assert res["avg_monthly_expense"] == 300 // 2


# ---------------------------------------------------------------- 9. ожидаемое


def test_expected_tasks_queued_not_withheld(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_collections(client)
    enable_subs(client)
    enable_analytics(client)
    a1 = add_accrual(client, 500)["accrual"]
    t = make_task(client, [a1["id"]])
    pay(client, t["id"], 200)
    add_accrual(client, 300)  # в очереди
    c = make_collection(client)
    assert join(client, c["id"], headers(ivan["telegram_id"]), amount=700).status_code == 200
    s = make_sub(client)
    assert subscribe(client, s["id"], headers(petya["telegram_id"])).status_code == 200
    d1, d2 = period()
    exp = ana(client, d1, d2).json()["expected"]
    assert exp["tasks"] == 300 and exp["queued"] == 300 and exp["total"] == 600
    assert sum(x["amount"] for x in exp["by_source"]) == 600
    assert exp["not_yet_withheld"] == {"collections": 700, "subscriptions": 500}
    assert fund_collections.expected_total(conn) == 700
    assert fund_subscriptions.expected_total(conn) == 500


# ---------------------------------------------------------------- 10. сравнение и сверка


def test_previous_and_reconciliation(client, conn):
    enable_analytics(client)
    add_accrual(client, 100)
    t = make_task(client)
    pay(client, t["id"], 100)
    pid = conn.execute("SELECT id FROM fund_payments ORDER BY id DESC LIMIT 1").fetchone()[0]
    d1, d2 = period()
    prev_day = (d1 - timedelta(days=5)).isoformat() + "T12:00:00+03:00"
    conn.execute("UPDATE fund_ops SET created_at = ? WHERE payment_id = ?", (prev_day, pid))
    conn.execute("UPDATE fund_payments SET created_at = ? WHERE id = ?", (prev_day, pid))
    expense(client, status="posted", amount=50)
    eid = conn.execute("SELECT id FROM fund_expenses ORDER BY id DESC LIMIT 1").fetchone()[0]
    conn.execute("UPDATE fund_ops SET created_at = ? WHERE expense_id = ? AND kind = 'expense'", (prev_day, eid))
    client.post("/api/admin/finance/reconciliations", json={"entered_amount": 10, "idempotency_key": key()},
                headers=OWNER)
    client.post("/api/admin/finance/reconciliations", json={"entered_amount": 20, "idempotency_key": key()},
                headers=OWNER)
    data = ana(client, d1, d2).json()
    assert data["previous"] == {"inflow": 100, "expenses": 50, "refunds": 0}
    assert data["inflow"]["total"] == 0
    rec = data["reconciliation"]
    assert rec["count"] == 2 and rec["last"]["entered_amount"] == 20
    assert rec["diff"] == rec["last"]["difference"]
    assert data["corrections"] == 0


# ---------------------------------------------------------------- 11. выключатели


def test_switches(client, conn):
    enable(client)
    d1, d2 = period()
    assert ana(client, d1, d2).json() == {"enabled": False}  # модуль выключен
    r = client.post("/api/admin/finance/export",
                    json={"kind": "report", "from": d1.isoformat(), "to": d2.isoformat(),
                          "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "analytics_disabled"
    enable_analytics(client)
    assert ana(client, d1, d2).json()["enabled"] is True
    client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()},
                 headers=OWNER)
    assert ana(client, d1, d2).json() == {"enabled": False}  # система выключена
    r = client.post("/api/admin/finance/export",
                    json={"kind": "report", "from": d1.isoformat(), "to": d2.isoformat(),
                          "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "finance_disabled"


# ---------------------------------------------------------------- 12. период


def test_bad_range(client, conn):
    enable_analytics(client)
    r = ana(client, TODAY, TODAY - timedelta(days=1))
    assert r.status_code == 422 and r.json()["code"] == "bad_range"
    r = ana(client, TODAY - timedelta(days=4000), TODAY)
    assert r.status_code == 422 and r.json()["code"] == "bad_range"
    r = client.post("/api/admin/finance/export", json={"kind": "report", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_range"
    r = client.post("/api/admin/finance/export",
                    json={"kind": "report", "from": TODAY.isoformat(), "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_range"


# ---------------------------------------------------------------- 13. выгрузка report


def test_export_report_matches_analytics(client, conn, notifier):
    enable_analytics(client)
    s2 = custom_source(client)
    a1 = add_accrual(client, 500)["accrual"]
    a2 = add_accrual(client, 300, source_id=s2)["accrual"]
    t = make_task(client, [a1["id"], a2["id"]])
    pay(client, t["id"], 800)
    expense(client, status="posted", amount=200)
    d1, d2 = period()
    data = ana(client, d1, d2).json()
    r = client.post("/api/admin/finance/export",
                    json={"kind": "report", "from": d1.isoformat(), "to": d2.isoformat(),
                          "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json() == {"ok": True}, r.text
    chat_id, filename, blob = notifier.docs[-1]
    assert chat_id == 999 and filename.startswith("fund_report_") and filename.endswith(".xlsx")
    wb = load_workbook(io.BytesIO(blob))
    assert wb.sheetnames == ["Сводка", "Поступления по источникам", "Расходы", "Динамика",
                             "Ожидаемое и фактическое", "Подписки и сборы"]
    summary_rows = {row[0]: row for row in wb["Сводка"].iter_rows(min_row=2, values_only=True)}
    assert summary_rows["Поступления"][4] == data["inflow"]["total"]
    assert summary_rows["Расходы"][4] == data["expenses"]["total"]
    assert summary_rows["Баланс на конец"][1:5] == tuple(data["balances"]["closing"][c]
                                                         for c in ("ops", "team", "reserve", "total"))
    src_rows = list(wb["Поступления по источникам"].iter_rows(min_row=2, values_only=True))
    assert [(r[0], r[2]) for r in src_rows] == [(x["title"], x["amount"]) for x in data["inflow"]["by_source"]]
    dyn = list(wb["Динамика"].iter_rows(min_row=2, values_only=True))
    assert dyn[-1][2:6] == tuple(data["dynamics"][-1][c] for c in ("ops", "team", "reserve", "total"))
    audit = conn.execute("SELECT new_value FROM fund_audit WHERE action = 'export' ORDER BY id DESC LIMIT 1").fetchone()
    assert json.loads(audit[0])["kind"] == "report"


# ---------------------------------------------------------------- 14. миграция


def test_migration_85_backfills_parts(monkeypatch):
    from app import db

    full = list(db.MIGRATIONS)
    idx = full.index(db._fund_analytics)
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx])
    c = db.connect(":memory:")
    split_id = c.execute("SELECT id FROM fund_split_rules ORDER BY id LIMIT 1").fetchone()[0]

    def mk_task(amount, paid, merged_into=None):
        cur = c.execute("INSERT INTO fund_tasks (status, amount, paid, merged_into, created_at, updated_at) "
                        "VALUES ('full', ?, ?, ?, 't', 't')", (amount, paid, merged_into))
        return cur.lastrowid

    def mk_accrual(task_id, amount, paid, n):
        cur = c.execute("INSERT INTO fund_accruals (event_key, kind, amount, paid, status, task_id, created_at) "
                        "VALUES (?, 'manual', ?, ?, 'filled', ?, 't')", (f"manual:m{n}", amount, paid, task_id))
        return cur.lastrowid

    def mk_payment(task_id, amount):
        cur = c.execute("INSERT INTO fund_payments (task_id, amount, split_rule_id, created_at, created_by) "
                        "VALUES (?, ?, ?, 't', 999)", (task_id, amount, split_id))
        return cur.lastrowid

    t1 = mk_task(800, 800)
    a1, a2 = mk_accrual(t1, 500, 500, 1), mk_accrual(t1, 300, 300, 2)
    p1 = mk_payment(t1, 800)
    p2 = mk_payment(t1, 100)  # второй взнос той же задачи: пропорция 62/38, остаток последнему
    t2 = mk_task(0, 0, merged_into=t1)
    p3 = mk_payment(t2, 50)  # задача объединена — части берутся из задачи-цели
    t3 = mk_task(0, 0)
    p4 = mk_payment(t3, 70)  # начислений нет — взнос остаётся без частей, код не падает
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx + 1])
    db.migrate(c)
    parts = [dict(r) for r in c.execute("SELECT * FROM fund_payment_parts ORDER BY id")]
    assert sum(p["amount"] for p in parts if p["payment_id"] == p1) == 800
    assert {(p["accrual_id"], p["amount"]) for p in parts if p["payment_id"] == p1} == {(a1, 500), (a2, 300)}
    assert {(p["accrual_id"], p["amount"]) for p in parts if p["payment_id"] == p2} == {(a1, 62), (a2, 38)}
    assert sum(p["amount"] for p in parts if p["payment_id"] == p3) == 50
    assert [p for p in parts if p["payment_id"] == p4] == []
    c.close()


# ---------------------------------------------------------------- 15. summary


def test_summary_month_refunds(client, conn):
    enable(client)
    e = expense(client, status="posted", amount=1000)
    client.post(f"/api/admin/finance/expenses/{e['id']}/refund",
                json={"amount": 400, "comment": "Вернули", "idempotency_key": key()}, headers=OWNER)
    r = client.get("/api/admin/finance", headers=OWNER)
    assert r.status_code == 200
    assert r.json()["month"]["refunds"] == 400
    assert fund.summary(conn)["month"]["refunds"] == 400
