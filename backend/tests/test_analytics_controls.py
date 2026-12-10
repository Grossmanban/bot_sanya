"""10.12 (просьба заказчика): тумблер «Не включать в аналитику» на человеке (исключает целиком) и блок
«Запрошено / Выдано / Недобор» за период — запрос автоматом из смен, выдача вручную и хранится."""

from fastapi.testclient import TestClient

from app import analytics, services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_lifecycle import team  # noqa: F401 — the fixture
from .test_rates import WEEK, did


def client_of(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


OH = headers(999, "Саня", "Владелец", "boss")


def test_analytics_exempt_hides_the_person_everywhere(conn, team):
    a, b, owner = team["a"], team["b"], team["owner"]
    c = client_of(conn)
    assert a["id"] in {p["user_id"] for p in analytics.people(conn, None)}
    r = c.post(f"/api/admin/team/{a['id']}/analytics-exempt", json={"on": True, "idempotency_key": key()}, headers=OH)
    assert r.status_code == 200 and r.json()["user"]["analytics_exempt"] is True
    assert a["id"] not in {p["user_id"] for p in analytics.people(conn, None)}
    did(conn, a, WEEK[0], 10, plan=20)
    did(conn, b, WEEK[0], 10, plan=20)
    t = analytics.team(conn, None, WEEK[0], WEEK[-1], 0)
    assert t["totals"]["requested"] == 20  # исключённый не считается в итогах
    assert a["id"] not in {p["user_id"] for p in t["people"]}
    r = c.get(f"/api/admin/analytics/requests?from={WEEK[0]}&to={WEEK[-1]}", headers=OH).json()
    assert r["requested"] == 20
    c.post(f"/api/admin/team/{a['id']}/analytics-exempt", json={"on": False, "idempotency_key": key()}, headers=OH)
    assert a["id"] in {p["user_id"] for p in analytics.people(conn, None)}


def test_hidden_are_out_of_analytics(conn, team):
    b, owner = team["b"], team["owner"]
    svc.set_user_hidden(conn, owner, b["id"], True, key())
    assert b["id"] not in {p["user_id"] for p in analytics.people(conn, None)}
    t = analytics.team(conn, None, WEEK[0], WEEK[-1], 0)
    assert b["id"] not in {p["user_id"] for p in t["people"]}


def test_only_a_superior_or_self_switches_it(conn, team):
    a, b, trainer = team["a"], team["b"], team["trainer"]
    c = client_of(conn)
    bh = headers(b["telegram_id"], b["first_name"], b["last_name"], b["username"])
    assert c.post(f"/api/admin/team/{a['id']}/analytics-exempt", json={"on": True, "idempotency_key": key()},
                  headers=bh).status_code == 403  # обычный сотрудник — не проходит гейт work_status
    th = headers(trainer["telegram_id"], trainer["first_name"], trainer["last_name"], trainer["username"])
    assert c.post(f"/api/admin/team/{trainer['id']}/analytics-exempt", json={"on": True, "idempotency_key": key()},
                  headers=th).status_code == 200  # себе — можно (как в «Не учитывать в рейтинге»)
    assert c.post(f"/api/admin/team/{a['id']}/analytics-exempt", json={"on": True, "idempotency_key": key()},
                  headers=th).status_code == 200  # тренер — своему человеку сети


def test_requests_block_counts_saves_and_corrects(conn, team):
    a, b = team["a"], team["b"]
    c = client_of(conn)
    did(conn, a, WEEK[0], 10, plan=20)
    did(conn, b, WEEK[1], 5, plan=30)
    url = f"/api/admin/analytics/requests?from={WEEK[0]}&to={WEEK[-1]}"
    r = c.get(url, headers=OH).json()
    assert r["requested"] == 50 and r["issued"] is None and r["shortfall_pct"] is None
    body = {"date_from": str(WEEK[0]), "date_to": str(WEEK[-1]), "issued": 40, "idempotency_key": key()}
    r = c.post("/api/admin/analytics/requests", json=body, headers=OH).json()
    assert r["issued"] == 40 and r["shortfall_pct"] == 20.0 and r["set_at"]
    assert c.get(url, headers=OH).json()["issued"] == 40  # сохранено
    r = c.post("/api/admin/analytics/requests", json={**body, "issued": 50, "idempotency_key": key()}, headers=OH).json()
    assert r["issued"] == 50 and r["shortfall_pct"] == 0.0  # правка перезаписывает
    other = c.get(f"/api/admin/analytics/requests?from={WEEK[0]}&to={WEEK[0]}", headers=OH).json()
    assert other["issued"] is None  # у другого периода своя запись
    assert c.post("/api/admin/analytics/requests", json={**body, "issued": -1, "idempotency_key": key()},
                  headers=OH).status_code == 422
