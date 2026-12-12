"""«Финансы владельца» (11.12, ТЗ финансовой системы): доступ всех ролей ко всем маршрутам и все правила фонда.

Раздел 8 промпта: перебор таблицы маршрутов, настройки, состояние после миграции, выключенная система,
распределение, взносы/округление/повторы, аннулирование/объединение/изменение начислений, расходы всех
статусов, сверка, корректировки, аудит, экспорт (настоящий Excel), целые деньги, подкатегории."""

import asyncio
import io
import json
import re
import sqlite3
import time
import uuid
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import fund, invites, media, permissions as perms, payouts, recruiting, services as svc
from app.api import create_app
from app.auth import sign_init_data
from app.config import settings
from app.notify import Notifier

from .conftest import requisites
from .test_payouts_manual import world
from .test_rates import WEEK, did_issued

TOKEN = settings.bot_token
OWNER = {"X-Telegram-Init-Data": sign_init_data({"id": 999, "first_name": "Саня", "last_name": "Владелец",
                                                 "username": "sanya"}, TOKEN)}


def headers(tg_id, first="Иван", last="Петров", username="ivan"):
    return {"X-Telegram-Init-Data": sign_init_data({"id": tg_id, "first_name": first, "last_name": last,
                                                   "username": username}, TOKEN)}


def key():
    return str(uuid.uuid4())


class CapturingNotifier(Notifier):
    """Отправка файлов и сообщений заглушена: байты и тексты сохраняются для проверок."""

    def __init__(self, conn):
        super().__init__(None, conn)
        self.docs = []
        self.sent = []

    async def send_document(self, chat_id, data, filename, caption=None):
        self.docs.append((chat_id, filename, data))
        return True

    async def send(self, chat_id, text, markup=None, force=False, silent=False):
        self.sent.append((chat_id, text, markup))
        return True


@pytest.fixture
def notifier(conn):
    return CapturingNotifier(conn)


@pytest.fixture
def client(conn, notifier):
    return TestClient(create_app(conn, notifier))


@pytest.fixture
def owner(conn, client):
    client.get("/api/me", headers=OWNER)
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "sanya")


