"""01.12 LADDER (docs/tz-ladder.md §4.5–4.8): повышение стандартное (2 недели) и ускоренное (любые 4 подряд),
без перепрыгивания в стандартном; только ручное подтверждение; недостаток LP блокирует; качество >30% не годится;
понижение до подтверждаемого статуса; нейтральная неделя пропускается; исключения 2/мес/статус со сбросом."""

import json
from datetime import date, timedelta

import pytest

from app import app_settings, ladder
from app import services as svc

from .test_api import key

BASE = date(2026, 10, 5)  # понедельник


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def week(conn, user, ws, done, pct=0.0, neutral=None):
    conn.execute(
        """INSERT INTO ladder_weeks (user_id, week_start, done, rejected, plan, pct, fulfillment, flags,
                                     neutral_kind, computed_at) VALUES (?, ?, ?, ?, ?, ?, NULL, '', ?, 't')""",
        (user["id"], ws.isoformat(), done, round(done * pct / 100), done, pct, neutral))


def rec(conn, user, kind, target):
    cur = conn.execute(
        """INSERT INTO ladder_recommendations (user_id, kind, target_status, weeks, lp_at_creation, created_at)
           VALUES (?, ?, ?, '[]', ?, 't')""", (user["id"], kind, target, user["lp_total"]))
    return cur.lastrowid


def test_standard_promotion_and_no_skip(conn, make_user):
    setup(conn)
    u = make_user()
    week(conn, u, BASE, 260)
    week(conn, u, BASE - timedelta(days=7), 260)
    recs = ladder.recommendations_for(conn, u)
    assert recs == [{"kind": "promote", "target": "GRINDER", "weeks": recs[0]["weeks"], "fast": False}]
    # объём PRIME, но стандартное повышение — только на одну ступень
    conn.execute("DELETE FROM ladder_weeks WHERE user_id = ?", (u["id"],))
    week(conn, u, BASE, 600)
    week(conn, u, BASE - timedelta(days=7), 600)
    assert ladder.recommendations_for(conn, u)[0]["target"] == "GRINDER"


def test_fast_promotion_four_weeks(conn, make_user):
    setup(conn)
    u = make_user()
    for i in range(4):
        week(conn, u, BASE - timedelta(days=7 * i), 520)
    r = ladder.recommendations_for(conn, u)[0]
    assert r["kind"] == "promote" and r["target"] == "PRIME" and r["fast"]
    # одна неделя ниже целевого — ускоренного нет, остаётся стандартное
    conn.execute("DELETE FROM ladder_weeks WHERE user_id = ?", (u["id"],))
    week(conn, u, BASE, 260)
    week(conn, u, BASE - timedelta(days=7), 260)
    week(conn, u, BASE - timedelta(days=14), 520)
    week(conn, u, BASE - timedelta(days=21), 520)
    r = ladder.recommendations_for(conn, u)[0]
    assert r["target"] == "GRINDER" and not r["fast"]


def test_lp_insufficient_then_manual_confirm(conn, make_user):
    owner = setup(conn)
    u = make_user()
    rid = rec(conn, u, "promote", "GRINDER")
    with pytest.raises(svc.ServiceError) as e:
        ladder.decide_recommendation(conn, owner, rid, True, None, None, key())
    assert e.value.code == "lp_insufficient"
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())
    r, history, changed = ladder.decide_recommendation(conn, owner, rid, True, None, "ок", key())
    assert changed and r["status"] == "confirmed" and history["kind"] == "promotion"
    assert svc.get_user(conn, u["id"])["ladder_status"] == "GRINDER"
    assert history["changed_at"] and history["basis"]
    _, _, again = ladder.decide_recommendation(conn, owner, rid, True, None, None, key())
    assert not again


def test_quality_blocks_promotion(conn, make_user):
    setup(conn)
    u = make_user()
    week(conn, u, BASE, 300, pct=35)
    week(conn, u, BASE - timedelta(days=7), 300, pct=35)
    assert ladder.recommendations_for(conn, u) == []        # BROKE не понижают, повышения нет


def test_demotion_to_confirmed_level(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "PRIME", None, key())
    ladder.manual_lp(conn, owner, u["id"], 600, None, key())
    u = svc.get_user(conn, u["id"])
    week(conn, u, BASE, 160)
    week(conn, u, BASE - timedelta(days=7), 160)
    r = ladder.recommendations_for(conn, u)[0]
    assert r["kind"] == "demote" and r["target"] == "CHAMP"   # 160 ≥ 150 (CHAMP), < 200 (HUSTLER)
    rid = rec(conn, u, "demote", "CHAMP")
    _, history, changed = ladder.decide_recommendation(conn, owner, rid, True, "GRINDER", None, key())
    assert changed and svc.get_user(conn, u["id"])["ladder_status"] == "GRINDER"  # админ выбрал иной статус
    assert history["kind"] == "demotion"


def test_neutral_week_skipped_in_streak(conn, make_user):
    owner = setup(conn)
    u = make_user()
    ladder.manual_status(conn, owner, u["id"], "PRIME", None, key())
    ladder.manual_lp(conn, owner, u["id"], 600, None, key())
    u = svc.get_user(conn, u["id"])
    week(conn, u, BASE, 160)
    week(conn, u, BASE - timedelta(days=7), 0, neutral="excused")
    week(conn, u, BASE - timedelta(days=14), 160)
    r = ladder.recommendations_for(conn, u)[0]
    assert r["kind"] == "demote"                             # нейтральная не сбросила серию


