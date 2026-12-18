"""10.12: контакты для связи и «Обзвон» — заявка на номера, подтверждение после звонка, список на день,
результаты звонков, запись в график прямо из списка."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import contacts, networks, profiles, templates
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import today_local

from .test_api import headers, key

PHONES = {"contacts": [{"phone": "8 900 123-45-67", "label": "Личный"}, {"phone": "+79027654321"}]}


@pytest.fixture
def setup(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    ivan = make_user(first="Иван", username="ivan")
    petya = make_user(first="Пётр", username="petya")
    client = TestClient(create_app(conn, Notifier(None, conn)))
    oh = headers(999, "Саня", "Владелец", "boss")
    client.get("/api/me", headers=oh)
    return owner, ivan, petya, client, oh, headers(ivan["telegram_id"])


def confirmed(conn, client, oh, h, body=PHONES):
    client.post("/api/me/contacts", json={**body, "idempotency_key": key()}, headers=h)
    req = [r for r in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if r["kind"] == "contacts"][-1]
    client.post(f"/api/admin/profile-requests/{req['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=oh)
    return req


def test_a_number_is_a_request_until_someone_calls_and_confirms(conn, setup):
    owner, ivan, _, client, oh, h = setup
    view = client.get("/api/me/contacts", headers=h).json()
    assert view["state"]["status"] == "incomplete" and view["contacts"] == []
    # the number is mandatory: a person without one is reminded, and «Команда» shows it
    assert profiles.needs_reminder(conn, ivan) is True
    team = client.get("/api/admin/team", headers=oh).json()["items"]
    assert [u for u in team if u["id"] == ivan["id"]][0]["profile_state"]["contacts"]["status"] == "incomplete"

    r = client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h).json()
    assert r["state"]["status"] == "pending" and r["contacts"] == []  # nothing acts until the decision
    assert r["pending"]["data"]["contacts"][0]["pretty"] == "+7 900 123-45-67"
    assert [c["label"] for c in r["pending"]["data"]["contacts"]] == ["Личный", None]
    again = client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h)
    assert again.status_code == 409 and again.json()["code"] == "pending"
    assert client.get("/api/admin/pending", headers=oh).json()["contact_changes"] == 1
    req = [x for x in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if x["kind"] == "contacts"][0]
    assert req["data"]["contacts"][1]["phone"] == "+79027654321" and req["old"]["contacts"] == []
    assert client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h)  # idempotency: one request
    assert client.get("/api/admin/pending", headers=oh).json()["contact_changes"] == 1

    client.post(f"/api/admin/profile-requests/{req['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=oh)
    view = client.get("/api/me/contacts", headers=h).json()
    assert view["state"]["status"] == "complete" and [c["phone"] for c in view["contacts"]] == ["+79001234567", "+79027654321"]
    assert view["contacts"][0]["primary"] is True and view["contacts"][1]["primary"] is False
    assert view["contacts"][0]["tel"] == "tel:+79001234567"
    assert profiles.state(conn, svc.get_user(conn, ivan["id"]))["contacts"]["status"] == "complete"
    same = client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h)
    assert same.status_code == 422 and same.json()["code"] == "no_changes"
    log = client.get(f"/api/admin/users/{ivan['id']}/contacts", headers=oh).json()
    assert log["can_edit"] is True and log["history"][0]["how"] == "номер подтверждён после звонка"


def test_the_form_is_checked(conn, setup):
    owner, ivan, _, client, oh, h = setup
    bad = client.post("/api/me/contacts", json={"contacts": [], "idempotency_key": key()}, headers=h)
    assert bad.status_code == 422 and bad.json()["code"] == "required"
    dup = [{"phone": "89001234567"}, {"phone": "+7 900 123-45-67"}]
    assert client.post("/api/me/contacts", json={"contacts": dup, "idempotency_key": key()}, headers=h).json()["code"] == "duplicate_phone"
    assert client.post("/api/me/contacts", json={"contacts": [{"phone": "123"}], "idempotency_key": key()}, headers=h).json()["code"] == "bad_phone"
    many = [{"phone": f"+790012345{d:02d}"} for d in range(6)]
    assert client.post("/api/me/contacts", json={"contacts": many, "idempotency_key": key()}, headers=h).json()["code"] == "too_many"
    assert client.post("/api/me/contacts", json={"contacts": "no", "idempotency_key": key()}, headers=h).status_code == 422
    # a number of another country stays with its code
    foreign = contacts.form({"contacts": [{"phone": "+375 29 123-45-67"}]})["contacts"][0]["phone"]
    assert foreign == "+375291234567" and contacts.pretty(foreign) == "+375 29 123-45-67"
    assert contacts.normalize("9001234567") == "+79001234567"


def test_a_trainer_decides_for_their_people_only(conn, setup, make_user):
    owner, ivan, petya, client, oh, _ = setup
    north = networks.create(conn, owner, "Север", svc.new_key())
    vera = make_user(first="Вера", username="vera")
    networks.set_trainer(conn, owner, north["id"], vera["id"], svc.new_key())
    networks.set_member(conn, owner, ivan["id"], north["id"], svc.new_key())
    vh = headers(vera["telegram_id"], "Вера", "Петрова", "vera")
    client.get("/api/me", headers=vh)
    ih = headers(ivan["telegram_id"])
    ph = headers(petya["telegram_id"])
    client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=ih)  # of the trainer's network
    client.post("/api/me/contacts", json={"contacts": [{"phone": "+79003334455"}], "idempotency_key": key()}, headers=ph)
    items = client.get("/api/admin/profile-requests", headers=vh).json()["items"]
    assert [r["user_id"] for r in items] == [ivan["id"]]  # the other network's request is not hers to decide
    assert client.get("/api/admin/pending", headers=vh).json()["contact_changes"] == 1
    client.post(f"/api/admin/profile-requests/{items[0]['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=vh)
    assert [c["phone"] for c in contacts.listing(conn, ivan["id"])] == ["+79001234567", "+79027654321"]
    other = [r for r in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if r["user_id"] == petya["id"]][0]
    no = client.post(f"/api/admin/profile-requests/{other['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=vh)
    assert no.status_code == 403 and contacts.listing(conn, petya["id"]) == []
    # a trainer can't confirm their own numbers
    client.post("/api/me/contacts", json={"contacts": [{"phone": "+79004445566"}], "idempotency_key": key()}, headers=vh)
    mine = [r for r in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if r["user_id"] == vera["id"]][0]
    own = client.post(f"/api/admin/profile-requests/{mine['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=vh)
    assert own.status_code == 403
    assert client.put(f"/api/admin/users/{petya['id']}/contacts",
                      json={"contacts": [{"phone": "+79001112233"}], "idempotency_key": key()}, headers=vh).status_code == 403


def test_reject_then_resend_and_a_direct_edit_by_the_owner(conn, setup):
    owner, ivan, petya, client, oh, h = setup
    client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h)
    req = client.get("/api/admin/profile-requests", headers=oh).json()["items"][0]
    no_reason = client.post(f"/api/admin/profile-requests/{req['id']}/decide", json={"approve": False, "idempotency_key": key()}, headers=oh)
    assert no_reason.status_code == 422
    client.post(f"/api/admin/profile-requests/{req['id']}/decide",
                json={"approve": False, "reason": "Это не ваш номер", "idempotency_key": key()}, headers=oh)
    view = client.get("/api/me/contacts", headers=h).json()
    assert view["state"] == {"status": "rejected", "reason": "Это не ваш номер"} and view["rejected"]
    # the owner writes the number at once (learned by phone) — the rejected request is settled too
    direct = client.put(f"/api/admin/users/{ivan['id']}/contacts",
                        json={"contacts": [{"phone": "+79005556677"}], "idempotency_key": key()}, headers=oh).json()
    assert [c["phone"] for c in direct["contacts"]] == ["+79005556677"] and direct["state"]["status"] == "complete"
    assert client.get(f"/api/admin/users/{ivan['id']}/contacts", headers=oh).json()["history"][0]["how"] == "изменено руководителем"
    assert client.post("/api/me/contacts", json={**PHONES, "idempotency_key": key()}, headers=h).status_code == 200
    # an employee can't write someone's numbers
    assert client.put(f"/api/admin/users/{petya['id']}/contacts",
                      json={"contacts": [{"phone": "+79005556677"}], "idempotency_key": key()}, headers=h).status_code == 403


def test_the_call_list_for_a_day_results_and_history(conn, setup, make_user):
    owner, ivan, petya, client, oh, h = setup
    maria = make_user(first="Мария", username="maria")
    confirmed(conn, client, oh, h)
    client.post("/api/me/contacts", json={"contacts": [{"phone": "+7 900 333-44-55"}], "idempotency_key": key()},
                headers=headers(maria["telegram_id"]))
    confirmed(conn, client, oh, headers(maria["telegram_id"]), {"contacts": [{"phone": "+7 900 333-44-55"}]})
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    data = client.get("/api/admin/call-list", headers=oh).json()
    assert data["day"] == tomorrow and data["today"] == today_local().isoformat()
    by_id = {u["id"]: u for u in data["items"]}
    assert set(by_id) == {ivan["id"], petya["id"], maria["id"]}  # the owner themself is not in the list
    assert [c["pretty"] for c in by_id[ivan["id"]]["contacts"]] == ["+7 900 123-45-67", "+7 902 765-43-21"]
    assert by_id[ivan["id"]]["call"] is None and by_id[petya["id"]]["contacts"] == []  # no number yet
    # a tap on the number is the start of the call; the result is marked afterwards
    cid = by_id[ivan["id"]]["contacts"][0]["id"]
    started = client.post(f"/api/admin/call-list/{ivan['id']}/call",
                          json={"day": tomorrow, "contact_id": cid, "idempotency_key": key()}, headers=oh).json()["call"]
    assert started["result"] is None and started["contact_id"] == cid
    item = {u["id"]: u for u in client.get("/api/admin/call-list", headers=oh).json()["items"]}[ivan["id"]]
    assert item["call"]["result"] is None and item["attempts"] == 1
    body = {"day": tomorrow, "result": "yes", "note": "Выходит в 10", "idempotency_key": key()}
    marked = client.post(f"/api/admin/call-list/{ivan['id']}/result", json=body, headers=oh).json()["call"]
    assert marked["result"] == "yes" and marked["note"] == "Выходит в 10" and marked["caller"] == "Владелец Саня"
    item = {u["id"]: u for u in client.get("/api/admin/call-list", headers=oh).json()["items"]}[ivan["id"]]
    assert item["attempts"] == 1  # the open call got its result, not a second line
    client.post(f"/api/admin/call-list/{ivan['id']}/result", json=body, headers=oh)  # a double tap — once
    again = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                        json={**body, "result": "no_answer", "idempotency_key": key()}, headers=oh).json()["call"]
    assert again["result"] == "no_answer"  # the latest result is the status
    item = {u["id"]: u for u in client.get("/api/admin/call-list", headers=oh).json()["items"]}[ivan["id"]]
    assert item["attempts"] == 2 and item["call"]["result"] == "no_answer"
    history = client.get(f"/api/admin/call-list/{ivan['id']}/history", headers=oh).json()["items"]
    assert [r["result"] for r in history] == ["no_answer", "yes"] and history[0]["caller"] == "Владелец Саня"
    assert client.get("/api/admin/call-list", headers=oh).json()["items"][0].get("shift") is None
    # unknown results and past days are refused
    bad = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                      json={**body, "day": (today_local() - timedelta(days=1)).isoformat(), "idempotency_key": key()}, headers=oh)
    assert bad.status_code == 409 and bad.json()["code"] == "past_date"
    unknown = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                          json={**body, "result": "maybe", "idempotency_key": key()}, headers=oh)
    assert unknown.status_code == 422


def test_wrong_number_takes_it_off_and_the_person_is_asked_again(conn, setup):
    owner, ivan, _, client, oh, h = setup
    confirmed(conn, client, oh, h)
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    second = contacts.listing(conn, ivan["id"])[1]
    no_contact = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                             json={"day": tomorrow, "result": "wrong", "idempotency_key": key()}, headers=oh)
    assert no_contact.status_code == 422 and no_contact.json()["code"] == "contact_required"
    r = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                    json={"day": tomorrow, "result": "wrong", "contact_id": second["id"], "idempotency_key": key()}, headers=oh).json()
    assert r["removed"]["phone"] == "+79027654321" and [c["phone"] for c in r["contacts"]] == ["+79001234567"]
    first = contacts.listing(conn, ivan["id"])[0]
    client.post(f"/api/admin/call-list/{ivan['id']}/result",
                json={"day": tomorrow, "result": "wrong", "contact_id": first["id"], "idempotency_key": key()}, headers=oh)
    assert contacts.listing(conn, ivan["id"]) == [] and contacts.state(conn, ivan["id"])["status"] == "incomplete"
    assert profiles.needs_reminder(conn, svc.get_user(conn, ivan["id"])) is True
    # the person adds a new number — again a request
    view = client.post("/api/me/contacts", json={"contacts": [{"phone": "+79009990000"}], "idempotency_key": key()}, headers=h).json()
    assert view["state"]["status"] == "pending"


def test_ask_for_a_number_right_from_the_call_list(conn, setup, make_user):
    """«Попросить номер» on a card without a number: a personal message in the bot — once in ten minutes; a trainer
    asks only their own people; someone with a number isn't asked."""
    owner, ivan, petya, client, oh, h = setup
    k = key()
    first = client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": k}, headers=oh)
    assert first.status_code == 200 and first.json() == {"sent": False}  # no bot in the test: the sending is only logged
    again = client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": k}, headers=oh)
    assert again.status_code == 200 and again.json() == {"sent": False}  # the same request again — nothing is sent twice
    soon = client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": key()}, headers=oh)
    assert soon.status_code == 409 and soon.json()["code"] == "asked_recently"
    assert conn.execute("SELECT COUNT(*) FROM event_logs WHERE user_id = ? AND event_type = 'CONTACTS_ASKED'",
                        (ivan["id"],)).fetchone()[0] == 1
    # ten minutes later the request goes again
    conn.execute("UPDATE event_logs SET created_at = ? WHERE user_id = ? AND event_type = 'CONTACTS_ASKED'",
                 ((svc.clock() - timedelta(minutes=11)).isoformat(timespec="seconds"), ivan["id"]))
    conn.commit()
    assert client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": key()}, headers=oh).status_code == 200
    confirmed(conn, client, oh, h)
    has = client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": key()}, headers=oh)
    assert has.status_code == 409 and has.json()["code"] == "has_contacts"
    # the words are the admin's to edit; the name is filled in
    text = templates.render(conn, "contacts_reminder", имя="Иван")
    assert "Иван, руководитель" in text and "Контакты для связи" in text
    texts = [t["key"] for t in client.get("/api/admin/texts", headers=oh).json()["items"]]
    assert "contacts_reminder" in texts and texts.index("contacts_reminder") < texts.index("referrer_help")
    # a trainer — only their own people, an employee — nobody
    north = networks.create(conn, owner, "Север", svc.new_key())
    vera = make_user(first="Вера", username="vera")
    networks.set_trainer(conn, owner, north["id"], vera["id"], svc.new_key())
    vh = headers(vera["telegram_id"], "Вера", "Петрова", "vera")
    client.get("/api/me", headers=vh)
    url = f"/api/admin/call-list/{petya['id']}/ask-number"
    assert client.post(url, json={"idempotency_key": key()}, headers=vh).status_code == 403
    networks.set_member(conn, owner, petya["id"], north["id"], svc.new_key())
    assert client.post(url, json={"idempotency_key": key()}, headers=vh).status_code == 200
    assert client.post(url, json={"idempotency_key": key()}, headers=h).status_code == 403


