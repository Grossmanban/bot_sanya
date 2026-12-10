"""01.12: полное удаление аккаунта из «Команды» (право delete_accounts, выдаваемое, опасное). Удаляются все
данные человека, чужие ссылки на него обнуляются, в журнале остаётся ACCOUNT_DELETED под актором. После удаления
живая реферальная ссылка регистрирует человека с нуля — это и есть «сброс» для потерявшихся в системе."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import finance, invites, recruiting
from app import services as svc
from app.api import create_app
from app.timeutil import today_local

from .conftest import requisites
from .test_api import headers, key
from .test_features import FakeNotifier

FORM = {"full_name": "Агмалетдинов Руслан Рашитович", "age": 25, "metro": "Чкаловская", "min_days": 3,
        "training_days": [1, 3], "communication": 8, "truthful": True, "consent": True}


def test_delete_lost_member_and_register_anew(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    friend = make_user(first="Аня")
    link = invites.current_ref(conn, friend)
    assert invites.use(conn, 5001, link)
    user, app = recruiting.submit(conn, {"id": 5001, "username": "trrrrttttt"}, FORM)
    # «потерявшийся»: принят, заблокирован, анкета возвращена в резерв — бот молчит, обучение не назначить
    conn.execute("UPDATE users SET status = 'approved', decided_at = ?, decided_by = 999 WHERE id = ?",
                 (svc.now_iso(), user["id"]))
    svc.set_account_state(conn, owner, user["id"], "blocked", "Прекращение сотрудничества", key())
    conn.execute("UPDATE applications SET status = 'returned' WHERE id = ?", (app["id"],))
    conn.execute("INSERT INTO group_members (user_id, kind, state, checked_at) VALUES (?, 'pre', 'member', ?)",
                 (user["id"], svc.now_iso()))
    uid, tg = user["id"], user["telegram_id"]
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE user_id = ?", (uid,)).fetchone()[0] > 0

    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post(f"/api/admin/team/{uid}/delete", json={"idempotency_key": "k-delete-1"}, headers=h)
    assert r.status_code == 200 and r.json() == {"deleted": True, "changed": True}, r.text
    r = client.post(f"/api/admin/team/{uid}/delete", json={"idempotency_key": "k-delete-1"}, headers=h)
    assert r.status_code == 200 and r.json() == {"deleted": True, "changed": False}  # идемпотентно

    assert svc.get_user(conn, uid) is None and svc.get_user_by_tg(conn, tg) is None
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table in ("applications", "group_members", "event_logs", "invite_uses", "access_attempts"):
        col = "telegram_id" if table in ("invite_uses", "access_attempts") else "user_id"
        val = tg if table in ("invite_uses", "access_attempts") else uid
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (val,)).fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM referral_hits WHERE telegram_id = ?", (tg,)).fetchone()[0] == 0
    event = conn.execute("SELECT * FROM event_logs WHERE event_type = 'ACCOUNT_DELETED'").fetchone()
    assert event["user_id"] == owner["id"] and "Агмалетдинов" in event["description"]

    # новая регистрация по живой ссылке — с нуля, новый аккаунт и анкета
    fresh = invites.current_ref(conn, svc.get_user(conn, friend["id"]))
    again, app2 = recruiting.submit(conn, {"id": 5001, "username": "trrrrttttt"}, FORM, f"ref_{fresh['token']}")
    assert again["id"] != uid and again["status"] == "pending"
    assert app2["status"] == "new" and app2["referrer_id"] == friend["id"]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_delete_takes_everything_and_nulls_references(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Пётр", last="Удалённый")
    other = make_user(first="Клик", last="Остальной")
    today = today_local()
    svc.create_shift(conn, u, today + timedelta(days=1),
                     {"start_time": "10:00", "end_time": "18:00", "volume": 20, "location": "Европа"},
                     key(), today=today)
    finance.record_fine(conn, user_id=u["id"], units=3, reason="тест", actor_tg=999)
    requisites(conn, u)
    svc.set_grants(conn, owner, u["id"], {"review": True}, key())
    link = invites.current_ref(conn, u)
    assert invites.use(conn, other["telegram_id"], link)
    conn.execute("UPDATE users SET referrer_id = ? WHERE id = ?", (u["id"], other["id"]))
    conn.execute("INSERT INTO networks (name, trainer_id, created_by, created_at) VALUES ('Сеть', ?, 999, ?)",
                 (u["id"], svc.now_iso()))
    conn.execute("""INSERT INTO applications (user_id, full_name, age, metro, min_days, training_days, communication,
                                              trainer_id, consent_at, created_at)
                    VALUES (?, 'Клик Тестов', 20, 'Метро', 3, '[1]', 5, ?, ?, ?)""",
                 (other["id"], u["id"], svc.now_iso(), svc.now_iso()))
    app_id = conn.execute("SELECT id FROM applications WHERE user_id = ?", (other["id"],)).fetchone()[0]
    conn.execute("""INSERT INTO training_requests (application_id, kind, initiator_id, initiator_role, app_version, created_at)
                    VALUES (?, 'start', ?, 'trainer', 1, ?)""", (app_id, u["id"], svc.now_iso()))
    conn.execute("""INSERT INTO goals (title, kind, target, date_from, date_to, user_id, created_by, created_at)
                    VALUES ('Личная', 'personal', 10, ?, ?, ?, 999, ?)""",
                 (today.isoformat(), today.isoformat(), u["id"], svc.now_iso()))
    goal_id = conn.execute("SELECT id FROM goals WHERE user_id = ?", (u["id"],)).fetchone()[0]
    conn.execute("INSERT INTO goal_participants (goal_id, user_id, joined_at) VALUES (?, ?, ?)",
                 (goal_id, other["id"], svc.now_iso()))

    deleted, changed = svc.delete_account(conn, owner, u["id"], key())
    assert deleted and changed
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table, col in (("shifts", "user_id"), ("financial_transactions", "user_id"), ("payment_profiles", "user_id"),
                       ("user_grants", "user_id"), ("goals", "user_id"), ("invite_links", "user_id"),
                       ("applications", "user_id"), ("training_requests", "initiator_id"), ("networks", "trainer_id")):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (u["id"],)).fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM goal_participants WHERE goal_id = ?", (goal_id,)).fetchone()[0] == 0
    assert svc.get_user(conn, other["id"])["referrer_id"] is None  # чужие ссылки обнулены
    assert conn.execute("SELECT trainer_id FROM applications WHERE id = ?", (app_id,)).fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM invite_uses WHERE telegram_id = ?",
                        (other["telegram_id"],)).fetchone()[0] == 0


def test_an_event_participant_and_the_wheel_winner_are_deleted_too(conn, make_user):
    """10.12 (регрессия к миграции 72): участник события, победитель колеса и получатель бонуса — записи в таблицах
    событий ссылаются на человека. До исправления удаление такого аккаунта падало по FOREIGN KEY."""
    from app import events
    from .test_events_rework import confirm, over, the_team, wheel
    from .test_features import THU, at

    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    ev = wheel(conn, owner)
    for u in (anya, borya):
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    events.sync_participants(conn, at(THU, "10:00"))  # оба вступили в событие сами
    over(conn)
    t = at(THU, "20:00")
    events.raffle_invite(conn, owner, ev["id"], key(), now=t)
    _, spin, _ = events.raffle_spin(conn, owner, ev["id"], False, key(), now=t + timedelta(seconds=1))
    events.raffle_bonus(conn, owner, ev["id"], 1500, key())
    winner, other = spin["winner_id"], next(iter({anya["id"], borya["id"]} - {spin["winner_id"]}))
    assert svc.delete_account(conn, owner, winner, key()) == (True, True)
    assert svc.get_user(conn, winner) is None and conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table, col in (("event_participants", "user_id"), ("event_entries", "user_id"), ("event_prizes", "user_id"),
                       ("event_raffles", "winner_id"), ("financial_transactions", "user_id")):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", (winner,)).fetchone()[0] == 0, table
    # the wheel of that event still opens for the other one
    raffle = events.view(conn, events.get(conn, ev["id"]), svc.get_user(conn, other),
                         now=t + timedelta(seconds=30))["raffle"]
    assert raffle["state"] == "done" and all(h["user_id"] != winner for h in raffle["history"])
    # the second participant goes the same way
    svc.delete_account(conn, owner, other, key())
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_delete_guards_and_the_grant(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Жертв", last="Удаления")
    admin = make_user(first="Админ")
    svc.set_role(conn, owner, admin["id"], "admin", svc.new_key())
    with pytest.raises(svc.ServiceError) as e:  # без права — нельзя
        svc.delete_account(conn, admin, u["id"], key())
    assert e.value.code == "forbidden"
    with pytest.raises(svc.ServiceError) as e:  # владельца нельзя
        svc.delete_account(conn, owner, owner["id"], key())
    assert e.value.code == "owner"
    grantee = make_user(first="Доверенный")
    svc.set_grants(conn, owner, grantee["id"], {"delete_accounts": True}, key())
    actor = svc.get_user(conn, grantee["id"])
    with pytest.raises(svc.ServiceError) as e:  # себя нельзя и с правом
        svc.delete_account(conn, actor, grantee["id"], key())
    assert e.value.code == "self"
    deleted, _ = svc.delete_account(conn, actor, u["id"], key())  # выданное право работает
    assert deleted and svc.get_user(conn, u["id"]) is None
    # удалённого нет и в «Команде»
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    ids = [i["id"] for i in client.get("/api/admin/team", headers=headers(999)).json()["items"]]
    assert u["id"] not in ids
    # право выдаётся и отзывается через общий механизм грантов
    assert "delete_accounts" in svc.grants_of(svc.get_user(conn, grantee["id"]))
    r = client.post(f"/api/admin/team/{grantee['id']}/grants",
                    json={"grants": {"delete_accounts": False}, "idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 200 and "delete_accounts" not in r.json()["grants"]