def test_exception_quota_reset_and_no_tasks(conn, make_user):
    owner = setup(conn)
    u = make_user()
    for ws in (BASE, BASE + timedelta(days=7)):
        _, changed = ladder.grant_exception(conn, owner, u["id"], ws, "excused", "болезнь", key())
        assert changed
    with pytest.raises(svc.ServiceError) as e:
        ladder.grant_exception(conn, owner, u["id"], BASE + timedelta(days=14), "excused", "ещё", key())
    assert e.value.code == "quota_exceeded"
    _, changed = ladder.grant_exception(conn, owner, u["id"], BASE + timedelta(days=21), "no_tasks", "мало заданий", key())
    assert changed                                           # no_tasks не расходует квоту
    assert ladder.exceptions_used(conn, u["id"], "2026-10", "BROKE") == 2
    ladder.manual_status(conn, owner, u["id"], "GRINDER", None, key())
    assert ladder.exceptions_used(conn, u["id"], "2026-10", "GRINDER") == 0  # сброс при повышении
    row = conn.execute("SELECT * FROM ladder_weeks WHERE user_id = ? AND week_start = ?",
                       (u["id"], BASE.isoformat())).fetchone()
    assert row["neutral_kind"] == "excused"


def test_trainer_cannot_decide_admin_can(conn, make_user):
    owner = setup(conn)
    u = make_user()
    trainer = make_user(first="Тренер")
    conn.execute("UPDATE users SET role = 'trainer', network_id = 1 WHERE id = ?", (trainer["id"],))
    trainer = svc.get_user(conn, trainer["id"])
    admin = make_user(first="Админ")
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (admin["id"],))
    admin = svc.get_user(conn, admin["id"])
    rid = rec(conn, u, "promote", "GRINDER")
    ladder.manual_lp(conn, owner, u["id"], 250, None, key())
    with pytest.raises(svc.ServiceError) as e:
        ladder.decide_recommendation(conn, trainer, rid, True, None, None, key())
    assert e.value.code == "forbidden"
    _, _, changed = ladder.decide_recommendation(conn, admin, rid, True, None, None, key())
    assert changed


def test_weekly_job_forms_recommendation(conn, make_user):
    setup(conn)
    u = make_user()
    today = BASE + timedelta(days=7)                         # prev = BASE
    week(conn, u, BASE - timedelta(days=7), 260)             # прошлая неделя уже в кэше
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, fact_volume, location, status,
                               report_state, training, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', 260, 260, 'Европа', 'active', 'approved', 0, 't', 't')""",
        (u["id"], BASE.isoformat()))
    created = ladder.weekly_job(conn, today)
    assert len(created) == 1 and created[0]["kind"] == "promote" and created[0]["target_status"] == "GRINDER"
    assert ladder.weekly_job(conn, today) == []              # повторно не создаётся


def test_delete_history_owner_only_and_route(conn, make_user):
    """11.12: владелец чистит историю присвоений статуса; админ не может; запись исчезает, текущий статус цел."""
    from fastapi.testclient import TestClient

    from app.api import create_app

    from .test_api import headers
    from .test_features import FakeNotifier
    owner = setup(conn)
    u = make_user()
    admin = make_user(first="Админ")
    conn.execute("UPDATE users SET role = 'admin' WHERE id = ?", (admin["id"],))
    admin = svc.get_user(conn, admin["id"])
    ladder.manual_status(conn, owner, u["id"], "GRINDER", "тест", key())
    hid = ladder.status_history(conn, u["id"], staff_view=True)[0]["id"]
    with pytest.raises(svc.ServiceError) as e:
        ladder.delete_history(conn, admin, u["id"], hid, key())
    assert e.value.code == "owner_only"
    row, changed = ladder.delete_history(conn, owner, u["id"], hid, k := key())
    assert changed and row["id"] == hid
    assert ladder.status_history(conn, u["id"], staff_view=True) == []
    assert svc.get_user(conn, u["id"])["ladder_status"] == "GRINDER"   # текущий статус не тронут
    _, again = ladder.delete_history(conn, owner, u["id"], hid, k)
    assert not again                                                   # идемпотентность по ключу
    with pytest.raises(svc.ServiceError) as e:
        ladder.delete_history(conn, owner, u["id"], 999999, key())
    assert e.value.code == "not_found"
    # HTTP: маршрут владельца и отказ админу
    ladder.manual_status(conn, owner, u["id"], "BROKE", "тест", key())
    hid2 = ladder.status_history(conn, u["id"], staff_view=True)[0]["id"]
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    ho = headers(999, "Саня", "Владелец", "boss")
    ha = headers(admin["telegram_id"], "Админ", "", "admin")
    assert client.post(f"/api/admin/ladder/{u['id']}/delete-history/{hid2}",
                       json={"idempotency_key": key()}, headers=ha).status_code == 403
    r = client.post(f"/api/admin/ladder/{u['id']}/delete-history/{hid2}",
                    json={"idempotency_key": key()}, headers=ho)
    assert r.status_code == 200 and r.json()["changed"]
