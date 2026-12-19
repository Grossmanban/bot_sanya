"""01.12: командные дневные лимиты — резерв (живые записи + pending-заявки), блокировка при 0,
освобождение при отмене, проверка при смене объёма и восстановлении, админ-пути не блокируются;
полный цикл исключения (запрос→одобрение→запись сверх→одноразовость→истечение; отклонение→повтор;
отмена сотрудником); метрики «Сделано»/«Запросили» раздельно; видимость по тумблеру; снижение лимита."""

import asyncio
from datetime import datetime, time, timedelta

import pytest
from fastapi.testclient import TestClient

from app import app_settings, limits, pending
from app import services as svc
from app.api import create_app
from app.config import settings
from app.notify import Notifier

from .test_api import headers, key
from .test_features import FakeNotifier, P, at, approved
from .test_tz2810_access import Recorder
from .test_violations import person


def setup(conn, make_user, limit=100):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    svc.create_point(conn, owner, "Европа", None)
    app_settings.update(conn, {"team_limits_enabled": True, "team_daily_limit": limit})
    return owner


def book(conn, user, day, volume, today=None):
    return svc.create_shift(conn, user, day, {**P, "volume": volume}, svc.new_key(),
                            today=today or svc.now_local().date()).shift


def client_of(conn):
    return TestClient(create_app(conn, Notifier(Recorder(), conn)))


def test_reserve_blocks_at_zero_and_frees_on_cancel(conn, make_user):
    owner = setup(conn, make_user)
    ivan, petya, olga, masha = (person(conn, make_user, n) for n in ("Иван", "Петя", "Оля", "Маша"))
    today = svc.now_local().date()
    day = today + timedelta(days=1)
    book(conn, ivan, day, 60)
    assert limits.reserved_on(conn, day) == 60
    book(conn, petya, day, 40)                                     # ровно до лимита
    with pytest.raises(svc.ServiceError) as e:
        book(conn, olga, day, 1)
    assert e.value.code == "limit_full"
    w = svc.week_view(conn, olga, 0)
    d = next(x for x in w["limits"]["days"] if x["date"] == day.isoformat())
    assert d["state"] == "full" and d["available"] == 0
    # отмена освобождает объём
    s = svc.get_user_shift_on(conn, petya["id"], day)
    svc.cancel_shift(conn, petya, s["id"], svc.new_key(), today=today)
    assert limits.reserved_on(conn, day) == 60
    book(conn, olga, day, 40)
    # изменение объёма перепроверяет лимит (с учётом самой смены)
    s2 = svc.get_user_shift_on(conn, olga["id"], day)
    with pytest.raises(svc.ServiceError) as e:
        svc.edit_shift(conn, olga, s2["id"], {**P, "volume": 50}, svc.new_key(), today=today)
    assert e.value.code == "limit_full"
    assert svc.edit_shift(conn, olga, s2["id"], {**P, "volume": 30}, svc.new_key(), today=today).changed
    # восстановление отменённой смены тоже проверяется
    svc.cancel_shift(conn, olga, s2["id"], svc.new_key(), today=today)
    with pytest.raises(svc.ServiceError) as e:
        svc.restore_shift(conn, olga, s2["id"], {**P, "volume": 50}, svc.new_key(), today=today)
    assert e.value.code == "limit_full"
    assert svc.restore_shift(conn, olga, s2["id"], {**P, "volume": 40}, svc.new_key(), today=today).changed
    # админ-путь не блокируется лимитом
    made = svc.admin_mark_day(conn, owner, masha["id"], day, "shift", {**P, "volume": 500}, svc.new_key())
    assert made.changed and limits.reserved_on(conn, day) > 100