def enable(client):
    r = client.patch("/api/admin/finance/settings", json={"finance_enabled": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text
    return r


def manual_source(client):
    items = client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
    return next(s["id"] for s in items if s["kind"] == "manual")


def add_accrual(client, amount, place="queue", source_id=None, k=None):
    r = client.post("/api/admin/finance/accruals",
                    json={"source_id": source_id or manual_source(client), "amount": amount, "place": place,
                          "idempotency_key": k or key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()


def make_task(client, accrual_ids=None, k=None):
    r = client.post("/api/admin/finance/tasks", json={"accrual_ids": accrual_ids, "idempotency_key": k or key()},
                    headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["task"]


def pay(client, task_id, amount, k=None, comment=None):
    return client.post(f"/api/admin/finance/tasks/{task_id}/pay",
                       json={"amount": amount, "comment": comment, "idempotency_key": k or key()}, headers=OWNER)


def ops_rows(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM fund_ops ORDER BY id")]


def audit_count(conn):
    return conn.execute("SELECT COUNT(*) FROM fund_audit").fetchone()[0]


def make_role_user(conn, tg_id, role=None, grants=None, blocked=False):
    user, _ = svc.create_registration(conn, tg_id, f"user{tg_id}", "Иван", "Петров")
    svc.decide_registration(conn, user["id"], True, 999)
    if role:
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user["id"]))
    if grants is not None:
        for cap in grants:
            conn.execute("INSERT INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, ?, ?, 999)",
                         (user["id"], cap, svc.now_iso()))
    if blocked:
        conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (user["id"],))
    return svc.get_user(conn, user["id"])


# ---------------------------------------------------------------- доступ: каждый маршрут, каждая роль


def test_access_every_route_every_role(client, conn):
    make_role_user(conn, 2001, role="admin")
    make_role_user(conn, 2002, role="trainer")
    make_role_user(conn, 2003, role="instructor")
    make_role_user(conn, 2004)
    make_role_user(conn, 2005, grants=sorted(perms.GRANTABLE))  # сотрудник со всеми выдающимися грантами
    make_role_user(conn, 2006, blocked=True)
    others = [headers(2001), headers(2002), headers(2003), headers(2004), headers(2005), headers(2006), {}]
    exp = int(time.time()) + 3600
    sig = media._sig(1, exp, "fundexpense0")
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    routes = [r for r in client.app.routes
              if isinstance(r, APIRoute) and (r.path == "/api/admin/finance" or r.path.startswith("/api/admin/finance/")
                                              or r.path.startswith("/api/media/fund-expense"))]
    assert len(routes) >= 30  # ни один маршрут не должен остаться вне проверки
    checked = 0
    for route in routes:
        path = re.sub(r"\{([^}]+)\}", lambda m: "0" if m.group(1) == "index" else "1", route.path)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            kwargs = {}
            if path.startswith("/api/media/fund-expense"):
                kwargs["params"] = {"exp": exp, "sig": sig}
            if method in ("POST", "PATCH"):
                if path.endswith("/media"):
                    kwargs.update(content=jpeg, params={"idempotency_key": key()})
                else:
                    kwargs["json"] = {"idempotency_key": key()}
            if method == "DELETE":
                kwargs["params"] = {"idempotency_key": key()}
            r = client.request(method, path, headers=OWNER, **kwargs)
            assert r.status_code not in (401, 403), f"владелец не прошёл {method} {path}: {r.status_code} {r.text}"
            for h in others:
                r = client.request(method, path, headers=h, **kwargs)
                assert r.status_code in (401, 403), f"{method} {path} пустил не-владельца: {r.status_code}"
            checked += 1
    assert checked >= 35


def test_settings_visibility_and_guards(client, conn):
    make_role_user(conn, 2001, role="admin")
    admin = headers(2001)
    s = client.get("/api/admin/settings", headers=admin).json()["settings"]
    assert not any(k.startswith("finance_") for k in s)
    s = client.get("/api/admin/settings", headers=OWNER).json()["settings"]
    finance_keys = {k: v for k, v in s.items() if k.startswith("finance_")}
    assert len(finance_keys) == 13
    assert finance_keys["finance_enabled"] is False
    assert all(v is False for k, v in finance_keys.items() if k.startswith("finance_mod_"))
    assert finance_keys["finance_reserve_target"] == 0 and finance_keys["finance_big_expense"] == 0
    assert finance_keys["finance_lazy_mode"] == "withheld" and finance_keys["finance_referral_mode"] == "each"
    for h in (OWNER, admin):
        for k in ("finance_enabled", "finance_lazy_mode", "finance_referral_mode"):
            r = client.patch("/api/admin/settings", json={k: True}, headers=h)
            assert r.status_code == 422 and r.json()["code"] == "finance_settings_elsewhere"
    assert client.get("/api/admin/finance/settings", headers=admin).status_code == 403


# ---------------------------------------------------------------- состояние после миграции


def test_migration_state(conn):
    split = conn.execute("SELECT * FROM fund_split_rules ORDER BY id DESC LIMIT 1").fetchone()
    assert (split["ops_pct"], split["team_pct"], split["reserve_pct"]) == (50, 20, 30)
    assert split["created_by"] == 0
    sources = [dict(r) for r in conn.execute("SELECT * FROM fund_sources ORDER BY id")]
    assert [s["kind"] for s in sources] == ["subscription", "referral", "lazy_tax", "company_fine", "manual", "collection"]
    assert all(s["builtin"] == 1 for s in sources)
    assert sources[0]["percent"] == 20 and sources[1]["fixed_amount"] == 1500
    assert sources[2]["percent"] == 50 and sources[3]["percent"] == 50
    assert sources[4]["percent"] is None and sources[4]["fixed_amount"] is None
    assert sources[5]["title"] == "Сборы" and sources[5]["percent"] == 100  # миграция 83
    assert conn.execute("SELECT COUNT(*) FROM fund_source_rules").fetchone()[0] == 6
    assert conn.execute("SELECT COUNT(*) FROM fund_ops").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM fund_audit").fetchone()[0] == 0
    from app import fund
    assert fund.balances(conn) == {"ops": 0, "team": 0, "reserve": 0, "total": 0}
    assert fund.enabled(conn) is False


# ---------------------------------------------------------------- выключенная система


def test_disabled_system_writes_nothing_reads_real_data(client, conn):
    """Правило 4 в новой редакции (правки 11.12, 1.6): чтение всегда возвращает настоящие данные владельцу
    (enabled: false в каждом списке), изменяющие запросы при выключенной системе — 409 и ничего не пишут."""
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    expense(client, status="posted", amount=200)
    client.post("/api/admin/finance/reconciliations", json={"entered_amount": 800, "idempotency_key": key()},
                headers=OWNER)
    client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                          "idempotency_key": key()}, headers=OWNER)
    r = client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200
    counts = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in
              ("fund_accruals", "fund_tasks", "fund_payments", "fund_expenses", "fund_reconciliations",
               "fund_subcategories", "fund_ops", "fund_audit", "fund_split_rules", "fund_sources")}
    # чтение — настоящее, с enabled: false
    s = client.get("/api/admin/finance", headers=OWNER).json()
    assert s["enabled"] is False
    assert s["balances"]["total"] == 800 and len(s["recent_ops"]) == 4
    assert s["last_reconciliation"] is not None
    for path in ("/api/admin/finance/tasks", "/api/admin/finance/accruals", "/api/admin/finance/ops",
                 "/api/admin/finance/expenses", "/api/admin/finance/audit", "/api/admin/finance/reconciliations"):
        body = client.get(path, headers=OWNER).json()
        assert body["enabled"] is False and body["items"], path
        assert body["total"] >= 1, path
    assert client.get("/api/admin/finance/split", headers=OWNER).json()["current"]["ops_pct"] == 50
    assert len(client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]) == 6
    assert client.get("/api/admin/finance/subcategories", headers=OWNER).json()["items"]
    assert client.get("/api/admin/finance/settings", headers=OWNER).json()["finance_enabled"] is False
    # изменяющие — 409, ничего не пишут
    bodies = [
        ("POST", "/api/admin/finance/accruals", {"source_id": 5, "amount": 100}),
        ("POST", "/api/admin/finance/tasks", {}),
        ("POST", "/api/admin/finance/split", {"ops": 50, "team": 20, "reserve": 30}),
        ("POST", "/api/admin/finance/sources", {"title": "Свой"}),
        ("POST", "/api/admin/finance/expenses", {"title": "Х", "category": "ops", "amount": 10,
                                                 "expense_date": "2026-12-11"}),
        ("POST", "/api/admin/finance/reconciliations", {"entered_amount": 0}),
        ("POST", "/api/admin/finance/subcategories", {"category": "ops", "title": "Х"}),
        ("POST", "/api/admin/finance/export", {"kind": "ops"}),
        ("POST", f"/api/admin/finance/tasks/{t['id']}/pay", {"amount": 1}),
    ]
    for method, path, body in bodies:
        r = client.request(method, path, json={**body, "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 409 and r.json()["code"] == "finance_disabled", f"{path}: {r.status_code} {r.text}"
    for tb, n in counts.items():
        assert conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] == n, tb
    # настройки фонда работают и при выключенной системе
    r = client.patch("/api/admin/finance/settings", json={"finance_reserve_target": 50000, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["finance_reserve_target"] == 50000


def test_module_rules(client):
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_calc": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "finance_module_requires_system"
    enable(client)
    r = client.patch("/api/admin/finance/settings", json={"finance_mod_calc": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["finance_mod_calc"] is True
    # выключение системы флажки модулей не меняет
    r = client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()},
                     headers=OWNER)
    assert r.json()["finance_enabled"] is False and r.json()["finance_mod_calc"] is True
    # система и модуль одним запросом — можно (итоговое состояние включено)
    r = client.patch("/api/admin/finance/settings",
                     json={"finance_enabled": True, "finance_mod_payouts": True, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["finance_mod_payouts"] is True


# ---------------------------------------------------------------- распределение


def test_split_rules(client, conn):
    enable(client)
    r = client.post("/api/admin/finance/split", json={"ops": 50, "team": 20, "reserve": 29, "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_split"
    a = add_accrual(client, 1000)
    t = make_task(client)
    assert pay(client, t["id"], 1000).status_code == 200
    before = ops_rows(conn)
    r = client.post("/api/admin/finance/split", json={"ops": 60, "team": 10, "reserve": 30, "note": "Новая версия",
                                                      "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    assert ops_rows(conn) == before  # записанные поступления не пересчитываются
    history = client.get("/api/admin/finance/split", headers=OWNER).json()
    assert history["current"]["ops_pct"] == 60 and len(history["history"]) == 2
    a2 = add_accrual(client, 1000)
    t2 = make_task(client)
    pay(client, t2["id"], 1000)
    new_ops = ops_rows(conn)[len(before):]
    by_cat = {o["category"]: o["delta"] for o in new_ops}
    assert by_cat == {"ops": 600, "team": 100, "reserve": 300}


# ---------------------------------------------------------------- начисление → задача → взнос


def test_full_flow(client, conn):
    enable(client)
    a = add_accrual(client, 7500)["accrual"]
    assert a["status"] == "queued" and a["event_key"].startswith("manual:")
    t = make_task(client)
    assert t["status"] == "pending" and t["amount"] == 7500 and t["accruals_count"] == 1
    r = pay(client, t["id"], 7500, comment="Взнос наличными")
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "full" and task["paid"] == 7500 and task["left"] == 0
    assert task["accruals"][0]["status"] == "filled" and task["accruals"][0]["paid"] == 7500
    assert len(task["payments"]) == 1 and task["payments"][0]["amount"] == 7500
    rows = ops_rows(conn)
    assert len(rows) == 3 and all(o["kind"] == "inflow" for o in rows)
    by_cat = {o["category"]: o["delta"] for o in rows}
    assert by_cat == {"ops": 3750, "team": 1500, "reserve": 2250}
    assert sum(by_cat.values()) == 7500
    s = client.get("/api/admin/finance", headers=OWNER).json()
    assert s["balances"] == {"ops": 3750, "team": 1500, "reserve": 2250, "total": 7500}
    assert s["expected"] == {"queued": 0, "tasks": 0, "count": 0}
    assert audit_count(conn) >= 3
    assert r.json()["payment"]["split_rule_id"] == rows[0]["split_rule_id"]


def test_partial_payments(client, conn):
    enable(client)
    add_accrual(client, 7500)
    t = make_task(client)
    r = pay(client, t["id"], 5000)
    assert r.json()["task"]["status"] == "partial" and r.json()["task"]["left"] == 2500
    n = len(ops_rows(conn))
    r = pay(client, t["id"], 3000)  # больше остатка 2500
    assert r.status_code == 422 and r.json()["code"] == "too_much"
    assert len(ops_rows(conn)) == n  # ничего не изменилось
    assert client.get(f"/api/admin/finance/tasks/{t['id']}", headers=OWNER).json()["paid"] == 5000
    r = pay(client, t["id"], 2500)
    assert r.json()["task"]["status"] == "full"
    n = len(ops_rows(conn))
    r = pay(client, t["id"], 1)  # закрытая задача взносы не принимает
    assert r.status_code == 422 and r.json()["code"] == "task_closed"
    assert len(ops_rows(conn)) == n
    # два начисления покрываются по порядку, сначала старые
    add_accrual(client, 3000)
    add_accrual(client, 4500)
    t2 = make_task(client)
    assert t2["amount"] == 7500
    pay(client, t2["id"], 5000)
    acc = client.get(f"/api/admin/finance/tasks/{t2['id']}", headers=OWNER).json()["accruals"]
    assert acc[0]["paid"] == 3000 and acc[0]["status"] == "filled"
    assert acc[1]["paid"] == 2000 and acc[1]["status"] == "in_task"
    pay(client, t2["id"], 2500)
    acc = client.get(f"/api/admin/finance/tasks/{t2['id']}", headers=OWNER).json()["accruals"]
    assert acc[1]["paid"] == 4500 and acc[1]["status"] == "filled"


def test_rounding_101(client, conn):
    enable(client)
    add_accrual(client, 101)
    t = make_task(client)
    pay(client, t["id"], 101)
    by_cat = {o["category"]: o["delta"] for o in ops_rows(conn)}
    assert by_cat == {"ops": 51, "team": 20, "reserve": 30}


def test_place_task_creates_task(client):
    enable(client)
    r = add_accrual(client, 900, place="task")
    assert r["task"] is not None and r["task"]["amount"] == 900
    assert r["accrual"]["status"] == "in_task" and r["accrual"]["task_id"] == r["task"]["id"]


def test_empty_task_and_bad_accrual(client):
    enable(client)
    r = client.post("/api/admin/finance/tasks", json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "nothing"
    r = client.post("/api/admin/finance/accruals", json={"source_id": 1, "amount": 100, "idempotency_key": key()},
                    headers=OWNER)  # subscription — автоматический источник, не ручной
    assert r.status_code == 422 and r.json()["code"] == "bad_source"
    r = client.post("/api/admin/finance/accruals",
                    json={"source_id": manual_source(client), "amount": 0, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422


# ---------------------------------------------------------------- защита от повторов


def test_idempotency(client, conn):
    enable(client)
    k = key()
    a1 = add_accrual(client, 1000, k=k)
    a2 = add_accrual(client, 1000, k=k)
    assert a1["accrual"]["id"] == a2["accrual"]["id"]
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals").fetchone()[0] == 1
    t = make_task(client)
    k = key()
    r1 = pay(client, t["id"], 1000, k=k)
    n_ops, n_pay, n_audit = len(ops_rows(conn)), len(r1.json()["task"]["payments"]), audit_count(conn)
    r2 = pay(client, t["id"], 1000, k=k)
    assert r2.status_code == 200
    assert r2.json()["task"]["paid"] == r1.json()["task"]["paid"] == 1000
    assert len(ops_rows(conn)) == n_ops and audit_count(conn) == n_audit
    assert len(r2.json()["task"]["payments"]) == n_pay
    # другой ключ — новое действие (вторая задача с тем же начислением невозможна, берём новое начисление)
    add_accrual(client, 500)
    t2 = make_task(client)
    assert pay(client, t2["id"], 500, k=key()).json()["task"]["paid"] == 500
    # проведение расхода и корректировка
    r = client.post("/api/admin/finance/expenses", json={"title": "Х", "category": "ops", "amount": 100,
                                                         "expense_date": "2026-12-11", "status": "draft",
                                                         "idempotency_key": key()}, headers=OWNER)
    eid = r.json()["expense"]["id"]
    k = key()
    n = len(ops_rows(conn))
    client.post(f"/api/admin/finance/expenses/{eid}/post", json={"idempotency_key": k}, headers=OWNER)
    client.post(f"/api/admin/finance/expenses/{eid}/post", json={"idempotency_key": k}, headers=OWNER)
    assert len(ops_rows(conn)) == n + 1  # повторное проведение тем же ключом ничего не добавило
    op_id = ops_rows(conn)[-1]["id"]
    kc = key()
    r1 = client.post(f"/api/admin/finance/ops/{op_id}/correct", json={"delta": 5, "comment": "Повтор", "idempotency_key": kc},
                     headers=OWNER)
    r2 = client.post(f"/api/admin/finance/ops/{op_id}/correct", json={"delta": 5, "comment": "Повтор", "idempotency_key": kc},
                     headers=OWNER)
    assert r1.json()["op"]["id"] == r2.json()["op"]["id"]
    assert len(ops_rows(conn)) == n + 2  # проведение + одна корректировка, повтор её не удвоил


# ---------------------------------------------------------------- аннулирование и объединение задач


def test_task_annul(client, conn):
    enable(client)
    add_accrual(client, 1000)
    t1 = make_task(client)
    r = client.post(f"/api/admin/finance/tasks/{t1['id']}/annul", json={"reason": "Не договорились", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 200
    assert r.json()["task"]["status"] == "annulled" and r.json()["task"]["closed_at"]
    assert r.json()["task"]["accruals"][0]["status"] == "void"
    assert r.json()["task"]["accruals"][0]["void_reason"] == "Не договорились"
    # частично внесённая — adjusted, внесённое целое
    add_accrual(client, 2000)
    t2 = make_task(client)
    pay(client, t2["id"], 500)
    bal_before = client.get("/api/admin/finance", headers=OWNER).json()["balances"]
    r = client.post(f"/api/admin/finance/tasks/{t2['id']}/annul", json={"reason": "Отмена", "idempotency_key": key()},
                    headers=OWNER)
    assert r.json()["task"]["status"] == "adjusted"
    a = r.json()["task"]["accruals"][0]
    assert a["status"] == "void" and a["paid"] == 500
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"] == bal_before
    # без причины — нельзя
    add_accrual(client, 100)
    t3 = make_task(client)
    r = client.post(f"/api/admin/finance/tasks/{t3['id']}/annul", json={"reason": "", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "reason_required"


def test_merge(client, conn):
    enable(client)
    ids = []
    for amount in (100, 200, 300):
        add_accrual(client, amount)
        ids.append(make_task(client)["id"])
    r = client.post("/api/admin/finance/tasks/merge", json={"task_ids": ids, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    new = r.json()["task"]
    assert new["amount"] == 600 and new["accruals_count"] == 3
    assert new["detail"][0]["amount"] == 600 and new["detail"][0]["count"] == 3
    for i in ids:
        old = client.get(f"/api/admin/finance/tasks/{i}", headers=OWNER).json()
        assert old["status"] == "annulled" and old["merged_into"] == new["id"]
        assert any(f"Объединена в задачу № {new['id']}" in h["text"] for h in old["history"])
    # задача со взносом — нельзя
    add_accrual(client, 400)
    t_paid = make_task(client)
    pay(client, t_paid["id"], 100)
    add_accrual(client, 50)
    t_free = make_task(client)
    r = client.post("/api/admin/finance/tasks/merge", json={"task_ids": [t_paid["id"], t_free["id"]],
                                                           "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "has_payments"
    r = client.post("/api/admin/finance/tasks/merge", json={"task_ids": [t_free["id"]], "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_tasks"


def test_adjust_accrual(client, conn):
    enable(client)
    a = add_accrual(client, 1000)["accrual"]
    r = client.post(f"/api/admin/finance/accruals/{a['id']}/adjust",
                    json={"amount": 1500, "reason": "Договорились на больше", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["accrual"]["amount"] == 1500
    assert len(r.json()["accrual"]["changes"]) == 1
    assert r.json()["accrual"]["changes"][0]["old_amount"] == 1000
    # в задаче после частичного взноса
    a2 = add_accrual(client, 2000)["accrual"]
    t = make_task(client, accrual_ids=[a2["id"]])
    pay(client, t["id"], 500)
    aid = t["accruals"][0]["id"]
    r = client.post(f"/api/admin/finance/accruals/{aid}/adjust", json={"amount": 400, "reason": "Меньше",
                                                                      "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "below_paid"
    r = client.post(f"/api/admin/finance/accruals/{aid}/adjust", json={"amount": 2500, "reason": "Больше",
                                                                      "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    assert r.json()["task"]["amount"] == 2500  # сумма задачи пересчитана
    assert any("2500" in h["text"] for h in r.json()["task"]["history"])
    assert conn.execute("SELECT COUNT(*) FROM fund_accrual_changes WHERE accrual_id = ?", (aid,)).fetchone()[0] == 1


# ---------------------------------------------------------------- расходы


def expense(client, **kw):
    body = {"title": "Реклама", "category": "ops", "amount": 1000, "expense_date": "2026-12-11",
            "idempotency_key": key(), **kw}
    r = client.post("/api/admin/finance/expenses", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["expense"]


def test_expenses_lifecycle(client, conn):
    enable(client)
    e = expense(client, status="draft")
    assert ops_rows(conn) == []  # черновик журнал не трогает
    r = client.patch(f"/api/admin/finance/expenses/{e['id']}", json={"amount": 1200, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["expense"]["amount"] == 1200
    assert ops_rows(conn) == []
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/post", json={"idempotency_key": key()}, headers=OWNER)
    assert r.json()["expense"]["status"] == "posted"
    assert ops_rows(conn)[-1]["delta"] == -1200
    bal = client.get("/api/admin/finance", headers=OWNER).json()["balances"]
    assert bal["ops"] == -1200
    # у проведённого сумма не правится, название — можно
    r = client.patch(f"/api/admin/finance/expenses/{e['id']}", json={"amount": 500, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "posted_locked"
    r = client.patch(f"/api/admin/finance/expenses/{e['id']}", json={"title": "Реклама VK", "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200 and r.json()["expense"]["title"] == "Реклама VK"
    # возвраты
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/refund", json={"amount": 400, "comment": "Вернули часть",
                                                                          "idempotency_key": key()}, headers=OWNER)
    assert r.json()["expense"]["status"] == "partial_refund" and r.json()["expense"]["refunded"] == 400
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/refund", json={"amount": 900, "idempotency_key": key()},
                    headers=OWNER)  # больше остатка 800
    assert r.status_code == 422 and r.json()["code"] == "too_much"
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/refund", json={"amount": 800, "idempotency_key": key()},
                    headers=OWNER)
    assert r.json()["expense"]["status"] == "refunded"
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/refund", json={"amount": 1, "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "not_posted"
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["ops"] == 0
    # запланированный баланс не меняет
    e2 = expense(client, status="planned", amount=700)
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["ops"] == 0
    # аннулирование проведённого возвращает расчётный остаток
    e3 = expense(client, status="posted", amount=1000)
    client.post(f"/api/admin/finance/expenses/{e3['id']}/refund", json={"amount": 300, "idempotency_key": key()},
                headers=OWNER)
    bal_before = client.get("/api/admin/finance", headers=OWNER).json()["balances"]["ops"]
    r = client.post(f"/api/admin/finance/expenses/{e3['id']}/annul", json={"reason": "Ошибка учёта", "idempotency_key": key()},
                    headers=OWNER)
    assert r.json()["expense"]["status"] == "annulled"
    annul_row = ops_rows(conn)[-1]
    assert annul_row["kind"] == "annul" and annul_row["delta"] == 700
    assert "Учётная отмена" in annul_row["comment"]
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["ops"] == bal_before + 700
    # восстановление
    r = client.post(f"/api/admin/finance/expenses/{e3['id']}/restore", json={"idempotency_key": key()}, headers=OWNER)
    assert r.json()["expense"]["status"] == "partial_refund"
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["ops"] == bal_before
    # скрытие оставляет аудит
    n = audit_count(conn)
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/hide", json={"hidden": True, "idempotency_key": key()},
                    headers=OWNER)
    assert r.json()["expense"]["hidden"] == 1
    assert audit_count(conn) == n + 1
    items = client.get("/api/admin/finance/expenses?hidden=true", headers=OWNER).json()["items"]
    assert [x["id"] for x in items] == [e["id"]]
    # аннулирование черновика — без журнальной строки
    e4 = expense(client, status="draft")
    n_ops = len(ops_rows(conn))
    client.post(f"/api/admin/finance/expenses/{e4['id']}/annul", json={"reason": "Не нужен", "idempotency_key": key()},
                headers=OWNER)
    assert len(ops_rows(conn)) == n_ops


def test_expense_filters_and_big(client, conn):
    enable(client)
    client.patch("/api/admin/finance/settings", json={"finance_big_expense": 5000, "idempotency_key": key()},
                 headers=OWNER)
    sub = client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                                "idempotency_key": key()}, headers=OWNER).json()["subcategory"]
    e1 = expense(client, title="Большая закупка", amount=6000, subcategory_id=sub["id"])
    e2 = expense(client, title="Мелочь", amount=100, category="team")
    assert e1["big"] is True and e2["big"] is False
    items = client.get("/api/admin/finance/expenses?q=закупка", headers=OWNER).json()["items"]
    assert [x["id"] for x in items] == [e1["id"]]
    items = client.get("/api/admin/finance/expenses?category=team", headers=OWNER).json()["items"]
    assert [x["id"] for x in items] == [e2["id"]]
    items = client.get(f"/api/admin/finance/expenses?subcategory_id={sub['id']}", headers=OWNER).json()["items"]
    assert [x["id"] for x in items] == [e1["id"]]
    sums = client.get("/api/admin/finance/expenses", headers=OWNER).json()["sums"]
    assert sums["draft"]["count"] == 2 and sums["draft"]["amount"] == 6100
    items = client.get("/api/admin/finance/expenses?from=2026-12-12", headers=OWNER).json()["items"]
    assert items == []


def test_expense_media(client, conn, notifier):
    enable(client)
    e = expense(client, status="draft")
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}", content=jpeg,
                    headers={**OWNER, "Content-Type": "image/jpeg"})
    assert r.status_code == 200, r.text
    urls = r.json()["expense"]["media"]
    assert len(urls) == 1 and urls[0].startswith("/api/media/fund-expense/")
    r = client.get(urls[0], headers=OWNER)
    assert r.status_code == 200 and r.content == jpeg
    # не-владелец не получает фото даже по подписанной ссылке
    make_role_user(conn, 2001, role="admin")
    assert client.get(urls[0], headers=headers(2001)).status_code == 403
    # добавить и убрать фото можно только у черновика/запланированного (правки 1.10)
    r = client.delete(f"/api/admin/finance/expenses/{e['id']}/media/0?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 200 and r.json()["expense"]["media"] == []
    client.post(f"/api/admin/finance/expenses/{e['id']}/post", json={"idempotency_key": key()}, headers=OWNER)
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}", content=jpeg,
                    headers={**OWNER, "Content-Type": "image/jpeg"})
    assert r.status_code == 422 and r.json()["code"] == "posted_media_locked"
    r = client.delete(f"/api/admin/finance/expenses/{e['id']}/media/0?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "posted_media_locked"


# ---------------------------------------------------------------- сверка и корректировки


def test_reconciliation(client, conn):
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    bal = client.get("/api/admin/finance", headers=OWNER).json()["balances"]["total"]
    r = client.post("/api/admin/finance/reconciliations", json={"entered_amount": bal + 50, "comment": "Нашёл 50 ₽",
                                                                "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    rec = r.json()["reconciliation"]
    assert rec["calculated_amount"] == bal and rec["entered_amount"] == bal + 50 and rec["difference"] == 50
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["total"] == bal
    assert client.get("/api/admin/finance", headers=OWNER).json()["last_reconciliation"]["id"] == rec["id"]


def test_correction(client, conn):
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    op_id = ops_rows(conn)[0]["id"]
    r = client.post(f"/api/admin/finance/ops/{op_id}/correct", json={"delta": 100, "comment": "", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "comment_required"
    r = client.post(f"/api/admin/finance/ops/{op_id}/correct", json={"delta": 0, "comment": "Ноль", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_delta"
    bal = client.get("/api/admin/finance", headers=OWNER).json()["balances"]["total"]
    r = client.post(f"/api/admin/finance/ops/{op_id}/correct",
                    json={"delta": -100, "comment": "Ошибка учёта", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    assert r.json()["op"]["kind"] == "correction" and r.json()["op"]["corrects_id"] == op_id
    assert client.get("/api/admin/finance", headers=OWNER).json()["balances"]["total"] == bal - 100
    assert audit_count(conn) >= 4


# ---------------------------------------------------------------- журнал и аудит


def test_ops_filters_and_sums(client, conn):
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    expense(client, status="posted", amount=200, category="team")
    r = client.get("/api/admin/finance/ops?kind=inflow", headers=OWNER).json()
    assert r["total"] == 3 and all(o["kind"] == "inflow" for o in r["items"])
    # суммы — по всем строкам журнала, а не по странице (взнос 1000: 500/200/300, расход 200 из team)
    assert r["sums"] == {"ops": 500, "team": 0, "reserve": 300, "total": 800}
    r = client.get("/api/admin/finance/ops?category=team&limit=1", headers=OWNER).json()
    assert r["total"] == 2 and len(r["items"]) == 1 and r["sums"]["total"] == 800
    r = client.get(f"/api/admin/finance/ops?task_id={t['id']}", headers=OWNER).json()
    assert r["total"] == 3
    assert client.get("/api/admin/finance/ops?from=2030-01-01", headers=OWNER).json()["total"] == 0
    page = client.get("/api/admin/finance/ops?limit=1&offset=1", headers=OWNER).json()
    assert len(page["items"]) == 1


def test_audit_append_only(client, conn):
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    e = expense(client, status="posted")
    client.post(f"/api/admin/finance/expenses/{e['id']}/hide", json={"hidden": True, "idempotency_key": key()},
                headers=OWNER)
    client.post(f"/api/admin/finance/expenses/{e['id']}/annul", json={"reason": "Скрыли и отменили", "idempotency_key": key()},
                headers=OWNER)
    rows = [dict(r) for r in conn.execute("SELECT * FROM fund_audit ORDER BY id")]
    assert len(rows) >= 6
    ids = [r["id"] for r in rows]
    # фильтры работают
    r = client.get("/api/admin/finance/audit?entity=expense", headers=OWNER).json()
    assert r["total"] >= 3 and all(a["entity"] == "expense" for a in r["items"])
    r = client.get(f"/api/admin/finance/audit?entity=expense&entity_id={e['id']}", headers=OWNER).json()
    assert all(a["entity_id"] == e["id"] for a in r["items"])
    r = client.get("/api/admin/finance/audit?action=expense_hidden", headers=OWNER).json()
    assert r["total"] == 1
    # ни один маршрут не меняет и не удаляет строки аудита: после всех действий те же id на месте
    assert [dict(r)["id"] for r in conn.execute("SELECT * FROM fund_audit ORDER BY id")] == ids
    assert not any(r.path.startswith("/api/admin/finance/audit") and "DELETE" in r.methods
                   for r in client.app.routes if isinstance(r, APIRoute))


# ---------------------------------------------------------------- экспорт


def test_export_real_xlsx(client, conn, notifier):
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 1000)
    expense(client, status="posted", amount=200)
    client.post("/api/admin/finance/reconciliations", json={"entered_amount": 800, "idempotency_key": key()},
                headers=OWNER)
    for kind in ("ops", "expenses", "tasks", "audit"):
        r = client.post("/api/admin/finance/export", json={"kind": kind, "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 200 and r.json() == {"ok": True}, r.text
    assert len(notifier.docs) == 4
    for chat_id, filename, data in notifier.docs:
        assert chat_id == 999 and filename.startswith("fund_") and filename.endswith(".xlsx")
        wb = load_workbook(io.BytesIO(data))  # настоящий Excel, не заглушка
        assert wb.sheetnames
    wb = load_workbook(io.BytesIO(notifier.docs[0][2]))
    assert wb["Журнал фонда"].max_row >= 4  # 3 взноса + итоги
    # период и повторный ключ
    r = client.post("/api/admin/finance/export", json={"kind": "ops", "from": "2026-12-01", "to": "2026-12-31",
                                                       "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    k = key()
    client.post("/api/admin/finance/export", json={"kind": "tasks", "idempotency_key": k}, headers=OWNER)
    n = len(notifier.docs)
    client.post("/api/admin/finance/export", json={"kind": "tasks", "idempotency_key": k}, headers=OWNER)
    assert len(notifier.docs) == n
    r = client.post("/api/admin/finance/export", json={"kind": "nope", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_kind"


# ---------------------------------------------------------------- целые деньги


def test_integer_money_everywhere(client, conn):
    enable(client)
    add_accrual(client, 101)
    t = make_task(client)
    pay(client, t["id"], 101)
    expense(client, status="posted", amount=33)
    client.post("/api/admin/finance/reconciliations", json={"entered_amount": 100, "idempotency_key": key()},
                headers=OWNER)

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        else:
            assert not isinstance(v, float), f"дробное число в ответе: {v}"

    for path in ("/api/admin/finance", "/api/admin/finance/tasks", "/api/admin/finance/accruals",
                 "/api/admin/finance/ops", "/api/admin/finance/expenses", "/api/admin/finance/reconciliations",
                 f"/api/admin/finance/tasks/{t['id']}"):
        walk(client.get(path, headers=OWNER).json())
    for table, col in (("fund_ops", "delta"), ("fund_accruals", "amount"), ("fund_tasks", "amount"),
                       ("fund_expenses", "amount"), ("fund_payments", "amount")):
        for r in conn.execute(f"SELECT {col} FROM {table}"):
            assert isinstance(r[0], int)


# ---------------------------------------------------------------- подкатегории и источники


def test_subcategories(client, conn):
    enable(client)
    r = client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                              "idempotency_key": key()}, headers=OWNER)
    sub = r.json()["subcategory"]
    e = expense(client, subcategory_id=sub["id"])
    assert e["subcategory"] == "Реклама"
    r = client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                              "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "duplicate"
    r = client.patch(f"/api/admin/finance/subcategories/{sub['id']}", json={"title": "Продвижение",
                                                                           "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    r = client.delete(f"/api/admin/finance/subcategories/{sub['id']}?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 200 and r.json()["subcategory"]["archived"] == 1
    # у расхода остаётся название даже после архива подкатегории
    e = client.get(f"/api/admin/finance/expenses/{e['id']}", headers=OWNER).json()
    assert e["subcategory"] == "Продвижение"
    # архивная подкатегория не подходит новому расходу
    r = client.post("/api/admin/finance/expenses", json={"title": "Х", "category": "ops", "amount": 10,
                                                         "expense_date": "2026-12-11", "subcategory_id": sub["id"],
                                                         "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_subcategory"


def test_sources(client, conn):
    enable(client)
    items = client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
    by_kind = {s["kind"]: s for s in items}
    # встроенному — только то, что у него есть
    r = client.patch(f"/api/admin/finance/sources/{by_kind['subscription']['id']}",
                     json={"percent": 25, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["source"]["percent"] == 25
    rules = client.get("/api/admin/finance/sources", headers=OWNER).json()["rules"]
    assert rules[0]["source_id"] == by_kind["subscription"]["id"] and rules[0]["percent"] == 25
    r = client.patch(f"/api/admin/finance/sources/{by_kind['manual']['id']}",
                     json={"percent": 10, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_field"
    r = client.patch(f"/api/admin/finance/sources/{by_kind['manual']['id']}",
                     json={"title": "Ручное внесение", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    r = client.patch(f"/api/admin/finance/sources/{by_kind['referral']['id']}",
                     json={"fixed_amount": 2000, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["source"]["fixed_amount"] == 2000
    # свой источник: создать, использовать, архив
    r = client.post("/api/admin/finance/sources", json={"title": "Донаты", "idempotency_key": key()}, headers=OWNER)
    custom = r.json()["source"]
    assert custom["kind"] == "custom" and custom["builtin"] == 0
    r = client.delete(f"/api/admin/finance/sources/{custom['id']}?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 200 and r.json()["source"]["archived"] == 1
    r = client.post("/api/admin/finance/sources", json={"title": "Донаты 2", "idempotency_key": key()}, headers=OWNER)
    custom2 = r.json()["source"]
    add_accrual(client, 100, source_id=custom2["id"])
    r = client.delete(f"/api/admin/finance/sources/{custom2['id']}?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 409 and r.json()["code"] == "in_use"
    r = client.delete(f"/api/admin/finance/sources/{by_kind['manual']['id']}?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "builtin_source"


def test_void_queued_accrual(client, conn):
    enable(client)
    a = add_accrual(client, 700)["accrual"]
    r = client.post(f"/api/admin/finance/accruals/{a['id']}/void", json={"reason": "Не актуально", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 200 and r.json()["accrual"]["status"] == "void"
    add_accrual(client, 800)
    t = make_task(client)
    aid = t["accruals"][0]["id"]
    r = client.post(f"/api/admin/finance/accruals/{aid}/void", json={"reason": "В задаче", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "not_queued"


# ---------------------------------------------------------------- правки после проверки (11.12)


def rich_setup(client, conn):
    """Включённая система с данными для тестов правок: очередь, задача с частичным взносом, расход, источники."""
    enable(client)
    items = client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
    by_kind = {s["kind"]: s["id"] for s in items}
    a = add_accrual(client, 1000)["accrual"]
    t = make_task(client)
    pay(client, t["id"], 400)  # partial, остаток 600
    e = expense(client, status="draft", amount=100)
    sub = client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                                "idempotency_key": key()}, headers=OWNER).json()["subcategory"]
    custom = client.post("/api/admin/finance/sources", json={"title": "Свой источник", "idempotency_key": key()},
                         headers=OWNER).json()["source"]
    op_id = conn.execute("SELECT id FROM fund_ops ORDER BY id LIMIT 1").fetchone()[0]
    a2 = add_accrual(client, 60)["accrual"]
    t2 = make_task(client, accrual_ids=[a2["id"]])
    a3 = add_accrual(client, 70)["accrual"]
    t3 = make_task(client, accrual_ids=[a3["id"]])
    return {"by_kind": by_kind, "accrual": a, "task": t, "expense": e, "sub": sub, "custom": custom, "op": op_id,
            "t2": t2["id"], "t3": t3["id"]}


def test_adjust_closes_task_when_paid_covers(client, conn):
    """1.1: задача 1000 → взнос 400 (partial) → начисление 1000→400: задача full, closed_at, left 0,
    взнос больше не принимается (task_closed), начисление filled; история и аудит закрытия."""
    enable(client)
    a = add_accrual(client, 1000)["accrual"]
    t = make_task(client)
    pay(client, t["id"], 400)
    assert client.get(f"/api/admin/finance/tasks/{t['id']}", headers=OWNER).json()["status"] == "partial"
    r = client.post(f"/api/admin/finance/accruals/{a['id']}/adjust",
                    json={"amount": 400, "reason": "Договорились на 400", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "full" and task["closed_at"] and task["left"] == 0
    assert r.json()["accrual"]["status"] == "filled" and r.json()["accrual"]["left"] == 0
    assert any("Сумма изменилась, внесено всё — задача закрыта" in h["text"] for h in task["history"])
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'task_closed_by_adjust' AND entity_id = ?",
                        (t["id"],)).fetchone()
    r = pay(client, t["id"], 1)
    assert r.status_code == 422 and r.json()["code"] == "task_closed"


def test_annul_keeps_fully_paid_accruals(client, conn):
    """1.1: аннулирование задачи — полностью внесённое начисление остаётся filled, частично внесённое — void
    с сохранённым paid; задача adjusted."""
    enable(client)
    add_accrual(client, 1000)
    add_accrual(client, 2000)
    t = make_task(client)
    pay(client, t["id"], 1500)  # первое покрыто целиком (1000), второе частично (500)
    r = client.post(f"/api/admin/finance/tasks/{t['id']}/annul", json={"reason": "Отмена", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["status"] == "adjusted" and task["left"] == 0
    first, second = task["accruals"]
    assert first["status"] == "filled" and first["paid"] == 1000
    assert second["status"] == "void" and second["paid"] == 500
    # задача без невнесённой части — уже full, аннулирование отвечает task_closed
    add_accrual(client, 300)
    t2 = make_task(client)
    pay(client, t2["id"], 300)
    r = client.post(f"/api/admin/finance/tasks/{t2['id']}/annul", json={"reason": "Отмена", "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "task_closed"


def mutating_requests(client, conn, s):
    """Все изменяющие маршруты фонда с валидными телами (ключ подставляется вызывающим)."""
    t, e, a = s["task"]["id"], s["expense"]["id"], s["accrual"]["id"]
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    return [
        ("PATCH", "/api/admin/finance/settings", {"finance_reserve_target": 1}, {}),
        ("POST", "/api/admin/finance/sources", {"title": "Ещё"}, {}),
        ("PATCH", f"/api/admin/finance/sources/{s['by_kind']['manual']}", {"title": "Новое имя"}, {}),
        ("DELETE", f"/api/admin/finance/sources/{s['custom']['id']}", None, {}),
        ("POST", "/api/admin/finance/split", {"ops": 50, "team": 20, "reserve": 30}, {}),
        ("POST", "/api/admin/finance/accruals", {"source_id": s["by_kind"]["manual"], "amount": 10}, {}),
        ("POST", "/api/admin/finance/tasks", {}, {}),
        ("POST", f"/api/admin/finance/tasks/{t}/pay", {"amount": 1}, {}),
        ("POST", f"/api/admin/finance/tasks/{t}/annul", {"reason": "Причина"}, {}),
        ("POST", "/api/admin/finance/tasks/merge", {"task_ids": [s["t2"], s["t3"]]}, {}),
        ("POST", f"/api/admin/finance/accruals/{a}/void", {"reason": "Причина"}, {}),
        ("POST", f"/api/admin/finance/accruals/{a}/adjust", {"amount": 900, "reason": "Причина"}, {}),
        ("POST", f"/api/admin/finance/ops/{s['op']}/correct", {"delta": 5, "comment": "Комментарий"}, {}),
        ("POST", "/api/admin/finance/expenses", {"title": "Х", "category": "ops", "amount": 10,
                                                 "expense_date": "2026-12-11"}, {}),
        ("PATCH", f"/api/admin/finance/expenses/{e}", {"title": "Новое"}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/post", {}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/annul", {"reason": "Причина"}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/restore", {}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/refund", {"amount": 1}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/hide", {"hidden": True}, {}),
        ("POST", f"/api/admin/finance/expenses/{e}/media", None,
         {"content": jpeg, "headers": {"Content-Type": "image/jpeg"}}),
        ("DELETE", f"/api/admin/finance/expenses/{e}/media/0", None, {}),
        ("POST", "/api/admin/finance/subcategories", {"category": "team", "title": "Подкат"}, {}),
        ("PATCH", f"/api/admin/finance/subcategories/{s['sub']['id']}", {"title": "Новое имя"}, {}),
        ("DELETE", f"/api/admin/finance/subcategories/{s['sub']['id']}", None, {}),
        ("POST", "/api/admin/finance/reconciliations", {"entered_amount": 0}, {}),
        ("POST", "/api/admin/finance/export", {"kind": "ops"}, {}),
    ]


def test_key_reused_by_other_action_is_409(client, conn):
    """1.2: ключ, занятый другим действием фонда или чужого модуля, — 409 idempotency_key_reused,
    таблицы не меняются; ни один маршрут не отвечает 500."""
    s = rich_setup(client, conn)
    k_accrual = key()
    add_accrual(client, 50, k=k_accrual)  # ключ занят FUND_ACCRUAL_CREATED
    k_pay = key()
    pay(client, s["task"]["id"], 100, k=k_pay)  # ключ занят FUND_TASK_PAID
    k_foreign = key()
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "sanya")
    svc.log_event(conn, user_id=owner["id"], actor_id=999, event_type="PAYOUT_COMMITTED", key=k_foreign,
                  new={"batch": 1})  # ключ чужого модуля (выплата)
    tables = ("fund_accruals", "fund_tasks", "fund_payments", "fund_ops", "fund_expenses", "fund_audit",
              "fund_subcategories", "fund_sources", "fund_reconciliations", "fund_split_rules", "fund_source_rules")
    before = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in tables}
    media_before = conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (s["expense"]["id"],)).fetchone()[0]
    for foreign in (k_accrual, k_foreign):
        for method, path, body, extra in mutating_requests(client, conn, s):
            k = k_pay if (foreign == k_accrual and (method, path) == ("POST", "/api/admin/finance/accruals")) \
                else foreign
            kwargs = dict(extra)
            h = {**OWNER, **kwargs.pop("headers", {})}
            if body is not None:
                kwargs["json"] = {**body, "idempotency_key": k}
            else:
                params = dict(kwargs.get("params", {}))
                params["idempotency_key"] = k
                kwargs["params"] = params
            r = client.request(method, path, headers=h, **kwargs)
            assert r.status_code == 409 and r.json()["code"] == "idempotency_key_reused", \
                f"{method} {path}: {r.status_code} {r.text[:120]}"
    after = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in tables}
    assert after == before
    assert conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (s["expense"]["id"],)).fetchone()[0] == media_before
    # повтор своего ключа — по-прежнему тот же результат без новых строк
    n = conn.execute("SELECT COUNT(*) FROM fund_accruals").fetchone()[0]
    r = client.post("/api/admin/finance/accruals", json={"source_id": s["by_kind"]["manual"], "amount": 50,
                                                         "idempotency_key": k_accrual}, headers=OWNER)
    assert r.status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals").fetchone()[0] == n


def test_export_writes_audit(client, conn, notifier):
    """1.3: каждая из четырёх выгрузок — +1 строка аудита export с видом и периодом."""
    enable(client)
    add_accrual(client, 100)
    t = make_task(client)
    pay(client, t["id"], 100)
    for kind in ("ops", "expenses", "tasks", "audit"):
        n = conn.execute("SELECT COUNT(*) FROM fund_audit WHERE action = 'export'").fetchone()[0]
        r = client.post("/api/admin/finance/export",
                        json={"kind": kind, "from": "2026-12-01", "to": "2026-12-31", "idempotency_key": key()},
                        headers=OWNER)
        assert r.status_code == 200 and r.json() == {"ok": True}
        row = conn.execute("SELECT * FROM fund_audit WHERE action = 'export' ORDER BY id DESC LIMIT 1").fetchone()
        assert conn.execute("SELECT COUNT(*) FROM fund_audit WHERE action = 'export'").fetchone()[0] == n + 1
        assert row["entity"] == "export"
        assert json.loads(row["new_value"]) == {"kind": kind, "from": "2026-12-01", "to": "2026-12-31"}
    assert len(notifier.docs) == 4


def test_strict_int_money_fields(client, conn):
    """1.4: true, "5", 1.0 и JSON 1e3 на каждом денежном поле каждого изменяющего маршрута — 422 до fund.py."""
    s = rich_setup(client, conn)
    t, e, a = s["task"]["id"], s["expense"]["id"], s["accrual"]["id"]
    cases = [
        ("POST", "/api/admin/finance/split", {"ops": 50, "team": 20, "reserve": 30}, ("ops", "team", "reserve")),
        ("PATCH", f"/api/admin/finance/sources/{s['by_kind']['subscription']}", {}, ("percent",)),
        ("PATCH", f"/api/admin/finance/sources/{s['by_kind']['referral']}", {}, ("fixed_amount",)),
        ("POST", "/api/admin/finance/accruals", {"source_id": s["by_kind"]["manual"]}, ("amount",)),
        ("POST", f"/api/admin/finance/tasks/{t}/pay", {}, ("amount",)),
        ("POST", f"/api/admin/finance/accruals/{a}/adjust", {"reason": "Причина"}, ("amount",)),
        ("POST", f"/api/admin/finance/ops/{s['op']}/correct", {"comment": "Комментарий"}, ("delta",)),
        ("POST", "/api/admin/finance/expenses", {"title": "Х", "category": "ops", "expense_date": "2026-12-11"},
         ("amount",)),
        ("PATCH", f"/api/admin/finance/expenses/{e}", {}, ("amount",)),
        ("POST", f"/api/admin/finance/expenses/{e}/refund", {}, ("amount",)),
        ("POST", "/api/admin/finance/reconciliations", {}, ("entered_amount",)),
    ]
    tables = ("fund_accruals", "fund_tasks", "fund_payments", "fund_ops", "fund_expenses", "fund_audit",
              "fund_split_rules", "fund_source_rules", "fund_reconciliations")
    before = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in tables}
    for method, path, base, fields in cases:
        for field in fields:
            for bad in (True, "5", 1.0, 1000.0):  # 1000.0 сериализуется как 1e3-подобное дробное
                r = client.request(method, path, json={**base, field: bad, "idempotency_key": key()}, headers=OWNER)
                assert r.status_code == 422, f"{method} {path} {field}={bad!r}: {r.status_code}"
    after = {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in tables}
    assert after == before
    # JSON 1e3 буквально — тоже дробное и тоже 422
    r = client.post(f"/api/admin/finance/tasks/{t}/pay", content='{"amount": 1e3, "idempotency_key": "' + key() + '"}',
                    headers={**OWNER, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_finance_grant_in_db_is_ignored(client, conn):
    """1.5: строка finance в user_grants, вставленная напрямую в базу, не открывает финансы не-владельцу."""
    admin = make_role_user(conn, 2001, role="admin")
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, 'finance', ?, 999)",
                 (admin["id"], svc.now_iso()))
    h = headers(2001)
    for route in [r for r in client.app.routes if isinstance(r, APIRoute)
                  and (r.path == "/api/admin/finance" or r.path.startswith("/api/admin/finance/"))]:
        path = re.sub(r"\{([^}]+)\}", lambda m: "0" if m.group(1) == "index" else "1", route.path)
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            kwargs = {"json": {"idempotency_key": key()}} if method in ("POST", "PATCH") else {}
            if method == "DELETE":
                kwargs = {"params": {"idempotency_key": key()}}
            r = client.request(method, path, headers=h, **kwargs)
            assert r.status_code == 403, f"{method} {path}: {r.status_code}"
    assert client.get("/api/admin/finance", headers=OWNER).status_code == 200


def test_lists_pagination_and_open_filter(client, conn):
    """1.7: limit по умолчанию 50, максимум 200, offset, total по фильтру; status=open — только открытые;
    в сводке open_tasks — первые 5 открытых, старые сначала."""
    enable(client)
    stamp = svc.now_iso()
    conn.executemany("INSERT INTO fund_tasks (status, amount, paid, created_at, updated_at, history) "
                     "VALUES ('pending', 100, 0, ?, ?, '[]')", [(stamp, stamp)] * 250)
    conn.execute("INSERT INTO fund_tasks (status, amount, paid, created_at, updated_at, closed_at, history) "
                 "VALUES ('full', 100, 100, ?, ?, ?, '[]')", (stamp, stamp, stamp))
    r = client.get("/api/admin/finance/tasks", headers=OWNER).json()
    assert len(r["items"]) == 50 and r["total"] == 251 and r["enabled"] is True
    r = client.get("/api/admin/finance/tasks?limit=200", headers=OWNER).json()
    assert len(r["items"]) == 200 and r["total"] == 251
    r = client.get("/api/admin/finance/tasks?limit=200&offset=200", headers=OWNER).json()
    assert len(r["items"]) == 51
    r = client.get("/api/admin/finance/tasks?limit=1000", headers=OWNER).json()
    assert len(r["items"]) == 200  # лимит обрезается до 200
    r = client.get("/api/admin/finance/tasks?status=open", headers=OWNER).json()
    assert r["total"] == 250 and all(t["status"] in ("pending", "partial") for t in r["items"])
    s = client.get("/api/admin/finance", headers=OWNER).json()
    assert s["expected"]["count"] == 250 and len(s["open_tasks"]) == 5
    ids = [t["id"] for t in s["open_tasks"]]
    assert ids == sorted(ids)  # старые сначала
    # у остальных списков тоже total/enabled/limit/offset
    add_accrual(client, 10)
    for path in ("/api/admin/finance/accruals", "/api/admin/finance/ops", "/api/admin/finance/expenses",
                 "/api/admin/finance/reconciliations", "/api/admin/finance/audit"):
        body = client.get(path + ("&" if "?" in path else "?") + "limit=1&offset=0", headers=OWNER).json()
        assert "total" in body and "enabled" in body and len(body["items"]) <= 1, path


def test_closed_tasks_and_accruals_left_zero(client, conn):
    """1.8: остаток закрытых задач и начислений — 0; сводка не учитает закрытые задачи в ожидаемом."""
    enable(client)
    add_accrual(client, 1000)
    t = make_task(client)
    pay(client, t["id"], 400)
    client.post(f"/api/admin/finance/tasks/{t['id']}/annul", json={"reason": "Отмена", "idempotency_key": key()},
                headers=OWNER)
    task = client.get(f"/api/admin/finance/tasks/{t['id']}", headers=OWNER).json()
    assert task["status"] == "adjusted" and task["left"] == 0
    assert task["accruals"][0]["status"] == "void" and task["accruals"][0]["left"] == 0
    s = client.get("/api/admin/finance", headers=OWNER).json()
    assert s["expected"]["tasks"] == 0 and s["expected"]["count"] == 0
    add_accrual(client, 700)
    t2 = make_task(client)
    pay(client, t2["id"], 700)
    full = client.get(f"/api/admin/finance/tasks/{t2['id']}", headers=OWNER).json()
    assert full["left"] == 0 and full["accruals"][0]["left"] == 0  # filled
    assert client.get("/api/admin/finance", headers=OWNER).json()["expected"]["tasks"] == 0


def test_category_change_checks_existing_subcategory(client, conn):
    """1.9: смена категории с оставшейся чужой подкатегорией — 422 bad_subcategory, расход не изменился."""
    enable(client)
    sub = client.post("/api/admin/finance/subcategories", json={"category": "ops", "title": "Реклама",
                                                                "idempotency_key": key()}, headers=OWNER).json()["subcategory"]
    e = expense(client, subcategory_id=sub["id"])
    r = client.patch(f"/api/admin/finance/expenses/{e['id']}", json={"category": "team", "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_subcategory"
    assert client.get(f"/api/admin/finance/expenses/{e['id']}", headers=OWNER).json()["category"] == "ops"
    # POST с чужой парой — тоже 422
    r = client.post("/api/admin/finance/expenses", json={"title": "Х", "category": "team", "amount": 10,
                                                         "expense_date": "2026-12-11", "subcategory_id": sub["id"],
                                                         "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_subcategory"
    # смена категории вместе с подходящей подкатегорией — проходит
    sub2 = client.post("/api/admin/finance/subcategories", json={"category": "team", "title": "Премии",
                                                                 "idempotency_key": key()}, headers=OWNER).json()["subcategory"]
    r = client.patch(f"/api/admin/finance/expenses/{e['id']}",
                     json={"category": "team", "subcategory_id": sub2["id"], "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["expense"]["category"] == "team"


def test_media_upload_checks_before_telegram(client, conn, notifier):
    """1.10: при выключенной системе загрузка фото — 409 до приёма файла, в Telegram ничего не уходит,
    media прежнее; у проведённого расхода — 422 до загрузки."""
    enable(client)
    e = expense(client, status="draft")
    client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}",
                content=b"\xff\xd8\xff\xe0" + b"0" * 64, headers={**OWNER, "Content-Type": "image/jpeg"})
    media_before = conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (e["id"],)).fetchone()[0]
    client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()},
                 headers=OWNER)
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}",
                    content=b"\xff\xd8\xff\xe0" + b"0" * 64, headers={**OWNER, "Content-Type": "image/jpeg"})
    assert r.status_code == 409 and r.json()["code"] == "finance_disabled"
    assert conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (e["id"],)).fetchone()[0] == media_before
    client.patch("/api/admin/finance/settings", json={"finance_enabled": True, "idempotency_key": key()},
                 headers=OWNER)
    client.post(f"/api/admin/finance/expenses/{e['id']}/post", json={"idempotency_key": key()}, headers=OWNER)
    r = client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}",
                    content=b"\xff\xd8\xff\xe0" + b"0" * 64, headers={**OWNER, "Content-Type": "image/jpeg"})
    assert r.status_code == 422 and r.json()["code"] == "posted_media_locked"
    assert conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (e["id"],)).fetchone()[0] == media_before


def test_missing_comment_and_reason_have_codes(client, conn):
    """1.11: без поля комментария/причины и с пустой строкой — одинаковый 422 с кодом fund.py."""
    s = rich_setup(client, conn)
    r = client.post(f"/api/admin/finance/ops/{s['op']}/correct", json={"delta": 5, "idempotency_key": key()},
                    headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "comment_required"
    r = client.post(f"/api/admin/finance/ops/{s['op']}/correct",
                    json={"delta": 5, "comment": "", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "comment_required"
    for path, body in ((f"/api/admin/finance/tasks/{s['task']['id']}/annul", {}),
                       (f"/api/admin/finance/accruals/{s['accrual']['id']}/void", {}),
                       (f"/api/admin/finance/accruals/{s['accrual']['id']}/adjust", {"amount": 900}),
                       (f"/api/admin/finance/expenses/{s['expense']['id']}/annul", {})):
        r = client.post(path, json={**body, "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 422 and r.json()["code"] == "reason_required", f"{path}: {r.text[:100]}"
        r = client.post(path, json={**body, "reason": "", "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 422 and r.json()["code"] == "reason_required"


# ---------------------------------------------------------------- автоматические источники (этап 2, промпт №2)

FUTURE = WEEK[-1] + timedelta(days=30)


def enable_auto(client, notify=True):
    enable(client)
    r = client.patch("/api/admin/finance/settings",
                     json={"finance_mod_calc": True, "finance_mod_payouts": True, "finance_mod_fines": True,
                           "finance_mod_referrals": True, "finance_mod_notify": notify, "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200, r.text


def commit_payout(client, user, amount=1200, day_from=WEEK[0], day_to=WEEK[-1], k=None):
    """Настоящая выплата через API: суммы вводит владелец, мастер считает и гасит долги сам."""
    body = {"title": "Зарплата", "date_from": day_from.isoformat(), "date_to": day_to.isoformat(),
            "choices": [{"user_id": user["id"], "include": True, "amount": amount}],
            "proof": [], "deduction_proof": [], "idempotency_key": k or key(), "notify": False}
    r = client.post("/api/admin/payouts", json=body, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["batch"]


def edit_payout(client, batch_id, choices, k=None):
    r = client.post(f"/api/admin/payouts/{batch_id}/edit",
                    json={"choices": choices, "idempotency_key": k or key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["batch"]


def annul_payout(client, batch_id):
    r = client.post(f"/api/admin/payouts/{batch_id}/annul",
                    json={"reason": "Отмена", "money_sent": False, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["batch"]


def sync_now(conn, notifier, scope=None):
    """Прямой вызов сверки с работающим циклом событий: фоновые уведомления досылаются до проверок."""
    async def go():
        changes = await fund.sync_events(conn, notifier, scope)
        if notifier._tasks:
            await asyncio.gather(*notifier._tasks)
        return changes
    return asyncio.run(go())


def table_counts(conn):
    return {tb: conn.execute(f"SELECT COUNT(*) FROM {tb}").fetchone()[0] for tb in
            ("fund_accruals", "fund_tasks", "fund_task_items", "fund_payments", "fund_ops", "fund_audit",
             "fund_accrual_changes", "event_logs")}


def accrual_by_key(conn, event_key):
    return fund._row(conn.execute("SELECT * FROM fund_accruals WHERE event_key = ?", (event_key,)).fetchone())


def fund_sent(notifier):
    """Только сообщения сверки фонда (заглушка ловит и уведомления выплат)."""
    markers = ("Требуется пополнение фонда компании", "требует проверки", "Новые начисления без задачи")
    return [s for s in notifier.sent if any(m in s[1] for m in markers)]


def make_application(conn, referrer, tg_id):
    """Заявка с пригласившим: настоящая реферальная ссылка → анкета; статус стажировки — для этапов."""
    link = invites.current_ref(conn, referrer)
    assert invites.use(conn, tg_id, link)
    form = {"full_name": "Сидоров Пётр Ильич", "age": 19, "metro": "Чкаловская", "min_days": 3,
            "training_days": [1, 3], "communication": 8, "truthful": True, "consent": True}
    user, app = recruiting.submit(conn, {"id": tg_id, "username": f"cand{tg_id}"}, form, f"ref_{link['token']}")
    conn.execute("UPDATE applications SET status = 'internship' WHERE id = ?", (app["id"],))
    return svc.get_user(conn, user["id"]), recruiting.get(conn, app["id"])


def confirm_stage(client, app_id, stage, counted, bonus=0):
    r = client.post(f"/api/admin/onboarding/{app_id}/stage",
                    json={"stage": stage, "counted": counted, "bonus": bonus, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    return r.json()["application"]


def test_auto_lazy_tax_modes_task_detail_and_payout_unchanged(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    batch = commit_payout(client, ivan, 1200)
    a = accrual_by_key(conn, f"lazy:{batch['id']}:{ivan['id']}")
    # withheld: 10 шт × (120 − 100) = 200 → 50 % = 100
    assert a["kind"] == "lazy_tax" and a["source_amount"] == 200 and a["percent"] == 50 and a["amount"] == 100
    assert a["payout_id"] == batch["id"] and a["payout_version"] == 1 and a["status"] == "in_task"
    t = fund._task(conn, a["task_id"])
    assert t["status"] == "pending" and t["amount"] == 100 and t["paid"] == 0
    detail = json.loads(t["detail"])
    assert sum(d["amount"] for d in detail) == t["amount"] and detail[0]["title"] == "Налог на лень"
    assert json.loads(t["payout_ids"]) == [batch["id"]]
    # сама выплата не изменилась
    assert batch["total"] == 1000 and batch["version"] == 1
    item = next(i for i in batch["items"] if i["user_id"] == ivan["id"])
    assert item["lazy_units"] == 10 and item["total"] == 1000
    # full: база = штуки по полной ставке; созданное начисление смена режима не пересчитывает
    r = client.patch("/api/admin/finance/settings", json={"finance_lazy_mode": "full", "idempotency_key": key()},
                     headers=OWNER)
    assert r.status_code == 200
    did_issued(conn, petya, WEEK[0], 10)
    batch2 = commit_payout(client, petya, 1200)
    a2 = accrual_by_key(conn, f"lazy:{batch2['id']}:{petya['id']}")
    assert a2["source_amount"] == 1200 and a2["amount"] == 600
    assert accrual_by_key(conn, f"lazy:{batch['id']}:{ivan['id']}")["amount"] == 100


def test_auto_notice_and_repeat_sync_changes_nothing(conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    fund.update_settings(conn, owner, {"finance_enabled": True, "finance_mod_calc": True, "finance_mod_payouts": True,
                                       "finance_mod_fines": True, "finance_mod_notify": True}, key())
    did_issued(conn, ivan, WEEK[0], 10)
    batch = payouts.commit(conn, owner, "Зарплата", WEEK[0], WEEK[-1], payouts.Rates.from_dict(None), north["id"],
                           [{"user_id": ivan["id"], "amount": 1200}], [], [], key())
    changes = sync_now(conn, notifier, {"batch": batch["id"]})
    assert any(c["action"] == "task_created" for c in changes)
    assert len(fund_sent(notifier)) == 1
    chat, text, markup = fund_sent(notifier)[0]
    assert chat == 999
    assert "Требуется пополнение фонда компании" in text and "Налог на лень: 100 ₽" in text
    assert "Итого: 100 ₽" in text and "Статус: ожидает пополнения" in text
    task_id = next(c["task"] for c in changes if c["action"] == "task_created")
    url = markup.inline_keyboard[0][0].web_app.url
    assert "open=fund" in url and f"entry={task_id}" in url
    # действия сверки — от «Системы»
    audit = fund.audit_view(conn)
    assert any(i["created_by"] == 0 and i["created_by_name"] == "Система" for i in audit["items"])
    before = table_counts(conn)
    assert sync_now(conn, notifier, {"batch": batch["id"]}) == []
    assert sync_now(conn, notifier, None) == []
    assert table_counts(conn) == before
    assert len(fund_sent(notifier)) == 1


def test_auto_payout_edit_before_payment(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    batch = commit_payout(client, ivan, 1200)
    a = accrual_by_key(conn, f"lazy:{batch['id']}:{ivan['id']}")
    tid = a["task_id"]
    edit_payout(client, batch["id"], [{"user_id": ivan["id"], "include": True, "amount": 600}])
    a2 = fund._accrual(conn, a["id"])
    assert a2["id"] == a["id"] and a2["amount"] == 50 and a2["source_amount"] == 100 and a2["payout_version"] == 2
    ch = conn.execute("SELECT * FROM fund_accrual_changes WHERE accrual_id = ?", (a["id"],)).fetchall()
    assert len(ch) == 1 and ch[0]["old_amount"] == 100 and ch[0]["new_amount"] == 50
    assert "версия 1 → 2" in ch[0]["reason"] and ch[0]["created_by"] == 0
    t = fund.task_view(conn, tid)
    assert t["amount"] == 50 and sum(d["amount"] for d in t["detail"]) == 50
    # человека убрали из выплаты — начисление void, пустая задача закрылась сама
    edit_payout(client, batch["id"], [{"user_id": vera["id"], "include": True, "amount": 0}])
    a3 = fund._accrual(conn, a["id"])
    assert a3["status"] == "void" and a3["void_reason"] == "Выплата изменена" and a3["paid"] == 0
    t = fund.task_view(conn, tid)
    assert t["status"] == "annulled" and t["closed_at"]
    assert any("Закрыта: начислений не осталось" in h["text"] for h in t["history"])


def test_auto_edit_after_partial_payment_excess_and_check(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    did_issued(conn, petya, WEEK[0], 10)
    b1 = commit_payout(client, ivan, 1200)
    a1 = accrual_by_key(conn, f"lazy:{b1['id']}:{ivan['id']}")
    pay(client, a1["task_id"], 60)
    edit_payout(client, b1["id"], [{"user_id": ivan["id"], "include": True, "amount": 600}])
    a = fund._accrual(conn, a1["id"])
    assert a["amount"] == 60 and a["excess"] == 10 and a["paid"] == 60
    t = fund.task_view(conn, a1["task_id"])
    assert t["status"] == "check" and t["excess"] == 10 and t["closed_at"] is None
    assert any("Выплата изменилась после взноса" in h["text"] for h in t["history"])
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'task_check'").fetchone()
    open_ids = [i["id"] for i in client.get("/api/admin/finance/tasks?status=open", headers=OWNER).json()["items"]]
    assert a1["task_id"] in open_ids
    r = pay(client, a1["task_id"], 10)
    assert r.status_code == 422 and r.json()["code"] == "too_much"
    r = client.post(f"/api/admin/finance/tasks/{a1['task_id']}/check", json={"idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    t = r.json()["task"]
    assert t["status"] == "full" and t["excess"] == 0
    assert t["accruals"][0]["status"] == "filled" and t["accruals"][0]["excess"] == 0
    assert conn.execute("SELECT 1 FROM fund_audit WHERE action = 'task_checked'").fetchone()
    # ожидается больше внесённого — сумма выросла, задача partial
    b2 = commit_payout(client, petya, 1200)
    a2 = accrual_by_key(conn, f"lazy:{b2['id']}:{petya['id']}")
    pay(client, a2["task_id"], 40)
    did_issued(conn, petya, WEEK[1], 10)
    edit_payout(client, b2["id"], [{"user_id": petya["id"], "include": True, "amount": 2400}])
    a = fund._accrual(conn, a2["id"])
    assert a["amount"] == 200 and a["excess"] == 0 and a["paid"] == 40
    assert fund.task_view(conn, a2["task_id"])["status"] == "partial"
    # уведомление с требованием проверки ушло владельцу
    notices = [s for s in fund_sent(notifier) if "требует проверки" in s[1]]
    assert notices and "внесено 60 ₽" in notices[0][1] and "ожидается теперь 50 ₽" in notices[0][1]


def test_auto_payout_annul_voids_unpaid_and_checks_paid(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    did_issued(conn, petya, WEEK[0], 10)
    b1 = commit_payout(client, ivan, 1200)
    a1 = accrual_by_key(conn, f"lazy:{b1['id']}:{ivan['id']}")
    annul_payout(client, b1["id"])
    a = fund._accrual(conn, a1["id"])
    assert a["status"] == "void" and a["void_reason"] == "Выплата аннулирована"
    assert fund.task_view(conn, a1["task_id"])["status"] == "annulled"
    b2 = commit_payout(client, petya, 1200)
    a2 = accrual_by_key(conn, f"lazy:{b2['id']}:{petya['id']}")
    pay(client, a2["task_id"], 40)
    annul_payout(client, b2["id"])
    a = fund._accrual(conn, a2["id"])
    assert a["status"] != "void" and a["amount"] == 40 and a["excess"] == 40 and a["paid"] == 40
    t = fund.task_view(conn, a2["task_id"])
    assert t["status"] == "check" and t["excess"] == 40


def test_auto_revival_suffix_and_manual_void_never_resurrects(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    batch = commit_payout(client, ivan, 1200)
    base = f"lazy:{batch['id']}:{ivan['id']}"
    first = accrual_by_key(conn, base)
    edit_payout(client, batch["id"], [{"user_id": vera["id"], "include": True, "amount": 0}])
    assert fund._accrual(conn, first["id"])["status"] == "void"
    edit_payout(client, batch["id"], [{"user_id": ivan["id"], "include": True, "amount": 1200}])
    second = accrual_by_key(conn, base + ":2")
    assert second and second["status"] == "in_task" and second["amount"] == 100
    assert fund._accrual(conn, first["id"])["status"] == "void"  # прошлая строка осталась историей
    # аннулированная владельцем строка не возрождается: возрождение — новая строка, старая не меняется
    friend = make_role_user(conn, 3001)
    cand, app = make_application(conn, friend, 5001)
    confirm_stage(client, app["id"], 1, 20)
    ref = accrual_by_key(conn, f"referral:{app['id']}:1")
    assert ref["status"] == "queued"
    r = client.post(f"/api/admin/finance/accruals/{ref['id']}/void",
                    json={"reason": "Тест", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    sync_now(conn, notifier, None)
    old = fund._accrual(conn, ref["id"])
    assert old["status"] == "void" and old["void_reason"] == "Тест"
    assert accrual_by_key(conn, f"referral:{app['id']}:1:2")["status"] == "queued"


def test_auto_fine_by_payout_customer_amount_and_other_types(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)

    def fine(user, units, customer=None):
        body = {"user_id": user["id"], "type": "fine", "units": units, "reason": "Штраф", "idempotency_key": key()}
        if customer is not None:
            body["customer_amount"] = customer
        r = client.post("/api/admin/finances", json=body, headers=OWNER)
        assert r.status_code == 200, r.text
        return r.json()["tx"]

    tx1 = fine(ivan, 10)                  # 1200 без заказчика → 600
    tx2 = fine(petya, 20, customer=1900)  # 2400 − 1900 = 500 → 250
    tx3 = fine(vera, 20, customer=2400)   # заказчик == сумма → начисления нет
    client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "deduction", "amount": 150,
                                             "reason": "Брак", "idempotency_key": key()}, headers=OWNER)
    client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "bonus", "amount": 300,
                                             "reason": "Премия", "idempotency_key": key()}, headers=OWNER)
    b1 = commit_payout(client, ivan, 2400, FUTURE, FUTURE + timedelta(days=6))
    b2 = commit_payout(client, petya, 2400, FUTURE, FUTURE + timedelta(days=6))
    b3 = commit_payout(client, vera, 2400, FUTURE, FUTURE + timedelta(days=6))
    a1 = accrual_by_key(conn, f"fine:{tx1['id']}:{b1['id']}")
    assert a1["amount"] == 600 and a1["source_amount"] == 1200 and a1["kind"] == "company_fine"
    a2 = accrual_by_key(conn, f"fine:{tx2['id']}:{b2['id']}")
    assert a2["amount"] == 250 and a2["source_amount"] == 500
    assert accrual_by_key(conn, f"fine:{tx3['id']}:{b3['id']}") is None
    # вычеты и бонусы в фонд не идут
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals WHERE user_id = ? AND kind = 'company_fine'",
                        (ivan["id"],)).fetchone()[0] == 1


def test_auto_fine_partial_not_closed_manual_payall_and_annul(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    extra = make_role_user(conn, 3004)
    requisites(conn, extra)
    r = client.post("/api/admin/finances", json={"user_id": extra["id"], "type": "fine", "units": 42,
                                                 "reason": "Крупный", "idempotency_key": key()}, headers=OWNER)
    big = r.json()["tx"]  # 5040 — больше выплаты
    b0 = commit_payout(client, extra, 1200, FUTURE, FUTURE + timedelta(days=6))
    assert accrual_by_key(conn, f"fine:{big['id']}:{b0['id']}") is None
    row = conn.execute("SELECT status, amount FROM financial_transactions WHERE id = ?", (big["id"],)).fetchone()
    assert row["status"] == "active" and row["amount"] == 3840  # частично взятый не закрыт
    # «Погасить» — ручное закрытие, начисление без выплаты остаётся в очереди
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "fine", "units": 5,
                                                 "reason": "Штраф", "idempotency_key": key()}, headers=OWNER)
    tx = r.json()["tx"]
    r = client.post("/api/admin/finances/pay-all", json={"user_id": ivan["id"], "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    a = accrual_by_key(conn, f"fine:{tx['id']}:manual")
    assert a["amount"] == 300 and a["payout_id"] is None and a["status"] == "queued"
    # выплата аннулирована — штраф вернулся в активные, начисление void
    r = client.post("/api/admin/finances", json={"user_id": petya["id"], "type": "fine", "units": 10,
                                                 "reason": "Штраф", "idempotency_key": key()}, headers=OWNER)
    txp = r.json()["tx"]
    b2 = commit_payout(client, petya, 2400, FUTURE, FUTURE + timedelta(days=6))
    assert accrual_by_key(conn, f"fine:{txp['id']}:{b2['id']}")["amount"] == 600
    annul_payout(client, b2["id"])
    assert accrual_by_key(conn, f"fine:{txp['id']}:{b2['id']}")["status"] == "void"
    assert conn.execute("SELECT status FROM financial_transactions WHERE id = ?", (txp["id"],)).fetchone()[0] == "active"


def test_auto_referral_each_after_both_and_no_referrer(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    friend = make_role_user(conn, 3001)
    cand, app = make_application(conn, friend, 5001)
    confirm_stage(client, app["id"], 1, 20, bonus=500)
    a1 = accrual_by_key(conn, f"referral:{app['id']}:1")
    assert a1["amount"] == 1500 and a1["user_id"] == cand["id"] and a1["status"] == "queued"
    assert a1["payout_id"] is None and a1["percent"] is None and a1["source_amount"] == 1500
    au = conn.execute("SELECT comment FROM fund_audit WHERE action = 'accrual_auto' AND entity_id = ?",
                      (a1["id"],)).fetchone()
    assert "Сидоров" in au[0] and friend["first_name"] in au[0]
    # бонус пригласившему не изменился — фонд не трогает журнал денег сотрудника
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ? AND type = 'bonus' "
                        "AND amount = 500", (friend["id"],)).fetchone()[0] == 1
    confirm_stage(client, app["id"], 2, 50)
    assert accrual_by_key(conn, f"referral:{app['id']}:2")["amount"] == 1500
    # after_both — только этап 2; созданное в each начисление этапа 1 остаётся
    client.patch("/api/admin/finance/settings", json={"finance_referral_mode": "after_both", "idempotency_key": key()},
                 headers=OWNER)
    cand2, app2 = make_application(conn, friend, 5002)
    confirm_stage(client, app2["id"], 1, 20)
    assert accrual_by_key(conn, f"referral:{app2['id']}:1") is None
    confirm_stage(client, app2["id"], 2, 50)
    assert accrual_by_key(conn, f"referral:{app2['id']}:2")["amount"] == 1500
    assert accrual_by_key(conn, f"referral:{app['id']}:1")["status"] == "queued"
    # без пригласившего — ничего
    cand3, app3 = make_application(conn, friend, 5003)
    conn.execute("UPDATE applications SET referrer_id = NULL WHERE id = ?", (app3["id"],))
    confirm_stage(client, app3["id"], 1, 20)
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals WHERE event_key LIKE ?",
                        (f"referral:{app3['id']}:%",)).fetchone()[0] == 0


def test_auto_referral_void_on_goal_correction_and_stage1_by_payout(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    friend = make_role_user(conn, 3001)
    cand, app = make_application(conn, friend, 5001)
    recruiting.close_internship(conn, owner, app["id"])  # автозакрытие (как выплатой)
    sync_now(conn, notifier, {"application": app["id"]})
    a = accrual_by_key(conn, f"referral:{app['id']}:1")
    assert a and a["amount"] == 1500
    r = client.post(f"/api/admin/onboarding/{app['id']}/internship-units",
                    json={"units": 0, "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200, r.text
    a = fund._accrual(conn, a["id"])
    assert a["status"] == "void" and a["void_reason"] == "Условие отменено"
    # стажировка закрылась настоящей выплатой — то же событие этапа 1
    cand2, app2 = make_application(conn, friend, 5002)
    svc.decide_registration(conn, cand2["id"], True, 999)
    cand2 = svc.get_user(conn, cand2["id"])
    requisites(conn, cand2)
    commit_payout(client, cand2, 2400, FUTURE, FUTURE + timedelta(days=6))
    assert recruiting.get(conn, app2["id"])["status"] == "done"
    a2 = accrual_by_key(conn, f"referral:{app2['id']}:1")
    assert a2 and a2["amount"] == 1500 and a2["status"] == "queued"


def test_auto_switches_skip_and_catchup(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable(client)
    client.patch("/api/admin/finance/settings", json={"finance_mod_calc": True, "finance_mod_payouts": True,
                                                      "idempotency_key": key()}, headers=OWNER)
    did_issued(conn, ivan, WEEK[0], 10)
    batch = commit_payout(client, ivan, 1200)
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals").fetchone()[0] == 0  # модуль штрафов выключен
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "fine", "units": 5,
                                                 "reason": "Штраф", "idempotency_key": key()}, headers=OWNER)
    tx = r.json()["tx"]
    client.post("/api/admin/finances/pay-all", json={"user_id": ivan["id"], "idempotency_key": key()}, headers=OWNER)
    assert accrual_by_key(conn, f"fine:{tx['id']}:manual") is None
    assert fund_sent(notifier) == []
    # включили модуль — догон начислил по действующим процентам; уведомлений нет (notify выключен)
    client.patch("/api/admin/finance/settings", json={"finance_mod_fines": True, "finance_mod_notify": False,
                                                      "idempotency_key": key()}, headers=OWNER)
    assert accrual_by_key(conn, f"lazy:{batch['id']}:{ivan['id']}")["amount"] == 100
    assert accrual_by_key(conn, f"fine:{tx['id']}:manual")["amount"] == 300
    assert fund_sent(notifier) == []
    # выключенная система — сверка ничего не пишет
    client.patch("/api/admin/finance/settings", json={"finance_enabled": False, "idempotency_key": key()}, headers=OWNER)
    before = table_counts(conn)
    assert sync_now(conn, notifier, None) == []
    assert table_counts(conn) == before


def test_auto_percent_change_adjust_stands_and_bad_mode(client, conn, make_user, notifier):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)
    did_issued(conn, petya, WEEK[0], 10)
    b1 = commit_payout(client, ivan, 1200)
    a1 = accrual_by_key(conn, f"lazy:{b1['id']}:{ivan['id']}")
    lazy_source = next(s["id"] for s in client.get("/api/admin/finance/sources", headers=OWNER).json()["items"]
                       if s["kind"] == "lazy_tax")
    client.patch(f"/api/admin/finance/sources/{lazy_source}", json={"percent": 60, "idempotency_key": key()},
                 headers=OWNER)
    sync_now(conn, notifier, None)
    assert fund._accrual(conn, a1["id"])["amount"] == 100  # прежние не пересчитаны
    b2 = commit_payout(client, petya, 1200)
    a2 = accrual_by_key(conn, f"lazy:{b2['id']}:{petya['id']}")
    assert a2["amount"] == 120 and a2["percent"] == 60  # новые — по новой версии правила
    # ручная правка стоит, пока не вышла новая версия выплаты
    r = client.post(f"/api/admin/finance/accruals/{a1['id']}/adjust",
                    json={"amount": 123, "reason": "Договорились", "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200
    sync_now(conn, notifier, None)
    assert fund._accrual(conn, a1["id"])["amount"] == 123
    did_issued(conn, ivan, WEEK[1], 10)
    edit_payout(client, b1["id"], [{"user_id": ivan["id"], "include": True, "amount": 2400}])
    assert fund._accrual(conn, a1["id"])["amount"] == 200  # новая версия: база 400 × процент строки 50
    for k in ("finance_lazy_mode", "finance_referral_mode"):
        r = client.patch("/api/admin/finance/settings", json={k: "wrong", "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 422 and r.json()["code"] == "bad_value"


def test_auto_sync_failure_does_not_break_payout(client, conn, make_user, monkeypatch):
    owner, north, vera, ivan, petya = world(conn, make_user)
    enable_auto(client)
    did_issued(conn, ivan, WEEK[0], 10)

    async def broken(conn_, notifier_, scope_):
        raise RuntimeError("обработчик сломан")

    monkeypatch.setattr(fund, "sync_events", broken)
    batch = commit_payout(client, ivan, 1200)
    assert batch["total"] == 1000
    assert conn.execute("SELECT COUNT(*) FROM fund_accruals").fetchone()[0] == 0


def test_customer_amount_validation_and_migration(client, conn, make_user):
    owner, north, vera, ivan, petya = world(conn, make_user)
    for customer in (-1, 1201):
        r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "fine", "units": 10,
                                                     "reason": "Штраф", "customer_amount": customer,
                                                     "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 422 and r.json()["code"] == "bad_customer_amount"
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "bonus", "amount": 100,
                                                 "reason": "Премия", "customer_amount": 50,
                                                 "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 422 and r.json()["code"] == "bad_customer_amount"
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "fine", "units": 10,
                                                 "reason": "Штраф", "customer_amount": 1200,
                                                 "idempotency_key": key()}, headers=OWNER)
    assert r.status_code == 200 and r.json()["tx"]["customer_amount"] == 1200
    r = client.post("/api/admin/finances", json={"user_id": ivan["id"], "type": "fine", "units": 1,
                                                 "reason": "Старый", "idempotency_key": key()}, headers=OWNER)
    assert r.json()["tx"]["customer_amount"] is None


def test_migration_82_on_existing_db(monkeypatch):
    """Миграция на базе с данными: существующий штраф получает пустое customer_amount, начисление — excess 0."""
    from app import db

    full = list(db.MIGRATIONS)
    idx = full.index(db._fund_auto_sources)
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx])
    c = db.connect(":memory:")
    user, _ = svc.create_registration(c, 777, "old", "Иван", "Петров")
    c.execute("""INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, event_date,
                 created_by, created_at) VALUES (?, 'fine', 500, 'active', 'Старый', 'manual', '2026-12-01', 999, 't')""",
              (user["id"],))
    c.execute("INSERT INTO fund_accruals (event_key, kind, amount, status, created_at) "
              "VALUES ('manual:x', 'manual', 100, 'queued', 't')")
    monkeypatch.setattr(db, "MIGRATIONS", full[:idx + 1])
    db.migrate(c)
    assert c.execute("SELECT customer_amount FROM financial_transactions").fetchone()[0] is None
    assert c.execute("SELECT excess FROM fund_accruals").fetchone()[0] == 0
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("UPDATE financial_transactions SET customer_amount = -5")
    c.close()
