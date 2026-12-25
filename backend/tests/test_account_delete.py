"""01.12: полное удаление аккаунта из «Команды». Удаляются все данные человека, чужие ссылки на него обнуляются,
в журнале остаётся ACCOUNT_DELETED под актором. После удаления живая реферальная ссылка регистрирует человека
с нуля — это и есть «сброс» для потерявшихся в системе.
18.12 (ТЗ онбординга §14): удаление — только владельца, правом больше не делятся; уходят и «Карьера», LP, лимиты,
качество, опросы, заявки на инструкторство; в журнале — внутренний номер и счётчики, без имени и Telegram ID;
тест обходит все внешние ключи схемы к users — новая таблица не может остаться за кадром."""

import json
import sqlite3
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, events, finance, invites, notify, polls, recruiting, training, violations, waves
from app import services as svc
from app.api import create_app
from app.timeutil import today_local
from scripts import stand

from .conftest import requisites
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_polls import deliver, mk, opts

FORM = {"full_name": "Агмалетдинов Руслан Рашитович", "age": 25, "metro": "Чкаловская", "min_days": 3,
        "training_days": [1, 3], "communication": 8, "truthful": True, "consent": True}


def links_to_users(conn) -> list[tuple[str, str]]:
    """(table, column) of every foreign key to users in the live schema."""
    out = set()
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
        for fk in conn.execute(f"PRAGMA foreign_key_list({table})"):
            if fk["table"] == "users":
                out.add((table, fk["from"]))
    return sorted(out)


def aim_at(conn, user_id: int, links) -> list[str]:
    """Point one row of every (table, column) at the person: a copy of a row that already exists (it satisfies every
    NOT NULL and foreign key of its table); where a copy does not fit a unique index, the row itself changes hands.
    Returns the references the scenario has no row for."""
    missing = []
    for table, column in links:
        if conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ? LIMIT 1", (user_id,)).fetchone():
            continue
        rows = conn.execute(f"SELECT * FROM {table} WHERE {column} IS NOT NULL LIMIT 50").fetchall()
        if not rows:
            missing.append(f"{table}.{column}")
            continue
        pk = [c["name"] for c in conn.execute(f"PRAGMA table_info({table})") if c["pk"]]
        done = False
        for row in rows:  # a copy first
            data = dict(row)
            if len(pk) == 1:
                data.pop(pk[0])  # a rowid alias: the copy takes the next number
            data[column] = user_id
            try:
                cols = ",".join(f'"{k}"' for k in data)
                conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' * len(data))})",
                             tuple(data.values()))
            except sqlite3.IntegrityError:
                continue
            done = True
            break
        if not done:  # the copy does not fit a unique index — an existing row is re-pointed
            for i in range(len(rows)):
                try:
                    conn.execute(f"UPDATE {table} SET {column} = ? WHERE rowid = "
                                 f"(SELECT rowid FROM {table} WHERE {column} IS NOT NULL LIMIT 1 OFFSET {i})", (user_id,))
                except sqlite3.IntegrityError:
                    continue
                done = True
                break
        if not done:
            missing.append(f"{table}.{column}")
    return missing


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
    assert event["user_id"] == owner["id"] and event["actor_id"] == 999
    # 18.12 (§14): the journal keeps the fact and the scope — the internal number and the counters, no name, no Telegram ID
    kept = json.dumps([event["description"], event["old_value"], event["new_value"]], ensure_ascii=False)
    assert "Агмалетдинов" not in kept and "trrrrttttt" not in kept and str(tg) not in kept
    old = json.loads(event["old_value"])
    assert (old["user_id"], old["status"], old["account_state"]) == (uid, "approved", "blocked")
    assert old["removed"]["applications"] == 1 and old["removed"]["group_members"] == 1
    assert old["removed"]["event_logs"] >= 1 and "telegram_id" not in old and "name" not in old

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
    # 18.12 (§15): the request he made on another candidate's application stays in that candidate's history — without him
    (request,) = training.requests_of(conn, app_id)
    assert request["initiator"] is None and request["initiator_tg"] is None and request["candidate"] == "Клик Тестов"


