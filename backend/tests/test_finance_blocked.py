"""08.12: заблокированные в сводке балансов помечены blocked — UI уносит их в «Скрытые сотрудники».
Деньги при блокировке/разблокировке не меняются."""

import pytest
from fastapi.testclient import TestClient

from app import finance
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def test_summary_marks_blocked_without_touching_money(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Иван")
    finance.create(conn, owner, u["id"], "fine", None, "Опоздание", svc.new_key(), units=4)  # 4 × 120 ₽
    finance.create(conn, owner, u["id"], "deduction", 100, "Форма", svc.new_key())
    [p] = finance.summary(conn, only={u["id"]})
    assert p["blocked"] is False and p["balance"] == -580

    svc.set_account_state(conn, owner, u["id"], "blocked", "Уволен", svc.new_key())
    [p] = finance.summary(conn, only={u["id"]})
    assert p["blocked"] is True
    assert (p["balance"], p["fines"], p["deductions"]) == (-580, 480, 100)  # деньги и история целы
    assert finance.journal(conn, user_id=u["id"])  # журнал на месте

    svc.set_account_state(conn, owner, u["id"], "active", None, svc.new_key())
    [p] = finance.summary(conn, only={u["id"]})
    assert p["blocked"] is False and p["balance"] == -580


def test_summary_http_blocked_flag(client, conn, make_user):
    h = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=h)
    owner = svc.get_user_by_tg(conn, 999)
    u = make_user(first="Иван")
    finance.create(conn, owner, u["id"], "fine", None, "Опоздание", svc.new_key(), units=4)
    svc.set_account_state(conn, owner, u["id"], "blocked", "Уволен", svc.new_key())
    people = client.get("/api/admin/finances/summary", headers=h).json()["people"]
    [p] = [x for x in people if x["user_id"] == u["id"]]
    assert p["blocked"] is True and p["balance"] == -480
    # карточка человека открывается и у заблокированного: полная финансовая информация
    r = client.get(f"/api/admin/finances?user_id={u['id']}", headers=h)
    assert r.status_code == 200 and r.json()["balance"]["fines"] == 480
