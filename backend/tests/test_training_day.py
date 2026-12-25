"""18.12 (ТЗ онбординга, этап 4): обучающие на дату и их нагрузка — кого можно отметить на дату (владельцы, тренеры,
все с доступом к «Обучению»), рекомендуемое число кандидатов (по умолчанию 1), нагрузка по назначениям обучения на
эту дату, предупреждение при превышении — не блокировка: «Всё равно назначить» в ручном назначении администратором,
у самого тренера и при одобрении запроса с новой датой; старый ручной способ работает как прежде; обучающий не
становится пригласившим или руководителем; миграция 88."""

import json
import sqlite3
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, recruiting, training
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import now_local

from .test_api import headers, key
from .test_questionnaire_experience import new_candidate
from .test_recruiting import FORM

DAY = (now_local().date() + timedelta(days=7)).isoformat()
OTHER = (now_local().date() + timedelta(days=8)).isoformat()


_next = {"tg": 7100}


def candidates(conn, make_user, n):
    """n new candidates; every call continues the Telegram numbers of the previous one."""
    first = _next["tg"]
    _next["tg"] += n
    return [new_candidate(conn, make_user, first + i) for i in range(n)]


def as_trainer(conn, user):
    conn.execute("UPDATE users SET role = 'trainer' WHERE id = ?", (user["id"],))
    return svc.get_user(conn, user["id"])


def put_on(conn, owner, app, trainer, day=DAY, force=False):
    """The old manual way: the trainer, then the date — one candidate at a time, no mass mailing."""
    training.assign_trainer(conn, owner, app["id"], trainer["id"], key())
    return training.schedule(conn, owner, app["id"], date.fromisoformat(day), "11:00", "Азия", trainer["id"], key(), force)[0]


