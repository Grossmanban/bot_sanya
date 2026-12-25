"""25.12 (ТЗ «Пешеходы» №17): пятое право-тумблер онбординга «Начинать обучение без согласования». Тренер с таким
личным правом (как и с «Подтверждением обучения и выхода» или с полным «Онбордингом») начинает обучение своего
кандидата сразу: тот же запрос `kind: "start"` не создаёт карточку владельцу, а выдаёт доступ и начинает стажировку;
владелец и держатели права подтверждения получают информационное уведомление. Остальные запросы (отказ, передача)
остаются запросами, чужого кандидата так начать нельзя, без права — прежний сценарий с согласованием."""

import pytest
from fastapi.testclient import TestClient

from app import app_settings, pending, permissions as perms, recruiting, training
from app import services as svc
from app.api import create_app
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_onboarding_placement import FORM, events, world


def _person(conn, make_user, owner, tg: int, first: str, grants: dict[str, bool]):
    u = make_user(first=first, last="Тестов", username=f"u{tg}")
    svc.set_grants(conn, owner, u["id"], grants, key())
    return svc.get_user(conn, u["id"])


def test_toggle_catalog_roles_and_implications(conn, make_user):
    w = world(conn, make_user)
    title, hint, group = perms.GRANT_CATALOG["training_autostart"]
    assert (title, group) == ("Начинать обучение без согласования", "Люди") and hint
    assert "training_autostart" in perms.GRANTABLE and "training_autostart" not in perms.DANGEROUS_GRANTS
    # владелец и администратор — по роли; тренер сети, инструктор и сотрудник — только тумблером
    admin = make_user(first="Админ")
    svc.set_role(conn, w.owner, admin["id"], "admin", key())
    assert perms.can(w.owner, "training_autostart") and perms.can(svc.get_user(conn, admin["id"]), "training_autostart")
    for u in (w.pyotr, w.ira, w.vera):
        assert not perms.can(u, "training_autostart")
    # один тумблер — только начало обучения своего кандидата (экран «Обучение» открыт ему и так как тренеру), без
    # просмотра кандидатов и остальных прав онбординга; подтверждение и полный «Онбординг» включают его
    starter = _person(conn, make_user, w.owner, 9861, "Стартующий", {"training_autostart": True})
    assert set(perms.capabilities(starter)) == {"training_autostart"}
    confirmer = _person(conn, make_user, w.owner, 9862, "Подтверждатель", {"training_confirm": True})
    assert set(perms.capabilities(confirmer)) == {"candidates_view", "training_confirm", "training_autostart"}
    full = _person(conn, make_user, w.owner, 9863, "Полный", {"registrations": True})
    assert set(perms.capabilities(full)) == {"registrations", "candidates_view", "training_assign", "training_waves",
                                              "training_confirm", "training_autostart"}


def test_trainer_with_the_right_starts_own_candidate_at_once(conn, make_user):
    w = world(conn, make_user)
    svc.set_grants(conn, w.owner, w.pyotr["id"], {"training_autostart": True}, key())
    pyotr = svc.get_user(conn, w.pyotr["id"])
    confirmer = _person(conn, make_user, w.owner, 9871, "Подтверждатель", {"training_confirm": True})
    app_settings.update(conn, {"staff_digest_enabled": False})
    n = FakeNotifier(conn)
    with TestClient(create_app(conn, n)) as client:
        h = headers(pyotr["telegram_id"])
        assert client.get("/api/training", headers=h).json()["autostart"] is True
        svc.set_grants(conn, w.owner, pyotr["id"], {"training_autostart": False}, key())
        assert client.get("/api/training", headers=headers(svc.get_user(conn, pyotr["id"])["telegram_id"])).json()["autostart"] is False
        svc.set_grants(conn, w.owner, pyotr["id"], {"training_autostart": True}, key())
        # запрос на старт, отправленный до выдачи права, закрывается сервером — решать нечего
        req, _ = training.create_request(conn, pyotr, w.app["id"], "start", "Готов", None, key())
        r = client.post(f"/api/training/{w.app['id']}/request", headers=h, json={"kind": "start", "idempotency_key": key()})
        assert r.status_code == 200, r.text
        assert (r.json()["request"], r.json()["started"]) == (None, True)
        app = recruiting.get(conn, w.app["id"])
        assert app["status"] == "internship" and app["training_started_at"]
        assert svc.get_user(conn, w.user["id"])["status"] == "approved"
        assert conn.execute("SELECT status FROM training_requests WHERE id = ?", (req["id"],)).fetchone()[0] == "stale"
        assert pending.counts(conn, pyotr)["training_requests"] == 0
        # в журнале кандидатской записи действует тренер
        row = conn.execute("SELECT actor_id FROM event_logs WHERE user_id = ? AND event_type = 'TRAINING_STARTED'",
                           (w.user["id"],)).fetchone()
        assert row[0] == pyotr["telegram_id"]
        client.get("/healthz")
        # кандидату — о стажировке; владельцу и подтверждающему — информационное уведомление (без кнопок), не тренеру
        assert any(chat == w.user["telegram_id"] and "стажировку" in text for chat, text in n.sent)
        assert {chat for chat, text in n.sent if "без согласования" in text} == {999, confirmer["telegram_id"]}
        # повтор уже начатого — 409, ничего не меняется
        r = client.post(f"/api/training/{w.app['id']}/request", headers=h, json={"kind": "start", "idempotency_key": key()})
        assert r.status_code == 409 and r.json()["code"] == "already"
        assert events(conn, w.user["id"]).count("TRAINING_STARTED") == 1


