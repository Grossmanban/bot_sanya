"""30.11: гранулярные личные разрешения — из «Команды» выдаётся любая capability кроме roles/grants,
сфера выданного права — вся команда, как у админа. Хранилище — user_grants (миграция 54)."""

import json
import sqlite3

import pytest

from app import db, networks, pending, permissions as perms, reports
from app import services as svc
from app.timeutil import today_local

from .test_api import headers, key
from .test_grants import client_of, grant, setup_world


# ---------------------------------------------------------------- migration 54


def test_migration_54_carries_the_old_toggles():
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA)
    for number, step in enumerate(db.MIGRATIONS[:53], start=1):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if callable(step):
            step(conn)
        else:
            db._run_script(conn, step)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """INSERT INTO users (telegram_id, username, first_name, last_name, status, role, created_at,
                              can_broadcast_all, can_onboard, can_assign_points)
           VALUES (1, 'a', 'А', 'А', 'approved', 'employee', '2026-01-01', 1, 0, 1),
                  (2, 'b', 'Б', 'Б', 'approved', 'employee', '2026-01-01', 0, 1, 0)""")
    db.migrate(conn)
    rows = {(r["user_id"], r["capability"]) for r in conn.execute("SELECT * FROM user_grants")}
    assert rows == {(1, "broadcast_all"), (1, "assign_points"), (2, "registrations")}
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    assert not cols & {"can_broadcast_all", "can_onboard", "can_assign_points"}
    user = svc.get_user(conn, 1)
    assert user["grants"] == ["assign_points", "broadcast_all"] and perms.is_staff(user)
    db.migrate(conn)  # повторный накат — ничего не делает
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    conn.close()


# ---------------------------------------------------------------- the catalog and the smoke of every right