def test_in_the_schedule_right_from_the_call(conn, setup):
    owner, ivan, petya, client, oh, h = setup
    tomorrow = today_local() + timedelta(days=1)
    day = tomorrow.isoformat()
    body = {"day": day, "start_time": "10:00", "end_time": "18:00", "volume": 20, "idempotency_key": key()}
    r = client.post(f"/api/admin/call-list/{ivan['id']}/schedule", json=body, headers=oh).json()
    assert r["created"] is True and r["shift"]["status"] == "active" and (r["shift"]["start_time"], r["shift"]["volume"]) == ("10:00", 20)
    assert r["shift"]["location"] is None  # the point may be assigned later
    client.post(f"/api/admin/call-list/{ivan['id']}/schedule", json=body, headers=oh)  # a double tap — one shift
    assert len(svc.shifts_on(conn, tomorrow)) == 1
    # an existing shift — the time and the volume are corrected
    edit = client.post(f"/api/admin/call-list/{ivan['id']}/schedule",
                       json={**body, "start_time": "12:00", "idempotency_key": key()}, headers=oh).json()
    assert edit["created"] is False and edit["shift"]["start_time"] == "12:00"
    assert len(svc.shifts_on(conn, tomorrow)) == 1
    # a day off agreed by phone gives way to the shift
    svc.pre_declare_off(conn, petya, tomorrow, svc.new_key())
    r = client.post(f"/api/admin/call-list/{petya['id']}/schedule", json={**body, "idempotency_key": key()}, headers=oh).json()
    assert r["created"] is True and r["shift"]["status"] == "active"
    assert svc.get_user_shift_on(conn, petya["id"], tomorrow)["status"] == "active"
    # the time is checked as everywhere
    bad = client.post(f"/api/admin/call-list/{petya['id']}/schedule",
                      json={**body, "end_time": "09:00", "idempotency_key": key()}, headers=oh)
    assert bad.status_code == 422 and bad.json()["code"] == "bad_time_range"
    past = client.post(f"/api/admin/call-list/{petya['id']}/schedule",
                       json={**body, "day": (today_local() - timedelta(days=1)).isoformat(), "idempotency_key": key()}, headers=oh)
    assert past.status_code == 409
    # an employee can't use the list at all
    assert client.get("/api/admin/call-list", headers=h).status_code == 403


