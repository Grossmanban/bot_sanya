"""09.12: «Не учитывать в рейтинге» (users.rating_exempt, миграция 64) — человек вне рейтинга LADDER
и снапшотов мест; статус и LP остаются. Скрытые из команды исключены из рейтинга и админ-обзора автоматически.
Включает руководитель (право work_status) или сам себя."""

import pytest
from fastapi.testclient import TestClient

from app import ladder
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_ladder_leaderboard import set_lp, setup
from .test_points_assign import world


def test_guards_idempotency_and_http(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Вольн", last="Рейтингов")
    pend = make_user(first="Ждун", approve=False)
    with pytest.raises(svc.ServiceError) as e:
        svc.set_rating_exempt(conn, owner, pend["id"], True, key())
    assert e.value.code == "not_approved"

    user = svc.set_rating_exempt(conn, owner, u["id"], True, key())
    assert user["rating_exempt"] == 1
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'RATING_EXEMPT_SET'").fetchone()
    assert ev["user_id"] == u["id"]
    k = key()
    svc.set_rating_exempt(conn, owner, u["id"], False, k)
    user = svc.set_rating_exempt(conn, owner, u["id"], False, k)  # идемпотентно
    assert user["rating_exempt"] == 0

    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post(f"/api/admin/team/{u['id']}/rating-exempt", json={"on": True, "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["user"]["rating_exempt"] is True
    # сам сотрудник (без прав) не может
    r = client.post(f"/api/admin/team/{u['id']}/rating-exempt", json={"on": False, "idempotency_key": key()},
                    headers=headers(u["telegram_id"], "Вольн", "Рейтингов", "ivan"))
    assert r.status_code == 403


def test_exempt_out_of_leaderboard_and_snapshots(conn, make_user):
    owner = setup(conn)
    a = make_user(first="Анна")
    b = make_user(first="Борис")
    set_lp(conn, a["id"], 300)
    set_lp(conn, b["id"], 100)
    assert {a["id"], b["id"]} <= {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}

    svc.set_rating_exempt(conn, owner, a["id"], True, key())
    assert a["id"] not in {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}
    assert b["id"] in {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}
    ladder.snapshot_ranks(conn)
    places = {r["user_id"] for r in conn.execute("SELECT user_id FROM ladder_rank_snapshots")}
    assert a["id"] not in places and b["id"] in places
    assert svc.get_user(conn, a["id"])["lp_total"] == 300  # статус и LP не тронуты

    svc.set_rating_exempt(conn, owner, a["id"], False, key())  # выключение возвращает
    assert a["id"] in {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}


def test_self_exclusion_and_hidden(conn, make_user):
    owner = setup(conn)
    u = make_user(first="Скрытый")
    set_lp(conn, u["id"], 500)
    svc.set_rating_exempt(conn, owner, owner["id"], True, key())  # владелец убирает себя сам
    assert owner["id"] not in {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}
    # скрытый из команды исключён из рейтинга и админ-обзора без всякого тумблера
    svc.set_user_hidden(conn, owner, u["id"], True, key())
    assert u["id"] not in {i["user_id"] for i in ladder.leaderboard(conn, owner)["items"]}
    assert u["id"] not in {o["user"]["id"] for o in ladder.overview(conn, owner)}


def test_trainer_scope(conn, make_user):
    w = world(conn, make_user)
    vera, ivan, gosha = w["vera"], w["ivan"], w["gosha"]
    user = svc.set_rating_exempt(conn, vera, ivan["id"], True, key())  # своя сеть — можно
    assert user["rating_exempt"] == 1
    with pytest.raises(svc.ServiceError) as e:  # чужая сеть — нельзя
        svc.set_rating_exempt(conn, vera, gosha["id"], True, key())
    assert e.value.code == "forbidden"
