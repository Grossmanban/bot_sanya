"""25.12 (ТЗ «Пешеходы» №12): заявки сверх дневного лимита.

1. Настройка limit_request_point (по умолчанию выключена): когда включена — точка в заявке обязательна
   (422 point_required без неё, точка сохраняется и доходит до уведомления и списка); когда выключена —
   как раньше, точка не участвует.
2. Держатель личного права «График смен» (schedule) получает уведомление о новой заявке и решает её —
   как владелец (маршрут, счётчики и кнопки бота пускали его и раньше, сервис решал — нет).
"""

import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, limits, networks
from app import services as svc
from app.api import create_app
from app.notify import Notifier

from .test_api import headers, key
from .test_features import FakeNotifier
from .test_team_limits import book, client_of, setup
from .test_tz2810_access import Recorder
from .test_violations import person


def test_point_ignored_while_setting_off(conn, make_user):
    """Выключенная настройка — прежнее поведение: точка не обязательна и не сохраняется."""
    owner = setup(conn, make_user)                                  # создаёт точку «Европа»
    assert app_settings.get_all(conn)["limit_request_point"] is False
    ivan = person(conn, make_user, "Иван")
    day = svc.now_local().date() + timedelta(days=1)
    req, changed = limits.create_request(conn, ivan, day, 20, None, key(), point="Европа")
    assert changed and req["point"] is None
    assert limits.public_request(req)["point"] is None


def test_point_required_and_kept_when_enabled(conn, make_user):
    """Включённая настройка: без точки — 422 point_required; с точкой — сохраняется и видна наружу."""
    setup(conn, make_user)
    app_settings.update(conn, {"limit_request_point": True})
    ivan = person(conn, make_user, "Иван")
    day = svc.now_local().date() + timedelta(days=1)
    with pytest.raises(svc.ServiceError) as e:
        limits.create_request(conn, ivan, day, 20, None, key())
    assert e.value.status == 422 and e.value.code == "point_required"
    req, changed = limits.create_request(conn, ivan, day, 20, None, key(), point="  Европа  ")
    assert changed and req["point"] == "Европа"                    # нормализована, как точка смены
    assert limits.public_request(req)["point"] == "Европа"
    # неделя отдаёт флаг настройки — и в дне, и на верхнем уровне
    w = limits.week_limits(conn, ivan, [day])
    assert w["point_required"] is True
    assert next(d for d in w["days"] if d["date"] == day.isoformat())["point_required"] is True


def test_point_in_notification_and_http(conn, make_user):
    """Точка доходит до уведомления; HTTP-маршрут принимает её, без точки при включённой настройке — 422."""
    setup(conn, make_user)
    app_settings.update(conn, {"limit_request_point": True})
    ivan = person(conn, make_user, "Иван")
    day = svc.now_local().date() + timedelta(days=1)
    req, _ = limits.create_request(conn, ivan, day, 30, None, key(), point="Европа")
    n = FakeNotifier(conn)
    asyncio.run(n.limit_request_new(dict(req)))
    text = " ".join(t for _, t in n.sent)
    assert "📍 Точка: Европа" in text

    client = client_of(conn)
    ok = client.post("/api/limit-requests", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"),
                     json={"date": (day + timedelta(days=1)).isoformat(), "volume": 10, "point": "Европа",
                           "idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["request"]["point"] == "Европа"
    bad = client.post("/api/limit-requests", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"),
                      json={"date": (day + timedelta(days=2)).isoformat(), "volume": 10,
                            "idempotency_key": key()})
    assert bad.status_code == 422 and bad.json()["code"] == "point_required"


def test_schedule_grant_holder_notified_and_decides(conn, make_user):
    """25.12: держатель личного права «График смен» получает заявку и решает её по всей команде;
    без права — сотрудник в уведомления не попадает и решать не может (403)."""
    owner = setup(conn, make_user)
    holder = person(conn, make_user, "Марья")
    stranger = person(conn, make_user, "Олег")
    svc.set_grants(conn, owner, holder["id"], {"schedule": True}, key())
    ivan = person(conn, make_user, "Иван")
    day = svc.now_local().date() + timedelta(days=1)
    book(conn, person(conn, make_user, "Петя"), day, 100)          # день заполнен
    req, _ = limits.create_request(conn, ivan, day, 30, None, key())

    # уведомление: владельцу (999), держателю права; постороннему — нет
    n = FakeNotifier(conn)
    asyncio.run(n.limit_request_new(dict(req)))
    assert any(chat == holder["telegram_id"] for chat, t in n.sent)
    assert any(chat == 999 for chat, t in n.sent)
    assert not any(chat == stranger["telegram_id"] for chat, t in n.sent)

    # держатель решает как владелец, посторонний сотрудник — 403
    client = client_of(conn)
    denied = client.post(f"/api/admin/limit-requests/{req['id']}/decide",
                         headers=headers(stranger["telegram_id"], "Олег", "Тренер", "oleg"),
                         json={"approve": True, "idempotency_key": key()})
    assert denied.status_code == 403
    ok = client.post(f"/api/admin/limit-requests/{req['id']}/decide",
                     headers=headers(holder["telegram_id"], "Марья", "Иванова", "marya"),
                     json={"approve": True, "idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["request"]["status"] == "approved"


def test_trainer_scope_not_widened(conn, make_user):
    """Право «График смен» не расширяет сферу тренера: чужой тренер по-прежнему 403."""
    owner = setup(conn, make_user)
    net_a = networks.create(conn, owner, "Сеть А", key())
    net_b = networks.create(conn, owner, "Сеть Б", key())
    vera = person(conn, make_user, "Вера", network=net_a["id"], role="trainer")
    networks.set_trainer(conn, owner, net_a["id"], vera["id"], key())
    ivan = person(conn, make_user, "Иван", network=net_b["id"])
    day = svc.now_local().date() + timedelta(days=1)
    book(conn, person(conn, make_user, "Петя", network=net_b["id"]), day, 100)
    req, _ = limits.create_request(conn, ivan, day, 30, None, key())
    with pytest.raises(svc.ServiceError) as e:
        limits.decide(conn, vera, req["id"], True, None, key())
    assert e.value.status == 403