def test_who_can_be_marked_for_a_date_and_how_many_are_recommended(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    pupil = make_user(first="Олег", last="Сидоров")
    helper = make_user(first="Инна", last="Учебнова")
    training.set_access(conn, owner, helper["id"], True, key())
    hidden = make_user(first="Тайна")
    stranger = make_user(first="Незнакомый")
    conn.execute("UPDATE users SET hidden_at = ? WHERE id = ?", (svc.now_iso(), hidden["id"]))
    pool = [t["id"] for t in training.day_pool(conn, DAY)]
    assert pool[:2] == [owner["id"], vera["id"]] and pool[2] == helper["id"] and len(pool) == 3  # the owner, the trainer, «Обучение»
    view = training.day_view(conn, DAY)
    assert (view["current"], view["recommended"], view["assigned"]) == (0, 0, [])
    assert [(t["name"], t["role"], t["ready"], t["recommended"], t["current"]) for t in view["trainers"]] == [
        ("Владелец Саня", "owner", False, 1, 0), ("Кузнецова Вера", "trainer", False, 1, 0),
        ("Учебнова Инна", "employee", False, 1, 0)]

    # a plain employee is not on the list — until they get a candidate on that date
    first = put_on(conn, owner, new_candidate(conn, make_user, 7000), pupil)
    assert pupil["id"] in [t["id"] for t in training.day_pool(conn, DAY)]
    assert training.day_view(conn, DAY)["assigned"] == [
        {"id": first["id"], "full_name": FORM["full_name"], "time": "11:00", "location": "Азия", "trainer_id": pupil["id"],
         "trainer_name": "Сидоров Олег", "confirmed": False}]

    # the list of the date: the named ones replace the old list; the number of candidates — with each
    first_view = training.set_day(conn, owner, DAY, [(vera["id"], 3), (helper["id"], None)], "day-list-one")
    assert [(t["name"], t["ready"], t["recommended"]) for t in first_view["trainers"] if t["ready"]] == [
        ("Кузнецова Вера", True, 3), ("Учебнова Инна", True, 1)]
    assert (first_view["current"], first_view["recommended"]) == (1, 4)
    again = training.set_day(conn, owner, DAY, [(owner["id"], 2)], "day-list-one")  # the same key — nothing new
    assert [(t["name"], t["ready"]) for t in again["trainers"] if t["ready"]] == [("Кузнецова Вера", True), ("Учебнова Инна", True)]
    second = training.set_day(conn, owner, DAY, [(owner["id"], 2)], "day-list-two")
    assert [(t["name"], t["recommended"]) for t in second["trainers"] if t["ready"]] == [("Владелец Саня", 2)]
    assert training.load_on(conn, vera["id"], DAY) == {"current": 0, "recommended": 1, "ready": False}
    assert training.load_on(conn, owner["id"], DAY) == {"current": 0, "recommended": 2, "ready": True}
    assert training.day_view(conn, OTHER)["recommended"] == 0  # another date — its own list
    events = conn.execute("SELECT old_value, new_value FROM event_logs WHERE event_type = 'TRAINING_DAY_SET' ORDER BY id"
                          ).fetchall()
    assert json.loads(events[-1]["new_value"]) == {"date": DAY, "trainers": [[owner["id"], 2]]}
    assert json.loads(events[-1]["old_value"])["trainers"] == [[vera["id"], 3], [helper["id"], 1]] and len(events) == 2
    assert "Вера" not in events[-1]["new_value"] + events[-1]["old_value"]  # the journal keeps the numbers, not the names

    for bad, code in (([(stranger["id"], 1)], "bad_trainer"), ([(hidden["id"], 1)], "bad_trainer"), ([(vera["id"], 0)], "bad_recommended"),
                      ([(vera["id"], 21)], "bad_recommended"), ([(vera["id"], "2")], "bad_recommended"), ([(vera["id"], True)], "bad_recommended")):
        with pytest.raises(svc.ServiceError) as e:
            training.set_day(conn, owner, DAY, bad, key())
        assert e.value.code == code
    with pytest.raises(svc.ServiceError) as e:
        training.set_day(conn, owner, (now_local().date() - timedelta(days=1)).isoformat(), [(vera["id"], 1)], key())
    assert e.value.code == "past_date"
    with pytest.raises(svc.ServiceError) as e:  # a plain employee doesn't lead the onboarding
        training.set_day(conn, pupil, DAY, [(vera["id"], 1)], key())
    assert e.value.code == "forbidden"

    client = TestClient(create_app(conn, Notifier(None, conn)))
    training.set_access(conn, owner, vera["id"], True, key())  # the trainer reads the list through «Обучение»
    day = client.get(f"/api/training-day?day={DAY}", headers=headers(999)).json()
    assert [t["ready"] for t in day["trainers"]] == [True, False, False, False] and day["date"] == DAY
    assert client.get("/api/training-day", headers=headers(vera["telegram_id"])).status_code == 200
    assert client.get("/api/training-day", headers=headers(stranger["telegram_id"])).status_code == 403
    assert client.put("/api/admin/training-day", json={"date": DAY, "trainers": [{"id": vera["id"], "recommended": 2}],
                                                       "idempotency_key": key()}, headers=headers(pupil["telegram_id"])).status_code == 403
    r = client.put("/api/admin/training-day", json={"date": DAY, "trainers": [{"id": vera["id"], "recommended": 2}],
                                                    "idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 200 and [(t["name"], t["recommended"]) for t in r.json()["trainers"] if t["ready"]] == [("Кузнецова Вера", 2)]


def test_the_load_is_the_training_already_on_that_date(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    other = as_trainer(conn, make_user(first="Глеб", last="Орлов"))
    c1, c2, c3, c4 = candidates(conn, make_user, 4)
    put_on(conn, owner, c1, vera)
    put_on(conn, owner, c2, vera, force=True)  # past the default 1 — the load counts all the same
    put_on(conn, owner, c3, other)       # another trainer on the same date
    put_on(conn, owner, c4, vera, OTHER)  # the same trainer on another date
    assert training.loads_on(conn, DAY) == {vera["id"]: 2, other["id"]: 1}
    assert training.load_on(conn, vera["id"], DAY)["current"] == 2
    assert training.load_on(conn, vera["id"], OTHER)["current"] == 1
    assert training.load_on(conn, vera["id"], DAY, exclude_app_id=c2["id"])["current"] == 1  # the one being moved is not in the way
    conn.execute("UPDATE applications SET status = 'internship' WHERE id = ?", (c1["id"],))  # the training is over — no load
    assert training.load_on(conn, vera["id"], DAY)["current"] == 1
    day = training.day_view(conn, DAY)
    assert [(a["full_name"], a["trainer_name"]) for a in day["assigned"]] == [(FORM["full_name"], "Кузнецова Вера"), (FORM["full_name"], "Орлов Глеб")]


def test_manual_assignment_warns_but_never_blocks(conn, make_user):
    """ТЗ §21: 1 — the old manual way still assigns a particular candidate; 2 — no mass mailing needed; 9 — the
    trainers for a date are chosen; 10 — past the recommended load there is a warning, not a block."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    c1, c2, c3 = candidates(conn, make_user, 3)
    put_on(conn, owner, c1, vera)  # the first one — within the default 1
    with pytest.raises(svc.ServiceError) as e:  # the second one on the same date — past the recommended
        put_on(conn, owner, c2, vera)
    assert e.value.code == "trainer_overloaded" and "рекомендуется 1" in e.value.message and "Кузнецова Вера" in e.value.message
    row = recruiting.get(conn, c2["id"])
    assert (row["status"], row["training_date"], row["trainer_id"]) == ("scheduled", None, vera["id"])  # nothing was assigned
    put_on(conn, owner, c2, vera, force=True)  # «Всё равно назначить» — the decision is the admin's
    assert recruiting.get(conn, c2["id"])["training_date"] == DAY
    training.set_day(conn, owner, DAY, [(vera["id"], 3)], key())  # the recommended number is the staff's to change
    put_on(conn, owner, c3, vera)
    assert training.load_on(conn, vera["id"], DAY)["current"] == 3
    c4 = candidates(conn, make_user, 4)[0]
    put_on(conn, owner, c4, vera, OTHER)  # another date — the load of that date
    kinds = [r[0] for r in conn.execute("SELECT event_type FROM event_logs WHERE user_id = ? ORDER BY id", (c2["user_id"],))]
    assert kinds[-2:] == ["TRAINER_ASSIGNED", "TRAINING_ASSIGNED"] and kinds.count("TRAINING_ASSIGNED") == 1

    # through the API: 409 without force, 200 with it
    client = TestClient(create_app(conn, Notifier(None, conn)))
    h = headers(999)
    c5 = candidates(conn, make_user, 5)[0]
    training.assign_trainer(conn, owner, c5["id"], vera["id"], key())
    body = {"date": DAY, "time": "12:00", "location": "Азия"}
    r = client.post(f"/api/admin/onboarding/{c5['id']}/training", json={**body, "idempotency_key": key()}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "trainer_overloaded", r.text
    r = client.post(f"/api/admin/onboarding/{c5['id']}/training", json={**body, "idempotency_key": key(), "force": True}, headers=h)
    assert r.status_code == 200 and r.json()["application"]["training_date"] == DAY
    assert client.get("/api/admin/onboarding?tab=scheduled", headers=h).json()["counts"]["scheduled"] == 5


def test_the_trainers_own_date_and_request_approval_count_too(conn, make_user):
    """The trainer's «Назначить дату» and the admin's approval of a change with a new date obey the same rule."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера"))
    c1, c2, c3 = candidates(conn, make_user, 3)
    put_on(conn, owner, c1, vera)
    training.assign_trainer(conn, owner, c2["id"], vera["id"], key())
    with pytest.raises(svc.ServiceError) as e:
        training.schedule_by_trainer(conn, vera, c2["id"], date.fromisoformat(DAY), "12:00", "Азия", key())
    assert e.value.code == "trainer_overloaded"
    a, changed, _ = training.schedule_by_trainer(conn, vera, c2["id"], date.fromisoformat(DAY), "12:00", "Азия", key(), True)
    assert changed and a["training_date"] == DAY
    client = TestClient(create_app(conn, Notifier(None, conn)))
    training.assign_trainer(conn, owner, c3["id"], vera["id"], key())
    r = client.post(f"/api/training/{c3['id']}/schedule", json={"date": DAY, "time": "13:00", "location": "Азия",
                                                                "idempotency_key": key()}, headers=headers(vera["telegram_id"]))
    assert r.status_code == 409 and r.json()["code"] == "trainer_overloaded"
    r = client.post(f"/api/training/{c3['id']}/schedule", json={"date": DAY, "time": "13:00", "location": "Азия",
                                                                "idempotency_key": key(), "force": True},
                    headers=headers(vera["telegram_id"]))
    assert r.status_code == 200 and r.json()["changed"] is True

    # a change request completed by the admin with a new date
    c4 = candidates(conn, make_user, 4)[0]
    put_on(conn, owner, c4, vera, OTHER)
    training.create_request(conn, svc.get_user(conn, c4["user_id"]), c4["id"], "change", "Не могу в этот день", {"date": DAY},
                            key())
    request = training.pending_requests(conn)[0]
    with pytest.raises(svc.ServiceError) as e:
        training.decide(conn, owner, request["id"], True, None, key(), {"date": DAY, "time": "15:00", "location": "Азия"})
    assert e.value.code == "trainer_overloaded"
    assert training.pending_requests(conn)[0]["id"] == request["id"]  # nothing happened — the request waits again
    _, changed, effect = training.decide(conn, owner, request["id"], True, None, key(),
                                         {"date": DAY, "time": "15:00", "location": "Азия", "force": True})
    assert changed and effect["app"]["training_date"] == DAY and not training.pending_requests(conn)


def test_the_trainer_does_not_become_the_inviter_or_the_manager(conn, make_user):
    """ТЗ §11: the four links stay apart — assigning the trainer and the date changes neither the inviter, nor the
    manager, nor the network."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера"))
    app = new_candidate(conn, make_user, 7200)  # came by a live link of the person who invited them
    before = svc.get_user(conn, app["user_id"])
    assert before["referrer_id"] not in (None, vera["id"]) and (before["instructor_id"], before["network_id"]) == (None, None)
    put_on(conn, owner, app, vera, force=True)
    training.set_day(conn, owner, DAY, [(vera["id"], 1)], key())
    after = svc.get_user(conn, app["user_id"])
    assert (after["referrer_id"], after["instructor_id"], after["network_id"]) == (
        before["referrer_id"], None, None)
    row = recruiting.get(conn, app["id"])
    assert (row["referrer_id"], row["trainer_id"]) == (before["referrer_id"], vera["id"])
    trainer = svc.get_user(conn, vera["id"])
    assert (trainer["referrer_id"], trainer["instructor_id"], trainer["network_id"]) == (None, None, None)  # the trainer's own links are not touched either


def test_migration_keeps_the_training_and_adds_the_day_list():
    """A base from before the day list: after migration 88 the training assigned earlier is in place, the table is
    empty, and the unique pair (date, trainer) and the 1–20 range hold."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA)
    for number, step in enumerate(db.MIGRATIONS[:87], start=1):
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if callable(step):
            step(conn)
        else:
            db._run_script(conn, step)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO users (id, telegram_id, username, first_name, last_name, status, created_at) "
                 "VALUES (1, 1, 'a', 'А', 'А', 'approved', '2026-01-01'), (2, 2, 'b', 'Б', 'Б', 'pending', '2026-01-01')")
    conn.execute("""INSERT INTO applications (user_id, status, full_name, age, metro, min_days, training_days, communication,
                                              consent_at, created_at, trainer_id, training_date, training_time, training_location)
                    VALUES (2, 'scheduled', 'Б Б', 20, 'М', 2, '[0]', 5, '2026-01-01', '2026-01-01', 1, '2030-01-10', '11:00', 'Азия')""")
    db.migrate(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    assert training.load_on(conn, 1, "2030-01-10") == {"current": 1, "recommended": 1, "ready": False}
    assert conn.execute("SELECT COUNT(*) FROM training_day_trainers").fetchone()[0] == 0
    assert {r[1] for r in conn.execute("PRAGMA index_list(training_day_trainers)")} == {
        "sqlite_autoindex_training_day_trainers_1", "ix_training_day_trainers_trainer"}
    conn.execute("INSERT INTO training_day_trainers (training_date, trainer_id, recommended, set_at) VALUES ('2030-01-10', 1, 2, 't')")
    with pytest.raises(sqlite3.IntegrityError):  # one row per date and trainer
        conn.execute("INSERT INTO training_day_trainers (training_date, trainer_id, recommended, set_at) VALUES ('2030-01-10', 1, 1, 't')")
    for n, bad in enumerate((0, 21)):  # the recommended number is 1–20
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO training_day_trainers (training_date, trainer_id, recommended, set_at) VALUES (?, 1, ?, 't')",
                         (f"2030-02-0{n + 1}", bad))
    conn.close()
