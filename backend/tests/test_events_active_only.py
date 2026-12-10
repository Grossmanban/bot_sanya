"""10.12 (хотфикс заказчика): в событиях только действующие — заблокированные и скрытые не вступают,
а уже вступившие уходят из участников, таблицы и колеса; «Не работаю» не выгоняем."""

from app import events
from app import services as svc

from .test_api import key
from .test_events_rework import confirm, event, over, resting, wheel
from .test_features import THU, at
from .test_lifecycle import team  # noqa: F401 — the fixture


def ids(conn, ev):
    return {p["user_id"] for p in events.participants(conn, ev["id"])}


def test_blocked_and_hidden_leave_the_event(conn, team):
    a, b, owner = team["a"], team["b"], team["owner"]
    ev = event(conn, owner)
    events.sync_participants(conn, at(THU, "10:30"))
    assert a["id"] in ids(conn, ev) and b["id"] in ids(conn, ev)

    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (a["id"],))
    svc.set_user_hidden(conn, owner, b["id"], True, key())
    events.sync_participants(conn, at(THU, "11:00"))
    assert a["id"] not in ids(conn, ev) and b["id"] not in ids(conn, ev)
    board = events.leaderboard(conn, events.get(conn, ev["id"]), at(THU, "11:00"))
    assert {r["user_id"] for r in board}.isdisjoint({a["id"], b["id"]})


def test_blocked_before_the_start_never_joins(conn, team):
    a, owner = team["a"], team["owner"]
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (a["id"],))
    ev = event(conn, owner)
    events.sync_participants(conn, at(THU, "10:30"))
    assert a["id"] not in ids(conn, ev)


def test_not_working_stays_in_the_event(conn, team):
    """Вступил работающим — переключение на «Не работаю» не выгоняет (правило вступления, не исключения)."""
    a, owner = team["a"], team["owner"]
    ev = event(conn, owner)
    events.sync_participants(conn, at(THU, "10:30"))
    assert a["id"] in ids(conn, ev)
    resting(conn, a)
    events.sync_participants(conn, at(THU, "11:00"))
    assert a["id"] in ids(conn, ev)


def test_blocked_and_hidden_are_out_of_the_wheel(conn, team):
    a, b, owner = team["a"], team["b"], team["owner"]
    ev = wheel(conn, owner)
    events.sync_participants(conn, at(THU, "10:30"))
    confirm(conn, owner, a, ev, 25, at(THU, "11:00"))
    confirm(conn, owner, b, ev, 25, at(THU, "11:10"))
    conn.execute("UPDATE users SET account_state = 'blocked' WHERE id = ?", (a["id"],))
    svc.set_user_hidden(conn, owner, b["id"], True, key())
    over(conn)
    fresh = events.get(conn, ev["id"])
    assert events.wheel_ids(conn, fresh) == []  # оба вне колеса — розыгрыш не из кого
    board = events.leaderboard(conn, fresh, at(THU, "19:00"))
    assert {r["user_id"] for r in board}.isdisjoint({a["id"], b["id"]})
