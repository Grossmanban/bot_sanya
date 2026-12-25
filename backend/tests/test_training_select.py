"""18.12 (ТЗ онбординга, этап 7): окончательный выбор — «Сформировать список» на карточке волны. Выбранные (кто сказал
«могу» и кто ещё не ответил) получают обычное назначение обучения с обучающим — та же запись, подтверждения, напоминания
и история, что при ручном назначении; «Я могу» — подтверждение кандидата, когда в приглашении были те же время и место
(решение 2), иначе кандидат подтверждает обычной кнопкой; согласившиеся, не взятые, — «Не выбран» с коротким
редактируемым сообщением (решение 6); ответ после выбора — только в историю (решение 8); превышение рекомендуемых мест
— предупреждение, не блокировка (409 trainer_overloaded и «Всё равно сформировать»); «Закрыть без выбора»; отменённое
обучение и неявка помнят приглашение (миграция 90); экраны и удаление аккаунтов."""

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import db, recruiting, templates, training, waves
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier, run
from .test_questionnaire_experience import new_candidate
from .test_training_day import as_trainer
from .test_training_waves import THU, TUE, cand, invitations, tg_of


def ready(conn, make_user, start=7600, time="12:00", place="Азия"):
    """A wave on TUE: a, b, c said «могу», d has not answered, e said «не могу»; the messages are delivered; the
    trainers — Вера for one, the owner for two."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    a, b, c, d, e = cand(conn, make_user, start, 5)
    wave, _, _ = waves.create(conn, owner, TUE, time, place, [x["id"] for x in (a, b, c, d, e)],
                              [(vera["id"], 1), (owner["id"], 2)], key())
    conn.execute("UPDATE training_invitations SET delivered = 1 WHERE wave_id = ?", (wave["id"],))
    inv = invitations(conn, wave["id"])
    for x, can in ((a, True), (b, True), (c, True), (e, False)):
        waves.answer(conn, tg_of(conn, x), inv[x["id"]], can)
    return owner, vera, (a, b, c, d, e), wave, inv


def test_the_final_choice_gives_the_usual_assignment(conn, make_user):
    owner, vera, (a, b, c, d, e), wave, inv = ready(conn, make_user)
    worker = make_user(first="Работник")
    # before the choice: the pill counts those waiting for it; the card offers the trainers, their seats and load
    assert waves.pending_choices(conn) == 3
    view = waves.wave_view(conn, wave["id"])
    assert {o["name"]: (o["recommended"], o["current"]) for o in view["options"]} == {"Кузнецова Вера": (1, 0), "Владелец Саня": (2, 0)}
    assert view["seats"] == 3
    pick = [(a["id"], vera["id"]), (c["id"], vera["id"]), (d["id"], owner["id"])]
    with pytest.raises(svc.ServiceError) as x:
        waves.select(conn, worker, wave["id"], "12:00", "Азия", pick, False, key())
    assert x.value.code == "forbidden"
    bad = [(None, "Азия", [(a["id"], vera["id"])], "bad_time"), ("25:00", "Азия", [(a["id"], vera["id"])], "bad_time"),
           ("12:00", "  ", [(a["id"], vera["id"])], "required"), ("12:00", "Азия", [], "nobody"),
           ("12:00", "Азия", [(a["id"], vera["id"]), (a["id"], owner["id"])], "bad_choice"),
           ("12:00", "Азия", [(e["id"], vera["id"])], "not_available"),  # said «не могу»
           ("12:00", "Азия", [(999_999, vera["id"])], "not_available")]
    for at, place, chosen, code in bad:
        with pytest.raises(svc.ServiceError) as x:
            waves.select(conn, owner, wave["id"], at, place, chosen, False, key())
        assert (x.value.code, x.value.status) == (code, 409 if code == "not_available" else 422), (code, x.value.status)
    # Вера is recommended one, two are chosen for her — a warning, not a block: without force nothing is written
    with pytest.raises(svc.ServiceError) as x:
        waves.select(conn, owner, wave["id"], "12:00", "Азия", pick, False, key())
    assert x.value.code == "trainer_overloaded" and x.value.status == 409 and "Всё равно сформировать" in x.value.message
    assert conn.execute("SELECT status FROM training_waves WHERE id = ?", (wave["id"],)).fetchone()[0] == "sent"
    assert [r[0] for r in conn.execute("SELECT status FROM applications WHERE id IN (?, ?, ?) ORDER BY id", (a["id"], c["id"], d["id"]))] == ["new"] * 3

    first = key()
    out, taken, rest, created = waves.select(conn, owner, wave["id"], "12:00", "Азия", pick, True, first)
    assert created and rest == [b["id"]]
    # «Я могу» was the confirmation for those who said it (the invitation named the same time and place); d did not
    # answer — confirms with the usual button
    assert taken == [{"application_id": a["id"], "previous": None, "by_answer": True},
                     {"application_id": c["id"], "previous": None, "by_answer": True},
                     {"application_id": d["id"], "previous": None, "by_answer": False}]
    for x, trainer in ((a, vera), (c, vera), (d, owner)):
        row = recruiting.get(conn, x["id"])
        assert (row["status"], row["training_date"], row["training_time"], row["training_location"], row["trainer_id"]) == (
            "scheduled", TUE, "12:00", "Азия", trainer["id"])
        assert bool(row["training_confirmed_at"]) is (x is not d) and row["trainer_confirmed_at"] is None
    assert [recruiting.get(conn, x["id"])["status"] for x in (b, e)] == ["new", "new"]  # not taken — still candidates
    rows = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT application_id, status, trainer_id FROM training_invitations WHERE wave_id = ?", (wave["id"],))}
    assert rows == {a["id"]: ("selected", vera["id"]), c["id"]: ("selected", vera["id"]), d["id"]: ("selected", owner["id"]),
                    b["id"]: ("not_selected", None), e["id"]: ("cannot", None)}
    assert tuple(conn.execute("SELECT status, training_time, training_location FROM training_waves WHERE id = ?",
                              (wave["id"],)).fetchone()) == ("selected", "12:00", "Азия")
    event = conn.execute("SELECT user_id, actor_id, new_value FROM event_logs WHERE event_type = 'WAVE_SELECTED'").fetchone()
    assert (event[0], event[1]) == (owner["id"], 999)
    assert json.loads(event[2]) == {"wave": wave["id"], "date": TUE, "time": "12:00", "location": "Азия",
                                    "chosen": [[a["id"], vera["id"]], [c["id"], vera["id"]], [d["id"], owner["id"]]],
                                    "not_selected": [b["id"]]}
    # every chosen one went through the usual assignment — the same journal as a manual one
    assigned = [json.loads(r[0]) for r in conn.execute(
        "SELECT new_value FROM event_logs WHERE event_type = 'TRAINING_ASSIGNED' ORDER BY id")]
    assert [(x["trainer"], x["date"]) for x in assigned] == [(vera["id"], TUE), (vera["id"], TUE), (owner["id"], TUE)]
    # the card: the result of the choice; nobody waits for it any more; the taken are not offered on this date again
    view = waves.wave_view(conn, wave["id"])
    assert (view["status"], view["can"], view["waiting"]) == ("selected", [], [])
    assert view["counts"] == {"total": 5, "delivered": 5, "sending": 0, "undelivered": 0, "can": 0, "cannot": 1, "waiting": 0,
                              "overdue": 0, "selected": 3, "not_selected": 1, "left": 0}
    assert [(i["status"], i["application_id"], i["trainer"]["id"] if i["trainer"] else None) for i in view["rest"]] == [
        ("selected", a["id"], vera["id"]), ("not_selected", b["id"], None), ("selected", c["id"], vera["id"]),
        ("selected", d["id"], owner["id"])]
    assert all(i["ended"] is None for i in view["rest"]) and all(i["selected_text"] for i in view["rest"] if i["status"] == "selected")
    assert waves.pending_choices(conn) == 0 and [x["id"] for x in waves.pool(conn, TUE)] == [e["id"], b["id"]]
    again = waves.select(conn, owner, wave["id"], "12:00", "Азия", pick, True, first)  # the same key — the same result
    assert again[0]["id"] == out["id"] and again[1:] == ([], [], False)
    with pytest.raises(svc.ServiceError) as x:
        waves.select(conn, owner, wave["id"], "12:00", "Азия", pick, True, key())
    assert x.value.code == "bad_status"

    # the messages: the taken — the assignment (the trainer confirms, the candidate by the answer or with the button),
    # the one not taken — the short message
    n = FakeNotifier(conn)
    run(waves.notify_choice(conn, n, wave["id"], taken, rest))
    texts = {chat: [text for c, text in n.sent if c == chat] for chat in {c for c, _ in n.sent}}
    (a_text,) = texts[tg_of(conn, a)]
    assert "Вы прошли на обучение" in a_text and "Азия" in a_text and "Кузнецова Вера" in a_text and "12:00" in a_text
    (d_text,) = texts[tg_of(conn, d)]
    assert "подтвердите запись" in d_text and "Владелец Саня" in d_text
    assert texts[tg_of(conn, b)] == [templates.render(conn, "training_not_selected", имя="Пётр Ильич",
                                                       дата=waves.day_text(TUE), день_недели="вторник")]
    assert len(texts[vera["telegram_id"]]) == 2 and all("Обучение кандидата назначено" in t for t in texts[vera["telegram_id"]])
    assert tg_of(conn, c) in texts and tg_of(conn, e) not in texts
    # d confirms with the usual button
    confirmed, changed = recruiting.confirm_training(conn, tg_of(conn, d), d["id"], recruiting.get(conn, d["id"])["version"])
    assert changed and confirmed["training_confirmed_at"]
    # after the choice the answers go to the history only (decision 8): the taken one's «не могу» is seen by the staff,
    # nothing changes by itself — the staff decide (the old cancellation on the candidate's card)
    assert waves.answer(conn, tg_of(conn, b), inv[b["id"]], True)[1] == "same"
    late, what = waves.answer(conn, tg_of(conn, b), inv[b["id"]], False)
    assert what == "late" and (late["status"], late["late_answer"]) == ("not_selected", "cannot")
    late, what = waves.answer(conn, tg_of(conn, a), inv[a["id"]], False)
    assert what == "late" and (late["status"], late["late_answer_title"], late["trainer"]["id"]) == ("selected", "Я не могу", vera["id"])
    assert waves.reply_text(late, "late") == "Список на эту дату уже сформирован. Ваш ответ передан администратору."
    assert recruiting.get(conn, a["id"])["trainer_id"] == vera["id"]
    (shown,) = [i for i in waves.wave_view(conn, wave["id"])["rest"] if i["application_id"] == a["id"]]
    assert shown["late_answer_title"] == "Я не могу" and shown["late_answered_text"]
    # reminders and the repeat do not touch a wave with a choice
    assert waves.due(conn) == ([], 0)
    with pytest.raises(svc.ServiceError) as x:
        waves.resend(conn, owner, wave["id"], key())
    assert x.value.code == "bad_status"


def test_the_time_and_the_place_named_at_the_choice_ask_to_confirm(conn, make_user):
    """The invitation named neither the time nor the place — «Я могу» is not a confirmation: the candidate gets the
    usual «Подтвердите запись». The same when the staff change the time or the place at the choice."""
    owner, vera, (a, b, c, d, e), wave, inv = ready(conn, make_user, time=None, place=None)
    out, taken, rest, created = waves.select(conn, owner, wave["id"], "15:00", "ТЦ «Галерея»", [(a["id"], vera["id"])], False, key())
    assert created and taken == [{"application_id": a["id"], "previous": None, "by_answer": False}]
    assert rest == sorted((b["id"], c["id"])) and (out["time"], out["location"]) == ("15:00", "ТЦ «Галерея»")
    row = recruiting.get(conn, a["id"])
    assert (row["training_time"], row["training_location"], row["training_confirmed_at"]) == ("15:00", "ТЦ «Галерея»", None)
    n = FakeNotifier(conn)
    run(waves.notify_choice(conn, n, wave["id"], taken, rest))
    assert "подтвердите запись" in [text for chat, text in n.sent if chat == tg_of(conn, a)][0]
    # the invitation named the time and the place, the choice named others — the candidate confirms again
    f = new_candidate(conn, make_user, 7620)
    second, _, _ = waves.create(conn, owner, THU, "10:00", "Азия", [f["id"]], [(vera["id"], 1)], key())
    waves.answer(conn, tg_of(conn, f), invitations(conn, second["id"])[f["id"]], True)
    out, taken, rest, created = waves.select(conn, owner, second["id"], "11:00", "Азия", [(f["id"], vera["id"])], False, key())
    assert taken == [{"application_id": f["id"], "previous": None, "by_answer": False}]
    assert recruiting.get(conn, f["id"])["training_confirmed_at"] is None and (out["time"], out["location"]) == ("11:00", "Азия")


def test_closing_without_a_choice_takes_nobody(conn, make_user):
    owner, vera, (a, b, c, d, e), wave, inv = ready(conn, make_user)
    first = key()
    out, rest, closed = waves.close(conn, owner, wave["id"], first)
    assert closed and rest == [a["id"], b["id"], c["id"]]
    assert out["status"] == "closed" and (out["counts"]["selected"], out["counts"]["not_selected"], out["counts"]["waiting"]) == (0, 3, 1)
    assert [recruiting.get(conn, x["id"])["status"] for x in (a, b, c, d, e)] == ["new"] * 5
    event = conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'WAVE_CLOSED'").fetchone()
    assert json.loads(event[0]) == {"wave": wave["id"], "date": TUE, "not_selected": [a["id"], b["id"], c["id"]]}
    n = FakeNotifier(conn)
    run(waves.notify_choice(conn, n, wave["id"], [], rest))
    assert {chat for chat, _ in n.sent} == {tg_of(conn, x) for x in (a, b, c)} and all("мест не хватило" in text for _, text in n.sent)
    # the same key — nothing new; a closed wave is neither chosen nor closed again
    assert waves.close(conn, owner, wave["id"], first)[1:] == ([], False)
    for attempt in (lambda: waves.select(conn, owner, wave["id"], "12:00", "Азия", [(d["id"], vera["id"])], False, key()),
                    lambda: waves.close(conn, owner, wave["id"], key())):
        with pytest.raises(svc.ServiceError) as x:
            attempt()
        assert x.value.code == "bad_status"
    # the one without an answer stays so, but no reminders any more; an answer is kept in the history
    assert waves.due(conn) == ([], 0) and waves.answer(conn, tg_of(conn, d), inv[d["id"]], True)[1] == "late"
    assert waves.pending_choices(conn) == 0


def test_a_cancelled_training_remembers_the_invitation(conn, make_user):
    owner, vera, (a, b, c, d, e), wave, inv = ready(conn, make_user)
    waves.select(conn, owner, wave["id"], "12:00", "Азия", [(a["id"], vera["id"])], False, key())
    training.cancel(conn, owner, a["id"], "Кандидат передумал", key())
    row = conn.execute("SELECT invitation_id, kind FROM training_cancellations WHERE application_id = ?", (a["id"],)).fetchone()
    assert tuple(row) == (inv[a["id"]], "cancel")
    (chosen,) = [i for i in waves.wave_view(conn, wave["id"])["rest"] if i["status"] == "selected"]
    assert chosen["ended"]["kind"] == "cancel" and chosen["ended"]["reason"] == "Кандидат передумал" and chosen["ended"]["text"]
    # a manual assignment after the wave is another attempt: its cancellation is not attributed to the invitation,
    # and the wave keeps its own end
    training.schedule(conn, owner, a["id"], date.fromisoformat(THU), "15:00", "Азия", vera["id"], key())
    training.cancel(conn, owner, a["id"], "Согласовали вручную, потом отменили", key())
    manual = conn.execute("SELECT invitation_id FROM training_cancellations WHERE application_id = ? ORDER BY id DESC LIMIT 1",
                          (a["id"],)).fetchone()
    assert manual[0] is None
    (chosen,) = [i for i in waves.wave_view(conn, wave["id"])["rest"] if i["status"] == "selected"]
    assert chosen["ended"]["reason"] == "Кандидат передумал"
    # the candidate is back among the waiting ones and can be invited and taken again — on another date, in a new wave
    assert recruiting.get(conn, a["id"])["status"] == "new" and a["id"] in [x["id"] for x in waves.pool(conn, THU)]
    second, _, _ = waves.create(conn, owner, THU, "10:00", "Азия", [a["id"]], [(vera["id"], 1)], key())
    waves.answer(conn, tg_of(conn, a), invitations(conn, second["id"])[a["id"]], True)
    waves.select(conn, owner, second["id"], "10:00", "Азия", [(a["id"], vera["id"])], False, key())
    # a no-show of the new attempt remembers the new invitation; the old wave keeps its own end
    training.cancel(conn, owner, a["id"], "Не пришёл", key(), "no_show")
    last = conn.execute("SELECT invitation_id, kind FROM training_cancellations WHERE application_id = ? ORDER BY id DESC LIMIT 1",
                        (a["id"],)).fetchone()
    assert tuple(last) == (invitations(conn, second["id"])[a["id"]], "no_show")
    (old,) = [i for i in waves.wave_view(conn, wave["id"])["rest"] if i["status"] == "selected"]
    assert old["ended"]["kind"] == "cancel"
    # deletion: the invitations go with the candidate, the links in his cancellations are cleared, foreign keys hold
    assert svc.delete_account(conn, owner, a["user_id"], key()) == (True, True)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM training_cancellations WHERE invitation_id IS NOT NULL").fetchone()[0] == 0
    # the trainer of a choice is deleted: the invitation stays, without the trainer
    third, _, _ = waves.create(conn, owner, THU, "10:00", "Азия", [b["id"]], [(vera["id"], 1)], key())
    waves.answer(conn, tg_of(conn, b), invitations(conn, third["id"])[b["id"]], True)
    waves.select(conn, owner, third["id"], "10:00", "Азия", [(b["id"], vera["id"])], False, key())
    # the date moved within the same attempt — it is still the wave's attempt: a no-show is attributed to it
    training.schedule(conn, owner, b["id"], date.fromisoformat(THU), "16:00", "ТЦ «Галерея»", vera["id"], key())
    training.cancel(conn, owner, b["id"], "Не пришёл после переноса", key(), "no_show")
    (moved,) = conn.execute("SELECT invitation_id FROM training_cancellations WHERE application_id = ?", (b["id"],)).fetchone()
    assert moved == invitations(conn, third["id"])[b["id"]]
    assert svc.delete_account(conn, owner, vera["id"], key()) == (True, True)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    (kept,) = [i for i in waves.wave_view(conn, third["id"])["rest"] if i["application_id"] == b["id"]]
    assert kept["status"] == "selected" and kept["trainer"] is None


def test_screens_and_the_migration(conn, make_user):
    owner, vera, (a, b, c, d, e), wave, inv = ready(conn, make_user)
    n = FakeNotifier(conn)
    worker = make_user(first="Работник")
    url = f"/api/admin/training-waves/{wave['id']}"
    with TestClient(create_app(conn, n)) as client:
        owner_headers = headers(999)
        body = {"time": "12:00", "location": "Азия", "idempotency_key": key(),
                "chosen": [{"application_id": a["id"], "trainer_id": vera["id"]}, {"application_id": b["id"], "trainer_id": vera["id"]}]}
        assert client.post(f"{url}/select", json=body, headers=headers(worker["telegram_id"])).status_code == 403
        r = client.post(f"{url}/select", json=body, headers=owner_headers)  # two for Вера — the warning first
        assert (r.status_code, r.json()["code"]) == (409, "trainer_overloaded")
        body.update(force=True, idempotency_key=key())
        r = client.post(f"{url}/select", json=body, headers=owner_headers)
        assert r.status_code == 200, r.text
        assert r.json()["queued"] == 3 and r.json()["wave"]["status"] == "selected"
        client.get("/healthz")  # the background messages are done
        assert sum("Вы прошли на обучение" in text for _, text in n.sent) == 2
        assert sum("мест не хватило" in text for _, text in n.sent) == 1
        got = client.get(url, headers=owner_headers).json()
        assert got["status"] == "selected" and got["seats"] == 3
        assert [i["status"] for i in got["rest"]] == ["selected", "selected", "not_selected"]
        listed = client.get("/api/admin/training-waves", headers=owner_headers).json()["items"]
        assert (listed[0]["status"], listed[0]["counts"]["selected"], listed[0]["counts"]["not_selected"]) == ("selected", 2, 1)
        assert client.get("/api/admin/onboarding?tab=new", headers=owner_headers).json()["counts"]["waves"] == 0
        board = client.get("/api/admin/onboarding?tab=scheduled", headers=owner_headers).json()
        (mine,) = [x for x in board["items"] if x["id"] == a["id"]]
        assert mine["invitations"] == [{"wave_id": wave["id"], "date": TUE, "time": "12:00", "location": "Азия",
                                        "status": "selected", "answer_title": "Я могу", "overdue": False, "changes": 0,
                                        "late_answer": None, "wave_status": "selected"}]
        assert client.post(f"{url}/close", json={"idempotency_key": key()}, headers=owner_headers).status_code == 409
        # «Закрыть без выбора» on a wave still waiting
        second, _, _ = waves.create(conn, owner, TUE, None, None, [e["id"]], [], key())
        r = client.post(f"/api/admin/training-waves/{second['id']}/close", json={"idempotency_key": key()}, headers=owner_headers)
        assert (r.status_code, r.json()["wave"]["status"], r.json()["queued"]) == (200, "closed", 0)
        assert client.post(f"/api/admin/training-waves/{second['id']}/close", json={"idempotency_key": key()},
                           headers=headers(worker["telegram_id"])).status_code == 403
    # the migration: the column, its link, the counter
    cols = {r[1] for r in conn.execute("PRAGMA table_info(training_cancellations)")}
    assert "invitation_id" in cols and conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    (fk,) = [tuple(r) for r in conn.execute("PRAGMA foreign_key_list(training_cancellations)") if r[3] == "invitation_id"]
    assert (fk[2], fk[4], fk[6]) == ("training_invitations", "id", "SET NULL")


def test_migration_keeps_old_cancellations():
    """A base with cancellations from before the choice: after the migration their link is empty, everything reads."""
    import sqlite3

    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.SCHEMA)
    for number, step in enumerate(db.MIGRATIONS[:89], start=1):  # everything from before migration 90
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
    conn.execute("INSERT INTO training_cancellations (application_id, kind, at) VALUES (1, 'cancel', '2026-12-02T12:00:00+03:00')")
    db.migrate(conn)
    assert tuple(conn.execute("SELECT invitation_id, kind FROM training_cancellations").fetchone()) == (None, "cancel")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
    conn.close()