def test_the_trainer_calls_their_own_network_only(conn, setup, make_user):
    owner, ivan, petya, client, oh, h = setup
    north = networks.create(conn, owner, "Север", svc.new_key())
    vera = make_user(first="Вера", username="vera")
    networks.set_trainer(conn, owner, north["id"], vera["id"], svc.new_key())
    networks.set_member(conn, owner, ivan["id"], north["id"], svc.new_key())
    confirmed(conn, client, oh, h)
    vh = headers(vera["telegram_id"], "Вера", "Петрова", "vera")
    client.get("/api/me", headers=vh)
    items = client.get("/api/admin/call-list", headers=vh).json()["items"]
    assert [u["id"] for u in items] == [ivan["id"]] and items[0]["network"] == "Север"
    assert items[0]["contacts"][0]["tel"] == "tel:+79001234567"
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    other = client.post(f"/api/admin/call-list/{petya['id']}/result",
                        json={"day": tomorrow, "result": "yes", "idempotency_key": key()}, headers=vh)
    assert other.status_code == 403
    ok = client.post(f"/api/admin/call-list/{ivan['id']}/result",
                     json={"day": tomorrow, "result": "yes", "idempotency_key": key()}, headers=vh)
    assert ok.status_code == 200 and ok.json()["call"]["caller"] == svc.full_name(svc.get_user(conn, vera["id"]))
    # the call list isn't opened to someone without the schedule right
    assert client.get("/api/admin/call-list", headers=h).status_code == 403


