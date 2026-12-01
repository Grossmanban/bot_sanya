"""01.12: каскад при блокировке — сегодняшние и будущие смены без отчёта и штрафа получают `removed`
(мягкое удаление: в базе и журнале остаются, из графиков/списков/отчётов исчезают); история прошлых
периодов цела; операция атомарна и идемпотентна; разблокировка ничего не восстанавливает."""

import asyncio
import io
import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import export, jobs
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_features import FakeNotifier, P, TODAY, at, approved, report
from .test_tz2810_access import Recorder
from .test_violations import person


def xlsx_names(conn, d1, d2):
    wb = load_workbook(io.BytesIO(export.build_xlsx(conn, d1, d2)))
    return [r[0].value for r in wb["Итоги"].iter_rows(min_row=2) if r[0].value]


def test_block_removes_today_and_future_keeps_history(conn, make_user, monkeypatch):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    svc.create_point(conn, owner, "Европа", None)
    ivan = person(conn, make_user, "Иван")
    petya = person(conn, make_user, "Петя")
    yesterday, tomorrow = TODAY - timedelta(days=1), TODAY + timedelta(days=1)
    worked = svc.create_shift(conn, ivan, yesterday, dict(P), svc.new_key(),
                              today=yesterday - timedelta(days=1)).shift
    approved(conn, ivan, worked, 20, now=at(yesterday, "19:30"))
    today_s = svc.create_shift(conn, ivan, TODAY, dict(P), svc.new_key(), today=yesterday).shift
    fut = svc.create_shift(conn, ivan, tomorrow, dict(P), svc.new_key(), today=TODAY).shift
    urgent = svc.create_shift(conn, ivan, TODAY + timedelta(days=2), dict(P), svc.new_key(),
                              today=TODAY + timedelta(days=2)).shift
    off = svc.pre_declare_off(conn, ivan, TODAY + timedelta(days=3), svc.new_key(), today=TODAY).shift
    gone = svc.create_shift(conn, ivan, TODAY + timedelta(days=4), dict(P), svc.new_key(), today=TODAY).shift
    svc.cancel_shift(conn, ivan, gone["id"], svc.new_key(), today=TODAY)
    mate = svc.create_shift(conn, petya, tomorrow, dict(P), svc.new_key(), today=TODAY).shift
    assert urgent["status"] == "awaiting_approval"

    monkeypatch.setattr(svc, "today_local", lambda: TODAY)
    k = svc.new_key()
    user, changed = svc.set_account_state(conn, owner, ivan["id"], "blocked", "пропал", k)
    assert changed and user["account_state"] == "blocked"
    assert svc.get_shift(conn, worked["id"])["status"] == "active"          # отработанное вчера — цело
    for s in (today_s, fut, urgent, off, gone):
        assert svc.get_shift(conn, s["id"])["status"] == "removed"
    assert svc.get_shift(conn, mate["id"])["status"] == "active"            # чужие смены не тронуты
    ev = conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'ACCOUNT_BLOCKED' AND user_id = ?",
                      (ivan["id"],)).fetchone()
    assert json.loads(ev[0])["removed_shifts"] == 5
    removed_events = lambda: conn.execute(  # noqa: E731
        "SELECT COUNT(*) FROM event_logs WHERE event_type = 'SHIFT_REMOVED_BY_ADMIN' AND user_id = ?",
        (ivan["id"],)).fetchone()[0]
    assert removed_events() == 5

    # график и списки: его нет нигде
    assert all(s["user_id"] != ivan["id"] for s in svc.active_shifts_on(conn, tomorrow))
    assert all(s["user_id"] != ivan["id"] for s in svc.shifts_on(conn, tomorrow))
    assert svc.full_name(ivan) not in svc.raspred(conn, tomorrow)["text"]
    # отчёты: за период без работы — нет строки; за рабочий период — как раньше
    future_names = xlsx_names(conn, tomorrow, TODAY + timedelta(days=6))
    assert svc.full_name(ivan) not in future_names and svc.full_name(petya) in future_names
    assert svc.full_name(ivan) in xlsx_names(conn, yesterday, yesterday)

    # идемпотентность: тот же ключ и повторная блокировка уже заблокированного — ничего не дублируют
    _, again = svc.set_account_state(conn, owner, ivan["id"], "blocked", "пропал", k)
    assert again is False and removed_events() == 5
    _, third = svc.set_account_state(conn, owner, ivan["id"], "blocked", "ещё раз", svc.new_key())
    assert third is False and removed_events() == 5

    # разблокировка не восстанавливает смены
    svc.set_account_state(conn, owner, ivan["id"], "active", None, svc.new_key())
    assert svc.get_shift(conn, fut["id"])["status"] == "removed"
    conn.execute("UPDATE users SET work_status = 'working' WHERE id = ?", (ivan["id"],))
    with pytest.raises(svc.ServiceError) as e:
        svc.restore_shift(conn, svc.get_user(conn, ivan["id"]), fut["id"], dict(P), svc.new_key(), today=TODAY)
    assert e.value.code == "cannot_restore"

    # напоминания о сменах ему не уходят, сосед получает своё
    rec = FakeNotifier(conn)
    asyncio.run(jobs.eve_reminders(conn, rec, tomorrow))
    assert all(chat != ivan["telegram_id"] for chat, _ in rec.sent)
    assert any(chat == petya["telegram_id"] for chat, _ in rec.sent)


def test_reports_and_fines_keep_their_shifts(conn, make_user, monkeypatch):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    svc.create_point(conn, owner, "Европа", None)
    ivan = person(conn, make_user, "Иван")
    reported = svc.create_shift(conn, ivan, TODAY, dict(P), svc.new_key(),
                                today=TODAY - timedelta(days=1)).shift
    report(conn, ivan, reported, 20, now=at(TODAY, "19:30"))                # отчёт сдан, ждёт решения
    fined = svc.create_shift(conn, ivan, TODAY + timedelta(days=2), dict(P), svc.new_key(), today=TODAY).shift
    conn.execute("UPDATE shifts SET status = 'finally_cancelled', penalty_amount = 500 WHERE id = ?",
                 (fined["id"],))
    monkeypatch.setattr(svc, "today_local", lambda: TODAY)
    _, changed = svc.set_account_state(conn, owner, ivan["id"], "blocked", "пропал", svc.new_key())
    assert changed
    assert svc.get_shift(conn, reported["id"])["status"] == "active"        # фактическая активность остаётся
    assert svc.get_shift(conn, reported["id"])["report_state"] == "pending_review"
    assert svc.get_shift(conn, fined["id"])["status"] == "finally_cancelled"  # финансовая история остаётся


def test_block_over_http(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    svc.create_point(conn, owner, "Европа", None)
    ivan = person(conn, make_user, "Иван")
    today = svc.now_local().date()
    s = svc.create_shift(conn, ivan, today + timedelta(days=1), dict(P), svc.new_key(), today=today).shift
    client = TestClient(create_app(conn, Notifier(Recorder(), conn)))
    r = client.post(f"/api/admin/team/{ivan['id']}/state", headers=headers(999),
                    json={"state": "blocked", "reason": "пропал", "idempotency_key": key()})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["account_state"] == "blocked"
    assert svc.get_shift(conn, s["id"])["status"] == "removed"
