"""01.12: «Скрыт из команды» for any approved member (`users.hidden_at/hidden_by`, миграция 52). A hidden member
leaves the team counts, broadcasts, reminders and the payout wizard — «Команда» keeps the card under «Скрытые»
only, `/admin/users` (the pickers) drops them altogether. Hiding is not blocking: access to the bot/app stays,
unblocking no longer unhides. An owner may be hidden only by an owner."""

import pytest
from fastapi.testclient import TestClient

from app import payouts, permissions as perms
from app import services as svc
from app.api import create_app
from app.timeutil import today_local

from .test_api import headers
from .test_features import FakeNotifier


def test_hide_any_approved_member_and_unblock_keeps_hidden(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    active = make_user(first="Жив", last="Один")
    user, changed = svc.set_user_hidden(conn, owner, active["id"], True, svc.new_key())
    assert changed and user["hidden_at"] and user["hidden_by"] == owner["id"]
    assert user["account_state"] == "active"  # скрытие не блокирует
    user, changed = svc.set_user_hidden(conn, owner, active["id"], True, svc.new_key())
    assert not changed and user["hidden_at"]

    blocked = make_user(first="Гоша", last="Скрытов")
    svc.set_account_state(conn, owner, blocked["id"], "blocked", "пропал", svc.new_key())
    svc.set_user_hidden(conn, owner, blocked["id"], True, svc.new_key())
    user, _ = svc.set_account_state(conn, owner, blocked["id"], "active", None, svc.new_key())
    assert user["hidden_at"]  # разблокировка больше не возвращает в списки сама
    user, _ = svc.set_user_hidden(conn, owner, blocked["id"], False, svc.new_key())
    assert user["hidden_at"] is None


@pytest.fixture
def two_owners():
    from app.config import settings
    old = settings.admin_ids
    object.__setattr__(settings, "admin_ids", frozenset({999, 998}))
    yield
    object.__setattr__(settings, "admin_ids", old)


def test_hide_guards(conn, make_user, two_owners):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    with pytest.raises(svc.ServiceError) as e:  # себе — нельзя
        svc.set_user_hidden(conn, owner, owner["id"], True, svc.new_key())
    assert e.value.code == "self"
    pending = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_user_hidden(conn, owner, pending["id"], True, svc.new_key())
    assert e.value.code == "not_approved"
    # владельца скрывает только владелец: админ и грантодержатель block — не могут
    second_owner = svc.ensure_admin(conn, 998, "Второй", "Владелец", "boss2")
    admin = make_user(first="Админ")
    svc.set_role(conn, owner, admin["id"], "admin", svc.new_key())
    with pytest.raises(svc.ServiceError) as e:
        svc.set_user_hidden(conn, admin, second_owner["id"], True, svc.new_key())
    assert e.value.code == "owner_only"
    grantee = make_user(first="Грант")
    svc.set_grants(conn, owner, grantee["id"], {"block": True}, svc.new_key())
    with pytest.raises(svc.ServiceError) as e:
        svc.set_user_hidden(conn, svc.get_user(conn, grantee["id"]), second_owner["id"], True, svc.new_key())
    assert e.value.code == "owner_only"
    user, changed = svc.set_user_hidden(conn, owner, second_owner["id"], True, svc.new_key())
    assert changed and user["hidden_at"]  # владелец владельца — можно
    assert perms.is_owner(svc.get_user(conn, second_owner["id"]))  # права владельца не тронуты


def test_hidden_member_leaves_the_lists_http(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Коля", last="Тайнин")
    mate = make_user(first="Жив", last="Один")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    h = headers(999, "Саня", "Владелец", "boss")

    r = client.post(f"/api/admin/team/{u['id']}/hide", json={"on": True, "idempotency_key": "k-hide-1"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["hidden"] is True
    r = client.post(f"/api/admin/team/{u['id']}/hide", json={"on": True, "idempotency_key": "k-hide-1"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["hidden"] is True  # idempotent

    team = client.get("/api/admin/team", headers=h).json()["items"]
    assert [(i["id"], i["hidden"]) for i in team if i["id"] == u["id"]] == [(u["id"], True)]  # the card — to «Скрытые»
    ids = [i["id"] for i in client.get("/api/admin/users", headers=h).json()["items"]]
    assert u["id"] not in ids and mate["id"] in ids  # out of every picker list

    # a stranger has no say here
    r = client.post(f"/api/admin/team/{u['id']}/hide", json={"on": False, "idempotency_key": "k-x"}, headers=headers(777))
    assert r.status_code == 403

    r = client.post(f"/api/admin/team/{u['id']}/hide", json={"on": False, "idempotency_key": "k-hide-2"}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["hidden"] is False
    ids = [i["id"] for i in client.get("/api/admin/users", headers=h).json()["items"]]
    assert u["id"] in ids  # «Вернуть» — back to the lists


def test_hidden_out_of_broadcasts_payouts_reminders(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Коля", last="Тайнин")
    mate = make_user(first="Жив", last="Один")
    svc.set_user_hidden(conn, owner, u["id"], True, svc.new_key())

    recipients = svc.broadcast_recipients(conn, "all")
    assert u["id"] not in [r["id"] for r in recipients] and mate["id"] in [r["id"] for r in recipients]
    picked = svc.broadcast_recipients(conn, [], user_ids=[u["id"], mate["id"]])
    assert [r["id"] for r in picked] == [mate["id"]]  # даже явный выбор скрытого не проходит

    day = today_local()
    grid = payouts.calculate(conn, day, day, payouts.Rates.from_dict(None))
    assert u["id"] not in [row["user_id"] for row in grid]
    grid_blocked = payouts.calculate(conn, day, day, payouts.Rates.from_dict(None), show_blocked=True)
    assert u["id"] not in [row["user_id"] for row in grid_blocked]  # и с «показывать заблокированных»

    from app import violations
    assert u["id"] not in [x["id"] for x in violations.unmarked(conn, day)]
    from app import assign
    assert not assign.may_assign(conn, owner, svc.get_user(conn, u["id"]))
    assert assign.may_assign(conn, owner, svc.get_user(conn, mate["id"]))
