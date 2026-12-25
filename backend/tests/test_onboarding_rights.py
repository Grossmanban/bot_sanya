"""18.12 (ТЗ онбординга §16, этап 9; решение 4): четыре новых права-тумблера в существующей системе личных разрешений
(«Кандидаты — просмотр», «Назначение обучения», «Массовые приглашения», «Подтверждение обучения и выхода»).
Владелец и администратор имеют их все по роли через «Онбординг»; тренер, инструктор и сотрудник — только когда право
выдано тумблером в «Команде». Действующее право открывает просмотр (`GRANT_IMPLIES`); полный «Онбординг»
(`registrations`) включает все четыре и сохраняет прежние действия (отказ, возврат, актуализация, доступ к разделу
«Обучение»). Проверки на сервере — и на маршрутах, и в сервисах, и в карточках бота."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import app_settings, bot as bot_mod, pending, permissions as perms, recruiting, training, waves
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_onboarding_placement import world
from .test_training_waves import THU, TUE


class _CardBot:
    """The smallest bot that records `send_message` cards (the ones with inline buttons)."""

    def __init__(self):
        self.chats: list[int] = []

    async def send_message(self, chat_id, text, **kw):
        self.chats.append(chat_id)
        return SimpleNamespace(message_id=len(self.chats))


def _person(conn, make_user, owner, tg: int, first: str, grants: dict[str, bool]):
    u = make_user(first=first, last="Тестов", username=f"u{tg}")
    if grants:
        svc.set_grants(conn, owner, u["id"], grants, key())
    return svc.get_user(conn, u["id"])


def test_four_toggles_catalog_roles_and_implications(conn, make_user):
    w = world(conn, make_user)
    four = ("candidates_view", "training_assign", "training_waves", "training_confirm")
    # каталог: все четыре в группе «Люди», без опасного флага, с русскими названиями решения 4
    titles = {
        "candidates_view": "Кандидаты — просмотр",
        "training_assign": "Назначение обучения",
        "training_waves": "Массовые приглашения",
        "training_confirm": "Подтверждение обучения и выхода",
    }
    for cap, title in titles.items():
        assert cap in perms.GRANTABLE and cap not in perms.DANGEROUS_GRANTS
        t, hint, group = perms.GRANT_CATALOG[cap]
        assert (t, group) == (title, "Люди") and hint
    # владелец и администратор имеют все права по роли; тренер, инструктор и сотрудник — ни одного
    admin = make_user(first="Админ")
    svc.set_role(conn, w.owner, admin["id"], "admin", key())
    trainer = make_user(first="Тренер")
    svc.set_role(conn, w.owner, trainer["id"], "trainer", key())
    for cap in ("registrations", *four):
        assert perms.can(w.owner, cap) and perms.can(svc.get_user(conn, admin["id"]), cap)
        assert not perms.can(trainer, cap) and not perms.can(w.ira, cap) and not perms.can(w.pyotr, cap)
    # выдача «Онбординг» включает все четыре; каждое из трёх действующих открывает просмотр; просмотр один ничего не открывает
    viewer = _person(conn, make_user, w.owner, 9811, "Смотрящий", {"candidates_view": True})
    assert perms.capabilities(viewer) == ["candidates_view"]
    assigner = _person(conn, make_user, w.owner, 9812, "Назначатель", {"training_assign": True})
    assert set(perms.capabilities(assigner)) == {"candidates_view", "training_assign"}
    waver = _person(conn, make_user, w.owner, 9813, "Волнистый", {"training_waves": True})
    assert set(perms.capabilities(waver)) == {"candidates_view", "training_waves"}
    confirmer = _person(conn, make_user, w.owner, 9814, "Подтверждатель", {"training_confirm": True})
    # 25.12 (ТЗ «Пешеходы» №17): подтверждение включает «Начинать обучение без согласования» — как и полный «Онбординг»
    assert set(perms.capabilities(confirmer)) == {"candidates_view", "training_confirm", "training_autostart"}
    full = _person(conn, make_user, w.owner, 9815, "Полный", {"registrations": True})
    assert set(perms.capabilities(full)) == {"registrations", *four, "training_autostart"}
    # снятие права закрывает доступ
    svc.set_grants(conn, w.owner, full["id"], {"registrations": False}, key())
    assert perms.capabilities(svc.get_user(conn, full["id"])) == []


def test_viewer_reads_everything_and_changes_nothing(conn, make_user):
    w = world(conn, make_user)
    viewer = _person(conn, make_user, w.owner, 9821, "Смотрящий", {"candidates_view": True})
    # один новый кандидат в «Ожидают рассмотрения», чтобы проверить счётчик onboarding_new у смотрящего
    newcomer = make_user(first="Новый", last="Кандидат", username="new_c", approve=False)
    recruiting.submit(conn, {"id": newcomer["telegram_id"], "username": "new_c"},
                      {"full_name": "Кандидат Новый", "age": 20, "metro": "Автово", "min_days": 2,
                       "training_days": [1], "communication": 6, "truthful": True, "consent": True, "exp_kind": "none"})
    wave, _, _ = waves.create(conn, w.owner, THU, "15:00", "Азия", [w.app["id"]], [(w.owner["id"], 2)], key())
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        h = headers(viewer["telegram_id"])
        assert client.get("/api/admin/onboarding?tab=scheduled", headers=h).status_code == 200
        assert client.get(f"/api/admin/onboarding/{w.app['id']}/history", headers=h).status_code == 200
        assert client.get("/api/admin/onboarding/refresh", headers=h).status_code == 200
        assert client.get(f"/api/training-day?day={TUE}", headers=h).status_code == 200
        assert client.get("/api/admin/training-waves", headers=h).status_code == 200
        assert client.get(f"/api/admin/training-waves/new?date={THU}", headers=h).status_code == 200
        assert client.get("/api/admin/training-waves/preview?date=2026-12-24&time=15:00", headers=h).status_code == 200
        assert client.get(f"/api/admin/training-waves/{wave['id']}", headers=h).status_code == 200
        # в «Решениях» у смотрящего — только счётчик новых анкет (остальные онбординг-счётчики по нулям)
        c = pending.counts(conn, viewer)
        assert c["onboarding_new"] >= 1 and (c["registrations"], c["training_requests"], c["internship_review"]) == (0, 0, 0)
        # любое действие — 403, ничего не меняется
        url = f"/api/admin/onboarding/{w.app['id']}"
        for method, path, body in (
            ("post", f"{url}/trainer", {"trainer_id": w.owner["id"], "send": False, "idempotency_key": key()}),
            ("post", f"{url}/training", {"date": TUE, "time": "12:00", "location": "Азия", "trainer_id": w.owner["id"], "idempotency_key": key()}),
            ("post", f"{url}/cancel-training", {"reason": "тест", "kind": "cancel", "idempotency_key": key()}),
            ("post", f"{url}/start-training", {"idempotency_key": key()}),
            ("post", f"{url}/reject", {"reason": "тест", "idempotency_key": key()}),
            ("post", f"{url}/priority", {"on": True, "idempotency_key": key()}),
            ("put", "/api/admin/training-day", {"date": THU, "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()}),
            ("post", "/api/admin/training-waves", {"date": THU, "time": "14:00", "location": "Азия", "candidates": [w.app["id"]],
                                                   "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()}),
            ("post", f"/api/admin/training-waves/{wave['id']}/close", {"idempotency_key": key()}),
            ("post", f"/api/admin/training-waves/{wave['id']}/select", {"time": "15:00", "location": "Азия",
             "chosen": [{"application_id": w.app["id"], "trainer_id": w.owner["id"]}], "idempotency_key": key()}),
            ("post", "/api/admin/onboarding/refresh", {"ids": None, "idempotency_key": key()}),
        ):
            r = getattr(client, method)(path, json=body, headers=h)
            assert r.status_code == 403 and r.json()["code"] == "forbidden", (method, path, r.status_code, r.text)
        assert recruiting.get(conn, w.app["id"])["trainer_id"] == w.pyotr["id"]


def test_training_assign_assigns_by_hand_without_waves_or_confirmation(conn, make_user):
    w = world(conn, make_user)
    assigner = _person(conn, make_user, w.owner, 9822, "Назначатель", {"training_assign": True})
    with TestClient(create_app(conn, FakeNotifier(conn))) as client:
        h = headers(assigner["telegram_id"])
        # список даты, предпросмотр, приоритет и ручное назначение — можно
        assert client.put("/api/admin/training-day", headers=h, json={
            "date": THU, "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()}).status_code == 200
        assert client.get(f"/api/admin/onboarding/{w.app['id']}/trainer-preview?trainer_id={w.owner['id']}",
                          headers=h).status_code == 200
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/priority", headers=h,
                           json={"on": True, "idempotency_key": key()}).status_code == 200
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/training", headers=h, json={
            "date": TUE, "time": "13:00", "location": "Азия", "trainer_id": w.pyotr["id"],
            "idempotency_key": key()}).status_code == 200
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/cancel-training", headers=h, json={
            "reason": "перенос", "kind": "cancel", "idempotency_key": key()}).status_code == 200
        # массовые приглашения, подтверждение, приём и отказ — нельзя (403)
        for method, path, body in (
            ("post", f"/api/admin/onboarding/{w.app['id']}/start-training", {"idempotency_key": key()}),
            ("post", f"/api/admin/onboarding/{w.app['id']}/stage", {"stage": 1, "counted": 5, "bonus": 0, "idempotency_key": key()}),
            ("post", "/api/admin/training-waves", {"date": THU, "time": "14:00", "location": "Азия", "candidates": [w.app["id"]],
                                                   "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()}),
            ("post", f"/api/admin/onboarding/{w.app['id']}/reject", {"reason": "нет", "idempotency_key": key()}),
        ):
            assert getattr(client, method)(path, json=body, headers=h).status_code == 403


def test_waves_and_confirm_work_independently_end_to_end(conn, make_user):
    w = world(conn, make_user)
    waver = _person(conn, make_user, w.owner, 9832, "Волнистый", {"training_waves": True})
    confirmer = _person(conn, make_user, w.owner, 9833, "Подтверждатель", {"training_confirm": True})
    n = FakeNotifier(conn)
    with TestClient(create_app(conn, n)) as client:
        hw, hc = headers(waver["telegram_id"]), headers(confirmer["telegram_id"])
        # «Массовые приглашения»: ручное назначение и список даты — 403; создание и окончательный выбор — 200
        assert client.put("/api/admin/training-day", headers=hw, json={
            "date": THU, "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()}).status_code == 403
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/training", headers=hw, json={
            "date": TUE, "time": "13:00", "location": "Азия", "trainer_id": w.pyotr["id"], "idempotency_key": key()}).status_code == 403
        r = client.post("/api/admin/training-waves", headers=hw, json={
            "date": THU, "time": "15:00", "location": "Азия", "candidates": [w.app["id"]],
            "trainers": [{"id": w.owner["id"], "recommended": 2}], "idempotency_key": key()})
        assert r.status_code == 200, r.text
        wave_id = r.json()["wave"]["id"]
        client.get("/healthz")
        r = client.post(f"/api/admin/training-waves/{wave_id}/select", headers=hw, json={
            "time": "15:00", "location": "Азия", "chosen": [{"application_id": w.app["id"], "trainer_id": w.owner["id"]}],
            "force": False, "idempotency_key": key()})
        assert r.status_code == 200, r.text
        # «Подтверждение обучения и выхода»: выдача доступа (с сетью без права «Сети» — 403 owner_only; без сети — 200) и приём — 200
        r = client.post(f"/api/admin/onboarding/{w.app['id']}/start-training", headers=hc, json={
            "network_id": w.north["id"], "idempotency_key": key()})
        assert r.status_code == 403 and r.json()["code"] == "owner_only"
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/start-training", headers=hc, json={
            "idempotency_key": key()}).status_code == 200
        client.get("/healthz")
        assert client.post(f"/api/admin/onboarding/{w.app['id']}/stage", headers=hc, json={
            "stage": 1, "counted": 5, "bonus": 0, "idempotency_key": key()}).status_code == 200
        assert recruiting.get(conn, w.app["id"])["status"] == "done"


def test_confirm_gets_request_cards_and_decides_them(conn, make_user):
    w = world(conn, make_user)
    viewer = _person(conn, make_user, w.owner, 9841, "Смотрящий", {"candidates_view": True})
    confirmer = _person(conn, make_user, w.owner, 9842, "Подтверждатель", {"training_confirm": True})
    bot = _CardBot()
    notifier = Notifier(bot, conn)
    # запрос на старт от обучающего: карточка уходит владельцу и подтверждающему, но не смотрящему
    req, _ = training.create_request(conn, w.pyotr, w.app["id"], "start", "Готов", None, key())
    asyncio.run(notifier.training_request_created(req))
    assert set(bot.chats) == {999, confirmer["telegram_id"]}
    # в счётчиках «Решений» у подтверждающего есть training_requests, у смотрящего — 0
    assert pending.counts(conn, confirmer)["training_requests"] == 1
    assert pending.counts(conn, viewer)["training_requests"] == 0
    # подтверждающий решает запрос на сервисе; смотрящий — 403
    with pytest.raises(svc.ServiceError) as x:
        training.decide(conn, viewer, req["id"], True, None, key())
    assert (x.value.code, x.value.status) == ("forbidden", 403)
    _, changed, _ = training.decide(conn, confirmer, req["id"], True, None, key())
    assert changed and recruiting.get(conn, w.app["id"])["status"] == "internship"
    # уведомление о завершении стажировки тоже уходит подтверждающему (и сразу, и через сводку)
    app_settings.update(conn, {"staff_digest_enabled": False})
    n = FakeNotifier(conn)
    asyncio.run(n.finish_requested(recruiting.get(conn, w.app["id"])))
    assert {chat for chat, _ in n.sent} == {999, confirmer["telegram_id"]}
    app_settings.update(conn, {"staff_digest_enabled": True})
    asyncio.run(n.finish_requested(recruiting.get(conn, w.app["id"])))
    queued = {r[0] for r in conn.execute("SELECT DISTINCT chat_id FROM notify_queue WHERE category = 'onboarding'")}
    assert queued == {999, confirmer["telegram_id"]}
    # список получателей общих карточек онбординга не расширился на подтверждающего
    assert confirmer["telegram_id"] not in svc.onboarding_telegram_ids(conn)
    assert sorted([999, confirmer["telegram_id"]]) == svc.training_confirm_telegram_ids(conn)


def test_bot_callbacks_respect_training_confirm(conn, make_user):
    w = world(conn, make_user)
    viewer = _person(conn, make_user, w.owner, 9851, "Смотрящий", {"candidates_view": True})
    confirmer = _person(conn, make_user, w.owner, 9852, "Подтверждатель", {"training_confirm": True})
    req, _ = training.create_request(conn, w.pyotr, w.app["id"], "start", "Готов", None, key())
    router = bot_mod.build_router(conn, FakeNotifier(conn))
    on_trq = next(h.callback for h in router.callback_query.handlers if h.callback.__name__ == "request_decide")
    on_reg = next(h.callback for h in router.callback_query.handlers if h.callback.__name__ == "registration_decide")

    def call(user, data: str):
        answered, stamped = [], []
        msg = SimpleNamespace(answer=lambda t, **kw: _noop())
        c = SimpleNamespace(from_user=SimpleNamespace(id=user["telegram_id"]), data=data, message=msg,
                            bot=SimpleNamespace(), answer=lambda t="", show_alert=False: _rec(answered, t))
        return c, answered, stamped

    async def _noop(*a, **kw):
        return None

    async def _rec(box, val):
        box.append(val)

    state = SimpleNamespace(clear=_noop, set_state=_noop, update_data=_noop)

    # смотрящий не может одобрить запрос обучающего, подтверждающий — может
    c, answered, _ = call(viewer, f"trq:a:{req['id']}")
    asyncio.run(on_trq(c, state))
    assert answered and "Недостаточно прав" in answered[0] and recruiting.get(conn, w.app["id"])["status"] == "scheduled"
    c, answered, _ = call(confirmer, f"trq:a:{req['id']}")
    asyncio.run(on_trq(c, state))
    assert recruiting.get(conn, w.app["id"])["status"] == "internship"
    # подтверждающий без полного «Онбординга» не решает заявки на доступ (`reg:`)
    c, answered, _ = call(confirmer, f"reg:ok:{w.user['id']}")
    asyncio.run(on_reg(c))
    assert answered and "Недостаточно прав" in answered[0]
