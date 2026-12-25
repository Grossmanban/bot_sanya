"""18.12 (ТЗ онбординга, этап 5): приглашения на дату — «волна»: кого можно пригласить на дату (активные кандидаты, у
кого этот день недели в «Удобных днях»), что пишется при отправке (волна, обучающие — он же список даты, по строке на
кандидата, без дублей), сообщение с кнопками «Я могу» / «Я не могу», ответы отдельно на каждую дату с точным временем
(первое нажатие, повтор, смена до окончательного выбора, ответ после выбора — только в историю), согласившиеся — при
равном рейтинге по времени ответа (сами веса и порядок — этап 6, test_rating.py), напоминание через сутки и «Просрочено»
через двое (шаг планировщика), доставка и «Повторить недоставленным», экраны и счётчик вкладки, миграция 89."""

import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db, jobs, recruiting, templates, waves
from app import services as svc
from app.api import create_app
from app.timeutil import now_local

from .test_api import headers, key
from .test_features import FakeNotifier, run
from .test_questionnaire_experience import new_candidate
from .test_training_day import as_trainer, put_on

TODAY = now_local().date()


def day_with(weekday: int) -> str:
    """A date at least a week ahead with the weekday (the questionnaire's «Удобные дни» are Tuesday and Thursday)."""
    base = TODAY + timedelta(days=7)
    return (base + timedelta(days=(weekday - base.weekday()) % 7)).isoformat()


TUE, THU = day_with(1), day_with(3)
WHEN = f"({waves.weekday_text(TUE)}) в 12:00, «Азия»"


def cand(conn, make_user, start, n, **over):
    return [new_candidate(conn, make_user, start + i, **over) for i in range(n)]


def tg_of(conn, app) -> int:
    return svc.get_user(conn, app["user_id"])["telegram_id"]


def invitations(conn, wave_id) -> dict[int, int]:
    return {r["application_id"]: r["id"] for r in conn.execute(
        "SELECT id, application_id FROM training_invitations WHERE wave_id = ?", (wave_id,))}


