"""09.12: копилки налога на лень в «Деньгах» — видны у каждого в балансах (люди с копилкой попадают
в список и без долгов), точечный сброс обнуляет копилку одного человека и не трогает остальных."""

from fastapi.testclient import TestClient

from app import finance, payouts
from app import services as svc
from app.api import create_app

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_rates import WEEK, did_issued as did
from .test_violations import person


def test_user_reset_wipes_only_his_pool(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = person(conn, make_user, "Иван")
    b = person(conn, make_user, "Пётр")
    did(conn, a, WEEK[0], 10)
    did(conn, b, WEEK[0], 15)
    assert payouts.lazy_pool(conn, a["id"], 20, WEEK[-1]) == 10
    assert payouts.lazy_pool(conn, b["id"], 20, WEEK[-1]) == 15

    since = payouts.reset_lazy_pool_user(conn, owner, a["id"], key())
    assert payouts.lazy_pool(conn, a["id"], 20, WEEK[-1]) == 0
    assert payouts.lazy_pool(conn, b["id"], 20, WEEK[-1]) == 15  # чужая копилка цела
    ev = conn.execute("SELECT * FROM event_logs WHERE event_type = 'LAZY_POOL_RESET' ORDER BY id DESC").fetchone()
    assert ev["user_id"] == a["id"]
    k = key()
    payouts.reset_lazy_pool_user(conn, owner, a["id"], k)
    assert payouts.reset_lazy_pool_user(conn, owner, a["id"], k) == since  # идемпотентно


def test_summary_shows_pools_and_pool_only_people(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = person(conn, make_user, "Иван")
    did(conn, a, WEEK[0], 10)
    people = {p["user_id"]: p for p in finance.summary(conn)}
    assert people[a["id"]]["lazy_pool"] == 10  # в списке балансов без долгов
    finance.create(conn, owner, a["id"], "fine", None, "Прогул", key(), units=1)
    people = {p["user_id"]: p for p in finance.summary(conn)}
    assert people[a["id"]]["lazy_pool"] == 10 and people[a["id"]]["fines"] == 120


def test_reset_user_http_and_rights(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = person(conn, make_user, "Иван")
    did(conn, a, WEEK[0], 10)
    client = TestClient(create_app(conn, FakeNotifier(conn)))
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.post("/api/admin/lazy-pool/reset-user", json={"user_id": a["id"], "idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["user_id"] == a["id"]
    assert payouts.lazy_pool(conn, a["id"], 20, WEEK[-1]) == 0
    r = client.post("/api/admin/lazy-pool/reset-user", json={"user_id": a["id"], "idempotency_key": key()},
                    headers=headers(a["telegram_id"], "Иван", "Тестов", "ivan"))
    assert r.status_code == 403  # сам сотрудник копилки не сбрасывает
