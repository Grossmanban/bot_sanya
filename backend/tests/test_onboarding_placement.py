"""18.12 (ТЗ онбординга, этап 8): переход в штат и история. «Выдать доступ к приложению» и «Принять в команду» могут
сразу поставить человека в сеть и под инструктора этой сети (решение владельца 3 — вариант А: только у кого есть право
«Сети», остальным — «Назначает владелец»); четыре связи не смешиваются — пригласивший, обучающий, руководитель и сеть;
ошибка размещения не оставляет половины действия; человек с доступом без сети — решение владельца (счётчик «без сети»);
единая «История» кандидата — анкета, приглашения и ответы, назначения и обучающие, отмены и неявки, доступ, стажировка,
приём, сеть и руководитель — из журнала и таблиц, назад по времени не переписывается."""

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import history, invites, networks, pending, recruiting, training, waves
from app import services as svc
from app.api import create_app
from .test_api import headers, key
from .test_features import FakeNotifier
from .test_recruiting import FORM, invited
from .test_training_waves import THU, TUE


def world(conn, make_user, start=9800):
    """The owner; the network «Север» with the trainer Вера and the instructor Ира; the candidate Никита (by the link
    of Ани) with the обучающий Пётр — a plain employee, nobody's manager; the training is scheduled."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    north = networks.create(conn, owner, "Север", key())
    vera, ira, pyotr, anya = (make_user(first=n) for n in ("Вера", "Ира", "Пётр", "Аня"))
    networks.set_trainer(conn, owner, north["id"], vera["id"], key())
    networks.set_member(conn, owner, ira["id"], north["id"], key())
    svc.set_role(conn, owner, ira["id"], "instructor", key())
    invited(conn, anya, start)
    _, app = recruiting.submit(conn, {"id": start, "username": "nikita_n"}, FORM)
    training.assign_trainer(conn, owner, app["id"], pyotr["id"], key())
    app = training.schedule(conn, owner, app["id"], date.fromisoformat(TUE), "12:00", "Азия", pyotr["id"], key())[0]
    fresh = lambda u: svc.get_user(conn, u["id"])  # noqa: E731
    return SimpleNamespace(owner=owner, north=north, vera=fresh(vera), ira=fresh(ira), pyotr=fresh(pyotr), anya=fresh(anya),
                           app=app, user=svc.get_user_by_tg(conn, start), tg=start)


def events(conn, user_id: int) -> list[str]:
    return [r[0] for r in conn.execute("SELECT event_type FROM event_logs WHERE user_id = ? ORDER BY id", (user_id,))]


def test_the_access_puts_the_person_into_the_network_under_an_instructor(conn, make_user):
    w = world(conn, make_user)
    app, changed = training.start(conn, w.owner, w.app["id"], key(), w.north["id"], w.ira["id"])
    assert changed and app["status"] == "internship"
    u = svc.get_user(conn, w.user["id"])
    assert (u["network_id"], u["instructor_id"], u["status"]) == (w.north["id"], w.ira["id"], "approved")
    # four different links: who invited, who trains, who manages, which network — the trainer is not the manager
    assert (app["referrer_id"], app["trainer_id"], u["instructor_id"], u["network_id"]) == (
        w.anya["id"], w.pyotr["id"], w.ira["id"], w.north["id"])
    card = recruiting.view(conn, app)
    assert (card["network"], card["instructor"], card["manager"]) == ("Север", svc.full_name(w.ira), svc.full_name(w.ira))
    # 18.12 (аудит): «Руководитель» opens the Telegram profile like the inviter and the trainer
    assert card["manager_tg"] == {"telegram_id": w.ira["telegram_id"], "username": w.ira["username"]}
    assert events(conn, u["id"])[-4:] == ["TRAINING_STARTED", "INTERNSHIP_STARTED", "NETWORK_MEMBER_SET", "INSTRUCTOR_SET"]
    # the same request again — nothing new
    _, changed = training.start(conn, w.owner, w.app["id"], key())
    assert not changed and events(conn, u["id"])[-4:] == ["TRAINING_STARTED", "INTERNSHIP_STARTED", "NETWORK_MEMBER_SET",
                                                          "INSTRUCTOR_SET"]


def test_only_who_holds_the_networks_right_places(conn, make_user):
    w = world(conn, make_user)
    helper = make_user(first="Помощник")
    svc.set_grants(conn, w.owner, helper["id"], {"registrations": True}, key())
    with pytest.raises(svc.ServiceError) as x:
        training.start(conn, helper, w.app["id"], key(), w.north["id"])
    assert (x.value.code, x.value.status) == ("owner_only", 403)
    # the refusal left nothing behind: no access, no network, no events
    assert recruiting.get(conn, w.app["id"])["status"] == "scheduled"
    assert svc.get_user(conn, w.user["id"])["network_id"] is None and "TRAINING_STARTED" not in events(conn, w.user["id"])
    # without a placement the same person opens the access as before — the owner places later
    _, changed = training.start(conn, helper, w.app["id"], key())
    assert changed and svc.get_user(conn, w.user["id"])["network_id"] is None
    # the right «Сети» by a grant is enough
    svc.set_grants(conn, w.owner, helper["id"], {"networks": True}, key())
    networks.set_member(conn, helper, w.user["id"], w.north["id"], key())
    networks.set_instructor(conn, helper, w.user["id"], w.ira["id"], key())
    assert svc.get_user(conn, w.user["id"])["instructor_id"] == w.ira["id"]


def test_the_acceptance_may_place_too(conn, make_user):
    w = world(conn, make_user)
    training.start(conn, w.owner, w.app["id"], key())  # the access without a placement
    app, tx, changed = recruiting.confirm_stage(conn, w.owner, w.app["id"], 1, 5, 0, key(), w.north["id"])
    assert changed and app["status"] == "done" and tx is None
    u = svc.get_user(conn, w.user["id"])
    # the network without an instructor — directly under the trainer of the network
    assert u["network_id"] == w.north["id"] and u["instructor_id"] is None
    card = recruiting.view(conn, app)
    assert (card["network"], card["instructor"], card["manager"]) == ("Север", None, svc.full_name(w.vera))
    assert card["manager_tg"] == {"telegram_id": w.vera["telegram_id"], "username": w.vera["username"]}
    assert events(conn, u["id"])[-2:] == ["NETWORK_MEMBER_SET", "REFERRAL_STAGE1_CONFIRMED"]
    # the second stage has no window: what is passed is not written
    recruiting.confirm_stage(conn, w.owner, w.app["id"], 2, 3, 0, key(), w.north["id"], w.ira["id"])
    assert svc.get_user(conn, w.user["id"])["instructor_id"] is None


def test_a_bad_placement_changes_nothing(conn, make_user):
    w = world(conn, make_user)
    south = networks.create(conn, w.owner, "Юг", key())
    zoya = make_user(first="Зоя")
    networks.set_member(conn, w.owner, zoya["id"], south["id"], key())
    svc.set_role(conn, w.owner, zoya["id"], "instructor", key())
    cases = ((w.north["id"], zoya["id"], "other_network", 409),  # an instructor of another network
             (None, w.ira["id"], "network_required", 422),  # an instructor without a network
             (south["id"], None, "not_found", 404))  # an archived network — archived below
    for network_id, instructor_id, code, status in cases[:2]:  # an instructor of another network; no network at all
        with pytest.raises(svc.ServiceError) as x:
            training.start(conn, w.owner, w.app["id"], key(), network_id, instructor_id)
        assert (x.value.code, x.value.status) == (code, status), (network_id, instructor_id, x.value.code)
        assert recruiting.get(conn, w.app["id"])["status"] == "scheduled"
        assert svc.get_user(conn, w.user["id"])["network_id"] is None and "TRAINING_STARTED" not in events(conn, w.user["id"])
    networks.set_member(conn, w.owner, zoya["id"], None, key())
    networks.archive(conn, w.owner, south["id"], key())  # an archived network is not offered
    with pytest.raises(svc.ServiceError) as x:
        training.start(conn, w.owner, w.app["id"], key(), *cases[2][:2])
    assert (x.value.code, x.value.status) == cases[2][2:]
    assert recruiting.get(conn, w.app["id"])["status"] == "scheduled" and "TRAINING_STARTED" not in events(conn, w.user["id"])


def test_a_person_with_access_and_no_network_is_a_decision(conn, make_user):
    """The counter «Не распределены по сети» on the owner's home is the list of those who got the access and have no
    network yet — the same tile as before, the people from onboarding fall into it at once."""
    w = world(conn, make_user)
    before = pending.counts(conn, w.owner)["no_network"]
    training.start(conn, w.owner, w.app["id"], key())
    assert pending.counts(conn, w.owner)["no_network"] == before + 1
    networks.set_member(conn, w.owner, w.user["id"], w.north["id"], key())
    assert pending.counts(conn, w.owner)["no_network"] == before
    assert pending.counts(conn, w.ira)["no_network"] == 0  # not for those who do not see everyone


def test_the_history_tells_the_whole_path(conn, make_user):
    w = world(conn, make_user)
    wave, _, _ = waves.create(conn, w.owner, THU, "15:00", "Азия", [w.app["id"]], [(w.owner["id"], 2)], key())
    (invitation,) = conn.execute("SELECT id FROM training_invitations WHERE wave_id = ?", (wave["id"],)).fetchone()
    conn.execute("UPDATE training_invitations SET delivered = 1 WHERE id = ?", (invitation,))
    waves.answer(conn, w.tg, invitation, True)
    training.cancel(conn, w.owner, w.app["id"], "Кандидат заболел", key())
    waves.select(conn, w.owner, wave["id"], "15:00", "Азия", [(w.app["id"], w.owner["id"])], False, key())
    training.start(conn, w.owner, w.app["id"], key(), w.north["id"], w.ira["id"])
    recruiting.confirm_stage(conn, w.owner, w.app["id"], 1, 5, 500, key())
    items = history.items(conn, recruiting.get(conn, w.app["id"]))
    kinds = [x["kind"] for x in items]
    assert sorted(kinds) == sorted([
        "REFERRAL_STAGE1_CONFIRMED", "INSTRUCTOR_SET", "NETWORK_MEMBER_SET", "INTERNSHIP_STARTED", "TRAINING_STARTED",
        "TRAINING_ASSIGNED", "INVITATION_ANSWERED", "TRAINING_ASSIGNED", "TRAINER_ASSIGNED", "APPLICATION_SUBMITTED",
        "selected", "invitation", "cancel"])
    # newest first: the later an event, the higher it is. The dates are relative to the server's today —
    # hardcoded 19–20.12 broke once the real clock passed them (the events of the day itself are stamped at noon)
    base = svc.now_local().date()
    conn.execute("UPDATE event_logs SET created_at = ? WHERE user_id = ? AND event_type = ?",
                 (f"{(base + timedelta(days=2)).isoformat()}T10:00:00+03:00", w.user["id"], "REFERRAL_STAGE1_CONFIRMED"))
    conn.execute("UPDATE event_logs SET created_at = ? WHERE user_id = ? AND event_type = ?",
                 (f"{(base + timedelta(days=1)).isoformat()}T10:00:00+03:00", w.user["id"], "INSTRUCTOR_SET"))
    assert [x["kind"] for x in history.items(conn, recruiting.get(conn, w.app["id"]))][:2] == [
        "REFERRAL_STAGE1_CONFIRMED", "INSTRUCTOR_SET"]

    def one(kind: str) -> dict:
        return next(x for x in items if x["kind"] == kind)

    assert one("REFERRAL_STAGE1_CONFIRMED")["title"] == "Принят в команду"
    assert one("REFERRAL_STAGE1_CONFIRMED")["text"] == "засчитано 5 шт. · бонус пригласившему 500 ₽"
    assert one("INSTRUCTOR_SET")["title"] == f"Непосредственный руководитель: {svc.full_name(w.ira)}"
    assert one("INSTRUCTOR_SET")["by"] == svc.full_name(w.owner) and one("NETWORK_MEMBER_SET")["title"] == "Сеть: «Север»"
    assert one("INTERNSHIP_STARTED")["title"] == "Стажировка начата"
    assert one("TRAINING_STARTED")["title"] == "Выдан доступ к приложению — стажировка начата"
    assigned = [x for x in items if x["kind"] == "TRAINING_ASSIGNED"]
    assert sorted(x["title"] for x in assigned) == sorted(
        f"Назначены дата и время: {d[8:10]}.{d[5:7]} в {t}" for d, t in ((TUE, "12:00"), (THU, "15:00")))
    assert sorted(x["text"] for x in assigned) == sorted(
        "Азия · обучающий: " + svc.full_name(u) for u in (w.pyotr, w.owner))
    answered = one("INVITATION_ANSWERED")
    # the candidate's own answer is not signed with their own name
    assert answered["title"] == f"Ответ на приглашение ({waves.day_text(THU)}): Я могу" and answered["by"] is None
    assert one("TRAINER_ASSIGNED")["title"] == f"Обучающий: {svc.full_name(w.pyotr)}"
    assert one("selected")["title"] == "Выбран на обучение по приглашению" and one("selected")["text"].endswith(
        "обучающий: " + svc.full_name(w.owner))
    invited_line = one("invitation")
    assert invited_line["title"] == "Приглашение на обучение доставлено" and invited_line["text"].startswith(waves.day_text(THU))
    assert one("APPLICATION_SUBMITTED")["title"] == "Анкета отправлена"
    cancelled = one("cancel")
    assert (cancelled["title"], cancelled["by"]) == ("Обучение отменено", svc.full_name(w.owner))
    assert cancelled["text"].endswith("причина: Кандидат заболел")
    # the journal keeps the ids: a deleted trainer leaves a line without a name, the history itself stays
    svc.delete_account(conn, w.owner, w.pyotr["id"], key())
    titles = [x["title"] for x in history.items(conn, recruiting.get(conn, w.app["id"]))]
    assert "Обучающий: —" in titles and len(titles) == len(items)


def test_the_screens_get_what_the_windows_need(conn, make_user):
    w = world(conn, make_user)
    helper = make_user(first="Помощник")
    svc.set_grants(conn, w.owner, helper["id"], {"registrations": True}, key())
    n = FakeNotifier(conn)
    url = f"/api/admin/onboarding/{w.app['id']}"
    with TestClient(create_app(conn, n)) as client:
        owner, staff = headers(999), headers(helper["telegram_id"])
        board = client.get("/api/admin/onboarding?tab=scheduled", headers=owner).json()
        assert board["networks"] == [{"id": w.north["id"], "name": "Север", "trainer": {"id": w.vera["id"], "name": svc.full_name(w.vera)},
                                      "instructors": [{"id": w.ira["id"], "name": svc.full_name(w.ira)}]}]
        (card,) = [a for a in board["items"] if a["id"] == w.app["id"]]
        assert (card["network"], card["instructor"], card["manager"]) == (None, None, None)
        # who has only «Онбординг»: no list to choose from, a placement is refused, the access itself works
        assert client.get("/api/admin/onboarding?tab=scheduled", headers=staff).json()["networks"] == []
        body = {"idempotency_key": key(), "network_id": w.north["id"], "instructor_id": w.ira["id"]}
        assert client.post(f"{url}/start-training", json=body, headers=staff).status_code == 403
        r = client.post(f"{url}/start-training", json=body, headers=owner)
        assert r.status_code == 200, r.text
        placed = r.json()["application"]
        assert (placed["status"], placed["network"], placed["manager"]) == ("internship", "Север", svc.full_name(w.ira))
        # «Принять в команду» through HTTP without a placement changes nothing about the network
        client.get("/healthz")
        r = client.post(f"{url}/stage", json={"stage": 1, "counted": 5, "bonus": 0, "idempotency_key": key(),
                                              "network_id": w.north["id"]}, headers=owner)
        assert r.status_code == 200 and r.json()["application"]["network"] == "Север"
        got = client.get(f"{url}/history", headers=owner).json()["items"]
        assert got[0]["kind"] == "REFERRAL_STAGE1_CONFIRMED" and got[1]["title"] == "Непосредственный руководитель: " + svc.full_name(w.ira)
        assert client.get(f"{url}/history", headers=headers(1001)).status_code == 403
        assert client.get("/api/admin/onboarding/999999/history", headers=owner).status_code == 404
    assert client.get("/api/admin/onboarding/999999/history", headers=headers(1001)).status_code == 403