def test_who_fits_the_date_and_what_the_wave_writes(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    worker = make_user(first="Вася")
    a, b, c, d = cand(conn, make_user, 7200, 4)
    monday = new_candidate(conn, make_user, 7204, training_days=[0])  # another weekday — does not fit
    gone = new_candidate(conn, make_user, 7205)
    recruiting.decline(conn, 7205, gone["id"])  # refused the onboarding
    blocked = new_candidate(conn, make_user, 7206)
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (blocked["user_id"],))
    put_on(conn, owner, d, vera, TUE)  # the old manual way — on this very date
    assert [x["id"] for x in waves.pool(conn, TUE)] == [c["id"], b["id"], a["id"]]
    put_on(conn, owner, c, vera, THU)  # training on another date — fits too, the wizard says what they already have
    material = waves.wizard(conn, TUE)
    assert [x["id"] for x in material["candidates"]] == [c["id"], b["id"], a["id"]]
    assert material["candidates"][0]["training_on"] == THU and material["candidates"][1]["training_on"] is None
    assert (material["date"], material["weekday"], material["time"], material["location"]) == (TUE, "вторник", None, None)
    assert [t["name"] for t in material["trainers"]][:2] == ["Владелец Саня", "Кузнецова Вера"]

    first = key()
    wave, chosen, created = waves.create(conn, owner, TUE, "12:00", "Азия", [a["id"], b["id"], b["id"]], [(vera["id"], 2)], first)
    assert created and chosen == [a["id"], b["id"]]  # the repeated id in the request is one invitation
    day = date.fromisoformat(TUE)
    assert (wave["date"], wave["date_text"], wave["weekday"], wave["time"], wave["location"], wave["status"]) == (
        TUE, f"{day.day} {waves.MONTHS[day.month - 1]}", "вторник", "12:00", "Азия", "sent")
    # the messages are not sent yet: the wave is «still sending» in this process
    assert wave["counts"] == {"total": 2, "delivered": 0, "sending": 2, "undelivered": 0, "can": 0, "cannot": 0, "waiting": 2,
                              "overdue": 0, "selected": 0, "not_selected": 0, "left": 0}
    assert wave["trainers"] == [{"id": vera["id"], "name": "Кузнецова Вера", "recommended": 2, "current": 1}]  # d is on that date
    assert training_day(conn, TUE) == [[vera["id"], 2]]  # the wave's trainers are the ready list of the date
    rows = conn.execute("""SELECT wave_id, application_id, user_id, status, delivered, answer_changes
                           FROM training_invitations ORDER BY id""").fetchall()
    assert [tuple(r) for r in rows] == [(wave["id"], a["id"], a["user_id"], "invited", None, 0),
                                        (wave["id"], b["id"], b["user_id"], "invited", None, 0)]
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'WAVE_SENT'").fetchall()
    assert json.loads(event["new_value"]) == {"wave": wave["id"], "date": TUE, "time": "12:00", "location": "Азия",
                                              "candidates": [a["id"], b["id"]], "trainers": [[vera["id"], 2]]}
    assert event["old_value"] is None and (event["user_id"], event["actor_id"]) == (owner["id"], 999)
    (day_event,) = conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'TRAINING_DAY_SET'").fetchall()
    assert json.loads(day_event[0]) == {"date": TUE, "trainers": [[vera["id"], 2]]}

    # the same key — the same wave, nothing new; nobody is invited twice
    again = waves.create(conn, owner, TUE, None, None, [a["id"]], [], first)
    assert (again[0]["id"], again[1], again[2]) == (wave["id"], [a["id"], b["id"]], False)
    assert conn.execute("SELECT COUNT(*) FROM training_invitations").fetchone()[0] == 2
    # a repeated mailing on the same date is a new wave; the wizard says who is invited there already
    second, _, _ = waves.create(conn, owner, TUE, None, None, [a["id"]], [], key())
    assert second["id"] == wave["id"] + 1 and second["time"] is None and second["location"] is None
    assert conn.execute("SELECT COUNT(*) FROM training_invitations").fetchone()[0] == 3
    assert training_day(conn, TUE) == [[vera["id"], 2]]  # a wave without trainers does not touch the list of the date
    asked = waves.wizard(conn, TUE)["candidates"]
    assert asked[2]["invited"]["wave_id"] == second["id"] and asked[1]["invited"]["wave_id"] == wave["id"]
    assert asked[0]["invited"] is None

    for who, ids, trainers, code in ((worker, [a["id"]], [], "forbidden"),  # a plain employee doesn't lead the onboarding
                                     (owner, [], [], "nobody"),
                                     (owner, [d["id"]], [], "not_available"),  # already has training on this date
                                     (owner, [monday["id"]], [], "not_available"),  # another weekday
                                     (owner, [gone["id"]], [], "not_available"), (owner, [blocked["id"]], [], "not_available"),
                                     (owner, [a["id"]], [(worker["id"], 1)], "bad_trainer"),
                                     (owner, [a["id"]], [(vera["id"], 0)], "bad_recommended")):
        with pytest.raises(svc.ServiceError) as e:
            waves.create(conn, who, TUE, None, None, ids, trainers, key())
        assert e.value.code == code
    assert conn.execute("SELECT COUNT(*) FROM training_waves").fetchone()[0] == 2  # nothing was written by the refusals
    with pytest.raises(svc.ServiceError) as e:
        waves.create(conn, owner, (TODAY - timedelta(days=1)).isoformat(), None, None, [a["id"]], [], key())
    assert e.value.code == "past_date"
    with pytest.raises(svc.ServiceError) as e:
        waves.create(conn, owner, TUE, "noon", None, [a["id"]], [], key())
    assert e.value.code == "bad_time"


def training_day(conn, day):
    return [[i, r] for i, r in conn.execute(
        "SELECT trainer_id, recommended FROM training_day_trainers WHERE training_date = ? ORDER BY trainer_id", (day,))]


