"""25.12 (ТЗ «Пешеходы» №3 и №8): доставка просьбы актуализировать — что ответил Telegram (refresh_delivered), чип
«Не доставлено» и повтор недоставленным без сброса таймеров; ручное «Напомнить ещё» — счётчик, сдвиг таймера
просрочки, идемпотентность; история циклов (refresh_history) — новая просьба открывает новую строку, ответ или
отказ её закрывают."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import jobs, recruiting
from app import services as svc
from app.api import create_app
from app.timeutil import now_local

from .test_api import headers, key
from .test_features import THU, FakeNotifier, at, run
from .test_questionnaire_experience import new_candidate
from .test_questionnaire_refresh import EMPTY, SENT, sent_ago


class SilentNotifier(FakeNotifier):
    """The bot that Telegram refuses: every personal send «fails»."""

    async def send(self, chat_id, text, markup=None, force=False, silent=False):
        return False


def test_delivery_is_recorded_and_undelivered_is_counted(conn, make_user):
    """25.12 (ТЗ «Пешеходы» №3): the send's result goes to refresh_delivered and into the cycle's row; «Не
    доставлено» has a counter of its own; a later success overwrites the mark."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ok = new_candidate(conn, make_user, 6470)
    silent = new_candidate(conn, make_user, 6471)
    chosen, _ = recruiting.send_refresh(conn, owner, [ok["id"], silent["id"]], key())
    assert len(chosen) == 2
    # one went through, Telegram refused the other
    recruiting.refresh_delivered_mark(conn, ok["id"], True)
    recruiting.refresh_delivered_mark(conn, silent["id"], False)
    rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM applications")}
    assert (rows[ok["id"]]["refresh_delivered"], rows[silent["id"]]["refresh_delivered"]) == (1, 0)
    counts = recruiting.refresh_counts(conn)
    assert counts == {**EMPTY, "pending": 2, "undelivered": 1}
    hist = {h["application_id"]: dict(h) for h in conn.execute(
        "SELECT application_id, delivered, remind_count, outcome FROM refresh_history")}
    assert (hist[ok["id"]]["delivered"], hist[silent["id"]]["delivered"]) == (1, 0)
    # the view carries the mark to the staff and the candidate
    view = recruiting.view(conn, recruiting.get(conn, silent["id"]))["refresh"]
    assert view["delivered"] == 0 and view["remind_count"] == 0
    # a later successful attempt (a resend) overwrites the mark — the last attempt wins
    recruiting.refresh_delivered_mark(conn, silent["id"], True)
    assert recruiting.refresh_counts(conn)["undelivered"] == 0


