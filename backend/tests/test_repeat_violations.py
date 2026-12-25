"""25.12 (ТЗ «Пешеходы» №14, решение §23 п. 15): повторные нарушения по четырём категориям (норма выходов, не
отметил график, неявка / не сдан отчёт, невыполнение объёма) за окно дней; прощённые и отменённые не считаются;
подсказка руководителю — только текст в карточке нарушения, в форме штрафа за отчёт и в блоке «Дисциплина»
карточки человека; штраф ничего не увеличивает сам."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, finance, reports, violations
from app import services as svc
from app.api import create_app
from app.templates import render
from app.timeutil import today_local

from .test_api import headers, key
from .test_features import FakeNotifier


def a_week_ago():
    return (today_local() - timedelta(days=7)).isoformat()


def make_weekly(conn, user_id, *, waived=False, weeks_ago=0):
    start = today_local() - timedelta(days=7 * (weeks_ago + 1))
    if waived:  # the CHECK wants the decision fields on every decided violation
        conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days,
                            actual_days, absent_dates, status, resolution_admin_id, resolution_comment, resolved_at,
                            created_at) VALUES (?, ?, ?, 3, 1, '[]', 'waived',
                                               (SELECT id FROM users WHERE telegram_id = 999), 'Прощено', ?, ?)""",
                     (user_id, start.isoformat(), (start + timedelta(days=6)).isoformat(), svc.now_iso(), svc.now_iso()))
    else:
        conn.execute("""INSERT INTO attendance_violations (user_id, week_start_date, week_end_date, required_days,
                            actual_days, absent_dates, status, created_at) VALUES (?, ?, ?, 3, 1, '[]', 'pending', ?)""",
                     (user_id, start.isoformat(), (start + timedelta(days=6)).isoformat(), svc.now_iso()))


def make_unmarked(conn, user_id, *, waived=False, days_ago=0):
    day = today_local() - timedelta(days=days_ago)
    if waived:
        conn.execute("""INSERT INTO attendance_violations (user_id, kind, week_start_date, week_end_date, required_days,
                            actual_days, absent_dates, status, resolution_admin_id, resolution_comment, resolved_at,
                            created_at) VALUES (?, 'unmarked', ?, ?, 1, 0, '[]', 'waived', 999, 'Прощено', ?, ?)""",
                     (user_id, day.isoformat(), day.isoformat(), svc.now_iso(), svc.now_iso()))
    else:
        conn.execute("""INSERT INTO attendance_violations (user_id, kind, week_start_date, week_end_date, required_days,
                            actual_days, absent_dates, status, created_at) VALUES (?, 'unmarked', ?, ?, 1, 0, '[]', 'pending', ?)""",
                     (user_id, day.isoformat(), day.isoformat(), svc.now_iso()))


def make_shift(conn, user_id, days_ago, *, fact=None):
    """A live shift of the past, straight in the base — the booking path only takes the future."""
    day = (today_local() - timedelta(days=days_ago)).isoformat()
    cur = conn.execute("""INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status,
                                              created_at, updated_at)
                          VALUES (?, ?, '16:00', '19:00', 10, 'Европа', 'active', ?, ?)""",
                       (user_id, day, svc.now_iso(), svc.now_iso()))
    if fact is not None:
        conn.execute("UPDATE shifts SET fact_volume = ? WHERE id = ?", (fact, cur.lastrowid))
    return cur.lastrowid


def make_no_show(conn, user_id, *, days_ago=0, waive=False):
    """A no-show shift of the past; waive=True — the decision «без штрафа», the way resolve_no_show leaves it."""
    shift_id = make_shift(conn, user_id, days_ago)
    conn.execute("UPDATE shifts SET report_state = 'no_show', no_show_at = ? WHERE id = ?", (svc.now_iso(), shift_id))
    if waive:
        conn.execute("""UPDATE shifts SET shortfall_status = 'waived', shortfall_decided_by = 999,
                          shortfall_decided_at = ? WHERE id = ?""", (svc.now_iso(), shift_id))
    else:
        finance.link_fine(conn, svc.get_shift(conn, shift_id), "no_show", 3, "Не сдан отчёт", 999, "active")
    return shift_id


def make_underwork(conn, user_id, *, days_ago=0):
    return make_shift(conn, user_id, days_ago, fact=4)


def test_counts_by_category_and_window(conn, make_user):
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вася")
    # «норма выходов»: two counted + one waived (not counted)
    make_weekly(conn, u["id"], weeks_ago=0)
    make_weekly(conn, u["id"], weeks_ago=5)
    make_weekly(conn, u["id"], waived=True, weeks_ago=1)
    # «не отметил график»: one in the window, one 40 days back (out of the default 30)
    make_unmarked(conn, u["id"], days_ago=3)
    make_unmarked(conn, u["id"], days_ago=40)
    # «неявка / не сдан отчёт»: a fined no-show (one occurrence, not two) + an excused one (waived — not counted)
    make_no_show(conn, u["id"], days_ago=2)
    make_no_show(conn, u["id"], days_ago=4, waive=True)
    # «не выполнил объём»: two days below the plan, one of them 60 days back
    make_underwork(conn, u["id"], days_ago=1)
    make_underwork(conn, u["id"], days_ago=60)
    in_window = violations.history_summary(conn, u["id"], 30)
    assert (in_window["weekly"], in_window["unmarked"], in_window["report"], in_window["underwork"]) == (1, 1, 1, 1)
    assert in_window["total"] == 4 and in_window["days"] == 30
    all_time = violations.history_summary(conn, u["id"])
    assert (all_time["weekly"], all_time["unmarked"], all_time["report"], all_time["underwork"]) == (2, 2, 1, 2)
    assert all_time["days"] is None
    # a wide window (90 days) collects more; a single kind on request
    wide = violations.history_summary(conn, u["id"], 90)
    assert (wide["weekly"], wide["unmarked"], wide["underwork"]) == (2, 2, 2)
    assert violations.history_summary(conn, u["id"], 30, "report")["report"] == 1
    assert violations.history_summary(conn, u["id"], 30, "weekly")["unmarked"] == 0