def test_answers_are_kept_per_date_with_their_time(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b, c = cand(conn, make_user, 7200, 3)
    tue, _, _ = waves.create(conn, owner, TUE, "12:00", "Азия", [a["id"], b["id"], c["id"]], [], key())
    thu, _, _ = waves.create(conn, owner, THU, None, None, [a["id"]], [], key())
    i_a, i_b, i_c = (invitations(conn, tue["id"])[x["id"]] for x in (a, b, c))
    i_thu = invitations(conn, thu["id"])[a["id"]]
    # the first press: the answer and its exact time
    inv, what = waves.answer(conn, tg_of(conn, a), i_a, True)
    assert what == "saved" and (inv["status"], inv["answer"], inv["answer_title"], inv["answer_changes"]) == ("can", "can", "Я могу", 0)
    assert inv["answered_at"] and inv["first_answered_at"] == inv["answered_at"] and inv["answer_minutes"] == 0.0
    first_at = inv["first_answered_at"]
    assert inv["answered_text"] and inv["overdue_at"] is None
    assert waves.reply_text(inv, "saved").startswith(f"✅ Спасибо! Записали: вы можете приехать на обучение {waves.day_text(TUE)} {WHEN}.")
    # the same again — already recorded: nothing changes
    assert waves.answer(conn, tg_of(conn, a), i_a, True)[1] == "same"
    # «могу» → «не могу» is allowed until the final choice; the previous answer and the number of changes stay
    inv, what = waves.answer(conn, tg_of(conn, a), i_a, False)
    assert what == "changed" and (inv["status"], inv["answer"], inv["answer_prev_title"], inv["answer_changes"]) == (
        "cannot", "cannot", "Я могу", 1)
    assert waves.reply_text(inv, "changed").startswith("Ответ изменён. Записали: вы не можете приехать на обучение")
    inv, what = waves.answer(conn, tg_of(conn, a), i_a, True)
    assert what == "changed" and (inv["status"], inv["answer_prev_title"], inv["answer_changes"]) == ("can", "Я не могу", 2)
    assert inv["first_answered_at"] == first_at  # when the person first answered is kept apart
    # another date answers on its own; «не могу» does not take the candidate out of the onboarding
    other, what = waves.answer(conn, tg_of(conn, a), i_thu, False)
    assert what == "saved" and other["status"] == "cannot" and other["time"] is None
    assert waves.reply_text(other, "saved") == (
        f"Записали: вы не можете приехать на обучение {waves.day_text(THU)} ({waves.weekday_text(THU)}).\n"
        "Вы остаётесь кандидатом — предложим обучение на другую дату. Если сможете приехать, нажмите «Я могу» в приглашении.")
    row = conn.execute("SELECT status, answer FROM training_invitations WHERE id = ?", (i_a,)).fetchone()
    assert tuple(row) == ("can", "can")
    assert recruiting.get(conn, a["id"])["status"] == "new" and len(recruiting.listing(conn, "new")) == 3
    # those who agreed — by the rating (an equal one, as here — the earliest answer first; ТЗ онбординга §6 — test_rating.py)
    waves.answer(conn, tg_of(conn, b), i_b, True)
    waves.answer(conn, tg_of(conn, c), i_c, True)
    conn.execute("UPDATE training_invitations SET answered_at = ? WHERE id = ?",
                 ((now_local() - timedelta(minutes=10)).isoformat(timespec="seconds"), i_c))
    view = waves.wave_view(conn, tue["id"])
    assert [i["application_id"] for i in view["can"]] == [c["id"], a["id"], b["id"]]
    assert (view["counts"]["can"], view["counts"]["waiting"], view["cannot"]) == (3, 0, [])
    # the candidate's card: the dates and the answers
    line = recruiting.view(conn, recruiting.get(conn, a["id"]))["invitations"]
    assert [(x["wave_id"], x["date"], x["time"], x["status"], x["answer_title"], x["changes"]) for x in line] == [
        (tue["id"], TUE, "12:00", "can", "Я могу", 2), (thu["id"], THU, None, "cannot", "Я не могу", 0)]
    answers = [json.loads(r[0]) for r in conn.execute(
        "SELECT new_value FROM event_logs WHERE event_type = 'INVITATION_ANSWERED' ORDER BY id")]
    assert [(x["invitation"], x["answer"], x["late"]) for x in answers] == [
        (i_a, "can", False), (i_a, "cannot", False), (i_a, "can", False), (i_thu, "cannot", False), (i_b, "can", False),
        (i_c, "can", False)]
    # someone else's button, no such invitation
    with pytest.raises(svc.ServiceError) as e:
        waves.answer(conn, tg_of(conn, b), i_a, True)
    assert e.value.code == "not_found"
    with pytest.raises(svc.ServiceError) as e:
        waves.answer(conn, tg_of(conn, a), i_a + 1000, True)
    assert e.value.code == "not_found"
    # an answer after the final choice — to the history only; the list is not touched
    conn.execute("UPDATE training_waves SET status = 'selected' WHERE id = ?", (tue["id"],))
    inv, what = waves.answer(conn, tg_of(conn, a), i_a, False)
    assert what == "late" and (inv["status"], inv["answer"], inv["late_answer"], inv["late_answer_title"]) == (
        "can", "can", "cannot", "Я не могу")
    assert inv["late_answered_text"] and inv["answer_changes"] == 2
    assert waves.reply_text(inv, "late") == "Список на эту дату уже сформирован. Ваш ответ передан администратору."
    # the candidate who left the onboarding: the buttons no longer act
    recruiting.decline(conn, tg_of(conn, b), b["id"])
    with pytest.raises(svc.ServiceError) as e:
        waves.answer(conn, tg_of(conn, b), i_b, False)
    assert e.value.code == "gone"
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE event_type = 'INVITATION_ANSWERED'").fetchone()[0] == 7


def test_messages_delivery_and_the_repeat(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    worker = make_user(first="Вася")
    a, b, c = cand(conn, make_user, 7200, 3)
    wave, chosen, _ = waves.create(conn, owner, TUE, "12:00", "ТЦ «Галерея»", [a["id"], b["id"], c["id"]], [(vera["id"], 1)],
                                   key())
    tg = {x["id"]: tg_of(conn, x) for x in (a, b, c)}

    class Half(FakeNotifier):
        """Telegram takes everyone's message but the second candidate's."""

        async def send(self, chat_id, text, markup=None, **kw):
            ok = chat_id != tg[b["id"]]
            if ok:
                await super().send(chat_id, text, markup, **kw)
            return ok

    n = Half(conn)
    assert run(waves.deliver(conn, n, wave["id"], chosen)) == 2
    text = n.sent[0][1]
    assert text == templates.render(conn, "training_invite", **waves.values(TUE, "12:00", "ТЦ «Галерея»", "Пётр Ильич"))
    assert f"Пётр Ильич, есть возможность приехать на обучение {waves.day_text(TUE)} (вторник) в 12:00, «ТЦ «Галерея»»." in text
    assert "«Я могу» или «Я не могу»" in text
    assert [chat for chat, _ in n.sent] == [tg[a["id"]], tg[c["id"]]]
    buttons = n._invite_keyboard(5).inline_keyboard[0]
    assert [(x.text, x.callback_data) for x in buttons] == [("Я могу", "wvc:5"), ("Я не могу", "wvn:5")]
    rows = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT application_id, delivered, invited_at FROM training_invitations")}
    assert (rows[a["id"]][0], rows[b["id"]][0], rows[c["id"]][0]) == (1, 0, 1)  # what Telegram said about each one
    assert all(at >= wave["created_at"] for _, at in rows.values())  # the real moment of the send
    view = waves.wave_view(conn, wave["id"])
    assert (view["counts"]["delivered"], view["counts"]["undelivered"], view["counts"]["sending"]) == (2, 1, 0)
    by_app = {i["application_id"]: i for i in view["can"] + view["cannot"] + view["waiting"]}
    assert by_app[b["id"]]["delivered"] is False and by_app[b["id"]]["undelivered"] is True
    assert by_app[a["id"]]["delivered"] is True and by_app[a["id"]]["undelivered"] is False and by_app[a["id"]]["wait"] == "0 мин"

    # «Повторить недоставленным»: only those; their time count starts over
    with pytest.raises(svc.ServiceError) as e:
        waves.resend(conn, worker, wave["id"], key())
    assert e.value.code == "forbidden"
    conn.execute("UPDATE training_invitations SET reminded_at = 't', overdue_at = 't' WHERE application_id = ?", (b["id"],))
    assert waves.resend(conn, owner, wave["id"], key()) == [b["id"]]
    row = conn.execute("SELECT reminded_at, overdue_at FROM training_invitations WHERE application_id = ?", (b["id"],)).fetchone()
    assert tuple(row) == (None, None)
    (event,) = conn.execute("SELECT new_value, description FROM event_logs WHERE event_type = 'WAVE_RESENT'").fetchall()
    assert json.loads(event[0]) == {"wave": wave["id"], "candidates": [b["id"]]} and event[1] == "приглашение повторно: 1 недоставленным"
    assert run(waves.deliver(conn, FakeNotifier(conn), wave["id"], [b["id"]])) == 1
    assert conn.execute("SELECT delivered FROM training_invitations WHERE application_id = ?", (b["id"],)).fetchone()[0] == 1
    with pytest.raises(svc.ServiceError) as e:  # nobody is left without the message
        waves.resend(conn, owner, wave["id"], key())
    assert e.value.code == "nobody"

    # a wave still being sent is left alone; one that lost its messages to a restart is repeated
    second, _, _ = waves.create(conn, owner, THU, None, None, [a["id"], c["id"]], [], key())
    assert waves.wave_view(conn, second["id"])["counts"]["sending"] == 2
    with pytest.raises(svc.ServiceError) as e:
        waves.resend(conn, owner, second["id"], key())
    assert e.value.code == "sending"
    conn.execute("UPDATE training_waves SET created_at = '2020-01-01T00:00:00+03:00' WHERE id = ?", (second["id"],))
    counts = waves.wave_view(conn, second["id"])["counts"]
    assert (counts["sending"], counts["undelivered"]) == (0, 2)
    assert waves.resend(conn, owner, second["id"], key()) == [a["id"], c["id"]]
    conn.execute("UPDATE training_waves SET status = 'closed' WHERE id = ?", (second["id"],))
    with pytest.raises(svc.ServiceError) as e:  # the list is formed — nobody is written to
        waves.resend(conn, owner, second["id"], key())
    assert e.value.code == "bad_status"
    with pytest.raises(svc.ServiceError) as e:
        waves.resend(conn, owner, second["id"] + 100, key())
    assert e.value.code == "not_found"

    # a failure in the middle of the sending marks the rest «не доставлено» — not «still sending» forever
    third, _, _ = waves.create(conn, owner, TUE, None, None, [a["id"], c["id"]], [], key())

    class Broken(FakeNotifier):
        async def training_invite(self, invitation):
            raise RuntimeError("bot is down")

    with pytest.raises(RuntimeError):
        run(waves.deliver(conn, Broken(conn), third["id"]))
    assert [tuple(r) for r in conn.execute(
        "SELECT status, delivered FROM training_invitations WHERE wave_id = ?", (third["id"],))] == [("invited", 0)] * 2
    # the candidate who left the onboarding is not written to — he is not among the undelivered
    d = new_candidate(conn, make_user, 7203)
    fourth, _, _ = waves.create(conn, owner, TUE, None, None, [d["id"]], [], key())
    conn.execute("UPDATE training_waves SET created_at = '2020-01-01T00:00:00+03:00' WHERE id = ?", (fourth["id"],))
    assert waves.wave_view(conn, fourth["id"])["counts"]["undelivered"] == 1
    recruiting.decline(conn, tg_of(conn, d), d["id"])
    counts = waves.wave_view(conn, fourth["id"])["counts"]
    assert (counts["undelivered"], counts["left"], counts["waiting"]) == (0, 1, 1)
    with pytest.raises(svc.ServiceError) as e:
        waves.resend(conn, owner, fourth["id"], key())
    assert e.value.code == "nobody"


def test_reminder_after_a_day_and_overdue_after_two(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = cand(conn, make_user, 7200, 2)
    wave, chosen, _ = waves.create(conn, owner, TUE, None, None, [a["id"], b["id"]], [], key())
    i_a, i_b = (invitations(conn, wave["id"])[x["id"]] for x in (a, b))
    run(waves.deliver(conn, FakeNotifier(conn), wave["id"], chosen))
    sent = now_local()
    conn.execute("UPDATE training_invitations SET invited_at = ?", (sent.isoformat(timespec="seconds"),))
    assert waves.due(conn, sent + timedelta(hours=23)) == ([], 0)
    to_remind, expired = waves.due(conn, sent + timedelta(hours=25))
    assert [r["id"] for r in to_remind] == [i_a, i_b] and expired == 0
    assert (to_remind[0]["training_date"], to_remind[0]["training_time"]) == (TUE, None)  # the date travels with the reminder
    assert waves.due(conn, sent + timedelta(hours=26)) == ([], 0)  # the reminder — once
    assert waves.due(conn, sent + timedelta(hours=49)) == ([], 2)
    later = sent + timedelta(hours=50)
    view = waves.wave_view(conn, wave["id"], now=later)
    assert (view["counts"]["overdue"], view["counts"]["waiting"], view["counts"]["undelivered"]) == (2, 2, 0)
    waiting = {i["application_id"]: i for i in view["waiting"]}
    assert all(i["state"] == "overdue" and i["overdue_wait"] == "2 часа" and i["reminded"] and i["reminded_text"] for i in waiting.values())
    assert waiting[a["id"]]["overdue_at"] == (sent + timedelta(hours=48)).isoformat(timespec="seconds")  # when it came, not noticed
    assert all(i["wait"] == "2 дня 2 часа" for i in waiting.values())
    assert waves.listing(conn, now=later)[0]["counts"]["overdue"] == 2
    # nothing is deleted or decided: the candidates are still in the onboarding, the reminder changes no answer
    assert len(recruiting.listing(conn, "new")) == 2 and all(i["answer"] is None for i in waiting.values())
    # the date has passed — no reminders and no marks any more
    conn.execute("UPDATE training_waves SET training_date = ?", ((TODAY - timedelta(days=1)).isoformat(),))
    conn.execute("UPDATE training_invitations SET reminded_at = NULL, overdue_at = NULL")
    assert waves.due(conn, sent + timedelta(hours=49)) == ([], 0)
    # a message that never reached the candidate is neither reminded nor «Просрочено»
    conn.execute("UPDATE training_waves SET training_date = ?", (TUE,))
    conn.execute("UPDATE training_invitations SET delivered = 0 WHERE application_id = ?", (b["id"],))
    to_remind, expired = waves.due(conn, sent + timedelta(hours=49))
    assert [r["id"] for r in to_remind] == [i_a] and expired == 1

    # the scheduler's tick sends the reminder — with the buttons, only to those who have not answered
    c, d = cand(conn, make_user, 7202, 2, training_days=[0, 1, 2, 3, 4, 5, 6])
    ticked, chosen, _ = waves.create(conn, owner, (TODAY + timedelta(days=9)).isoformat(), "15:00", None, [c["id"], d["id"]],
                                     [], key())
    n = FakeNotifier(conn)
    run(waves.deliver(conn, n, ticked["id"], chosen))
    now = (now_local() + timedelta(days=2)).replace(hour=4, minute=7, second=0, microsecond=0)
    conn.execute("UPDATE training_invitations SET invited_at = ? WHERE wave_id = ?",
                 ((now - timedelta(hours=25)).isoformat(timespec="seconds"), ticked["id"]))
    waves.answer(conn, tg_of(conn, d), invitations(conn, ticked["id"])[d["id"]], True)
    ran = run(jobs.tick(conn, n, now=now))
    assert "wave_reminder" in ran
    assert [chat for chat, text in n.sent if "ждём ответа" in text] == [tg_of(conn, c)]
    reminder = [text for _, text in n.sent if "ждём ответа" in text][0]
    assert reminder == templates.render(conn, "training_invite_reminder", **waves.values(
        ticked["date"], "15:00", None, "Пётр Ильич"))
    row = conn.execute("SELECT reminded_at, overdue_at FROM training_invitations WHERE application_id = ?", (c["id"],)).fetchone()
    assert row["reminded_at"] and row["overdue_at"] is None
    assert conn.execute("SELECT reminded_at FROM training_invitations WHERE application_id = ?", (d["id"],)).fetchone()[0] is None


def test_screens_the_pill_and_the_migration(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    vera = as_trainer(conn, make_user(first="Вера", last="Кузнецова"))
    worker = make_user(first="Вася")
    a, b = cand(conn, make_user, 7200, 2)
    n = FakeNotifier(conn)
    with TestClient(create_app(conn, n)) as client:
        h = headers(999)
        r = client.get(f"/api/admin/training-waves/new?date={TUE}", headers=h)
        assert r.status_code == 200, r.text
        material = r.json()
        assert [x["id"] for x in material["candidates"]] == [b["id"], a["id"]] and material["weekday"] == "вторник"
        assert material["candidates"][0]["invited"] is None and material["candidates"][0]["training_on"] is None
        assert client.get(f"/api/admin/training-waves/new?date={TUE}", headers=headers(worker["telegram_id"])).status_code == 403
        assert client.get("/api/admin/training-waves", headers=h).json() == {"items": []}
        r = client.get(f"/api/admin/training-waves/preview?date={TUE}&time=12:00&location=Азия", headers=h)
        assert r.status_code == 200, r.text
        assert f"Имя, есть возможность приехать на обучение {waves.day_text(TUE)} {WHEN}." in r.json()["text"]
        assert "<" not in r.json()["text"]  # plain text for the screen
        assert client.get("/api/admin/training-waves/preview?date=bad", headers=h).status_code == 422
        body = {"date": TUE, "time": "12:00", "location": "Азия", "candidates": [a["id"], b["id"]],
                "trainers": [{"id": vera["id"], "recommended": 2}], "idempotency_key": key()}
        assert client.post("/api/admin/training-waves", json=body, headers=headers(worker["telegram_id"])).status_code == 403
        assert client.post("/api/admin/training-waves", json={**body, "candidates": []}, headers=h).status_code == 422
        r = client.post("/api/admin/training-waves", json=body, headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["queued"] == 2 and r.json()["wave"]["counts"]["total"] == 2 and r.json()["wave"]["time"] == "12:00"
        client.get("/healthz")  # the sending goes on in the background — by the next request it is over
        tg = [tg_of(conn, x) for x in (a, b)]
        assert [chat for chat, _ in n.sent] == tg
        assert conn.execute("SELECT COUNT(*) FROM training_invitations WHERE delivered = 1").fetchone()[0] == 2
        r = client.post("/api/admin/training-waves", json=body, headers=h)  # the same key — the same wave, nothing sent twice
        assert r.status_code == 200 and r.json()["queued"] == 0 and len(n.sent) == 2
        wave_id = r.json()["wave"]["id"]
        full = client.get(f"/api/admin/training-waves/{wave_id}", headers=h).json()
        assert (full["counts"]["delivered"], full["counts"]["sending"], full["author"]) == (2, 0, "Владелец Саня")
        assert client.get(f"/api/admin/training-waves/{wave_id + 100}", headers=h).status_code == 404
        assert client.get("/api/admin/training-waves/1", headers=headers(worker["telegram_id"])).status_code == 403
        # who is invited already; the pill of the tab and the lists follow the answers
        assert client.get(f"/api/admin/training-waves/new?date={TUE}", headers=h).json()["candidates"][1]["invited"][
            "wave_id"] == wave_id
        assert client.get("/api/admin/onboarding?tab=new", headers=h).json()["counts"]["waves"] == 0
        i_a = invitations(conn, wave_id)[a["id"]]
        waves.answer(conn, tg[0], i_a, True)
        board = client.get("/api/admin/onboarding?tab=new", headers=h).json()
        assert board["counts"]["waves"] == 1
        (card,) = [x for x in board["items"] if x["id"] == a["id"]]
        assert [(x["date"], x["time"], x["status"], x["answer_title"], x["wave_status"]) for x in card["invitations"]] == [
            (TUE, "12:00", "can", "Я могу", "sent")]
        full = client.get(f"/api/admin/training-waves/{wave_id}", headers=h).json()
        assert [i["application_id"] for i in full["can"]] == [a["id"]] and (full["counts"]["can"], full["counts"]["waiting"]) == (1, 1)
        assert full["can"][0]["full_name"] == "Сидоров Пётр И." and full["trainers"] == [
            {"id": vera["id"], "name": "Кузнецова Вера", "recommended": 2, "current": 0}]
        listed = client.get("/api/admin/training-waves", headers=h).json()["items"]
        assert len(listed) == 1 and listed[0]["id"] == wave_id and listed[0]["counts"]["can"] == 1 and listed[0]["sent_text"]
        # «Повторить недоставленным» — the messages go out in the background the same way
        conn.execute("UPDATE training_invitations SET delivered = 0 WHERE application_id = ?", (b["id"],))
        conn.execute("UPDATE training_waves SET created_at = '2020-01-01T00:00:00+03:00' WHERE id = ?", (wave_id,))
        url = f"/api/admin/training-waves/{wave_id}/resend"
        assert client.post(url, json={"idempotency_key": key()}, headers=headers(worker["telegram_id"])).status_code == 403
        r = client.post(url, json={"idempotency_key": key()}, headers=h)
        assert r.status_code == 200 and r.json()["queued"] == 1, r.text
        client.get("/healthz")
        assert [chat for chat, _ in n.sent] == [*tg, tg[1]]
        assert conn.execute("SELECT COUNT(*) FROM training_invitations WHERE delivered = 1").fetchone()[0] == 2
        assert client.post(url, json={"idempotency_key": key()}, headers=h).status_code == 409  # nobody is left
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS) == 101