def test_exception_full_cycle(conn, make_user):
    owner = setup(conn, make_user)
    ivan, petya, olga = (person(conn, make_user, n) for n in ("Иван", "Петя", "Оля"))
    today = svc.now_local().date()
    day, day2 = today + timedelta(days=1), today + timedelta(days=2)
    book(conn, petya, day, 100)                                    # день заполнен
    req, changed = limits.create_request(conn, ivan, day, 30, "очень надо", key())
    assert changed and req["status"] == "pending"
    assert limits.reserved_on(conn, day) == 130                    # pending-заявка резервирует
    with pytest.raises(svc.ServiceError) as e:
        limits.create_request(conn, ivan, day, 10, None, key())
    assert e.value.code == "already_pending"
    with pytest.raises(svc.ServiceError) as e:
        book(conn, olga, day, 1)
    assert e.value.code == "limit_full"                            # другим день по-прежнему закрыт
    row, ch = limits.decide(conn, owner, req["id"], True, None, key())
    assert ch and row["status"] == "approved" and row["expires_at"]
    assert limits.reserved_on(conn, day) == 100                    # одобренная не резервирует стандартный объём
    with pytest.raises(svc.ServiceError) as e:
        book(conn, olga, day, 1)
    assert e.value.code == "limit_full"
    s = book(conn, ivan, day, 30)                                  # сверх лимита — по исключению
    used = conn.execute("SELECT * FROM limit_requests WHERE id = ?", (req["id"],)).fetchone()
    assert used["used_at"] is not None and used["used_shift_id"] == s["id"]
    # одноразовость: отменил свою смену — восстановить сверх лимита второй раз нельзя
    svc.cancel_shift(conn, ivan, s["id"], svc.new_key(), today=today)
    with pytest.raises(svc.ServiceError) as e:
        svc.restore_shift(conn, ivan, s["id"], {**P, "volume": 30}, svc.new_key(), today=today)
    assert e.value.code == "limit_full"
    # истечение неиспользованного одобрения
    req2, _ = limits.create_request(conn, ivan, day2, 10, None, key())
    limits.decide(conn, owner, req2["id"], True, None, key())
    expired = limits.expire_approved(conn, now=datetime.combine(day2, time(23, 59), tzinfo=settings.tz)
                                     + timedelta(minutes=1))
    assert any(r["id"] == req2["id"] for r in expired)
    assert conn.execute("SELECT status FROM limit_requests WHERE id = ?", (req2["id"],)).fetchone()[0] == "expired"
    # отклонение → можно запросить снова; отмена сотрудником → одобрить уже нельзя
    req3, _ = limits.create_request(conn, olga, day, 20, None, key())
    row3, ch3 = limits.decide(conn, owner, req3["id"], False, "не надо", key())
    assert ch3 and row3["status"] == "rejected" and row3["decision_reason"] == "не надо"
    req4, ch4 = limits.create_request(conn, olga, day, 20, None, key())
    assert ch4
    limits.cancel_request(conn, olga, req4["id"], key())
    row5, ch5 = limits.decide(conn, owner, req4["id"], True, None, key())
    assert ch5 is False and row5["status"] == "cancelled"
    # тренер чужой сети не решает (19.12: руководитель сети — по своим людям, право settings — по всей команде)
    vera = person(conn, make_user, "Вера", role="trainer")
    with pytest.raises(svc.ServiceError) as e:
        limits.decide(conn, vera, req3["id"], True, None, key())
    assert e.value.status == 403