def test_report_counts_a_fined_no_show_once(conn, make_user):
    """A no-show shift with its fine is one occurrence: the fine's row and the shift's row are the same case;
    a report fine on a shift that is not marked no_show counts by itself."""
    svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вася")
    make_no_show(conn, u["id"], days_ago=1)  # shift + fine of the same case
    # a rejected report fined by itself (source='report'), the shift is not a no-show
    shift_id = make_shift(conn, u["id"], days_ago=2)
    conn.execute("UPDATE shifts SET report_state = 'rejected' WHERE id = ?", (shift_id,))
    conn.execute("""INSERT INTO financial_transactions (user_id, type, amount, status, reason, source, shift_id, event_date,
                        created_by, created_at) VALUES (?, 'fine', 300, 'active', 'Не сдал отчёт', 'report', ?, ?, 999, ?)""",
                 (u["id"], shift_id, today_local().isoformat(), svc.now_iso()))
    assert violations.history_summary(conn, u["id"], 30)["report"] == 2
    # the fine was cancelled — the occurrence is gone, the shift part stays for the no-show one
    tx = conn.execute("SELECT id FROM financial_transactions WHERE source = 'report'").fetchone()[0]
    conn.execute("UPDATE financial_transactions SET status = 'cancelled' WHERE id = ?", (tx,))
    assert violations.history_summary(conn, u["id"], 30)["report"] == 1


def test_hint_threshold_and_template(conn, make_user):
    """The hint appears from repeat_count of one category over repeat_window_days; the wording is the editable
    template; below the threshold — None; the fine amount is never touched by the hint."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вася")
    cfg = app_settings.get_all(conn)
    assert (cfg["repeat_count"], cfg["repeat_window_days"]) == (3, 30)
    make_weekly(conn, u["id"])
    make_weekly(conn, u["id"], weeks_ago=1)
    assert violations.repeat_hint(conn, u["id"], "weekly") is None  # 2 < 3
    make_weekly(conn, u["id"], weeks_ago=2)
    hint = violations.repeat_hint(conn, u["id"], "weekly")
    assert hint == "3-е нарушение категории «норма выходов» за 30 дней — рассмотрите увеличение штрафа"
    # the wording is editable («Настройки → Тексты сообщений»); the placeholders must stay in the text
    assert render(conn, "repeat_hint", n="4", category="неявка / не сдан отчёт", days="30") == \
        "4-е нарушение категории «неявка / не сдан отчёт» за 30 дней — рассмотрите увеличение штрафа"
    from app import templates

    with pytest.raises(svc.ServiceError) as e:
        templates.save_text(conn, owner, "repeat_hint", "просто текст", key())
    assert e.value.code == "placeholder_missing"


def test_hint_in_public_and_forms_and_the_person_block(conn, make_user):
    """The hint travels: the violation card (public), the fine form of the report queue and of «День», and the
    «Дисциплина» block of the person's card (the summary endpoint)."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    worker = make_user(first="Вася")
    u = make_user(first="Оля")
    for i in range(3):
        make_unmarked(conn, u["id"], days_ago=i + 1)
    v = violations.public(conn, violations.get(conn, conn.execute(
        "SELECT id FROM attendance_violations WHERE user_id = ?", (u["id"],)).fetchone()[0]))
    assert v["repeat_hint"] == "3-е нарушение категории «не отметил график» за 30 дней — рассмотрите увеличение штрафа"
    # the queue row of the report form: the hint of the «report» category
    shift_id = make_no_show(conn, u["id"], days_ago=1)
    row = reports.queue(conn, "no_show")[0]
    assert row["repeat_hint"] is None  # one no-show — below the threshold
    make_no_show(conn, u["id"], days_ago=2)
    make_no_show(conn, u["id"], days_ago=3)
    row = [r for r in reports.queue(conn, "no_show") if r["shift_id"] == shift_id][0]
    assert row["repeat_hint"] == "3-е нарушение категории «неявка / не сдан отчёт» за 30 дней — рассмотрите увеличение штрафа"
    # the «Дисциплина» block of the person's card: counters by category, rights as in «Дисциплина»
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    r = client.get(f"/api/admin/violations/summary/{u['id']}", headers=headers(999))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"]["unmarked"] == 3 and body["summary"]["report"] == 3
    assert body["window_days"] == 30 and body["titles"]["report"] == "неявка / не сдан отчёт"
    r = client.get(f"/api/admin/violations/summary/{u['id']}", headers=headers(worker["telegram_id"]))
    assert r.status_code == 403
    r = client.get(f"/api/admin/violations/summary/{u['id'] + 500}", headers=headers(999))
    assert r.status_code == 404
    # the settings follow the hint (the window and the threshold are editable)
    r = client.patch("/api/admin/settings", json={"repeat_count": 5, "repeat_window_days": 90}, headers=headers(999))
    assert r.status_code == 200 and r.json()["settings"]["repeat_count"] == 5
    v = violations.public(conn, violations.get(conn, conn.execute(
        "SELECT id FROM attendance_violations WHERE user_id = ?", (u["id"],)).fetchone()[0]))
    assert v["repeat_hint"] is None  # 3 < 5 with the new threshold