def test_catalog_lists_everything_except_roles_and_grants(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    r = client.get("/api/admin/grants-catalog", headers=headers(999))
    assert r.status_code == 200, r.text
    body = r.json()
    assert {i["capability"] for i in body["items"]} == set(perms.GRANTABLE)
    assert len(body["items"]) == len(perms.GRANTABLE)
    assert body["groups"] == list(perms.GRANT_GROUPS)
    assert {i["capability"] for i in body["items"] if i["danger"]} == {"money", "block", "global_actual", "delete_accounts"}
    assert all(i["title"] and i["hint"] and i["group"] in body["groups"] for i in body["items"])
    th = headers(trainer["telegram_id"], "Вера", "Петров", None)
    assert client.get("/api/admin/grants-catalog", headers=th).status_code == 403


# lp_manage — особый грант LADDER: операций любому, но не capability из CAN и не открывает историю/профили
# (его семантика проверяется в test_ladder_permissions.py), поэтому здесь он исключён из общего смока.
@pytest.mark.parametrize("capability", sorted(perms.GRANTABLE - {"lp_manage"}))
def test_every_grantable_capability_opens_the_panel_and_the_picker(conn, make_user, capability):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    assert client.get("/api/admin/team", headers=ph).status_code == 403
    grant(conn, owner, plain["id"], **{capability: True})
    me = client.get("/api/me", headers=ph).json()
    assert capability in me["capabilities"]
    assert perms.is_staff(svc.get_user(conn, plain["id"]))
    items = client.get("/api/admin/team", headers=ph).json()["items"]
    assert {u["id"] for u in items} >= {owner["id"], trainer["id"], mine["id"], theirs["id"], plain["id"]}


# ---------------------------------------------------------------- prohibitions


def test_forbidden_capabilities_and_targets(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    oh = headers(999)
    for bad in ("roles", "grants", "nonsense"):
        r = client.post(f"/api/admin/team/{mine['id']}/grants",
                        json={"grants": {bad: True}, "idempotency_key": key()}, headers=oh)
        assert r.status_code == 422 and r.json()["code"] == "bad_capability", bad
    # себе — нельзя (админ пробует выдать себе)
    admin = make_user(first="Админ")
    svc.set_role(conn, owner, admin["id"], "admin", key())
    ah = headers(admin["telegram_id"], "Админ", "Петров", "admin")
    r = client.post(f"/api/admin/team/{admin['id']}/grants",
                    json={"grants": {"review": True}, "idempotency_key": key()}, headers=ah)
    assert r.status_code == 409 and r.json()["code"] == "self"
    # заблокированному — нельзя
    svc.set_account_state(conn, owner, theirs["id"], "blocked", "тест", key())
    with pytest.raises(svc.ServiceError) as e:
        svc.set_grants(conn, owner, theirs["id"], {"review": True}, key())
    assert e.value.code == "blocked"
    # админ (не владелец) выдаёт права — можно
    r = client.post(f"/api/admin/team/{plain['id']}/grants",
                    json={"grants": {"review": True}, "idempotency_key": key()}, headers=ah)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- scope: everyone, but only the granted capability


def test_grant_acts_on_everyone_but_only_its_capability(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    grant(conn, owner, plain["id"], review=True)
    actor = svc.get_user(conn, plain["id"])
    assert perms.can(actor, "review", svc.get_user(conn, mine["id"]))  # чужая сеть — можно
    assert not perms.manages(actor, svc.get_user(conn, mine["id"]))  # ролевая сфера не расширилась
    assert not perms.can(actor, "schedule", svc.get_user(conn, mine["id"]))  # другое право — нельзя
    # тренер с грантом рассылки: ролевые права остались в своей сети
    grant(conn, owner, trainer["id"], broadcast_all=True)
    t = svc.get_user(conn, trainer["id"])
    assert perms.can(t, "fine_request", svc.get_user(conn, mine["id"]))
    assert not perms.can(t, "fine_request", svc.get_user(conn, theirs["id"]))
    assert not perms.can(t, "review", svc.get_user(conn, theirs["id"]))


def test_review_grant_opens_the_journal_of_the_whole_team(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    # владелец штрафует человека юга; северянин mine без гранта его не видит
    r = client.post("/api/admin/finances", json={"user_id": theirs["id"], "type": "fine", "units": 1,
                                                 "reason": "тест", "idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 200, r.text
    mh = headers(mine["telegram_id"], "Мой", "Петров", "mine")
    svc.set_role(conn, owner, mine["id"], "instructor", key())  # инструктор видит только своих
    assert client.get("/api/admin/finances", headers=mh).json()["items"] == []
    grant(conn, owner, mine["id"], review=True)
    items = client.get("/api/admin/finances", headers=mh).json()["items"]
    assert any(i["user_id"] == theirs["id"] for i in items)


# ---------------------------------------------------------------- money and fines


def test_money_grant_opens_payouts_and_money_fields(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    assert client.get("/api/admin/payouts", headers=ph).status_code == 403
    grant(conn, owner, plain["id"], money=True)
    assert client.get("/api/admin/payouts", headers=ph).status_code == 200
    item = next(u for u in client.get("/api/admin/team", headers=ph).json()["items"] if u["id"] == mine["id"])
    assert "lazy_pool" in item  # денежные поля владельца видны грантодержателю money


def test_fine_direct_grant_fines_anyone_at_once(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    grant(conn, owner, plain["id"], fine_direct=True)
    r = client.post("/api/admin/finances", json={"user_id": mine["id"], "type": "fine", "units": 2,
                                                 "reason": "тест", "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text
    assert r.json()["tx"]["status"] == "active"  # без согласования, как у админа
    # карточки отчётов со кнопкой штрафа тоже приходят грантодержателю
    assert plain["telegram_id"] in reports.reviewers(conn, svc.get_user(conn, mine["id"]))


def test_approve_fines_grant_decides_a_trainers_fine(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    th = headers(trainer["telegram_id"], "Вера", "Петров", None)
    r = client.post("/api/admin/finances", json={"user_id": mine["id"], "type": "fine", "units": 1,
                                                 "reason": "тест", "idempotency_key": key()}, headers=th)
    assert r.status_code == 200 and r.json()["tx"]["status"] == "pending_admin_approval"
    tx_id = r.json()["tx"]["id"]
    grant(conn, owner, plain["id"], approve_fines=True)
    assert plain["telegram_id"] in svc.granted_telegram_ids(conn, "approve_fines")
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    r = client.post(f"/api/admin/finances/{tx_id}/decide",
                    json={"approve": True, "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text
    assert r.json()["tx"]["status"] == "active"


def test_forgive_and_bonus_grants(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    oh = headers(999)
    r = client.post("/api/admin/finances", json={"user_id": mine["id"], "type": "fine", "units": 1,
                                                 "reason": "тест", "idempotency_key": key()}, headers=oh)
    tx_id = r.json()["tx"]["id"]
    grant(conn, owner, plain["id"], forgive_fines=True, bonus=True)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    r = client.post(f"/api/admin/finances/{tx_id}/forgive", json={"idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text
    r = client.post("/api/admin/finances", json={"user_id": theirs["id"], "type": "bonus", "amount": 100,
                                                 "reason": "тест", "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- people and sections


def test_block_and_pause_grants(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    grant(conn, owner, plain["id"], block=True, pause=True)
    r = client.post(f"/api/admin/team/{mine['id']}/state",
                    json={"state": "paused", "reason": "тест", "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/admin/team/{theirs['id']}/state",
                    json={"state": "blocked", "reason": "тест", "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text
    assert svc.get_user(conn, theirs["id"])["account_state"] == "blocked"


def test_section_grants_open_their_endpoints(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    grant(conn, owner, plain["id"], settings=True, invites=True, access_log=True, groups=True,
          manuals=True, networks=True, points=True, global_actual=True, raspred=True, profiles=True)
    for path in ("/api/admin/settings", "/api/admin/invites", "/api/admin/access-attempts", "/api/admin/groups",
                 "/api/admin/manuals", "/api/admin/networks", "/api/admin/points", "/api/admin/day-actuals",
                 "/api/admin/raspred/tomorrow", f"/api/admin/users/{mine['id']}/profile"):
        assert client.get(path, headers=ph).status_code == 200, path
    r = client.post("/api/admin/networks", json={"name": "Новая сеть", "idempotency_key": key()}, headers=ph)
    assert r.status_code == 200, r.text


def test_broadcast_network_grant_alone_opens_everyone(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    grant(conn, owner, plain["id"], broadcast_network=True)
    view = client.get("/api/admin/broadcasts", headers=ph).json()
    assert view["scope"] == "all"
    assert {p["id"] for p in view["people"]} >= {mine["id"], theirs["id"]}


def test_all_people_grant_creates_a_team_goal(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    client = client_of(conn)
    ph = headers(plain["telegram_id"], "Иван", "Петров", "ivan")
    today = today_local()
    body = {"title": "Общая цель", "kind": "team", "target": 10, "date_from": today.isoformat(),
            "date_to": today.isoformat(), "idempotency_key": key()}
    assert client.post("/api/admin/goals", json=body, headers=ph).status_code == 403
    grant(conn, owner, plain["id"], all_people=True)
    assert client.post("/api/admin/goals", json={**body, "idempotency_key": key()}, headers=ph).status_code == 200


# ---------------------------------------------------------------- idempotency, audit, pending


def test_idempotency_and_audit(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    k = key()
    _, g1, c1 = svc.set_grants(conn, owner, plain["id"], {"review": True}, k)
    _, g2, c2 = svc.set_grants(conn, owner, plain["id"], {"money": True}, k)
    assert c1 and not c2 and g2 == ["review"]  # повтор ключа не меняет ничего
    row = conn.execute("SELECT * FROM event_logs WHERE event_type = 'GRANTS_CHANGED' ORDER BY id DESC LIMIT 1").fetchone()
    assert json.loads(row["old_value"]) == [] and json.loads(row["new_value"]) == ["review"]
    assert row["actor_id"] == 999 and row["user_id"] == plain["id"]
    g = conn.execute("SELECT * FROM user_grants WHERE user_id = ? AND capability = 'review'", (plain["id"],)).fetchone()
    assert g["granted_by"] == 999 and g["granted_at"]


def test_pending_scope_opens_for_the_grant(conn, make_user):
    owner, trainer, mine, theirs, plain, north, south = setup_world(conn, make_user)
    actor = svc.get_user(conn, plain["id"])
    assert pending.scope(conn, actor, "review") is not None
    grant(conn, owner, plain["id"], review=True)
    actor = svc.get_user(conn, plain["id"])
    assert pending.scope(conn, actor, "review") is None
    assert pending.scope(conn, actor, "schedule") is not None  # другое право — сфера прежняя