def test_an_event_participant_and_the_wheel_winner_are_deleted_too(conn, make_user):
    """10.12 (регрессия к миграции 72): участник события, победитель колеса и получатель бонуса — записи в таблицах
    событий ссылаются на человека. До исправления удаление такого аккаунта падало по FOREIGN KEY.
    18.12: последний победитель забывается — колесо открывается и крутится снова, бонус ему не начислить."""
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
    assert raffle["winner"] is None and raffle["can_spin"] and events.get(conn, ev["id"])["raffle_winner_id"] is None
    with pytest.raises(svc.ServiceError) as e:  # there is nobody to pay the bonus to
        events.raffle_bonus(conn, owner, ev["id"], 1500, svc.new_key())
    assert e.value.code == "no_winner"
    # the second participant goes the same way
    svc.delete_account(conn, owner, other, key())
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_delete_guards_and_is_owner_only(conn, make_user):
    """01.12: владельца и себя — нельзя. 18.12 (ТЗ онбординга §14, §16): удаление — только владельца: правом больше
    не делятся (эндпоинт разрешений его отвергает, в каталоге его нет), строка, вставленная в user_grants в обход
    API, не действует."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Жертв", last="Удаления")
    admin = make_user(first="Админ")
    svc.set_role(conn, owner, admin["id"], "admin", svc.new_key())
    with pytest.raises(svc.ServiceError) as e:  # администратор — не владелец
        svc.delete_account(conn, admin, u["id"], key())
    assert e.value.code == "forbidden" and svc.get_user(conn, u["id"]) is not None
    with pytest.raises(svc.ServiceError) as e:  # владельца нельзя
        svc.delete_account(conn, owner, owner["id"], key())
    assert e.value.code == "owner"
    grantee = make_user(first="Доверенный")
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    r = client.post(f"/api/admin/team/{grantee['id']}/grants",
                    json={"grants": {"delete_accounts": True}, "idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 422 and r.json()["code"] == "bad_capability"
    assert "delete_accounts" not in {i["capability"] for i in client.get(
        "/api/admin/grants-catalog", headers=headers(999)).json()["items"]}
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at) VALUES (?, 'delete_accounts', ?)",
                 (grantee["id"], svc.now_iso()))  # в обход API
    with pytest.raises(svc.ServiceError) as e:  # выданное не действует
        svc.delete_account(conn, svc.get_user(conn, grantee["id"]), u["id"], key())
    assert e.value.code == "forbidden" and svc.get_user(conn, u["id"]) is not None
    deleted, _ = svc.delete_account(conn, owner, u["id"], key())  # владелец — может
    assert deleted and svc.get_user(conn, u["id"]) is None
    # удалённого нет и в «Команде»
    ids = [i["id"] for i in client.get("/api/admin/team", headers=headers(999)).json()["items"]]
    assert u["id"] not in ids


def test_migration_86_owner_only_deletion():
    """18.12 (ТЗ онбординга §14): выданные раньше права «Удаление аккаунтов» снимаются миграцией, прочие остаются;
    решённое нарушение переживает перестройку таблицы и может остаться без того, кто его решил."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA)
    for number, step in enumerate(db.MIGRATIONS[:85], start=1):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if callable(step):
            step(conn)
        else:
            db._run_script(conn, step)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("""INSERT INTO users (telegram_id, username, first_name, last_name, status, created_at)
                    VALUES (1, 'a', 'А', 'А', 'approved', '2026-01-01')""")
    conn.execute("""INSERT INTO user_grants (user_id, capability, granted_at)
                    VALUES (1, 'delete_accounts', '2026-01-01'), (1, 'review', '2026-01-01')""")
    conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days, actual_days,
                    status, resolution_admin_id, resolution_comment, resolved_at, created_at)
                    VALUES (1, '2025-12-29', '2025-01-04', 3, 1, 'waived', 1, 'тест', 't', 't')""")
    db.migrate(conn)
    rows = {r["capability"] for r in conn.execute("SELECT capability FROM user_grants WHERE user_id = 1")}
    assert rows == {"review"}
    kept = conn.execute("SELECT * FROM attendance_violations").fetchone()
    assert (kept["id"], kept["status"], kept["resolution_comment"], kept["resolved_at"]) == (1, "waived", "тест", "t")
    assert {r[1] for r in conn.execute("PRAGMA index_list(attendance_violations)")} >= {
        "ix_violations_status", "ix_violations_kind_week"}
    conn.execute("UPDATE attendance_violations SET resolution_admin_id = NULL")  # the resolver's account is gone
    with pytest.raises(sqlite3.IntegrityError):  # a resolved row still needs its comment and time
        conn.execute("UPDATE attendance_violations SET resolution_comment = NULL")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    conn.close()


def sample_rows(conn, people) -> None:
    """One row in the tables the stand's week does not touch — the walk below needs a model to copy in every table."""
    owner, maria = people["owner"], svc.get_user_by_tg(conn, 1005)
    dmitry = svc.get_user_by_tg(conn, 1004)
    mid = maria["id"]
    t = svc.now_iso()
    conn.execute("INSERT INTO group_members (user_id, kind, state, checked_at) VALUES (?, 'main', 'member', ?)", (mid, t))
    conn.execute("INSERT INTO group_invites (user_id, kind, link, created_at, expires_at) VALUES (?, 'main', 't.me/x', ?, ?)",
                 (mid, t, t))
    conn.execute("INSERT INTO product_access (user_id, product, granted_at, granted_by) VALUES (?, 'work', ?, 999)", (mid, t))
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at) VALUES (?, 'review', ?)", (mid, t))
    requisites(conn, maria)
    conn.execute("""INSERT INTO payout_batches (title, period_from, period_to, rates, total, created_by, created_at)
                    VALUES ('Март', '2026-03-01', '2026-03-31', '{}', 0, 999, ?)""", (t,))
    conn.execute("""INSERT INTO payout_items (batch_id, user_id, role, personal_volume, team_volume, base_calc, base,
                                             bonuses, fines, deductions, total, carried_debt)
                    VALUES ((SELECT MAX(id) FROM payout_batches), ?, 'employee', 1, 0, 1, 0, 0, 0, 0, 0, 0)""", (mid,))
    # 25.12 (ТЗ «Пешеходы» №15): the wizard's draft with a photo and a «Выплачено» mark on the item above
    conn.execute("INSERT INTO payout_drafts (user_id, state, revision, created_at, updated_at) VALUES (?, '{}', 1, ?, ?)",
                 (mid, t, t))
    conn.execute("INSERT INTO payout_draft_files (user_id, mime, data, sha256, created_at) VALUES (?, 'image/png', x'00', 's', ?)",
                 (mid, t))
    conn.execute("""INSERT INTO payout_marks (payout_item_id, user_id, amount, marked_by, marked_at)
                    VALUES ((SELECT MAX(id) FROM payout_items), ?, 500, 999, ?)""", (mid, t))
    conn.execute("INSERT INTO broadcasts (author_id, audience, text, created_at) VALUES (999, 'all', 'Текст', ?)", (t,))
    broadcast = conn.execute("SELECT MAX(id) FROM broadcasts").fetchone()[0]
    conn.execute("INSERT INTO broadcast_deliveries (broadcast_id, user_id, delivered, sent_at) VALUES (?, ?, 1, ?)",
                 (broadcast, mid, t))
    conn.execute("INSERT INTO broadcast_replies (broadcast_id, user_id, text, created_at) VALUES (?, ?, 'Принял', ?)",
                 (broadcast, mid, t))
    conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days, actual_days,
                                                      created_at) VALUES (?, '2026-01-05', '2026-01-11', 3, 1, ?)""", (mid, t))
    conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days, actual_days,
                    status, resolution_admin_id, resolution_comment, resolved_at, created_at)
                    VALUES (?, '2025-12-29', '2025-01-04', 3, 1, 'waived', ?, 'тест', 't', 't')""", (mid, owner["id"]))
    conn.execute("INSERT INTO payment_profile_log (user_id, old_value, new_value, actor, created_at) VALUES (?, NULL, '{}', 999, 't')",
                 (mid,))
    conn.execute("""INSERT INTO goals (title, kind, target, date_from, date_to, user_id, created_by, created_at)
                    VALUES ('Личная', 'personal', 10, '2026-01-05', '2026-01-11', ?, 999, ?)""", (mid, t))
    conn.execute("INSERT INTO goal_participants (goal_id, user_id, joined_at) VALUES ((SELECT MAX(id) FROM goals), ?, ?)",
                 (dmitry["id"], t))
    conn.execute("INSERT INTO ladder_status_history (user_id, new_status, kind, changed_by, changed_at) "
                 "VALUES (?, 'GRINDER', 'promotion', 999, 't')", (mid,))
    conn.execute("INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at) "
                 "VALUES (?, 'promote', 'GRINDER', '[]', 0, 't')", (mid,))
    conn.execute("""INSERT INTO ladder_exceptions (user_id, week_start, month, status, kind, reason, granted_by, granted_at)
                    VALUES (?, '2026-01-05', '2026-01', 'active', 'excused', 'тест', 999, 't')""", (mid,))
    conn.execute("INSERT INTO manuals (title, created_at, created_by) VALUES ('Методичка', 't', 999)")
    conn.execute("INSERT INTO manual_access (manual_id, user_id, granted_at) VALUES ((SELECT MAX(id) FROM manuals), ?, 't')",
                 (mid,))
    conn.execute("""INSERT INTO manual_sections (manual_id, position, title, html, hash, updated_at)
                    VALUES ((SELECT MAX(id) FROM manuals), 1, 'Раздел', '<p>x</p>', 'h', 't')""")
    conn.execute("INSERT INTO manual_progress (user_id, section_id, hash, read_at) "
                 "VALUES (?, (SELECT MAX(id) FROM manual_sections), 'h', 't')", (mid,))
    conn.execute("UPDATE networks SET trainer_id = ? WHERE id = (SELECT MIN(id) FROM networks)",
                 (people["trainer"]["id"],))
    conn.execute("INSERT INTO quality_marks (user_id, week_start, pct, set_by, set_at) VALUES (?, '2026-01-05', 90, 999, 't')",
                 (mid,))
    conn.execute("INSERT INTO instructor_requests (user_id, created_at) VALUES (?, 't')", (mid,))
    # 25.12 (ТЗ «Пешеходы» №16): заявка на замену номера — данные сотрудника, уходят с аккаунтом
    conn.execute("INSERT INTO contact_requests (user_id, requested_by, status, reason, created_at) "
                 "VALUES (?, 999, 'sent', 'номер не отвечает', 't')", (mid,))
    # 25.12 (ТЗ «Пешеходы» №10): a confirmed work check — the measurement goes with the person's account
    conn.execute("""INSERT INTO work_checks (user_id, kind, units, status, created_by, created_at)
                    VALUES (?, 'cumulative', 20, 'confirmed', 999, '2026-10-15T16:00:00+03:00')""", (mid,))
    conn.execute("INSERT INTO training_day_trainers (training_date, trainer_id, recommended, set_at) VALUES ('2030-01-10', ?, 2, ?)",
                 (mid, t))
    # 18.12 (ТЗ онбординга §5): a wave — its author, its trainer and one invitation
    conn.execute("""INSERT INTO training_waves (training_date, training_time, training_location, created_by, created_at)
                    VALUES ('2030-01-11', '12:00', 'Азия', ?, 't')""", (mid,))
    wave = conn.execute("SELECT MAX(id) FROM training_waves").fetchone()[0]
    conn.execute("INSERT INTO training_wave_trainers (wave_id, trainer_id, recommended) VALUES (?, ?, 2)", (wave, mid))
    conn.execute("""INSERT INTO training_invitations (wave_id, application_id, user_id, delivered, invited_at, trainer_id)
                    VALUES (?, (SELECT MIN(id) FROM applications), ?, 1, 't', ?)""", (wave, mid, mid))
    conn.execute("INSERT INTO fund_accruals (event_key, kind, user_id, amount, created_at) "
                 "VALUES ('sample:1', 'lazy_tax', ?, 250, 't')", (mid,))
    # 25.12 (ТЗ «Пешеходы» №11): начисление единиц магазина — уходит с аккаунтом (_OWN_ROWS)
    conn.execute("""INSERT INTO shop_accruals (user_id, kind, period_from, period_to, proposed_units, units,
                    status, created_by, created_at) VALUES (?, 'accrual', '2030-01-01', '2030-01-07', 40, 40,
                    'confirmed', 999, 't')""", (mid,))
    # 25.12 (ТЗ «Пешеходы» №7): a conversion of the lazy pool and its write-off go with the person's account (_OWN_ROWS)
    conversion = conn.execute("""INSERT INTO lazy_conversions (user_id, pool_units, rate_base, rate_lazy, unit_rate,
                               fine_units, remainder_units, created_by, created_at) VALUES (?, 60, 120, 100, 120, 10, 0, 999, 't')""",
                              (mid,)).lastrowid
    conn.execute("INSERT INTO lazy_writes (user_id, units, kind, conversion_id, created_at) VALUES (?, 60, 'lazy_conversion', ?, 't')",
                 (mid, conversion))
    # 18.12 (ТЗ финансов §13–14): sample collection + participant and subscription + member
    conn.execute("""INSERT INTO collections (title, mode, kind, organizer_id, version, created_by, created_at, updated_at)
                    VALUES ('Пробный сбор', 'voluntary', 'free', ?, 1, 999, 't', 't')""", (mid,))
    col = conn.execute("SELECT MAX(id) FROM collections").fetchone()[0]
    conn.execute("""INSERT INTO collection_participants (collection_id, user_id, status, created_at, updated_at)
                    VALUES (?, ?, 'joined', 't', 't')""", (col, mid))
    conn.execute("""INSERT INTO subscriptions (title, price, period_days, version, created_by, created_at, updated_at)
                    VALUES ('Пробная подписка', 500, 30, 1, 999, 't', 't')""")
    sub = conn.execute("SELECT MAX(id) FROM subscriptions").fetchone()[0]
    conn.execute("""INSERT INTO subscription_members (subscription_id, user_id, status, created_at, updated_at)
                    VALUES (?, ?, 'active', 't', 't')""", (sub, mid))
    conn.execute("INSERT INTO alice_qr (image, created_at, created_by) VALUES ('x', 't', 999)")
    qr = conn.execute("SELECT MAX(id) FROM alice_qr").fetchone()[0]
    conn.execute("INSERT INTO alice_qr_assign (qr_id, user_id, assigned_at, assigned_by) VALUES (?, ?, 't', 999)", (qr, mid))
    conn.execute("INSERT INTO alice_tasks (user_id, qr_id, query, started_at) VALUES (?, ?, 'запрос', 't')", (mid, qr))
    conn.execute("INSERT INTO alice_topics (user_id, chat_id, thread_id, created_at) VALUES (?, -1001, 5, 't')", (mid,))
    shift = conn.execute("SELECT id, user_id FROM shifts WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()
    conn.execute("""INSERT INTO shift_change_requests (shift_id, user_id, start_time, end_time, location, status, created_at)
                    VALUES (?, ?, '10:00', '18:00', 'Точка', 'expired', 't')""", tuple(shift))
    app = conn.execute("SELECT id, trainer_id FROM applications WHERE trainer_id IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    conn.execute("""INSERT INTO training_requests (application_id, kind, initiator_id, initiator_role, app_version, created_at)
                    VALUES (?, 'start', ?, 'trainer', 1, 't')""", (app["id"], app["trainer_id"]))
    poll, poll_broadcast, _, _ = mk(conn, owner, [mid], allow_suggest=True)
    deliver(conn, poll_broadcast["id"], maria)
    polls.suggest(conn, maria, poll["id"], "Возможно", key())
    polls.vote(conn, maria, poll["id"], [opts(conn, poll["id"])[0]["id"]], key())


def test_deletion_covers_every_reference_in_the_schema(conn):
    """18.12 (ТЗ онбординга §14: «проверить все внешние ключи, ограничения уникальности и связанные записи»).
    The stand's week gives a row in nearly every table; one row of each table that references users is pointed at
    one employee — so the deletion meets every foreign key of the schema, and a new table fails here until it is
    written into the deletion."""
    people = stand.seed(conn)
    sample_rows(conn, people)
    owner, victim = people["owner"], svc.get_user(conn, people["employee"]["id"])
    links = links_to_users(conn)
    assert len(links) >= 60
    rest = [u for u in svc.list_users(conn) if u["id"] not in (owner["id"], victim["id"])][:2]
    before = len(svc.list_users(conn))
    conn.execute("UPDATE users SET referrer_id = ? WHERE id = ?", (victim["id"], rest[0]["id"]))
    conn.execute("UPDATE users SET instructor_id = ? WHERE id = ?", (victim["id"], rest[1]["id"]))
    missing = aim_at(conn, victim["id"], [link for link in links if link[0] != "users"])
    assert not missing, f"в сценарии нет строки-образца: {missing}"

    assert svc.delete_account(conn, owner, victim["id"], key()) == (True, True)
    assert svc.get_user(conn, victim["id"]) is None
    # 18.12 (§4): the dates he was ready to teach on went with him — and are counted in the journal
    marks = json.loads(conn.execute("SELECT old_value FROM event_logs WHERE event_type = 'ACCOUNT_DELETED' ORDER BY id DESC"
                                    ).fetchone()[0])["removed"]
    assert marks["training_day_trainers"] == 1
    # 18.12 (§5): the waves he taught in and the invitation that pointed at him are counted too
    assert marks["training_wave_trainers"] == 1 and marks["training_invitations"] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    left = [f"{t}.{c}" for t, c in links
            if conn.execute(f"SELECT 1 FROM {t} WHERE {c} = ?", (victim["id"],)).fetchone()]
    assert not left, f"на удалённого остались ссылки: {left}"
    assert svc.get_user(conn, rest[0]["id"])["referrer_id"] is None
    assert svc.get_user(conn, rest[1]["id"])["instructor_id"] is None
    assert len(svc.list_users(conn)) == before - 1  # только он
    assert conn.execute("SELECT 1 FROM event_logs WHERE actor_id = ?", (victim["telegram_id"],)).fetchone() is None


def test_history_of_others_stays_without_the_person(conn, make_user):
    """18.12 (§14–15): his own rows of the later modules go with the account; what belongs to other people and only
    pointed at him stays — the poll keeps its option and the other votes, the fund keeps its sums, other people's
    journal lines keep their events."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Пётр", last="Удалённый")
    other = make_user(first="Оля", last="Осталась")
    uid = u["id"]
    conn.execute("""INSERT INTO ladder_weeks (user_id, week_start, done, rejected, plan, pct, fulfillment, flags, computed_at)
                    VALUES (?, '2026-01-05', 3, 0, 3, 100.0, NULL, '', 't')""", (uid,))
    conn.execute("INSERT INTO ladder_status_history (user_id, new_status, kind, changed_by, changed_at) "
                 "VALUES (?, 'CHAMP', 'promotion', 999, 't')", (uid,))
    conn.execute("INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at) "
                 "VALUES (?, 'promote', 'CHAMP', '[]', 0, 't')", (uid,))
    conn.execute("INSERT INTO ladder_rank_snapshots (user_id, week_start, place, lp_total) VALUES (?, '2026-01-05', 3, 10)",
                 (uid,))
    conn.execute("""INSERT INTO lp_transactions (user_id, delta, kind, category, status, balance_after, created_by, created_at)
                    VALUES (?, 10, 'award', 'test', 'active', 10, 999, 't')""", (uid,))
    conn.execute("INSERT INTO limit_requests (user_id, shift_date, volume, created_at) VALUES (?, '2026-01-05', 10, 't')", (uid,))
    conn.execute("INSERT INTO quality_marks (user_id, week_start, pct, set_by, set_at) VALUES (?, '2026-01-05', 90, 999, 't')",
                 (uid,))
    conn.execute("INSERT INTO instructor_requests (user_id, created_at) VALUES (?, 't')", (uid,))
    conn.execute("INSERT INTO fund_accruals (event_key, kind, user_id, amount, created_at) "
                 "VALUES ('lazy_tax:1', 'lazy_tax', ?, 250, 't')", (uid,))
    poll, broadcast, _, _ = mk(conn, owner, [uid, other["id"]], allow_suggest=True,
                               options=[{"text": "Да"}, {"text": "Нет"}])
    deliver(conn, broadcast["id"], u)
    deliver(conn, broadcast["id"], other)
    o = opts(conn, poll["id"])
    polls.vote(conn, u, poll["id"], [o[0]["id"]], key())
    polls.suggest(conn, u, poll["id"], "Возможно", key())
    polls.vote(conn, other, poll["id"], [opts(conn, poll["id"])[2]["id"]], key())
    conn.execute("INSERT INTO notify_queue (chat_id, category, text, created_at) VALUES (?, 'shift', 'сводка', 't')",
                 (u["telegram_id"],))
    conn.execute("INSERT INTO event_logs (user_id, actor_id, event_type, new_value, idempotency_key, created_at) "
                 "VALUES (?, ?, 'MANUAL_BONUS', '{}', 'k-other-1', 't')", (other["id"], u["telegram_id"]))
    conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days, actual_days,
                    status, resolution_admin_id, resolution_comment, resolved_at, created_at)
                    VALUES (?, '2025-12-29', '2025-01-04', 3, 1, 'waived', ?, 'уважительная причина', 't', 't')""",
                 (other["id"], uid))  # the violation of another person that he waived

    assert svc.delete_account(conn, owner, uid, key()) == (True, True)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table in ("ladder_weeks", "ladder_status_history", "ladder_recommendations", "ladder_rank_snapshots",
                  "lp_transactions", "limit_requests", "quality_marks", "instructor_requests", "poll_votes",
                  "broadcast_deliveries"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,)).fetchone()[0] == 0, table
    # the fund keeps its sums; the accrual only forgot whose payout it came from
    assert conn.execute("SELECT user_id, amount FROM fund_accruals WHERE event_key = 'lazy_tax:1'").fetchone()[:] == (
        None, 250)
    # the poll: the option he suggested stays without him, the other vote stays
    res = polls.results(conn, polls.get(conn, poll["id"]), with_names=True)
    assert [(x["text"], x["votes"], x["suggested_by"]) for x in res["options"]] == [("Да", 0, None), ("Нет", 0, None),
                                                                                   ("Возможно", 1, None)]
    assert res["total_voters"] == 1 and polls.view(conn, polls.get(conn, poll["id"]), other)["my"]["voted"]
    # other people's journal lines keep their events without him; nothing is queued for his chat any more
    (line,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'MANUAL_BONUS'").fetchall()
    assert line["user_id"] == other["id"] and line["actor_id"] == 0
    # the violation he waived stays in the other person's history, without the name of the one who decided
    (v,) = conn.execute("SELECT * FROM attendance_violations WHERE user_id = ?", (other["id"],)).fetchall()
    assert v["status"] == "waived" and v["resolution_admin_id"] is None
    assert violations.public(conn, dict(v))["resolved_by"] is None
    assert "НАРУШЕНИЕ ПОГАШЕНО" in notify.violation_archive_text(dict(v), other, None, None)
    assert conn.execute("SELECT COUNT(*) FROM notify_queue WHERE chat_id = ?", (u["telegram_id"],)).fetchone()[0] == 0
    event = conn.execute("SELECT * FROM event_logs WHERE event_type = 'ACCOUNT_DELETED'").fetchone()
    removed = json.loads(event["old_value"])["removed"]
    assert removed["lp_transactions"] == 1 and removed["poll_votes"] == 1 and removed["instructor_requests"] == 1
    assert "fund_accruals" not in removed  # it was not removed — only detached


def test_the_waves_stay_when_people_are_deleted(conn, make_user):
    """18.12 (ТЗ онбординга §5, §14): the candidate's invitations go with the questionnaire and the journal; a deleted
    trainer leaves the waves and the lists of the dates — the waves keep other people's answers."""
    from .test_questionnaire_experience import new_candidate
    from .test_training_waves import day_with

    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = make_user(first="Вера")
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (vera["id"],))
    a = new_candidate(conn, make_user, 7300)
    b = new_candidate(conn, make_user, 7301)
    tue = day_with(1)
    wave, _, _ = waves.create(conn, owner, tue, "12:00", "Азия", [a["id"], b["id"]], [(vera["id"], 2)], key())
    (invited_a,) = conn.execute("SELECT id FROM training_invitations WHERE application_id = ?", (a["id"],)).fetchone()
    waves.answer(conn, 7300, invited_a, True)

    assert svc.delete_account(conn, owner, vera["id"], key()) == (True, True)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM training_wave_trainers").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM training_day_trainers").fetchone()[0] == 0
    view = waves.wave_view(conn, wave["id"])
    assert view["trainers"] == [] and view["counts"]["can"] == 1 and view["counts"]["total"] == 2
    marks = json.loads(conn.execute("SELECT old_value FROM event_logs WHERE event_type = 'ACCOUNT_DELETED'").fetchone()[0])["removed"]
    assert marks["training_wave_trainers"] == 1 and marks["training_day_trainers"] == 1 and "training_invitations" not in marks

    assert svc.delete_account(conn, owner, a["user_id"], key()) == (True, True)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    view = waves.wave_view(conn, wave["id"])
    assert view["counts"]["total"] == 1 and view["can"] == []  # his invitation and his answer are gone
    assert [i["application_id"] for i in view["waiting"]] == [b["id"]]  # the other candidate's invitation stays
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE event_type = 'INVITATION_ANSWERED'").fetchone()[0] == 0
    assert recruiting.view(conn, recruiting.get(conn, b["id"]))["invitations"] == [{
        "wave_id": wave["id"], "date": tue, "time": "12:00", "location": "Азия", "status": "invited", "answer_title": None,
        "overdue": False, "changes": 0, "late_answer": None, "wave_status": "sent"}]
    # nobody is reminded about the deleted candidate: the step of the scheduler sees nobody there
    assert waves.due(conn)[1] == 0