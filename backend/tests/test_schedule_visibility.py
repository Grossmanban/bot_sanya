"""08.12: три независимых переключателя видимости в «Графике» — имена, время начала, рабочие точки."""

import pytest
from fastapi.testclient import TestClient

from app import app_settings
from app.api import create_app
from app.notify import Notifier
from app.timeutil import today_local

from .test_api import headers
from .test_violations import person


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def owner_h(client):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    return h


@pytest.fixture
def two_shifts(conn, make_user):
    a, b = person(conn, make_user, "Иван"), person(conn, make_user, "Вера")
    for u in (a, b):
        conn.execute("""INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status,
                        created_at, updated_at) VALUES (?, ?, '16:00', '19:00', 20, 'Европа', 'active', 't', 't')""",
                     (u["id"], today_local().isoformat()))
    return a, b


def day(client, h):
    return next(d for d in client.get("/api/schedule/week", headers=h).json()["days"] if d["is_today"])


def test_default_everything_visible(client, conn, two_shifts):
    a, _ = two_shifts
    d = day(client, headers(a["telegram_id"]))
    c = d["colleagues"][0]
    assert (c["name"], c["start_time"], c["end_time"], c["location"]) == ("Вера П.", "16:00", "19:00", "Европа")
    assert d["points_load"] == {"Европа": 2}
    assert not d["names_hidden"] and not d["times_hidden"] and not d["locations_hidden"]


def test_hide_times_only(client, conn, two_shifts):
    a, _ = two_shifts
    app_settings.update(conn, {"hide_colleague_times": True})
    d = day(client, headers(a["telegram_id"]))
    c = d["colleagues"][0]
    assert d["times_hidden"] and c["start_time"] is None and c["end_time"] is None
    assert c["name"] == "Вера П." and c["location"] == "Европа"  # имена и точки не задеты
    assert d["points_load"] == {"Европа": 2} and not d["names_hidden"] and not d["locations_hidden"]
    assert day(client, owner_h(client))["colleagues"][0]["start_time"] == "16:00"  # руководитель видит время


def test_hide_locations_only(client, conn, two_shifts):
    a, _ = two_shifts
    app_settings.update(conn, {"hide_colleague_locations": True})
    d = day(client, headers(a["telegram_id"]))
    c = d["colleagues"][0]
    assert d["locations_hidden"] and c["location"] is None and d["points_load"] == {}
    assert c["name"] == "Вера П." and c["start_time"] == "16:00"  # имена и время не задеты
    assert not d["names_hidden"] and not d["times_hidden"]
    staff_day = day(client, owner_h(client))
    assert staff_day["colleagues"][0]["location"] == "Европа" and staff_day["points_load"] == {"Европа": 2}


def test_hide_names_keeps_times_and_points(client, conn, two_shifts):
    a, _ = two_shifts
    app_settings.update(conn, {"show_colleague_names": False})
    d = day(client, headers(a["telegram_id"]))
    c = d["colleagues"][0]
    assert d["names_hidden"] and c["name"] == "Коллега" and c["first_name"] == ""
    assert c["start_time"] == "16:00" and c["location"] == "Европа"
    assert not d["times_hidden"] and not d["locations_hidden"]


def test_all_three_combined(client, conn, two_shifts):
    a, _ = two_shifts
    app_settings.update(conn, {"show_colleague_names": False, "hide_colleague_times": True,
                               "hide_colleague_locations": True})
    d = day(client, headers(a["telegram_id"]))
    c = d["colleagues"][0]
    assert (c["name"], c["first_name"], c["start_time"], c["end_time"], c["location"]) == ("Коллега", "", None, None, None)
    assert d["points_load"] == {} and d["names_hidden"] and d["times_hidden"] and d["locations_hidden"]
    assert len(d["colleagues"]) == 1  # количество выходящих остаётся видно
    staff_day = day(client, owner_h(client))
    sc = staff_day["colleagues"][0]
    assert (sc["name"], sc["start_time"], sc["location"]) == ("Вера П.", "16:00", "Европа")
    assert not staff_day["names_hidden"] and not staff_day["times_hidden"] and not staff_day["locations_hidden"]


def test_toggles_editable_over_http(client, conn, two_shifts):
    oh = owner_h(client)
    r = client.patch("/api/admin/settings", json={"hide_colleague_times": True, "hide_colleague_locations": True}, headers=oh)
    assert r.status_code == 200
    cfg = r.json()["settings"]
    assert cfg["hide_colleague_times"] and cfg["hide_colleague_locations"]
    a, _ = two_shifts
    d = day(client, headers(a["telegram_id"]))
    assert d["times_hidden"] and d["locations_hidden"]
    client.patch("/api/admin/settings", json={"hide_colleague_times": False}, headers=oh)
    assert not day(client, headers(a["telegram_id"]))["times_hidden"]