def test_only_the_start_the_right_removes_the_rest_stays_a_request(conn, make_user):
    w = world(conn, make_user)
    svc.set_grants(conn, w.owner, w.pyotr["id"], {"training_autostart": True}, key())
    pyotr = svc.get_user(conn, w.pyotr["id"])
    other = _person(conn, make_user, w.owner, 9881, "Чужой", {"training_autostart": True})
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        h = headers(pyotr["telegram_id"])
        # отказ — по-прежнему запрос администратору
        r = client.post(f"/api/training/{w.app['id']}/request", headers=h,
                        json={"kind": "refuse", "reason": "не вышел на связь", "idempotency_key": key()})
        assert r.status_code == 200, r.text
        assert r.json()["request"]["kind"] == "refuse" and "started" not in r.json()
        assert recruiting.get(conn, w.app["id"])["status"] == "scheduled"
        # административные маршруты правом не открываются
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/start-training", headers=h,
                           json={"idempotency_key": key()}).status_code == 403
        # чужой кандидат: своё право не помогает (у «чужого» есть свой кандидат — доступ к разделу есть)
        newcomer = make_user(first="Новый", last="Кандидат", username="new_c2", approve=False)
        _, app2 = recruiting.submit(conn, {"id": newcomer["telegram_id"], "username": "new_c2"},
                                    {**FORM, "full_name": "Кандидат Новый"})
        training.assign_trainer(conn, w.owner, app2["id"], other["id"], key())
        r = client.post(f"/api/training/{w.app['id']}/request", headers=headers(other["telegram_id"]),
                        json={"kind": "start", "idempotency_key": key()})
        assert r.status_code == 403 and r.json()["code"] == "forbidden"
        assert recruiting.get(conn, w.app["id"])["training_started_at"] is None


def test_service_checks_the_right_confirm_and_full_grants_start_too(conn, make_user):
    w = world(conn, make_user)
    # без права — 403, ничего не начато
    with pytest.raises(svc.ServiceError) as x:
        training.start_own(conn, w.pyotr, w.app["id"], key())
    assert (x.value.code, x.value.status) == ("forbidden", 403)
    assert recruiting.get(conn, w.app["id"])["status"] == "scheduled"
    # «Подтверждение обучения и выхода» включает начало без согласования
    svc.set_grants(conn, w.owner, w.pyotr["id"], {"training_confirm": True}, key())
    pyotr = svc.get_user(conn, w.pyotr["id"])
    k = key()
    app, changed = training.start_own(conn, pyotr, w.app["id"], k)
    assert changed and app["status"] == "internship"
    assert events(conn, w.user["id"])[-2:] == ["TRAINING_STARTED", "INTERNSHIP_STARTED"]
    # тот же ключ повторно — без изменений и без ошибки
    _, changed = training.start_own(conn, pyotr, w.app["id"], k)
    assert not changed
    assert events(conn, w.user["id"]).count("INTERNSHIP_STARTED") == 1