def test_deleting_an_account_removes_the_numbers_and_the_calls(conn, setup):
    owner, ivan, _, client, oh, h = setup
    confirmed(conn, client, oh, h)
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    client.post(f"/api/admin/call-list/{ivan['id']}/result",
                json={"day": tomorrow, "result": "yes", "idempotency_key": key()}, headers=oh)
    assert conn.execute("SELECT COUNT(*) FROM user_contacts WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 2
    client.post(f"/api/admin/team/{ivan['id']}/delete", json={"idempotency_key": key()}, headers=oh)
    assert conn.execute("SELECT COUNT(*) FROM user_contacts WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM call_log WHERE user_id = ?", (ivan["id"],)).fetchone()[0] == 0


def test_wrong_status_resets_when_numbers_are_given_again(conn, setup):
    """Хотфикс 10.12 (заказчик): «Неверный номер» не висит в «Обзвоне» — заявка человека (тот же номер или новый)
    и прямая правка руководителя сбрасывают статус дня сразу; история звонков сохраняется."""
    owner, ivan, _, client, oh, h = setup
    confirmed(conn, client, oh, h, body={"contacts": [{"phone": "+79001234567"}]})
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    day_url = f"/api/admin/call-list?day={tomorrow}"

    def item():
        return {u["id"]: u for u in client.get(day_url, headers=oh).json()["items"]}[ivan["id"]]

    def mark_wrong():
        c = contacts.listing(conn, ivan["id"])[0]
        return client.post(f"/api/admin/call-list/{ivan['id']}/result",
                           json={"day": tomorrow, "result": "wrong", "contact_id": c["id"], "idempotency_key": key()},
                           headers=oh).json()

    # 1) the person sends the SAME number again — the status resets at once, while the request is pending
    mark_wrong()
    assert item()["call"]["result"] == "wrong" and item()["contacts"] == []
    r = client.post("/api/me/contacts", json={"contacts": [{"phone": "+79001234567"}], "idempotency_key": key()}, headers=h).json()
    assert r["state"]["status"] == "pending"
    it = item()
    assert it["call"] is None and it["contacts_pending"] is True
    # asking again while the request waits is refused — the person already did their part
    ask = client.post(f"/api/admin/call-list/{ivan['id']}/ask-number", json={"idempotency_key": key()}, headers=oh)
    assert ask.status_code == 409 and ask.json()["code"] == "contacts_pending"
    # the attempt stays in history
    hist = client.get(f"/api/admin/call-list/{ivan['id']}/history", headers=oh).json()["items"]
    assert [x["result"] for x in hist] == ["wrong"]
    # the manager confirms — the number acts, the status stays clear
    req = [x for x in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if x["kind"] == "contacts"][-1]
    client.post(f"/api/admin/profile-requests/{req['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=oh)
    it = item()
    assert [c["phone"] for c in it["contacts"]] == ["+79001234567"] and it["call"] is None and it["contacts_pending"] is False

    # 2) wrong again — the manager writes a DIFFERENT number by hand: reset at once
    mark_wrong()
    assert item()["call"]["result"] == "wrong"
    client.put(f"/api/admin/users/{ivan['id']}/contacts",
               json={"contacts": [{"phone": "+79009990000"}], "idempotency_key": key()}, headers=oh)
    it = item()
    assert it["call"] is None and [c["phone"] for c in it["contacts"]] == ["+79009990000"]

    # 3) wrong again — the manager writes the SAME number back: reset too
    mark_wrong()
    assert item()["call"]["result"] == "wrong"
    client.put(f"/api/admin/users/{ivan['id']}/contacts",
               json={"contacts": [{"phone": "+79009990000"}], "idempotency_key": key()}, headers=oh)
    assert item()["call"] is None
    # a new call after the reset works as usual
    c = contacts.listing(conn, ivan["id"])[0]
    client.post(f"/api/admin/call-list/{ivan['id']}/call",
                json={"day": tomorrow, "contact_id": c["id"], "idempotency_key": key()}, headers=oh)
    client.post(f"/api/admin/call-list/{ivan['id']}/result",
                json={"day": tomorrow, "result": "yes", "idempotency_key": key()}, headers=oh)
    assert item()["call"]["result"] == "yes"


def test_wrong_while_pending_is_cleared_by_the_confirmation(conn, setup):
    """The request went in first, the wrong number was marked after it — the confirmation clears the status too
    (contacts._apply): a request submitted before the hotfix does not keep the wrong status hanging."""
    owner, ivan, _, client, oh, h = setup
    confirmed(conn, client, oh, h)
    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    client.post("/api/me/contacts", json={"contacts": [{"phone": "+79009990000"}], "idempotency_key": key()}, headers=h)
    c = contacts.listing(conn, ivan["id"])[0]
    client.post(f"/api/admin/call-list/{ivan['id']}/result",
                json={"day": tomorrow, "result": "wrong", "contact_id": c["id"], "idempotency_key": key()}, headers=oh)
    item = {u["id"]: u for u in client.get(f"/api/admin/call-list?day={tomorrow}", headers=oh).json()["items"]}[ivan["id"]]
    assert item["call"]["result"] == "wrong" and item["contacts_pending"] is True
    req = [x for x in client.get("/api/admin/profile-requests", headers=oh).json()["items"] if x["kind"] == "contacts"][-1]
    client.post(f"/api/admin/profile-requests/{req['id']}/decide", json={"approve": True, "idempotency_key": key()}, headers=oh)
    item = {u["id"]: u for u in client.get(f"/api/admin/call-list?day={tomorrow}", headers=oh).json()["items"]}[ivan["id"]]
    assert item["call"] is None and [c["phone"] for c in item["contacts"]] == ["+79009990000"]
    hist = client.get(f"/api/admin/call-list/{ivan['id']}/history", headers=oh).json()["items"]
    assert [x["result"] for x in hist] == ["wrong"]
