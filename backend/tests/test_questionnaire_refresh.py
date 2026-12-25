"""18.12 (ТЗ онбординга, этап 3): актуализация анкет зарегистрированных кандидатов — кому уходит просьба обновить
анкету и что она отмечает, кнопки «Обновить анкету» и «Отказаться», сохранение в ту же запись с отметкой
«актуализирована», отказ самим кандидатом (без блокировки, с возвратом в резерв), напоминание через сутки и
«Просрочено» через двое, индикация персоналу и пригласившему, сроки в настройках."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, jobs, recruiting, templates, training
from app import services as svc
from app.api import create_app
from app.notify import app_link
from app.timeutil import now_local

from .test_api import headers, key
from .test_features import THU, FakeNotifier, at, run
from .test_questionnaire_experience import EXP, aswho, new_candidate
from .test_recruiting import FORM, invited

EMPTY = {"pool": 0, "pending": 0, "overdue": 0, "done": 0, "declined": 0, "undelivered": 0}
SENT = "UPDATE applications SET refresh_sent_at = ?"


def sent_ago(conn, hours: float, now=None):
    conn.execute(SENT, (((now or now_local()) - timedelta(hours=hours)).isoformat(timespec="seconds"),))


def test_who_is_asked_and_what_the_request_marks(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    old = new_candidate(conn, make_user, 6400)             # the questionnaire from before the experience block
    scheduled = new_candidate(conn, make_user, 6401)
    conn.execute("UPDATE applications SET status = 'scheduled' WHERE id = ?", (scheduled["id"],))
    new_candidate(conn, make_user, 6402, **EXP)            # the block is filled — not asked
    blocked = new_candidate(conn, make_user, 6403)
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (blocked["user_id"],))  # a candidate can't be blocked through the usual way
    assert [a["id"] for a in recruiting.refresh_pool(conn)] == [scheduled["id"], old["id"]]  # the newest first
    assert recruiting.refresh_counts(conn) == {**EMPTY, "pool": 2}
    with pytest.raises(svc.ServiceError) as e:  # a plain employee doesn't lead the onboarding
        recruiting.send_refresh(conn, worker, None, key())
    assert e.value.code == "forbidden"
    with pytest.raises(svc.ServiceError) as e:  # one of the chosen can't be asked any more
        recruiting.send_refresh(conn, owner, [old["id"], blocked["id"]], key())
    assert e.value.code == "not_asked" and recruiting.refresh_counts(conn)["pending"] == 0  # nothing was marked

    first = key()
    chosen, counts = recruiting.send_refresh(conn, owner, [old["id"]], first)  # the chosen one
    assert [a["id"] for a in chosen] == [old["id"]] and counts == {**EMPTY, "pool": 1, "pending": 1}
    assert recruiting.send_refresh(conn, owner, [old["id"]], first) == ([], counts)  # идемпотентно: тот же запрос — ничего нового
    chosen, counts = recruiting.send_refresh(conn, owner, None, key())        # everyone who is left
    assert [a["id"] for a in chosen] == [scheduled["id"]] and counts == {**EMPTY, "pending": 2}
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM applications WHERE refresh_state = 'pending'")}
    assert set(rows) == {old["id"], scheduled["id"]}
    assert all(r["refresh_sent_at"] and r["refresh_reminded_at"] is None and r["refresh_overdue_at"] is None
               and r["refreshed_at"] is None for r in rows.values())
    sent = [json.loads(r["new_value"])["applications"] for r in conn.execute(
        "SELECT new_value FROM event_logs WHERE event_type = 'REFRESH_SENT' ORDER BY id")]
    assert sent == [[old["id"]], [scheduled["id"]]]
    with pytest.raises(svc.ServiceError) as e:  # nobody is asked twice
        recruiting.send_refresh(conn, owner, None, key())
    assert e.value.code == "nobody"
    v = recruiting.view(conn, recruiting.get(conn, old["id"]))["refresh"]
    assert (v["state"], v["reminded"], v["overdue_at"]) == ("pending", False, None) and v["sent_text"]


def test_saving_the_questionnaire_answers_the_request(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6410)
    recruiting.send_refresh(conn, svc.get_user_by_tg(conn, 999), [app["id"]], key())
    form = {**recruiting.form_of(app), "communication": 9, "truthful": True, "consent": True, **EXP}
    recruiting.update(conn, {"id": 6410}, form)
    row = recruiting.get(conn, app["id"])
    assert (row["refresh_state"], row["refreshed_at"] is not None, row["status"]) == ("done", True, "new")
    v = recruiting.view(conn, row)
    assert v["refresh"] == {**v["refresh"], "state": "done", "refreshed_at": row["refreshed_at"], "overdue_at": None}
    assert v["experience"] == "Работал с людьми — Продажи, Промоутер · 6 месяцев" and v["communication"] == 9
    assert conn.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (row["user_id"],)).fetchone()[0] == 1  # no duplicate
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'APPLICATION_UPDATED'").fetchall()
    assert event["description"] == "анкета актуализирована по просьбе" and "communication" in json.loads(event["new_value"])
    # an ordinary save later doesn't move the mark of the actualization
    recruiting.update(conn, {"id": 6410}, {**recruiting.form_of(row), "truthful": True, "consent": True})
    assert recruiting.get(conn, app["id"])["refreshed_at"] == row["refreshed_at"]
    assert recruiting.refresh_counts(conn) == {**EMPTY, "done": 1}


def test_reminder_after_a_day_and_overdue_after_two(conn, make_user):
    """25.12 (ТЗ «Пешеходы» №8): the first reminder goes after reply_reminder_hours, the repeats — after the same
    interval, at most refresh_remind_max per request; the automatic reminders never move the overdue timer —
    «Просрочено» comes reply_overdue_hours after the request, as before — and the mark of the actual actualization
    (refreshed_at) stays where it is."""
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    apps = [new_candidate(conn, make_user, 6420 + i) for i in range(2)]
    recruiting.send_refresh(conn, svc.get_user_by_tg(conn, 999), None, key())
    sent = now_local()
    deadline = (sent + timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute(SENT, (sent.isoformat(timespec="seconds"),))
    conn.execute("UPDATE applications SET refresh_overdue_at = ?", (deadline,))  # the request's own deadline
    assert recruiting.refresh_due(conn, sent + timedelta(hours=23)) == ([], 0)
    due, expired = recruiting.refresh_due(conn, sent + timedelta(hours=25))     # the first reminder
    assert sorted(a["id"] for a in due) == sorted(a["id"] for a in apps) and expired == 0
    rows = [dict(r) for r in conn.execute("SELECT * FROM applications ORDER BY id")]
    assert all(r["refresh_remind_count"] == 1 and r["refresh_reminded_at"] for r in rows)
    assert all(r["refresh_overdue_at"] == deadline for r in rows)  # the reminder did not postpone it
    assert recruiting.refresh_due(conn, sent + timedelta(hours=26)) == ([], 0)  # the interval has not passed
    due, expired = recruiting.refresh_due(conn, sent + timedelta(hours=49))     # the second — and «Просрочено»
    assert len(due) == 2 and expired == 2
    due, expired = recruiting.refresh_due(conn, sent + timedelta(hours=74))     # the third — the last one
    assert len(due) == 2 and expired == 2
    assert recruiting.refresh_due(conn, sent + timedelta(hours=98)) == ([], 2)  # the repeats are over, still overdue
    # «Просрочено» comes reply_overdue_hours after the request — the reminders did not postpone it (the counter in
    # the base is already at its maximum: all three ticks above have run)
    v = recruiting.view(conn, recruiting.get(conn, apps[0]["id"]), now=sent + timedelta(hours=49))["refresh"]
    assert (v["state"], v["reminded"], v["remind_count"]) == ("overdue", True, 3)
    # 25.12 (хотфикс по слову владельца): счётчик смотрит на срок — до него «Ждут ответа», после — «Просрочено»
    assert recruiting.refresh_counts(conn, sent + timedelta(hours=47)) == {**EMPTY, "pending": 2}
    assert recruiting.refresh_counts(conn, sent + timedelta(hours=49)) == {**EMPTY, "overdue": 2}
    # the history row of the cycle keeps the whole story; refreshed_at was never moved
    hist = recruiting.refresh_view(conn, recruiting.get(conn, apps[0]["id"]))["history"]
    assert hist == []  # the cycle is still open
    assert all(r["refreshed_at"] is None for r in rows)
    assert [a["id"] for a in recruiting.refresh_listing(conn)] == sorted((a["id"] for a in apps), reverse=True)
    # nothing is deleted or decided: the candidates are still where they were
    assert {a["status"] for a in recruiting.listing(conn, "new")} == {"new"}
    assert len(recruiting.listing(conn, "new")) == 2
    # the scheduler's tick sends the reminder (and records what Telegram said); the answered one is left alone
    app = new_candidate(conn, make_user, 6429)
    recruiting.send_refresh(conn, svc.get_user_by_tg(conn, 999), [app["id"]], key())
    now = at(THU, "03:00")
    sent_ago(conn, 25, now)
    conn.execute("UPDATE applications SET refresh_reminded_at = NULL, refresh_overdue_at = NULL, refresh_remind_count = 0, status = 'new'")
    conn.execute("UPDATE applications SET refresh_state = 'done' WHERE id != ?", (app["id"],))
    tg = svc.get_user(conn, app["user_id"])["telegram_id"]
    n = FakeNotifier(conn)
    ran = run(jobs.tick(conn, n, now=now))
    assert "refresh_reminder" in ran
    assert [c for c, t in n.sent if "дополните анкету" in t] == [tg]
    row = recruiting.get(conn, app["id"])
    assert row["refresh_reminded_at"] and row["refresh_remind_count"] == 1 and row["refresh_delivered"] == 1
    (cycle,) = conn.execute("SELECT * FROM refresh_history WHERE application_id = ?", (app["id"],)).fetchall()
    assert cycle["remind_count"] == 1 and cycle["delivered"] == 1 and cycle["outcome"] is None


def test_the_candidate_may_refuse(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = make_user(first="Вера")
    friend = make_user(first="Аня")
    invited(conn, friend, 6430)
    user, app = recruiting.submit(conn, {"id": 6430, "username": "cand"}, FORM)
    training.assign_trainer(conn, owner, app["id"], vera["id"], key())
    training.create_request(conn, vera, app["id"], "refuse", "На связь не вышел", None, key())
    recruiting.send_refresh(conn, owner, [app["id"]], key())

    refused, changed = recruiting.decline(conn, 6430, app["id"])
    assert changed and refused["status"] == "rejected" and refused["reject_side"] == "candidate"
    person = svc.get_user(conn, user["id"])
    assert person["status"] == "rejected" and person["account_state"] == "active"  # refused themselves — not blocked
    assert (refused["trainer_id"], refused["training_date"]) == (None, None)  # the assigned training is released
    assert conn.execute("SELECT status FROM training_requests WHERE application_id = ?", (app["id"],)).fetchone()[0] == "stale"
    assert [a["id"] for a in recruiting.listing(conn, "new") + recruiting.listing(conn, "scheduled")] == []
    assert [a["id"] for a in recruiting.listing(conn, "rejected")] == [app["id"]]
    assert refused["refresh_state"] == "declined" and refused["reject_reason"] is None
    assert recruiting.view(conn, refused)["refresh"]["state"] == "declined"
    assert training.my_candidates(conn, svc.get_user(conn, vera["id"])) == []
    # the referrer sees the refusal — and nothing beyond what they saw before
    (line,) = [r for r in recruiting.referrals(conn, svc.get_user(conn, friend["id"])) if r["id"] == app["id"]]
    assert line["declined"] is True and line["status"] == "rejected" and line["progress"] is None
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'CANDIDATE_DECLINED'").fetchall()
    assert event["actor_id"] == 6430 and json.loads(event["old_value"])["status"] == "scheduled"
    assert recruiting.decline(conn, 6430, app["id"]) == (refused, False)  # again — nothing changes
    with pytest.raises(svc.ServiceError) as e:  # someone else's button
        recruiting.decline(conn, friend["telegram_id"], app["id"])
    assert e.value.code == "not_found"
    with pytest.raises(svc.ServiceError) as e:  # no such questionnaire
        recruiting.decline(conn, 6430, app["id"] + 1000)
    assert e.value.code == "not_found"
    assert recruiting.refresh_counts(conn) == {**EMPTY, "declined": 1}

    # «Вернуть в резерв» brings the person back: the questionnaire again, the refused one stays in the history
    back, changed = recruiting.return_to_reserve(conn, owner, app["id"], key())
    assert changed and back["status"] == "returned" and back["reject_side"] is None
    assert svc.get_user(conn, user["id"])["status"] == "pending" and recruiting.current(conn, user["id"]) is None
    (line,) = [r for r in recruiting.referrals(conn, svc.get_user(conn, friend["id"])) if r["id"] == app["id"]]
    assert line["declined"] is False and line["status"] == "returned"
    _, again = recruiting.submit(conn, {"id": 6430, "username": "cand"}, FORM)
    assert again["id"] != app["id"] and again["refresh_state"] is None and again["reject_side"] is None
    assert [a["id"] for a in recruiting.refresh_pool(conn)] == [again["id"]]  # the new old-style questionnaire can be asked
    conn.execute("UPDATE applications SET status = 'internship' WHERE id = ?", (again["id"],))
    with pytest.raises(svc.ServiceError) as e:  # a trainee doesn't «refuse the onboarding»
        recruiting.decline(conn, 6430, again["id"])
    assert e.value.code == "bad_status"


def test_staff_refusal_is_marked_as_theirs(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = new_candidate(conn, make_user, 6445)
    b = new_candidate(conn, make_user, 6446)
    conn.execute("UPDATE applications SET status = 'scheduled' WHERE id = ?", (b["id"],))
    training.assign_trainer(conn, owner, b["id"], owner["id"], key())
    refused, _ = recruiting.reject(conn, owner, a["id"], "Не прошёл", key())
    assert refused["reject_side"] == "staff"
    refused, _ = training.reject(conn, owner, b["id"], "Не вышел на связь", key())
    assert refused["reject_side"] == "staff" and svc.get_user(conn, b["user_id"])["account_state"] == "blocked"


def test_messages_screens_and_the_pill(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    app = new_candidate(conn, make_user, 6450)
    tg = svc.get_user(conn, app["user_id"])["telegram_id"]
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    h = headers(999)
    r = client.get("/api/admin/onboarding/refresh", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert [a["id"] for a in body["pool"]] == [app["id"]] and body["items"] == [] and body["counts"] == {**EMPTY, "pool": 1}
    assert body["pool"][0]["refresh"] is None and body["pool"][0]["experience"] is None
    assert client.get("/api/admin/onboarding/refresh", headers=headers(worker["telegram_id"])).status_code == 403
    # the message: the saved answers are already in the questionnaire, the two buttons underneath
    buttons = n._refresh_keyboard(app).inline_keyboard
    assert buttons[0][0].text == "📝 Обновить анкету" and buttons[0][0].web_app.url == app_link(open="application")
    assert buttons[1][0].text == "Отказаться от обучения" and buttons[1][0].callback_data == f"rfd:{app['id']}"
    for name in ("refresh_request", "refresh_reminder"):
        text = templates.render(conn, name, имя="Оля")
        assert "Оля" in text and "«Предыдущий опыт работы»" in text and "«Отказаться от обучения»" in text  # the button's own name
    r = client.post("/api/admin/onboarding/refresh", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json() == {"sent": 1, "counts": {**EMPTY, "pending": 1}}, r.text
    assert [c for c, t in n.sent if "дополните её" in t] == [tg]
    r = client.post("/api/admin/onboarding/refresh", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "nobody"
    assert client.post("/api/admin/onboarding/refresh", json={"idempotency_key": key()},
                       headers=headers(worker["telegram_id"])).status_code == 403
    # the onboarding's pill counts those past the time limit; the card says how long (here the repeats are over —
    # the cap is reached, so the tick only puts the overdue mark reply_overdue_hours after the request)
    conn.execute("UPDATE applications SET refresh_remind_count = 3")
    sent_ago(conn, 49)
    assert recruiting.refresh_due(conn)[1] == 1
    board = client.get("/api/admin/onboarding?tab=new", headers=h).json()
    assert board["counts"]["refresh"] == 1 and board["items"][0]["refresh"]["state"] == "overdue"
    assert board["items"][0]["refresh"]["overdue_wait"] == "1 час"
    listed = client.get("/api/admin/onboarding/refresh", headers=h).json()
    assert listed["counts"] == {**EMPTY, "overdue": 1} and listed["items"][0]["refresh"]["state"] == "overdue"
    # the candidate's own screen: the request is there, the questionnaire can be updated
    mine = client.get("/api/me", headers=aswho(tg)).json()["application"]
    assert mine["refresh"]["state"] == "overdue" and mine["editable"] and mine["reject_side"] is None
    # the refusal closes the request; the person's screen names whose refusal it is
    refused, _ = recruiting.decline(conn, tg, app["id"])
    mine = client.get("/api/me", headers=aswho(tg)).json()
    assert mine["user"]["status"] == "rejected" and mine["application"]["reject_side"] == "candidate"
    assert mine["application"]["refresh"]["state"] == "declined" and mine["application"]["editable"] is False
    run(n.candidate_declined(refused))
    assert any("отказался от онбординга сам" in t for _, t in n.sent)


def test_answer_time_limits_in_settings(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    url = "/api/admin/settings"
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999)
    assert client.patch(url, json={"reply_reminder_hours": 12}, headers=headers(worker["telegram_id"])).status_code == 403
    base = client.get(url, headers=h).json()["settings"]
    assert (base["reply_reminder_hours"], base["reply_overdue_hours"]) == (24, 48)
    for bad in ({"reply_reminder_hours": 0}, {"reply_overdue_hours": 337}, {"reply_reminder_hours": True},
                {"reply_overdue_hours": 12}, {"reply_reminder_hours": 48}, {"reply_reminder_hours": "24"}):
        r = client.patch(url, json=bad, headers=h)
        assert r.status_code == 422 and r.json()["code"] == "bad_setting", bad
    r = client.patch(url, json={"reply_reminder_hours": 12, "reply_overdue_hours": 36}, headers=h)
    assert r.status_code == 200, r.text
    assert (r.json()["settings"]["reply_reminder_hours"], r.json()["settings"]["reply_overdue_hours"]) == (12, 36)
    # the time control follows the settings (12 ч до напоминания, 36 ч до просрочки — от самой просьбы)
    app = new_candidate(conn, make_user, 6460)
    recruiting.send_refresh(conn, owner, [app["id"]], key())
    base = now_local()
    deadline = (base + timedelta(hours=36)).isoformat(timespec="seconds")
    conn.execute(SENT, ((base - timedelta(hours=13)).isoformat(timespec="seconds"),))
    conn.execute("UPDATE applications SET refresh_overdue_at = ?", (deadline,))
    due, expired = recruiting.refresh_due(conn, base)
    assert [a["id"] for a in due] == [app["id"]] and expired == 0
    assert recruiting.get(conn, app["id"])["refresh_overdue_at"] == deadline  # the automatic reminder did not move it
    conn.execute("UPDATE applications SET refresh_remind_count = 3")  # the repeats are over
    assert recruiting.refresh_due(conn, base + timedelta(hours=35)) == ([], 0)
    assert recruiting.refresh_due(conn, base + timedelta(hours=37)) == ([], 1)
