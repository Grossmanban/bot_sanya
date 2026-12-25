"""25.12 (ТЗ «Пешеходы» №3, решение владельца §23 п. 6): архив анкет вместо удаления — «В архив» с обязательной
причиной для rejected/returned/done и зависших new (30 дней), для scheduled — с закрытием запросов и выпадением
приглашений из онбординга (как при отказе), идущая стажировка не архивируется; архив скрыт из всех списков,
счётчиков и пулов, но доступен во вкладке «Архив» с историей; «Вернуть из архива»; аккаунт и выплаты не трогаются."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import recruiting, training, waves
from app import services as svc
from app.api import create_app
from app.timeutil import now_local

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_questionnaire_experience import EXP, new_candidate


def archived(conn, app_id):
    return recruiting.get(conn, app_id)


def test_archive_rules_and_reason(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    rejected = new_candidate(conn, make_user, 6600)
    recruiting.reject(conn, owner, rejected["id"], "Не прошёл", key())
    done = new_candidate(conn, make_user, 6601)
    conn.execute("UPDATE applications SET status = 'done', stage1_counted = 10 WHERE id = ?", (done["id"],))
    fresh_new = new_candidate(conn, make_user, 6602)
    stuck_new = new_candidate(conn, make_user, 6603)
    conn.execute("UPDATE applications SET created_at = ? WHERE id = ?",
                 ((now_local() - timedelta(days=31)).isoformat(timespec="seconds"), stuck_new["id"]))
    internship = new_candidate(conn, make_user, 6604, **EXP)
    conn.execute("UPDATE applications SET status = 'internship' WHERE id = ?", (internship["id"],))
    returned = new_candidate(conn, make_user, 6605)
    recruiting.reject(conn, owner, returned["id"], None, key())
    recruiting.return_to_reserve(conn, owner, returned["id"], key())

    with pytest.raises(svc.ServiceError) as e:  # a plain employee doesn't archive
        recruiting.archive(conn, worker, rejected["id"], "мусор", key())
    assert e.value.code == "forbidden"
    with pytest.raises(svc.ServiceError) as e:  # the reason is required (В2)
        recruiting.archive(conn, owner, rejected["id"], "   ", key())
    assert e.value.code == "reason_required"
    with pytest.raises(svc.ServiceError) as e:  # an internship is never archived
        recruiting.archive(conn, owner, internship["id"], "мусор", key())
    assert e.value.code == "bad_status"
    with pytest.raises(svc.ServiceError) as e:  # a fresh «new» waits for a decision
        recruiting.archive(conn, owner, fresh_new["id"], "мусор", key())
    assert e.value.code == "bad_status"

    for app in (rejected, done, stuck_new, returned):
        status = recruiting.get(conn, app["id"])["status"]
        recruiting.archive(conn, owner, app["id"], "Неактуальная анкета", key())
        row = archived(conn, app["id"])
        assert row["archived_at"] and row["archived_by"] == owner["id"] and row["archive_reason"] == "Неактуальная анкета"
        assert row["status"] == status  # the pipeline status is kept — the archive is a flag, not a rewrite
    with pytest.raises(svc.ServiceError) as e:  # twice — nothing to do
        recruiting.archive(conn, owner, rejected["id"], "ещё раз", key())
    assert e.value.code == "bad_status"
    events = [json.loads(r["new_value"])["application"] for r in conn.execute(
        "SELECT new_value FROM event_logs WHERE event_type = 'APPLICATION_ARCHIVED'")]
    assert events == [rejected["id"], done["id"], stuck_new["id"], returned["id"]]
    # the account and its money are not touched
    person = svc.get_user(conn, rejected["user_id"])
    assert person["status"] == "rejected" and person["account_state"] == "active"


def test_archive_of_scheduled_closes_requests_and_living_invitations_block(conn, make_user):
    """scheduled: pending requests go stale, the unanswered wave invitations fall out of the onboarding (as with a
    refusal), but an invitation already answered «Я могу» keeps the archive off until the wave is done."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6610)
    conn.execute("UPDATE applications SET status = 'scheduled' WHERE id = ?", (app["id"],))
    # a pending training request — closed by the archive
    conn.execute("""INSERT INTO training_requests (application_id, kind, initiator_role, status, app_version, created_at)
                    VALUES (?, 'cancel', 'candidate', 'pending', 0, ?)""", (app["id"], svc.now_iso()))
    # an unanswered invitation of an open wave
    day = (now_local() + timedelta(days=3)).date().isoformat()
    cur = conn.execute("INSERT INTO training_waves (training_date, status, created_at) VALUES (?, 'sent', ?)",
                       (day, svc.now_iso()))
    wave_id = cur.lastrowid
    conn.execute("""INSERT INTO training_invitations (wave_id, application_id, user_id, status, delivered, invited_at)
                    VALUES (?, ?, ?, 'invited', 1, ?)""", (wave_id, app["id"], app["user_id"], svc.now_iso()))
    recruiting.archive(conn, owner, app["id"], "Ушёл сам", key())
    assert conn.execute("SELECT status FROM training_requests WHERE application_id = ?", (app["id"],)).fetchone()[0] == "stale"
    # the invitation stays as history (nothing is deleted), but the candidate is no longer «active» for the wave
    (row,) = [dict(r) for r in conn.execute("SELECT * FROM training_invitations WHERE application_id = ?", (app["id"],))]
    assert row["status"] == "invited"
    # «Я могу» on an open wave — the archive waits until the choice is made
    app2 = new_candidate(conn, make_user, 6611)
    conn.execute("UPDATE applications SET status = 'scheduled' WHERE id = ?", (app2["id"],))
    conn.execute("""INSERT INTO training_invitations (wave_id, application_id, user_id, status, delivered, invited_at)
                    VALUES (?, ?, ?, 'can', 1, ?)""", (wave_id, app2["id"], app2["user_id"], svc.now_iso()))
    with pytest.raises(svc.ServiceError) as e:
        recruiting.archive(conn, owner, app2["id"], "Ушёл сам", key())
    assert e.value.code == "has_active"


