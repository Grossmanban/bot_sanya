"""18.12 (ТЗ онбординга, этап 1): блок анкеты «Предыдущий опыт работы» — четыре варианта, сфера без общения,
направления с общением из редактируемого списка, необязательная продолжительность; правка анкеты в той же записи
(POST /api/me/application); список направлений в настройках; что видят персонал и тренер. Рейтинг и фильтры — этап 6,
актуализация старых анкет и отказ — этап 3."""

import json

import pytest
from fastapi.testclient import TestClient

from app import app_settings, db, recruiting, training
from app import services as svc
from app.api import create_app
from app.auth import sign_init_data
from app.config import settings

from .test_api import headers
from .test_features import FakeNotifier, run
from .test_recruiting import FORM, invited

EXP = {"exp_kind": "people", "exp_people": ["Продажи", "Промоутер"], "exp_duration": "6 месяцев"}


def aswho(telegram_id, first="Оля"):
    return {"X-Telegram-Init-Data": sign_init_data({"id": telegram_id, "first_name": first}, settings.bot_token)}


def new_candidate(conn, make_user, telegram_id, form=None, **over):
    """A candidate sent the questionnaire by a live link; returns the application."""
    friend = make_user(first="Аня")
    invited(conn, friend, telegram_id)
    _, app = recruiting.submit(conn, {"id": telegram_id, "username": "cand"}, {**(form or FORM), **over})
    return app


# ---------------------------------------------------------------- the block itself