def test_resend_goes_to_undelivered_only_and_keeps_the_timers(conn, make_user):
    """«Повторить недоставленным» (по образцу waves.resend): the same request again, only to those Telegram
    refused; the timers of the answer are left as they are."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    a = new_candidate(conn, make_user, 6480)
    b = new_candidate(conn, make_user, 6481)
    recruiting.send_refresh(conn, owner, [a["id"], b["id"]], key())
    recruiting.refresh_delivered_mark(conn, a["id"], True)
    recruiting.refresh_delivered_mark(conn, b["id"], True)
    with pytest.raises(svc.ServiceError) as e:  # a plain employee doesn't run the onboarding
        recruiting.refresh_resend(conn, worker, key())
    assert e.value.code == "forbidden"
    with pytest.raises(svc.ServiceError) as e:  # everyone is either delivered or answered
        recruiting.refresh_resend(conn, owner, key())
    assert e.value.code == "nobody"
    # b's message did not go through after all — and the answer timers are already running
    recruiting.refresh_delivered_mark(conn, b["id"], False)
    sent_ago(conn, 30)
    conn.execute("UPDATE applications SET refresh_remind_count = 1, refresh_reminded_at = ? WHERE id = ?",
                 (svc.now_iso(), b["id"]))
    before = recruiting.get(conn, b["id"])
    again = recruiting.refresh_resend(conn, owner, key())
    assert [x["id"] for x in again] == [b["id"]]
    after = recruiting.get(conn, b["id"])
    for k in ("refresh_sent_at", "refresh_reminded_at", "refresh_remind_count", "refresh_overdue_at", "refresh_state"):
        assert after[k] == before[k], k
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'REFRESH_RESENT'").fetchall()
    assert json.loads(event["new_value"])["applications"] == [b["id"]]  # only the undelivered one went again


def test_manual_remind_button(conn, make_user, monkeypatch):
    """«Напомнить ещё»: pending only, the right «registrations», the counter goes up, the overdue timer is pushed
    by reply_overdue_hours, the delivery is recorded; a repeated tap with the same key changes nothing."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    app = new_candidate(conn, make_user, 6490)
    recruiting.send_refresh(conn, owner, [app["id"]], key())
    conn.execute(SENT, ((svc.now_local() - timedelta(hours=30)).isoformat(timespec="seconds"),))
    now = at(now_local().date() + timedelta(days=2), "10:00")
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999)
    # rights and status: the worker is 403, an answered request is a 409
    r = client.post(f"/api/admin/onboarding/{app['id']}/refresh-remind", json={"idempotency_key": key()},
                    headers=headers(worker["telegram_id"]))
    assert r.status_code == 403
    conn.execute("UPDATE applications SET refresh_state = 'done' WHERE id = ?", (app["id"],))
    r = client.post(f"/api/admin/onboarding/{app['id']}/refresh-remind", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 409 and r.json()["code"] == "bad_status"
    conn.execute("UPDATE applications SET refresh_state = 'pending' WHERE id = ?", (app["id"],))
    # the clock is pinned, so the pushed overdue timer has an exact value
    monkeypatch.setattr(recruiting, "now_local", lambda: now)
    k1 = key()
    r = client.post(f"/api/admin/onboarding/{app['id']}/refresh-remind", json={"idempotency_key": k1}, headers=h)
    assert r.status_code == 200, r.text
    row = recruiting.get(conn, app["id"])
    assert (row["refresh_remind_count"], row["refresh_delivered"]) == (1, 1)  # FakeNotifier delivers
    assert row["refresh_overdue_at"] == (now + timedelta(hours=48)).isoformat(timespec="seconds")
    (cycle,) = conn.execute("SELECT * FROM refresh_history WHERE application_id = ?", (app["id"],)).fetchall()
    assert (cycle["remind_count"], cycle["delivered"], cycle["outcome"]) == (1, 1, None)
    # идемпотентность: the same key — no second reminder
    r = client.post(f"/api/admin/onboarding/{app['id']}/refresh-remind", json={"idempotency_key": k1}, headers=h)
    assert r.status_code == 200
    assert recruiting.get(conn, app["id"])["refresh_remind_count"] == 1
    # a manual reminder works past the automatic cap: the staff decides
    conn.execute("UPDATE applications SET refresh_remind_count = 3 WHERE id = ?", (app["id"],))
    r = client.post(f"/api/admin/onboarding/{app['id']}/refresh-remind", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and recruiting.get(conn, app["id"])["refresh_remind_count"] == 4
    events = conn.execute("SELECT * FROM event_logs WHERE event_type = 'REFRESH_REMINDER_SENT'").fetchall()
    assert len(events) == 2 and events[-1]["actor_id"] == 999  # two manual reminders went out


def test_remind_everyone_overdue(conn, make_user, monkeypatch):
    """25.12 (хотфикс по слову владельца): «Просрочено» — only those whose deadline has come; after a manual
    reminder the person waits for the answer again — in the counter too. «Напомнить всем просрочившим» — one
    request for every late one: the counter goes up, the timers start afresh, those still in time are left alone;
    the right «registrations», 409 when there is nobody, идемпотентность, the delivery is recorded."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    apps = [new_candidate(conn, make_user, 6550 + i) for i in range(4)]  # three late, one in time
    recruiting.send_refresh(conn, owner, [a["id"] for a in apps], key())
    sent = at(THU, "12:00")  # the clock is pinned: nothing here depends on the real time
    fmt = lambda dt: dt.isoformat(timespec="seconds")
    conn.execute(SENT, (fmt(sent),))
    conn.execute("UPDATE applications SET refresh_overdue_at = ? WHERE id != ?", (fmt(sent - timedelta(hours=1)), apps[3]["id"]))
    conn.execute("UPDATE applications SET refresh_overdue_at = ? WHERE id = ?", (fmt(sent + timedelta(hours=30)), apps[3]["id"]))
    assert recruiting.refresh_counts(conn, sent) == {**EMPTY, "pending": 1, "overdue": 3}
    # the single «Напомнить ещё»: the timer is pushed — the person is not late any more (that was the owner's bug)
    recruiting.refresh_remind(conn, owner, apps[0]["id"], key(), now=sent)
    assert recruiting.refresh_counts(conn, sent) == {**EMPTY, "pending": 2, "overdue": 2}
    assert recruiting.refresh_counts(conn, sent + timedelta(hours=40)) == {**EMPTY, "pending": 1, "overdue": 3}
    with pytest.raises(svc.ServiceError) as e:  # a plain employee doesn't run the onboarding
        recruiting.refresh_remind_overdue(conn, worker, key(), now=sent)
    assert e.value.code == "forbidden"
    before = {a["id"]: recruiting.get(conn, a["id"]) for a in apps}
    k = key()
    chosen = recruiting.refresh_remind_overdue(conn, owner, k, now=sent)
    assert [a["id"] for a in chosen] == [apps[2]["id"], apps[1]["id"]]  # the newest first
    for a in apps:
        row = recruiting.get(conn, a["id"])
        if a["id"] in (apps[1]["id"], apps[2]["id"]):  # reminded: the counter is up, the timer starts afresh
            assert (row["refresh_remind_count"], row["refresh_overdue_at"]) == (1, fmt(sent + timedelta(hours=48)))
            (cycle,) = conn.execute("SELECT remind_count, overdue_at, outcome FROM refresh_history WHERE application_id = ?",
                                    (a["id"],)).fetchall()
            assert tuple(cycle) == (1, fmt(sent + timedelta(hours=48)), None)
        else:  # the one reminded by hand and the one still in time — untouched
            assert row == before[a["id"]]
    assert recruiting.refresh_counts(conn, sent) == {**EMPTY, "pending": 4}
    (event,) = conn.execute("SELECT * FROM event_logs WHERE event_type = 'REFRESH_REMINDER_SENT' "
                            "AND new_value LIKE '%to_overdue%'").fetchall()
    assert json.loads(event["new_value"])["applications"] == [apps[2]["id"], apps[1]["id"]]
    assert event["actor_id"] == 999 and "всем просрочившим: 2" in event["description"]
    # идемпотентность: the same key — nobody else, nothing changes
    after = {a["id"]: recruiting.get(conn, a["id"]) for a in apps}
    assert recruiting.refresh_remind_overdue(conn, owner, k, now=sent) == []
    assert {a["id"]: recruiting.get(conn, a["id"]) for a in apps} == after
    with pytest.raises(svc.ServiceError) as e:  # nobody is late now
        recruiting.refresh_remind_overdue(conn, owner, key(), now=sent)
    assert e.value.code == "nobody"
    # the screen's button: POST sends the reminders and returns the new counters
    extra = new_candidate(conn, make_user, 6559)
    recruiting.send_refresh(conn, owner, [extra["id"]], key())
    conn.execute("UPDATE applications SET refresh_overdue_at = ? WHERE id = ?", (fmt(sent - timedelta(minutes=5)), extra["id"]))
    now = sent + timedelta(hours=1)
    monkeypatch.setattr(recruiting, "now_local", lambda: now)
    n = FakeNotifier(conn)
    client = TestClient(create_app(conn, n))
    tg = svc.get_user(conn, extra["user_id"])["telegram_id"]
    r = client.post("/api/admin/onboarding/refresh/remind-overdue", json={"idempotency_key": key()},
                    headers=headers(worker["telegram_id"]))
    assert r.status_code == 403
    r = client.post("/api/admin/onboarding/refresh/remind-overdue", json={"idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 200, r.text
    assert (r.json()["sent"], r.json()["counts"]) == (1, {**EMPTY, "pending": 5})
    assert [c for c, t in n.sent if "дополните анкету" in t] == [tg]
    row = recruiting.get(conn, extra["id"])
    assert (row["refresh_remind_count"], row["refresh_delivered"]) == (1, 1)
    assert row["refresh_overdue_at"] == fmt(now + timedelta(hours=48))
    r = client.post("/api/admin/onboarding/refresh/remind-overdue", json={"idempotency_key": key()}, headers=headers(999))
    assert r.status_code == 409 and r.json()["code"] == "nobody"


def test_cycles_open_and_close(conn, make_user):
    """One row per request: the answer closes it as refreshed, a refusal — as declined, a new request opens a new
    row; the view shows the past cycles and never moves refreshed_at."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6500)
    recruiting.send_refresh(conn, owner, [app["id"]], key())
    form = {**recruiting.form_of(app), "truthful": True, "consent": True,
            "exp_kind": "none"}
    recruiting.update(conn, {"id": 6500}, form)
    row = recruiting.get(conn, app["id"])
    assert (row["refresh_state"], row["refreshed_at"] is not None) == ("done", True)
    (cycle,) = conn.execute("SELECT * FROM refresh_history WHERE application_id = ?", (app["id"],)).fetchall()
    assert (cycle["outcome"], cycle["closed_at"] is not None, cycle["remind_count"]) == ("refreshed", True, 0)
    v = recruiting.refresh_view(conn, row)
    assert [(h["outcome"], h["sent_text"]) for h in v["history"]] == [("refreshed", v["sent_text"])]
    # the second request (the experience block is empty again — the pool sees the person anew) opens a new row
    conn.execute("UPDATE applications SET refresh_state = NULL, refreshed_at = NULL, exp_kind = NULL WHERE id = ?",
                 (app["id"],))
    recruiting.send_refresh(conn, owner, [app["id"]], key())
    assert conn.execute("SELECT COUNT(*) FROM refresh_history WHERE application_id = ?", (app["id"],)).fetchone()[0] == 2
    recruiting.decline(conn, 6500, app["id"])
    rows = conn.execute("SELECT outcome FROM refresh_history WHERE application_id = ? ORDER BY id", (app["id"],)).fetchall()
    assert [r["outcome"] for r in rows] == ["refreshed", "declined"]


def test_scheduler_marks_delivery_of_reminders(conn, make_user):
    """The tick's reminders record what Telegram said (a silent failure keeps «не доставлено»)."""
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6510)
    recruiting.send_refresh(conn, svc.get_user_by_tg(conn, 999), [app["id"]], key())
    recruiting.refresh_delivered_mark(conn, app["id"], False)
    now = at(now_local().date() + timedelta(days=1), "13:00")
    sent_ago(conn, 25, now)
    n = SilentNotifier(conn)
    ran = run(jobs.tick(conn, n, now=now))
    assert "refresh_reminder" in ran
    row = recruiting.get(conn, app["id"])
    assert row["refresh_delivered"] == 0 and row["refresh_remind_count"] == 1
    (cycle,) = conn.execute("SELECT * FROM refresh_history WHERE application_id = ?", (app["id"],)).fetchall()
    assert cycle["delivered"] == 0 and cycle["remind_count"] == 1