def test_archived_are_hidden_everywhere(conn, make_user):
    """The archive leaves every list and counter: the onboarding tabs, the pools of the refresh and of the waves,
    the trainer's candidates; it is visible only in «Архив», with the story intact."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    trainer = make_user(first="Тренер")
    app = new_candidate(conn, make_user, 6620)
    training.assign_trainer(conn, owner, app["id"], trainer["id"], key())  # the candidate is «scheduled» now
    assert app["id"] in [a["id"] for a in recruiting.listing(conn, "scheduled")]
    assert app["id"] in [a["id"] for a in training.my_candidates(conn, svc.get_user(conn, trainer["id"]))]
    assert app["id"] in [a["id"] for a in recruiting.refresh_pool(conn)]
    recruiting.archive(conn, owner, app["id"], "Не пришёл", key())
    assert [a["id"] for a in recruiting.listing(conn, "scheduled")] == []
    assert training.my_candidates(conn, svc.get_user(conn, trainer["id"])) == []
    assert recruiting.refresh_pool(conn) == [] and recruiting.refresh_listing(conn) == []
    counts = recruiting.counts(conn)
    assert counts["scheduled"] == 0 and counts["archived"] == 1
    assert app["id"] in [a["id"] for a in recruiting.listing(conn, "archived")]  # and only there
    # the waves: an archived candidate is not offered a date (the day must be among the «Удобные дни»)
    day = now_local().date() + timedelta(days=1)
    while day.weekday() != 1:  # вт — one of the questionnaire's days
        day += timedelta(days=1)
    conn.execute("UPDATE applications SET archived_at = NULL WHERE id = ?", (app["id"],))
    assert app["id"] in [a["id"] for a in waves.pool(conn, day.isoformat())]
    recruiting.archive(conn, owner, app["id"], "Не пришёл", key())
    assert app["id"] not in [a["id"] for a in waves.pool(conn, day.isoformat())]


def test_restore_and_the_archive_tab(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    app = new_candidate(conn, make_user, 6630)
    recruiting.reject(conn, owner, app["id"], "Не прошёл", key())
    recruiting.archive(conn, owner, app["id"], "Спам", key())
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999)
    r = client.get("/api/admin/onboarding?tab=archived", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    (mine,) = [a for a in body["items"] if a["id"] == app["id"]]
    assert mine["archived_at"] and mine["archive_reason"] == "Спам" and mine["experience"] is None
    assert body["counts"]["archived"] == 1 and body["counts"]["rejected"] == 0
    # the history of the person is still there (nothing was deleted)
    r = client.get(f"/api/admin/onboarding/{app['id']}/history", headers=h)
    assert r.status_code == 200 and any("Анкета отправлена" in (i["title"] or "") for i in r.json()["items"])
    r = client.post(f"/api/admin/onboarding/{app['id']}/restore", json={"idempotency_key": key()},
                    headers=headers(worker["telegram_id"]))
    assert r.status_code == 403
    r = client.post(f"/api/admin/onboarding/{app['id']}/restore", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200, r.text
    row = recruiting.get(conn, app["id"])
    assert (row["archived_at"], row["archive_reason"]) == (None, None)
    assert [a["id"] for a in recruiting.listing(conn, "rejected")] == [app["id"]]
    assert recruiting.counts(conn)["archived"] == 0
    # a second restore — nothing to do
    r = client.post(f"/api/admin/onboarding/{app['id']}/restore", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 409
    kinds = [r["event_type"] for r in conn.execute(
        "SELECT event_type FROM event_logs WHERE event_type IN ('APPLICATION_ARCHIVED', 'APPLICATION_RESTORED')")]
    assert kinds == ["APPLICATION_ARCHIVED", "APPLICATION_RESTORED"]


def test_delete_account_takes_the_refresh_history(conn, make_user):
    """The cycles of actualization go with the questionnaires (svc.delete_account)."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    app = new_candidate(conn, make_user, 6640)
    recruiting.send_refresh(conn, owner, [app["id"]], key())
    assert conn.execute("SELECT COUNT(*) FROM refresh_history").fetchone()[0] == 1
    svc.delete_account(conn, owner, app["user_id"], key())
    assert conn.execute("SELECT COUNT(*) FROM refresh_history").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM applications WHERE user_id = ?", (app["user_id"],)).fetchone()[0] == 0
