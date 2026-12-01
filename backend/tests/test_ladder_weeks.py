"""01.12 LADDER (docs/tz-ladder.md §4.2): недельные метрики. «Выполнено» = только проверенные факты
(approved + rejected, без учебных); отклонённые не вычитаются из производительности; качество = rejected/done;
план = запрошенный объём живых смен; поздняя модерация пересчитывает неделю (хук reports)."""

from datetime import date, timedelta

from app import app_settings, ladder, reports
from app import services as svc

from .test_features import P

WS = date(2026, 10, 5)  # понедельник


def setup(conn):
    app_settings.update(conn, {"ladder_enabled": True})
    return svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")


def add(conn, user, day, fact, state="approved", volume=None, training=0, status="active"):
    conn.execute(
        """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, fact_volume, location, status,
                               report_state, training, created_at, updated_at)
           VALUES (?, ?, '16:00', '19:00', ?, ?, 'Европа', ?, ?, ?, 't', 't')""",
        (user["id"], day.isoformat(), volume if volume is not None else fact, fact, status, state, training))


def test_done_counts_checked_only_without_training(conn, make_user):
    setup(conn)
    u = make_user()
    d = lambda i: WS + timedelta(days=i)
    add(conn, u, d(0), 350, "approved")
    add(conn, u, d(1), 150, "rejected")
    add(conn, u, d(2), 100, "pending_review")   # ещё не проверен — не считается
    add(conn, u, d(3), 50, "needs_fix")         # возврат — не считается
    add(conn, u, d(4), None, "no_show")         # факт NULL — не считается
    add(conn, u, d(5), 200, "approved", training=1)  # учебная — не входит
    w = ladder.week_stats(conn, u["id"], WS)
    assert w["done"] == 500 and w["rejected"] == 150
    assert w["pct"] == 30.0                      # 150/500 = 30% — допустимо
    assert ladder._qualifies(w, "PRIME")         # 500 ≥ 500 и pct ≤ 30
    assert not ladder._qualifies({**w, "pct": 30.01}, "PRIME")


def test_quality_boundaries(conn, make_user):
    setup(conn)
    u = make_user()
    # для повышения качество допустимо до 30% включительно (10/15/20% — границы рекомендаций LP, не повышения)
    for rejected, ok in [(0, True), (30, True), (60, True), (90, True), (91, False), (150, False)]:
        w = {"done": 300, "pct": round(rejected / 300 * 100, 2)}
        assert ladder._qualifies(w, "CHAMP") is ok


def test_plan_and_fulfillment(conn, make_user):
    setup(conn)
    u = make_user()
    add(conn, u, WS, 240, "approved", volume=200)
    add(conn, u, WS + timedelta(days=1), 0, "approved", volume=100, status="removed")  # мёртвая — не в плане
    add(conn, u, WS + timedelta(days=2), 50, "approved", volume=50, training=1)        # учебная — не в плане
    w = ladder.week_stats(conn, u["id"], WS)
    assert w["plan"] == 200 and w["done"] == 240
    assert w["fulfillment"] == 120.0


def test_performance_norm_boundaries(conn, make_user):
    setup(conn)
    u = make_user()
    for done, status in [(249, "BROKE"), (250, "GRINDER"), (299, "GRINDER"), (300, "CHAMP"),
                         (399, "CHAMP"), (400, "HUSTLER"), (499, "HUSTLER"), (500, "PRIME")]:
        w = {"done": done, "pct": 0.0}
        assert ladder._qualifies(w, status)
        if status != "PRIME":
            assert not ladder._qualifies(w, ladder.next_status(status))


def test_late_moderation_recomputes_week(conn, make_user):
    owner = setup(conn)
    svc.create_point(conn, owner, "Европа", None)
    u = make_user()
    add(conn, u, WS, 100, "pending_review")
    assert ladder.week_stats(conn, u["id"], WS)["done"] == 0
    shift = svc.get_user_shift_on(conn, u["id"], WS)
    reports.manual_result(conn, owner, shift["id"], 300, svc.new_key())  # хук пересчитывает неделю
    assert ladder.week_stats(conn, u["id"], WS)["done"] == 300


def test_touch_hook_noop_when_disabled(conn, make_user):
    u = make_user()  # ladder выключен
    add(conn, u, WS, 100, "approved")
    ladder.touch_shift_week(conn, {"user_id": u["id"], "shift_date": WS.isoformat()})
    assert conn.execute("SELECT COUNT(*) FROM ladder_weeks").fetchone()[0] == 0