def test_four_answers_are_stored_and_named(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    cases = [
        ({"exp_kind": "none"}, "Не работал"),
        ({"exp_kind": "no_people", "exp_sphere": "  кофейня   на Пятницкой "}, "Работал без общения с людьми — кофейня на Пятницкой"),
        ({"exp_kind": "people", "exp_people": ["Продажи"], "exp_duration": "1 год"}, "Работал с людьми — Продажи · 1 год"),
        ({"exp_kind": "both", "exp_sphere": "кофейня", "exp_people": ["Продажи", "Промоутер"]},
         "Работал и с людьми, и без — Продажи, Промоутер, без людей: кофейня"),
    ]
    for n, (exp, text) in enumerate(cases):
        app = new_candidate(conn, make_user, 6100 + n, **exp)
        row = recruiting.get(conn, app["id"])
        assert row["exp_kind"] == exp["exp_kind"] and row["updated_at"] == row["created_at"]
        v = recruiting.view(conn, row)
        assert v["experience"] == text and v["exp_kind"] == exp["exp_kind"]
        assert v["exp_people"] == exp.get("exp_people", []) and v["updated_at"]
        assert recruiting.form_of(row)["exp_kind"] == exp["exp_kind"]
    # what was typed for another answer is not kept: «с людьми» — no sphere, «не работал» — nothing
    row = recruiting.get(conn, new_candidate(conn, make_user, 6190, exp_kind="people", exp_people=["Продажи"],
                                             exp_sphere="кофейня")["id"])
    assert row["exp_sphere"] is None
    row = recruiting.get(conn, new_candidate(conn, make_user, 6191, exp_kind="none", exp_sphere="кофейня",
                                             exp_people=["Продажи"], exp_duration="2 года")["id"])
    assert (row["exp_sphere"], row["exp_people"], row["exp_duration"]) == (None, None, None)


def test_experience_is_checked(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    bad = [
        ({"exp_kind": "no_people"}, "exp_sphere_required"),
        ({"exp_kind": "both", "exp_people": ["Продажи"]}, "exp_sphere_required"),
        ({"exp_kind": "people"}, "exp_people_required"),
        ({"exp_kind": "both", "exp_sphere": "кофейня"}, "exp_people_required"),
        ({"exp_kind": "people", "exp_people": "Продажи"}, "exp_people_required"),  # a string, not a list
        ({"exp_kind": "people", "exp_people": [7]}, "exp_people_required"),
        ({"exp_kind": "people", "exp_people": ["Свой вариант"]}, "exp_people_unknown"),
        ({"exp_kind": "sales", "exp_people": ["Продажи"]}, "bad_exp"),
    ]
    for n, (exp, code) in enumerate(bad):
        with pytest.raises(svc.ServiceError) as e:
            new_candidate(conn, make_user, 6200 + n, **exp)
        assert e.value.code == code and e.value.status == 422, (exp, e.value.code)
    # long texts are cut to 60, not refused; repeats in the list are folded
    app = new_candidate(conn, make_user, 6290, exp_kind="people", exp_people=["Продажи", "Продажи", "Промоутер"],
                        exp_duration="д" * 80)
    v = recruiting.view(conn, app)
    assert v["exp_people"] == ["Продажи", "Промоутер"] and len(v["exp_duration"]) == 60


def test_a_client_from_before_the_update_is_accepted(conn, make_user):
    """The questionnaire without the block (a Mini App opened before the update) is accepted and stored empty —
    the staff see «не заполнено», the update later asks for it."""
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6300)
    assert app["exp_kind"] is None
    v = recruiting.view(conn, app)
    assert v["experience"] is None and v["exp_people"] == [] and v["updated_at"]
    assert recruiting.form_of(app)["exp_kind"] is None
    n = FakeNotifier(conn)
    run(n.application_submitted(app))
    assert not any("Опыт работы" in t for _, t in n.sent)


def test_staff_see_the_experience_on_the_card_and_in_training(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainer = make_user(first="Тренер")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    client.get("/api/me", headers=aswho(999, "Саня"))
    friend = make_user(first="Аня")
    invited(conn, friend, 6400)
    r = client.post("/api/register", json={**FORM, **EXP}, headers=aswho(6400))
    assert r.status_code == 200, r.text
    [notice] = [t for chat, t in n.sent if chat != 6400]
    assert "Опыт работы: Работал с людьми — Продажи, Промоутер · 6 месяцев" in notice
    (a,) = client.get("/api/admin/onboarding?tab=new", headers=headers(999)).json()["items"]
    assert a["experience"] == "Работал с людьми — Продажи, Промоутер · 6 месяцев" and a["exp_people"] == EXP["exp_people"]
    training.assign_trainer(conn, owner, a["id"], trainer["id"], svc.new_key())
    (mine,) = client.get("/api/training", headers=aswho(trainer["telegram_id"], "Тренер")).json()["items"]
    assert mine["experience"] == a["experience"]


# ---------------------------------------------------------------- the update (the same application)


UPDATE = {**FORM, "metro": "Площадь Революции", **EXP}


def test_update_rewrites_the_same_application(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainer = make_user(first="Тренер")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    client.get("/api/me", headers=aswho(999, "Саня"))
    app = new_candidate(conn, make_user, 6500)
    recruiting.set_priority(conn, owner, app["id"], True, svc.new_key())
    training.assign_trainer(conn, owner, app["id"], trainer["id"], svc.new_key())
    before = client.get("/api/me", headers=aswho(6500)).json()["application"]
    assert before["editable"] is True and before["form"]["metro"] == "Чкаловская" and before["form"]["exp_kind"] is None
    assert before["updated"] is False  # sent once — not rewritten yet
    # the clock moves on: updated_at must differ from created_at
    conn.execute("UPDATE applications SET created_at = '2026-12-01T12:00:00+03:00' WHERE id = ?", (app["id"],))

    r = client.post("/api/me/application", json={**UPDATE, "full_name": "Сидоров Пётр Ильич"}, headers=aswho(6500))
    assert r.status_code == 200, r.text
    body = r.json()["application"]
    assert body["status"] == "scheduled" and body["form"]["metro"] == "Площадь Революции"
    me = client.get("/api/me", headers=aswho(6500)).json()["application"]
    assert me["form"]["exp_people"] == EXP["exp_people"] and me["form"]["training_days"] == [1, 3]
    assert me["updated_at"] and me["updated_at"] > "2026-12-01T12:00:00+03:00" and me["updated"] is True
    # one application, not a new one; the status, the priority and the training assignment are untouched
    rows = conn.execute("SELECT * FROM applications WHERE user_id = ?", (app["user_id"],)).fetchall()
    [row] = rows
    assert row["id"] == app["id"] and row["status"] == "scheduled" and row["priority"] == 1
    assert (row["trainer_id"], row["training_date"]) == (trainer["id"], None)
    user = svc.get_user(conn, app["user_id"])
    assert (user["first_name"], user["last_name"]) == ("Пётр Ильич", "Сидоров") and user["status"] == "pending"
    # what changed is in the journal: old and new values, only the changed fields
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'APPLICATION_UPDATED'").fetchall()
    old, new = json.loads(event["old_value"]), json.loads(event["new_value"])
    assert old["metro"] == "Чкаловская" and new["metro"] == "Площадь Революции"
    assert "age" not in new and new["exp_kind"] == "people" and old["exp_kind"] is None
    assert event["actor_id"] == 6500 and event["user_id"] == app["user_id"]
    # a scheduled training survives the update: the date and the trainer stay
    scheduled, _, _ = training.schedule(conn, owner, app["id"], svc.now_local().date(), "11:00", "Европа", trainer["id"], svc.new_key())
    r = client.post("/api/me/application", json=UPDATE, headers=aswho(6500))
    assert r.status_code == 200 and r.json()["application"]["status"] == "scheduled"
    row = recruiting.get(conn, app["id"])
    assert (row["status"], row["training_date"], row["trainer_id"]) == ("scheduled", scheduled["training_date"], trainer["id"])
    events = conn.execute("SELECT old_value, new_value, description FROM event_logs WHERE event_type = 'APPLICATION_UPDATED' "
                          "ORDER BY id").fetchall()
    assert len(events) == 2 and "без изменений" in events[1]["description"] and json.loads(events[1]["new_value"]) == {}


def test_update_is_guarded(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    client.get("/api/me", headers=aswho(999, "Саня"))
    app = new_candidate(conn, make_user, 6600)
    me = aswho(6600)
    assert client.get("/api/me", headers=me).json()["application"]["editable"] is True
    # the block of experience is what the update is for; the consent is given again
    r = client.post("/api/me/application", json={**UPDATE, "exp_kind": None, "exp_people": None}, headers=me)
    assert (r.status_code, r.json()["code"]) == (422, "exp_required")
    r = client.post("/api/me/application", json={**UPDATE, "consent": False}, headers=me)
    assert (r.status_code, r.json()["code"]) == (422, "consent_required")
    r = client.post("/api/me/application", json={**UPDATE, "exp_people": []}, headers=me)
    assert (r.status_code, r.json()["code"]) == (422, "exp_people_required")
    # not this application, a stranger, a person without an account
    assert client.post("/api/me/application", json={**UPDATE, "application_id": app["id"] + 50}, headers=me).status_code == 404
    assert client.post("/api/me/application", json=UPDATE, headers=aswho(6699)).status_code == 404
    assert client.post("/api/me/application", json=UPDATE).status_code == 401
    assert recruiting.get(conn, app["id"])["metro"] == "Чкаловская"  # nothing changed
    # once the person is in the team the questionnaire is read-only
    training.assign_trainer(conn, owner, app["id"], make_user(first="Тренер")["id"], svc.new_key())
    training.start(conn, owner, app["id"], svc.new_key())
    assert client.get("/api/me", headers=me).json()["user"]["status"] == "approved"
    r = client.post("/api/me/application", json=UPDATE, headers=me)
    assert (r.status_code, r.json()["code"]) == (409, "bad_status")
    # a refused questionnaire is not editable either (until «Вернуть в резерв»)
    other = new_candidate(conn, make_user, 6700)
    training.reject(conn, owner, other["id"], "Не вышел на связь", svc.new_key())
    me2 = aswho(6700)
    assert client.get("/api/me", headers=me2).json()["application"]["editable"] is False
    r = client.post("/api/me/application", json=UPDATE, headers=me2)
    assert (r.status_code, r.json()["code"]) == (409, "bad_status")


# ---------------------------------------------------------------- the list of directions


def test_directions_setting(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    owner = headers(999)
    client.get("/api/me", headers=owner)
    assert recruiting.directions(conn) == ["Промоутер", "Продажи", "Обзвон по телефону"]
    # a stranger who opens the app gets the list with the questionnaire
    r = client.get("/api/me", headers=aswho(7777)).json()
    assert r["registered"] is False and r["experience_directions"] == ["Промоутер", "Продажи", "Обзвон по телефону"]
    # the owner edits the list: empty lines are dropped, repeats and too long lines are refused
    url = "/api/admin/settings"
    bad = [[], ["Продажи", "продажи"], ["д" * 41], "Продажи", [["Продажи"]], [""] * 31]
    for value in bad:
        r = client.patch(url, json={"experience_directions": value}, headers=owner)
        assert (r.status_code, r.json()["code"]) == (422, "bad_setting"), value
    r = client.patch(url, json={"experience_directions": [" Продажи ", "", "Колл-центр", "Розничный кассир"]}, headers=owner)
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["experience_directions"] == ["Продажи", "Колл-центр", "Розничный кассир"]
    assert recruiting.directions(conn) == ["Продажи", "Колл-центр", "Розничный кассир"]
    old = new_candidate(conn, make_user, 6800, exp_kind="people", exp_people=["Колл-центр"])
    # an employee has no right to the settings; an admin has
    worker = make_user(first="Работник")
    admin = make_user(first="Админ")
    svc.set_role(conn, svc.get_user_by_tg(conn, 999), admin["id"], "admin", svc.new_key())
    r = client.patch(url, json={"experience_directions": ["Продажи"]}, headers=aswho(worker["telegram_id"]))
    assert r.status_code == 403
    r = client.patch(url, json={"experience_directions": ["Продажи", "Промоутер"]}, headers=aswho(admin["telegram_id"], "Админ"))
    assert r.status_code == 200 and recruiting.directions(conn) == ["Продажи", "Промоутер"]
    # a direction removed from the list can no longer be chosen; what was chosen before keeps its text
    assert recruiting.view(conn, old)["experience"] == "Работал с людьми — Колл-центр"
    with pytest.raises(svc.ServiceError) as e:
        new_candidate(conn, make_user, 6801, exp_kind="people", exp_people=["Колл-центр"])
    assert e.value.code == "exp_people_unknown"


# ---------------------------------------------------------------- migration


def test_migration_keeps_old_questionnaires():
    """A base with questionnaires from before the block: after the migration their new columns are empty and
    everything reads as «не заполнено»."""
    import sqlite3

    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA)
    for number, step in enumerate(db.MIGRATIONS[:84], start=1):  # everything from before migration 85
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if callable(step):
            step(conn)
        else:
            db._run_script(conn, step)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO users (id, telegram_id, first_name, last_name, status, created_at) "
                 "VALUES (5, 5, 'А', 'Б', 'pending', '2026-12-01T12:00:00+03:00')")
    conn.execute("""INSERT INTO applications (user_id, status, full_name, age, metro, min_days, training_days, communication,
                                              consent_at, created_at)
                    VALUES (5, 'new', 'А Б', 20, 'М', 2, '[0]', 5, '2026-12-01T12:00:00+03:00', '2026-12-01T12:00:00+03:00')""")
    db.migrate(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(applications)")}
    assert {"exp_kind", "exp_sphere", "exp_people", "exp_duration", "updated_at"} <= cols
    row = recruiting.get(conn, 1)
    assert row["exp_kind"] is None and row["updated_at"] is None and row["full_name"] == "А Б"
    assert recruiting.view(conn, row)["experience"] is None
    with pytest.raises(sqlite3.IntegrityError):  # the column only takes the four answers
        conn.execute("UPDATE applications SET exp_kind = 'sales' WHERE id = 1")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    conn.close()
