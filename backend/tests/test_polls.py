"""11.12: «Опрос» в рассылке — создание, голосование (один/несколько, смена), предложение вариантов, имена/аноним,
гейтинг результатов, случайный порядок, викторина, срок с автозакрытием и рассылкой итогов, права и идемпотентность."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import jobs, polls
from app import permissions as perms
from app import services as svc
from app.api import create_app
from app.db import connect
from app.notify import Notifier

from .test_api import headers, key
from .test_features import THU, FakeNotifier, at, run
from .test_lifecycle import team  # noqa: F401 — the fixture: owner, two networks, trainer, people
from .test_violations import person


def mk(conn, actor, ids, *, options=None, key=None, now=None, **kw):
    opts = options if options is not None else [{"text": "Да"}, {"text": "Нет"}]
    return polls.create(conn, actor, question="Идём на субботник?", options=opts, key=key or svc.new_key(),
                        audiences=[], user_ids=ids, now=now or at(THU, "09:00"), **kw)


def opts(conn, poll_id):
    return polls._options(conn, poll_id)


def deliver(conn, broadcast_id, user, delivered=True):
    conn.execute(
        """INSERT INTO broadcast_deliveries (broadcast_id, user_id, delivered, sent_at) VALUES (?, ?, ?, ?)
           ON CONFLICT(broadcast_id, user_id) DO UPDATE SET delivered = excluded.delivered, sent_at = excluded.sent_at""",
        (broadcast_id, user["id"], int(delivered), svc.now_iso()))


def client_of(conn):
    n = FakeNotifier(conn)
    n.bot = object()  # pass the «бот не запущен» guard; FakeNotifier overrides delivery (no real bot)
    return TestClient(create_app(conn, n))


# ---------------------------------------------------------------- creation


def test_creation_validation(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    u = make_user(first="Иван")
    ids = [u["id"]]
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, options=[])
    assert e.value.code == "bad_options"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, options=[{"text": "x"}] * 11)
    assert e.value.code == "bad_options"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, options=[{"text": "Да"}, {"text": "да"}])
    assert e.value.code == "duplicate_option"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, options=[{"text": " "}, {"text": "Нет"}])
    assert e.value.code == "bad_options"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, quiz=True)  # no correct marked
    assert e.value.code == "bad_correct"
    for bad in (True, "60", 45, 0):
        with pytest.raises(svc.ServiceError) as e:
            mk(conn, owner, ids, deadline_min=bad)
        assert e.value.code == "bad_deadline"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, ids, media_kind="audio")
    assert e.value.code == "bad_media"
    with pytest.raises(svc.ServiceError) as e:
        polls.create(conn, owner, question="  ", options=[{"text": "Да"}], key=svc.new_key(), audiences=[], user_ids=ids)
    assert e.value.code == "question_required"


def test_creation_atomic_and_idempotent(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = make_user(first="Аня"), make_user(first="Боря")
    k = key()
    poll, broadcast, recipients, changed = mk(conn, owner, [a["id"], b["id"]], key=k, deadline_min=60,
                                              signature="📣 Сообщение от администратора")
    assert changed and len(recipients) == 2
    assert broadcast["require_ack"] == 0 and broadcast["allow_reply"] == 0
    assert broadcast["signature"] == "📣 Сообщение от администратора"
    assert poll["deadline_at"] == (at(THU, "09:00") + timedelta(minutes=60)).isoformat(timespec="seconds")
    assert len(opts(conn, poll["id"])) == 2
    assert conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0] == 1
    # same key — nothing new
    poll2, b2, r2, changed2 = mk(conn, owner, [a["id"], b["id"]], key=k)
    assert not changed2 and poll2["id"] == poll["id"] and r2 == []
    assert conn.execute("SELECT COUNT(*) FROM polls").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM broadcasts").fetchone()[0] == 1
    with pytest.raises(svc.ServiceError):
        mk(conn, owner, [a["id"]], key="short")


def test_no_recipients(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, owner, [])
    assert e.value.code in ("no_recipients", "bad_audience")


# ---------------------------------------------------------------- permissions


def test_author_rights(conn, team):
    t = team
    a, b = t["a"], t["b"]
    # trainer writes only own network
    poll, _, rec, _ = mk(conn, t["trainer"], [a["id"], b["id"]])
    assert {u["id"] for u in rec} == {a["id"], b["id"]}
    # an employee cannot author
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, a, [b["id"]])
    assert e.value.code == "forbidden"


def test_trainer_only_own_network(conn, team, make_user):
    t = team
    stranger = person(conn, make_user, "Чужой", t["south"]["id"])
    poll, _, rec, _ = mk(conn, t["trainer"], [t["a"]["id"], stranger["id"]])
    assert stranger["id"] not in {u["id"] for u in rec}  # the fence drops the other network


def test_manage_fence(conn, team, make_user):
    t = team
    poll, _, _, _ = mk(conn, t["owner"], [t["a"]["id"]])
    assert polls.can_manage(conn, t["owner"], poll)
    assert polls.can_manage(conn, t["admin"], poll)  # broadcast_all
    assert not polls.can_manage(conn, t["trainer"], poll)  # not the author, no broadcast_all
    own, _, _, _ = mk(conn, t["trainer"], [t["a"]["id"]])
    assert polls.can_manage(conn, t["trainer"], own)
    # a bare broadcast_network grant does not open another's poll
    g = make_user(first="Грант")
    conn.execute("INSERT INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, 'broadcast_network', ?, 999)",
                 (g["id"], svc.now_iso()))
    g = svc.get_user(conn, g["id"])
    assert not polls.can_manage(conn, g, poll)


# ---------------------------------------------------------------- recipient fence


def test_readable_only_recipients(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = make_user(first="Аня"), make_user(first="Боря")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]])
    deliver(conn, broadcast["id"], a)
    assert polls.readable(conn, a, poll["id"])["id"] == poll["id"]
    with pytest.raises(svc.ServiceError) as e:
        polls.readable(conn, b, poll["id"])
    assert e.value.code == "not_found"
    # hidden/blocked never reach the recipients even hand-picked
    hidden = make_user(first="Скрыт")
    svc.set_user_hidden(conn, owner, hidden["id"], True, svc.new_key())
    _, _, rec, _ = mk(conn, owner, [a["id"], hidden["id"]])
    assert hidden["id"] not in {u["id"] for u in rec}


# ---------------------------------------------------------------- voting


def test_vote_single_multiple_change(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]], options=[{"text": "Раз"}, {"text": "Два"}, {"text": "Три"}])
    deliver(conn, broadcast["id"], a)
    o = opts(conn, poll["id"])
    # single choice rejects two
    with pytest.raises(svc.ServiceError) as e:
        polls.vote(conn, a, poll["id"], [o[0]["id"], o[1]["id"]], key())
    assert e.value.code == "single_choice"
    v, changed = polls.vote(conn, a, poll["id"], [o[0]["id"]], key())
    assert changed and v["my"]["voted"] and v["my"]["option_ids"] == [o[0]["id"]]
    # second vote without allow_change
    with pytest.raises(svc.ServiceError) as e:
        polls.vote(conn, a, poll["id"], [o[1]["id"]], key())
    assert e.value.code == "already_voted"
    # foreign option id
    with pytest.raises(svc.ServiceError) as e:
        polls.vote(conn, a, poll["id"], [999999], key())
    assert e.value.code == "bad_options"
    # multiple + change replaces the whole set
    poll2, b2, _, _ = mk(conn, owner, [a["id"]], options=[{"text": "Раз"}, {"text": "Два"}, {"text": "Три"}],
                         multiple=True, allow_change=True)
    deliver(conn, b2["id"], a)
    o2 = opts(conn, poll2["id"])
    polls.vote(conn, a, poll2["id"], [o2[0]["id"], o2[1]["id"]], key())
    v, _ = polls.vote(conn, a, poll2["id"], [o2[2]["id"]], key())
    assert v["my"]["option_ids"] == [o2[2]["id"]]
    assert conn.execute("SELECT COUNT(*) FROM poll_votes WHERE poll_id = ? AND user_id = ?", (poll2["id"], a["id"])).fetchone()[0] == 1


def test_vote_idempotent_and_closed(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]])
    deliver(conn, broadcast["id"], a)
    o = opts(conn, poll["id"])
    k = key()
    polls.vote(conn, a, poll["id"], [o[0]["id"]], k)
    _, changed = polls.vote(conn, a, poll["id"], [o[0]["id"]], k)
    assert not changed
    assert conn.execute("SELECT COUNT(*) FROM poll_votes WHERE poll_id = ?", (poll["id"],)).fetchone()[0] == 1
    polls.close(conn, owner, poll["id"], key())
    with pytest.raises(svc.ServiceError) as e:
        polls.vote(conn, a, poll["id"], [o[1]["id"]], key())
    assert e.value.code == "closed"


# ---------------------------------------------------------------- suggest


def test_suggest_rules(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]])
    deliver(conn, broadcast["id"], a)
    with pytest.raises(svc.ServiceError) as e:
        polls.suggest(conn, a, poll["id"], "Свой вариант", key())
    assert e.value.code == "no_suggest"
    poll2, b2, _, _ = mk(conn, owner, [a["id"]], allow_suggest=True, quiz=True,
                         options=[{"text": "Да", "correct": True}, {"text": "Нет"}])
    deliver(conn, b2["id"], a)
    v, changed = polls.suggest(conn, a, poll2["id"], "Возможно", key())
    assert changed
    suggested = [o for o in v["options"] if o["text"] == "Возможно"][0]
    assert suggested["suggested_by"] == a["id"]
    row = conn.execute("SELECT correct FROM poll_options WHERE id = ?", (suggested["id"],)).fetchone()
    assert row["correct"] == 0  # suggested never correct
    with pytest.raises(svc.ServiceError) as e:
        polls.suggest(conn, a, poll2["id"], "возможно", key())
    assert e.value.code == "duplicate_option"
    for i in range(2):
        polls.suggest(conn, a, poll2["id"], f"Ещё {i}", key())
    with pytest.raises(svc.ServiceError) as e:
        polls.suggest(conn, a, poll2["id"], "Лишний", key())
    assert e.value.code == "suggest_limit"


# ---------------------------------------------------------------- results gating, names, random, quiz


def test_results_gating_and_names(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = make_user(first="Аня"), make_user(first="Боря")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"], b["id"]], show_names=True)
    deliver(conn, broadcast["id"], a)
    deliver(conn, broadcast["id"], b)
    o = opts(conn, poll["id"])
    # before voting — no results
    assert polls.view(conn, poll, a)["results"] is None
    polls.vote(conn, a, poll["id"], [o[0]["id"]], key())
    v = polls.view(conn, poll, a)
    assert v["results"] is not None and v["results"]["total_voters"] == 1
    assert v["results"]["options"][0]["voters"] == ["Аня П."]  # show_names on
    # manager sees results without voting
    assert polls.view(conn, poll, owner)["results"]["total_voters"] == 1
    # anonymous — counts but no names
    poll2, b2, _, _ = mk(conn, owner, [a["id"]], show_names=False)
    deliver(conn, b2["id"], a)
    o2 = opts(conn, poll2["id"])
    polls.vote(conn, a, poll2["id"], [o2[0]["id"]], key())
    assert polls.view(conn, poll2, a)["results"]["options"][0]["voters"] == []
    assert polls.view(conn, poll2, owner)["results"]["options"][0]["voters"] == ["Аня П."]  # manager always


def test_quiz_correct_only_when_closed(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]], quiz=True,
                               options=[{"text": "Верно", "correct": True}, {"text": "Неверно"}])
    deliver(conn, broadcast["id"], a)
    o = opts(conn, poll["id"])
    polls.vote(conn, a, poll["id"], [o[1]["id"]], key())
    v = polls.view(conn, poll, a)
    assert all("correct" not in x for x in v["options"])  # hidden while active
    assert all("correct" not in x for x in v["results"]["options"])
    assert "correct" in polls.view(conn, poll, owner)["options"][0]  # manager sees
    polls.close(conn, owner, poll["id"], key())
    v = polls.view(conn, polls.get(conn, poll["id"]), a)
    assert v["options"][0]["correct"] is True and v["options"][1]["correct"] is False


def test_random_order_stable_per_viewer(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = make_user(first="Аня"), make_user(first="Боря")
    texts = [{"text": f"Вариант {i}"} for i in range(6)]
    poll, broadcast, _, _ = mk(conn, owner, [a["id"], b["id"]], options=texts, random_order=True)
    deliver(conn, broadcast["id"], a)
    deliver(conn, broadcast["id"], b)
    order_a = [o["id"] for o in polls.view(conn, poll, a)["options"]]
    order_a2 = [o["id"] for o in polls.view(conn, poll, a)["options"]]
    order_b = [o["id"] for o in polls.view(conn, poll, b)["options"]]
    insertion = [o["id"] for o in opts(conn, poll["id"])]
    assert order_a == order_a2  # stable across reloads
    assert order_a != order_b  # different per viewer
    assert sorted(order_a) == sorted(insertion)
    assert [o["id"] for o in polls.view(conn, poll, owner)["options"]] == insertion  # manager: insertion order
    # stable after a suggestion appends an option
    poll3, b3, _, _ = mk(conn, owner, [a["id"], b["id"]], options=texts, random_order=True, allow_suggest=True)
    deliver(conn, b3["id"], a)
    deliver(conn, b3["id"], b)
    before = [o["id"] for o in polls.view(conn, poll3, a)["options"]]
    polls.suggest(conn, b, poll3["id"], "Добавленный", key())
    after = [o["id"] for o in polls.view(conn, poll3, a)["options"] if o["id"] in before]
    assert after == before  # the original options keep their relative order
    # off — identical for everyone
    poll4, b4, _, _ = mk(conn, owner, [a["id"], b["id"]], options=texts, random_order=False)
    deliver(conn, b4["id"], a)
    deliver(conn, b4["id"], b)
    assert [o["id"] for o in polls.view(conn, poll4, a)["options"]] == [o["id"] for o in polls.view(conn, poll4, b)["options"]]


# ---------------------------------------------------------------- deadline + scheduler


def test_due_closes_once_and_notifies(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]], deadline_min=30, now=at(THU, "09:00"))
    deliver(conn, broadcast["id"], a)
    o = opts(conn, poll["id"])
    polls.vote(conn, a, poll["id"], [o[0]["id"]], key(), now=at(THU, "09:10"))
    assert polls.due(conn, at(THU, "09:29")) == []  # not yet
    closed = polls.due(conn, at(THU, "09:31"))
    assert [p["id"] for p in closed] == [poll["id"]]
    assert closed[0]["status"] == "closed" and closed[0]["closed_reason"] == "deadline" and closed[0]["results_sent"] == 1
    assert polls.due(conn, at(THU, "09:32")) == []  # one pass
    # «без срока» never auto-closes
    poll2, _, _, _ = mk(conn, owner, [a["id"]], deadline_min=None)
    assert polls.due(conn, at(THU, "23:00")) == []


def test_scheduler_tick_notifies(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]], deadline_min=30, show_names=True, now=at(THU, "09:00"))
    deliver(conn, broadcast["id"], a)
    o = opts(conn, poll["id"])
    polls.vote(conn, a, poll["id"], [o[0]["id"]], key(), now=at(THU, "09:10"))
    n = Notifier(None, conn)
    sent = []

    async def fake_send(chat_id, text, markup=None, force=False, silent=False):
        sent.append((chat_id, text))
        return True

    n.send = fake_send
    ran = run(jobs.tick(conn, n, at(THU, "09:31")))
    assert f"poll_closed:{poll['id']}" in ran
    assert any(chat == owner["telegram_id"] and "завершён" in text for chat, text in sent)
    assert any(chat == a["telegram_id"] for chat, text in sent)
    assert polls.get(conn, poll["id"])["status"] == "closed"


def test_manual_close_once(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]])
    deliver(conn, broadcast["id"], a)
    closed, changed = polls.close(conn, owner, poll["id"], key())
    assert changed and closed["status"] == "closed" and closed["closed_reason"] == "manual"
    _, changed2 = polls.close(conn, owner, poll["id"], key())
    assert not changed2
    with pytest.raises(svc.ServiceError) as e:
        polls.close(conn, a, poll["id"], key())
    assert e.value.code == "forbidden"


# ---------------------------------------------------------------- HTTP routes


def test_http_author_and_participant(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a = make_user(first="Аня")
    c = client_of(conn)
    h = headers(999, "Саня", "Владелец", "boss")
    body = {"audiences": [], "html": "Идём на субботник?", "user_ids": [a["id"]],
            "poll": {"question": "Идём на субботник?", "options": [{"text": "Да"}, {"text": "Нет"}],
                     "allow_change": True, "idempotency_key": key()}}
    r = c.post("/api/admin/broadcasts", json=body, headers=h)
    assert r.status_code == 200, r.text
    poll = r.json()["poll"]
    bid = r.json()["broadcast"]["id"]
    deliver(conn, bid, a)  # delivery is async over HTTP; insert it for the participant flow
    ah = headers(a["telegram_id"], "Аня", "Петрова", "anya")
    # me counter
    assert c.get("/api/me", headers=ah).json()["polls"] == 1
    # list + view
    assert c.get("/api/polls", headers=ah).json()["items"][0]["id"] == poll["id"]
    assert c.get(f"/api/polls/{poll['id']}", headers=ah).json()["poll"]["question"] == "Идём на субботник?"
    oid = poll["options"][0]["id"]
    r = c.post(f"/api/polls/{poll['id']}/vote", json={"option_ids": [oid], "idempotency_key": key()}, headers=ah)
    assert r.status_code == 200 and r.json()["poll"]["my"]["voted"]
    # author results + receipts poll block + close
    assert c.get(f"/api/admin/broadcasts/{bid}/poll", headers=h).json()["poll"]["results"]["total_voters"] == 1
    assert c.get(f"/api/admin/broadcasts/{bid}", headers=h).json()["poll"]["id"] == poll["id"]
    r = c.post(f"/api/admin/broadcasts/{bid}/poll/close", json={"idempotency_key": key()}, headers=h)
    assert r.status_code == 200 and r.json()["poll"]["phase"] == "closed"
    # an employee cannot author
    r = c.post("/api/admin/broadcasts", json={**body, "poll": {**body["poll"], "idempotency_key": key()}}, headers=ah)
    assert r.status_code == 403


def test_http_non_recipient_404(conn, make_user):
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    a, b = make_user(first="Аня"), make_user(first="Боря")
    poll, broadcast, _, _ = mk(conn, owner, [a["id"]])
    deliver(conn, broadcast["id"], a)
    c = client_of(conn)
    bh = headers(b["telegram_id"], "Боря", "Петров", "borya")
    assert c.get(f"/api/polls/{poll['id']}", headers=bh).status_code == 404
    assert c.post(f"/api/polls/{poll['id']}/vote", json={"option_ids": [1], "idempotency_key": key()}, headers=bh).status_code == 404


# ---------------------------------------------------------------- lifecycle, правка, кастомный срок (11.12)


def test_visibility_delete_and_mine(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"]])
    deliver(conn, b["id"], t["a"])
    assert [p["id"] for p in polls.mine(conn, t["a"])] == [poll["id"]]
    p2, changed = polls.set_visibility(conn, t["owner"], poll["id"], True, key())
    assert changed and p2["visibility"] == "hidden"
    assert polls.mine(conn, t["a"]) == []                       # скрыт из ленты участника
    polls.set_visibility(conn, t["owner"], poll["id"], False, key())
    assert [p["id"] for p in polls.mine(conn, t["a"])] == [poll["id"]]
    with pytest.raises(svc.ServiceError) as e:                  # не автор не может
        polls.set_visibility(conn, t["trainer"], poll["id"], True, key())
    assert e.value.code == "forbidden"
    p3, changed = polls.delete(conn, t["owner"], poll["id"], key())
    assert changed and p3["deleted_at"]
    assert polls.mine(conn, t["a"]) == []
    with pytest.raises(svc.ServiceError) as e:
        polls.readable(conn, t["a"], poll["id"])
    assert e.value.code == "not_found"
    assert polls.can_manage(conn, t["owner"], p3)               # менеджер видит удалённый


def test_update_locks_after_votes(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"]], options=[{"text": "Да"}, {"text": "Нет"}])
    deliver(conn, b["id"], t["a"])
    p2, changed, msg = polls.update(conn, t["owner"], poll["id"], poll["version"],
                                    {"question": "Новый вопрос", "options": [{"text": "А"}, {"text": "Б"}]}, key())
    assert changed and msg and p2["question"] == "Новый вопрос"
    assert [o["text"] for o in opts(conn, poll["id"])] == ["А", "Б"]
    polls.vote(conn, t["a"], poll["id"], [opts(conn, poll["id"])[0]["id"]], key())
    fresh = polls.get(conn, poll["id"])
    with pytest.raises(svc.ServiceError) as e:                  # варианты после голоса заблокированы
        polls.update(conn, t["owner"], poll["id"], fresh["version"], {"options": [{"text": "В"}]}, key())
    assert e.value.code == "has_votes"
    p3, changed, msg = polls.update(conn, t["owner"], poll["id"], fresh["version"], {"question": "Ещё вопрос"}, key())
    assert changed and msg and p3["question"] == "Ещё вопрос"
    with pytest.raises(svc.ServiceError) as e:                  # устаревшая версия
        polls.update(conn, t["owner"], poll["id"], 1, {"question": "x"}, key())
    assert e.value.code == "stale"


def test_custom_deadline(conn, team):
    t = team
    poll, _, _, _ = mk(conn, t["owner"], [t["a"]["id"]], deadline_value=90, deadline_unit="sec", now=at(THU, "09:00"))
    assert poll["deadline_min"] is None and poll["deadline_value"] == 90 and poll["deadline_unit"] == "sec"
    assert poll["deadline_at"] == (at(THU, "09:00") + timedelta(seconds=90)).isoformat(timespec="seconds")
    assert [p["id"] for p in polls.due(conn, at(THU, "09:02"))] == [poll["id"]]
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, t["owner"], [t["a"]["id"]], deadline_min=60, deadline_value=5, deadline_unit="min")
    assert e.value.code == "bad_deadline"
    with pytest.raises(svc.ServiceError) as e:
        mk(conn, t["owner"], [t["a"]["id"]], deadline_value=5, deadline_unit="week")
    assert e.value.code == "bad_deadline"


# ---------------------------------------------------------------- награды викторины (11.12)


def test_quiz_rewards_money_and_lp(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"], t["b"]["id"]],
                       options=[{"text": "Верно", "correct": True}, {"text": "Неверно"}], quiz=True,
                       reward_type="money", reward_amount=100, penalty_type="lp", penalty_amount=20)
    deliver(conn, b["id"], t["a"])
    deliver(conn, b["id"], t["b"])
    o = opts(conn, poll["id"])
    polls.vote(conn, t["a"], poll["id"], [o[0]["id"]], key())    # правильно
    conn.execute("UPDATE users SET lp_total = 50 WHERE id = ?", (t["b"]["id"],))
    polls.vote(conn, t["b"], poll["id"], [o[1]["id"]], key())    # неправильно
    closed, changed = polls.close(conn, t["owner"], poll["id"], key())
    assert changed
    notices = polls.settle_rewards(conn, closed)
    bonus = conn.execute("SELECT * FROM financial_transactions WHERE user_id = ? AND type = 'bonus'", (t["a"]["id"],)).fetchone()
    assert bonus and bonus["amount"] == 100
    assert svc.get_user(conn, t["b"]["id"])["lp_total"] == 30    # вычет 20 LP из бонусных
    assert {n["kind"] for n in notices} == {"bonus", "lp_deduct"}
    polls.settle_rewards(conn, closed)                          # идемпотентность
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ? AND type = 'bonus'",
                        (t["a"]["id"],)).fetchone()[0] == 1
    assert svc.get_user(conn, t["b"]["id"])["lp_total"] == 30


def test_quiz_prize_no_money(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"]], options=[{"text": "Да", "correct": True}, {"text": "Нет"}],
                       quiz=True, reward_type="prize", reward_text="Кофе")
    deliver(conn, b["id"], t["a"])
    polls.vote(conn, t["a"], poll["id"], [opts(conn, poll["id"])[0]["id"]], key())
    closed, _ = polls.close(conn, t["owner"], poll["id"], key())
    notices = polls.settle_rewards(conn, closed)
    assert notices and notices[0]["kind"] == "prize" and notices[0]["text"] == "Кофе"
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ?", (t["a"]["id"],)).fetchone()[0] == 0


def test_quiz_money_penalty_owner_only(conn, team):
    t = team
    # денежный штраф (вычет) проводит только владелец: тренер-автор без права money — пропуск, закрытие не падает
    poll, b, _, _ = mk(conn, t["trainer"], [t["a"]["id"]], options=[{"text": "Да", "correct": True}, {"text": "Нет"}],
                       quiz=True, penalty_type="money", penalty_amount=100)
    deliver(conn, b["id"], t["a"])
    polls.vote(conn, t["a"], poll["id"], [opts(conn, poll["id"])[1]["id"]], key())   # неправильно
    closed, _ = polls.close(conn, t["trainer"], poll["id"], key())
    notices = polls.settle_rewards(conn, closed)
    assert notices == []
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE user_id = ?", (t["a"]["id"],)).fetchone()[0] == 0


# ---------------------------------------------------------------- не проголосовавшие + напоминание (11.12)


def test_non_voters_only_manager(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"], t["b"]["id"]])
    deliver(conn, b["id"], t["a"])
    deliver(conn, b["id"], t["b"])
    polls.vote(conn, t["a"], poll["id"], [opts(conn, poll["id"])[0]["id"]], key())
    assert [n["user_id"] for n in polls.non_voters(conn, poll)] == [t["b"]["id"]]
    v = polls.view(conn, poll, t["owner"])
    assert v["results"]["non_voters"][0]["user_id"] == t["b"]["id"]
    va = polls.view(conn, poll, t["a"])
    assert "non_voters" not in (va["results"] or {})            # участнику не видно


def test_poll_remind(conn, team):
    t = team
    poll, b, _, _ = mk(conn, t["owner"], [t["a"]["id"], t["b"]["id"]])
    deliver(conn, b["id"], t["a"])
    deliver(conn, b["id"], t["b"])
    polls.vote(conn, t["a"], poll["id"], [opts(conn, poll["id"])[0]["id"]], key())
    n = FakeNotifier(conn)
    sent = run(n.poll_remind(poll, b, None))
    assert sent == 1                                            # только не проголосовавший b
    assert conn.execute("SELECT reminders FROM broadcast_deliveries WHERE broadcast_id = ? AND user_id = ?",
                        (b["id"], t["b"]["id"])).fetchone()["reminders"] == 1
    assert conn.execute("SELECT reminders FROM broadcast_deliveries WHERE broadcast_id = ? AND user_id = ?",
                        (b["id"], t["a"]["id"])).fetchone()["reminders"] == 0


# ---------------------------------------------------------------- правка/удаление отправленных рассылок (11.12)


def test_broadcast_edit_delete_sent(conn, team):
    from app import broadcasts
    t = team
    row, _ = svc.create_broadcast(conn, t["owner"], [], "<b>Привет</b>", True, None, [t["a"]["id"]])
    deliver(conn, row["id"], t["a"])
    upd, changed = broadcasts.edit_sent(conn, t["owner"], row["id"], "<b>Пока</b>", None, "photo", key())
    assert changed and upd["edited_at"] and "Пока" in upd["html"]
    # медиа: добавить/заменить/убрать
    upd, _ = broadcasts.edit_sent(conn, t["owner"], row["id"], "<b>С фото</b>", "file-1", "photo", key())
    assert upd["media_file_id"] == "file-1" and upd["media_kind"] == "photo"
    upd, _ = broadcasts.edit_sent(conn, t["owner"], row["id"], "<b>Видео</b>", "file-2", "video", key())
    assert upd["media_file_id"] == "file-2" and upd["media_kind"] == "video"
    upd, _ = broadcasts.edit_sent(conn, t["owner"], row["id"], "<b>Без фото</b>", None, "photo", key())
    assert upd["media_file_id"] is None
    with pytest.raises(svc.ServiceError) as e:
        broadcasts.edit_sent(conn, t["owner"], row["id"], "x", "f", "audio", key())
    assert e.value.code == "bad_media"
    with pytest.raises(svc.ServiceError) as e:
        broadcasts.edit_sent(conn, t["trainer"], row["id"], "<b>x</b>", None, "photo", key())
    assert e.value.code == "forbidden"
    upd2, changed = broadcasts.delete_sent(conn, t["owner"], row["id"], key())
    assert changed and upd2["deleted_at"]


def test_edit_broadcast_media_and_text(conn, team):
    """notify.edit_broadcast: текст → edit_message_text, медиа → edit_message_media; убрать фото у
    фото-сообщения правкой нельзя → failed (не роняет)."""
    from app import broadcasts

    class RecBot:
        def __init__(self):
            self.calls = []
            self.fail_text = False

        async def edit_message_text(self, **kw):
            if self.fail_text:
                raise RuntimeError("message is not a text message")
            self.calls.append(("text", kw))

        async def edit_message_media(self, **kw):
            self.calls.append(("media", kw))

        async def edit_message_caption(self, **kw):
            self.calls.append(("caption", kw))

    t = team
    row, _ = svc.create_broadcast(conn, t["owner"], [], "<b>Привет</b>", True, None, [t["a"]["id"]])
    deliver(conn, row["id"], t["a"])
    conn.execute("UPDATE broadcast_deliveries SET message_id = 111 WHERE broadcast_id = ? AND user_id = ?",
                 (row["id"], t["a"]["id"]))
    n = Notifier(None, conn)
    n.bot = RecBot()
    res = run(n.edit_broadcast(row["id"], "Новый текст", None, "photo", None))
    assert res == {"edited": 1, "failed": 0} and n.bot.calls[0][0] == "text"
    n.bot.calls.clear()
    res = run(n.edit_broadcast(row["id"], "С фото", "file-1", "photo", None))
    assert res["edited"] == 1 and n.bot.calls[0][0] == "media"
    # убрать фото у фото-сообщения: edit_message_text падает → failed
    n.bot.fail_text = True
    res = run(n.edit_broadcast(row["id"], "Без фото", None, "photo", None))
    assert res == {"edited": 0, "failed": 1}


def test_read_at_only_via_ack_or_reply(conn, team):
    """Прочтение фиксируется только кнопкой «Ознакомился» или ответом; Telegram не сообщает об открытии чата."""
    from app import broadcasts
    t = team
    row, _ = svc.create_broadcast(conn, t["owner"], [], "<b>Привет</b>", True, None, [t["a"]["id"]], require_ack=True)
    deliver(conn, row["id"], t["a"])
    assert svc.broadcast_deliveries(conn, row["id"])[0]["read_at"] is None   # просто доставлено — не прочитано
    svc.acknowledge(conn, row["id"], t["a"]["telegram_id"])
    assert svc.broadcast_deliveries(conn, row["id"])[0]["read_at"] is not None
    # ответ тоже фиксирует прочтение
    row2, _ = svc.create_broadcast(conn, t["owner"], [], "<b>Вопрос</b>", True, None, [t["b"]["id"]], allow_reply=True)
    deliver(conn, row2["id"], t["b"])
    broadcasts.add_reply(conn, row2["id"], t["b"], "ответ", [])
    assert svc.broadcast_deliveries(conn, row2["id"])[0]["read_at"] is not None


def test_receipts_window_and_recipients(conn, team):
    t = team
    row, _ = svc.create_broadcast(conn, t["owner"], [], "<b>Привет</b>", True, None, [t["a"]["id"], t["b"]["id"]])
    deliver(conn, row["id"], t["a"])
    deliver(conn, row["id"], t["b"], delivered=False)
    client = client_of(conn)
    h = headers(999, "Саня", "Владелец", "boss")
    r = client.get(f"/api/admin/broadcasts/{row['id']}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 2                              # видно всех получателей
    assert body["window"]["can_delete"] and body["window"]["can_edit"]
    assert body["window"]["delete_until"]


def test_migration_counter():
    c = connect(":memory:")
    assert c.execute("PRAGMA user_version").fetchone()[0] == 101
    c.close()