def test_week_metrics_visibility_and_lowering(conn, make_user):
    owner = setup(conn, make_user)
    ivan, petya = person(conn, make_user, "Иван"), person(conn, make_user, "Петя")
    today = svc.now_local().date()
    yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)
    worked = svc.create_shift(conn, ivan, yesterday, {**P, "volume": 80}, svc.new_key(),
                              today=yesterday - timedelta(days=1)).shift
    approved(conn, ivan, worked, 80, now=at(yesterday, "19:30"))
    book(conn, ivan, tomorrow, 60)
    limits.create_request(conn, petya, tomorrow, 20, None, key())
    w = svc.week_view(conn, ivan, 0)["limits"]
    assert w["enabled"] and w["week"]["limit"] == 700              # 100 × 7
    assert w["week"]["done"] == 80                                 # принятый факт недели
    assert w["week"]["requested"] == 160                           # 80 (вчера, живая) + 60 + 20 (заявка)
    # видимость выключена: сотруднику цифр нет, состояния есть; персоналу видно всё
    app_settings.update(conn, {"team_limits_show_remaining": False})
    emp = svc.week_view(conn, ivan, 0)["limits"]
    assert emp["show_numbers"] is False and emp["week"]["done"] is None
    d = next(x for x in emp["days"] if x["date"] == tomorrow.isoformat())
    assert d["available"] is None and d["state"] == "open" and d["over"] is None
    adm = svc.week_view(conn, owner, 0)["limits"]
    assert adm["show_numbers"] is True and adm["week"]["done"] == 80
    # снижение лимита ниже резерва: записи целы, превышение видно персоналу
    app_settings.update(conn, {"team_daily_limit": 50})
    adm = svc.week_view(conn, owner, 0)["limits"]
    d = next(x for x in adm["days"] if x["date"] == tomorrow.isoformat())
    assert d["over"] == 30 and d["available"] == 0
    assert svc.get_user_shift_on(conn, ivan["id"], tomorrow)["status"] == "active"
    # переопределение по дню недели
    app_settings.update(conn, {"team_daily_limit": 100, "team_limit_days": [None, 40, None, None, None, None, None]})
    assert limits.limit_for(conn, tomorrow) == (40 if tomorrow.weekday() == 1 else 100)
    with pytest.raises(svc.ServiceError):
        app_settings.update(conn, {"team_limit_days": [1, 2, 3]})


def test_limit_requests_over_http_and_notifications(conn, make_user):
    owner = setup(conn, make_user)
    ivan, petya = person(conn, make_user, "Иван"), person(conn, make_user, "Петя")
    today = svc.now_local().date()
    day = today + timedelta(days=1)
    book(conn, petya, day, 100)
    client = client_of(conn)
    r = client.post("/api/limit-requests", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"),
                    json={"date": day.isoformat(), "volume": 30, "comment": "надо", "idempotency_key": key()})
    assert r.status_code == 200, r.text
    rid = r.json()["request"]["id"]
    assert r.json()["request"]["status"] == "pending"
    assert pending.counts(conn, owner)["limit_requests"] == 1
    mine = client.get("/api/limit-requests/mine", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"))
    assert len(mine.json()["items"]) == 1
    lst = client.get("/api/admin/limit-requests", headers=headers(999))
    assert lst.status_code == 200 and lst.json()["items"][0]["name"] == svc.full_name(ivan)
    assert lst.json()["items"][0]["limit"] == 100
    denied = client.post(f"/api/admin/limit-requests/{rid}/decide",
                         headers=headers(petya["telegram_id"], "Петя", "Петров", "petya"),
                         json={"approve": True, "idempotency_key": key()})
    assert denied.status_code == 403
    ok = client.post(f"/api/admin/limit-requests/{rid}/decide", headers=headers(999),
                     json={"approve": True, "idempotency_key": key()})
    assert ok.status_code == 200 and ok.json()["request"]["status"] == "approved"
    created = client.post("/api/shifts/create", headers=headers(ivan["telegram_id"], "Иван", "Петров", "ivan"),
                          json={**P, "volume": 30, "shift_date": day.isoformat(), "idempotency_key": key()})
    assert created.status_code == 200, created.text
    # уведомления: админам карточка с кнопками, сотруднику — решение
    n = FakeNotifier(conn)
    row = dict(conn.execute("SELECT * FROM limit_requests WHERE id = ?", (rid,)).fetchone())
    asyncio.run(n.limit_request_new(row))
    assert any(chat == 999 and "дополнительный выход" in text for chat, text in n.sent)
    asyncio.run(n.limit_request_decided(row, owner))
    assert any(chat == ivan["telegram_id"] and "одобрен" in text for chat, text in n.sent)
