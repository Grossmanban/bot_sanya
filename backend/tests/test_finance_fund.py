"""«Финансы владельца» (11.12, ТЗ финансовой системы): доступ всех ролей ко всем маршрутам и все правила фонда.

Раздел 8 промпта: перебор таблицы маршрутов, настройки, состояние после миграции, выключенная система,
распределение, взносы/округление/повторы, аннулирование/объединение/изменение начислений, расходы всех
статусов, сверка, корректировки, аудит, экспорт (настоящий Excel), целые деньги, подкатегории."""

import io
import json
import re
import time
import uuid

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import media, permissions as perms, services as svc
from app.api import create_app
from app.auth import sign_init_data
from app.config import settings
from app.notify import Notifier

TOKEN = settings.bot_token
OWNER = {"X-Telegram-Init-Data": sign_init_data({"id": 999, "first_name": "Саня", "last_name": "Владелец",
                                                 "username": "sanya"}, TOKEN)}


def headers(tg_id, first="Иван", last="Петров", username="ivan"):
    return {"X-Telegram-Init-Data": sign_init_data({"id": tg_id, "first_name": first, "last_name": last,
                                                   "username": username}, TOKEN)}


def key():
    return str(uuid.uuid4())


class CapturingNotifier(Notifier):
    """Отправка файлов заглушена: байты сохраняются для проверки настоящего Excel."""

    def __init__(self, conn):
        super().__init__(None, conn)
        self.docs = []

    async def send_document(self, chat_id, data, filename, caption=None):
        self.docs.append((chat_id, filename, data))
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
    assert len(finance_keys) == 11
    assert finance_keys["finance_enabled"] is False
    assert all(v is False for k, v in finance_keys.items() if k.startswith("finance_mod_"))
    assert finance_keys["finance_reserve_target"] == 0 and finance_keys["finance_big_expense"] == 0
    for h in (OWNER, admin):
        r = client.patch("/api/admin/settings", json={"finance_enabled": True}, headers=h)
        assert r.status_code == 422 and r.json()["code"] == "finance_settings_elsewhere"
    assert client.get("/api/admin/finance/settings", headers=admin).status_code == 403


# ---------------------------------------------------------------- состояние после миграции


def test_migration_state(conn):
    split = conn.execute("SELECT * FROM fund_split_rules ORDER BY id DESC LIMIT 1").fetchone()
    assert (split["ops_pct"], split["team_pct"], split["reserve_pct"]) == (50, 20, 30)
    assert split["created_by"] == 0
    sources = [dict(r) for r in conn.execute("SELECT * FROM fund_sources ORDER BY id")]
    assert [s["kind"] for s in sources] == ["subscription", "referral", "lazy_tax", "company_fine", "manual"]
    assert all(s["builtin"] == 1 for s in sources)
    assert sources[0]["percent"] == 20 and sources[1]["fixed_amount"] == 1500
    assert sources[2]["percent"] == 50 and sources[3]["percent"] == 50
    assert sources[4]["percent"] is None and sources[4]["fixed_amount"] is None
    assert conn.execute("SELECT COUNT(*) FROM fund_source_rules").fetchone()[0] == 5
    assert conn.execute("SELECT COUNT(*) FROM fund_ops").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM fund_audit").fetchone()[0] == 0
    from app import fund
    assert fund.balances(conn) == {"ops": 0, "team": 0, "reserve": 0, "total": 0}
    assert fund.enabled(conn) is False


# ---------------------------------------------------------------- выключенная система


def test_disabled_system_writes_nothing(client, conn):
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
    ]
    for method, path, body in bodies:
        r = client.request(method, path, json={**body, "idempotency_key": key()}, headers=OWNER)
        assert r.status_code == 409 and r.json()["code"] == "finance_disabled", f"{path}: {r.status_code} {r.text}"
    for table in ("fund_accruals", "fund_tasks", "fund_payments", "fund_expenses", "fund_reconciliations",
                  "fund_subcategories", "fund_ops", "fund_audit"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM fund_split_rules").fetchone()[0] == 1  # только начальная версия
    s = client.get("/api/admin/finance", headers=OWNER).json()
    assert s["enabled"] is False
    assert s["balances"] == {"ops": 0, "team": 0, "reserve": 0, "total": 0}
    assert s["recent_ops"] == [] and s["open_tasks"] == [] and s["last_reconciliation"] is None
    for path in ("/api/admin/finance/tasks", "/api/admin/finance/accruals", "/api/admin/finance/ops",
                 "/api/admin/finance/expenses", "/api/admin/finance/audit", "/api/admin/finance/reconciliations"):
        assert client.get(path, headers=OWNER).json()["items"] == []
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
    # убрать фото можно только у черновика/запланированного
    r = client.delete(f"/api/admin/finance/expenses/{e['id']}/media/0?idempotency_key={key()}", headers=OWNER)
    assert r.status_code == 200 and r.json()["expense"]["media"] == []
    client.post(f"/api/admin/finance/expenses/{e['id']}/post", json={"idempotency_key": key()}, headers=OWNER)
    client.post(f"/api/admin/finance/expenses/{e['id']}/media?idempotency_key={key()}", content=jpeg,
                headers={**OWNER, "Content-Type": "image/jpeg"})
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
