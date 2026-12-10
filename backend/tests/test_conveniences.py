"""10.12 (этапы 3, 4 и 6 дорожной карты, «доведи разделы до ума»): мелкие удобства.

- «как в прошлый раз»: новая запись в график начинается с последней смены человека (время, точка, объём);
- рейтинг «моя сеть»: места считаются внутри сети человека, без стрелок за неделю; фильтр — на сервере."""

from datetime import timedelta

from app import ladder, networks
from app import services as svc

from .test_features import THU, shift
from .test_violations import person


def test_a_new_booking_starts_from_the_last_shift(conn, make_user):
    u = make_user()
    assert svc.week_view(conn, u, 0, today=THU)["last_shift"] is None  # no shifts yet — the form keeps its defaults
    first = shift(conn, u, THU)  # 16:00–19:00, Европа, 25
    got = svc.week_view(conn, u, 0, today=THU)["last_shift"]
    assert got == {"date": THU.isoformat(), "start_time": "16:00", "end_time": "19:00", "location": "Европа", "volume": 25}
    assert first["id"] and got["date"] == first["shift_date"]
    # the latest one is the template, and a cancelled shift counts too — the habit matters, not the outcome
    conn.execute("UPDATE shifts SET start_time = '10:00', end_time = '18:00', volume = 30, location = 'Азия' WHERE id = ?",
                 (first["id"],))
    conn.execute("UPDATE shifts SET status = 'cancelled' WHERE id = ?", (first["id"],))
    got = svc.week_view(conn, u, 0, today=THU)["last_shift"]
    assert (got["start_time"], got["end_time"], got["location"], got["volume"]) == ("10:00", "18:00", "Азия", 30)
    # a shift of a day that hasn't come yet is not «the last one»
    later = shift(conn, u, THU + timedelta(days=2))
    conn.execute("UPDATE shifts SET status = 'cancelled', start_time = '09:00' WHERE id = ?", (later["id"],))
    assert svc.week_view(conn, u, 0, today=THU + timedelta(days=1))["last_shift"]["start_time"] == "10:00"
    assert svc.week_view(conn, u, 0, today=THU + timedelta(days=3))["last_shift"]["start_time"] == "09:00"


def test_the_rating_of_my_network(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    moscow = networks.create(conn, owner, "Москва", svc.new_key())
    north = networks.create(conn, owner, "Север", svc.new_key())
    anya = person(conn, make_user, "Аня", network=moscow["id"])
    person(conn, make_user, "Боря", network=moscow["id"])
    person(conn, make_user, "Вика", network=north["id"])
    for name, lp in (("Аня", 300), ("Боря", 200), ("Вика", 100)):
        conn.execute("UPDATE users SET lp_total = ? WHERE first_name = ?", (lp, name))
    whole = ladder.leaderboard(conn, anya)  # the owner takes part in the general rating too
    assert [r["place"] for r in whole["items"]] == [1, 2, 3, 4] and whole["network"] is None and whole["can_network"] is True
    assert [r["mine"] for r in whole["items"]] == [True, False, False, False]
    # «моя сеть»: only Moscow, the places are its own, no weekly arrows (the snapshot keeps the general places)
    mine = ladder.leaderboard(conn, anya, True)
    assert [r["place"] for r in mine["items"]] == [1, 2] and mine["items"][0]["lp"]["total"] == 300
    assert mine["network"] == {"id": moscow["id"], "name": "Москва"} and all(r["week_delta"] is None for r in mine["items"])
    # a person without a network (the owner, someone not in one) gets the general rating whatever they ask
    free = person(conn, make_user, "Гоша")
    for viewer in (owner, free):
        asked = ladder.leaderboard(conn, viewer, True)
        assert asked["network"] is None and asked["can_network"] is False and len(asked["items"]) == 5
    assert [r["mine"] for r in ladder.leaderboard(conn, free, True)["items"]].count(True) == 1
