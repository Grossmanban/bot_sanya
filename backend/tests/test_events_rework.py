"""10.12: события — участие само со старта, время и темп результата, «Для кого», напоминания и «Колесо удачи»."""

import dataclasses
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import events, jobs, notify
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import now_local

from .test_api import headers, key
from .test_features import THU, FakeNotifier, at, run
from .test_lifecycle import team  # noqa: F401 — the fixture: the owner, two networks, a trainer, people
from .test_violations import person


class Bot(FakeNotifier):
    """Remembers the buttons too — the messages about an event carry the one opening it."""

    def __init__(self, conn):
        super().__init__(conn)
        self.buttons: list[tuple[int, str, object]] = []

    async def send(self, chat_id, text, markup=None, force=False, silent=False):
        self.buttons.append((chat_id, text, markup))
        return await super().send(chat_id, text, markup, force, silent)

    async def _deliver(self, chat_id, body, media, markup, kind="photo"):  # the prize photo carries the text
        self.buttons.append((chat_id, body, markup))
        return await super()._deliver(chat_id, body, media, markup, kind)


@pytest.fixture
def https(monkeypatch):
    monkeypatch.setattr(notify, "settings", dataclasses.replace(notify.settings, webapp_url="https://app.example/?v=2"))


@pytest.fixture
def client(conn):
    return TestClient(create_app(conn, Notifier(None, conn)))


def event(conn, actor, **kw):
    base = dict(title="Гонка", mode="first_to_reach", target=30, starts_at=at(THU, "10:00"), ends_at=at(THU, "18:00"),
                key=svc.new_key())
    return events.create(conn, actor, **{**base, **kw})


def wheel(conn, actor, **kw):
    return event(conn, actor, **{"title": "Колесо", "mode": "raffle", "target": 20, **kw})


def confirm(conn, actor, user, ev, value, moment):
    entry, _ = events.submit(conn, user, ev["id"], value, "p", svc.new_key(), now=moment)
    events.review(conn, actor, entry["id"], True, None, svc.new_key(), now=moment)
    return entry


def over(conn, moment=None):
    """The scheduler closes the day's events: the timer and the buffer are over."""
    return events.finish_due(conn, moment or at(THU, "19:00"))


def state(conn, ev, now):
    return events.view(conn, events.get(conn, ev["id"]), now=now)["raffle"]


def resting(conn, *users):
    conn.executemany("UPDATE users SET work_status = 'not_working' WHERE id = ?", [(u["id"],) for u in users])


def working(conn, *users):
    conn.executemany("UPDATE users SET work_status = 'working' WHERE id = ?", [(u["id"],) for u in users])


def the_team(conn, make_user, n=3):
    """The owner (who doesn't take part himself) and n working people."""
    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")
    resting(conn, owner)
    return [svc.get_user(conn, owner["id"])], [make_user(first=name) for name in ("Аня", "Боря", "Вика")[:n]]


def link_of(markup, ev):
    return markup.inline_keyboard[0][0].web_app.url.endswith(f"open=event&id={ev['id']}")


# ---------------------------------------------------------------- participation by itself


def test_everyone_who_may_take_part_joins_when_the_event_starts(conn, make_user):
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    resting(conn, borya)
    ev = event(conn, owner)
    # before the start nobody is in, at the start — everyone who may take part and is working
    assert events.sync_participants(conn, at(THU, "09:59")) == [] and events.participants(conn, ev["id"]) == []
    assert events.sync_participants(conn, at(THU, "10:00")) == [ev["id"]]
    board = events.view(conn, ev, now=at(THU, "10:00"))["leaderboard"]
    assert [(r["name"].split()[1], r["has_result"], r["score"], r["place"]) for r in board] == [("Аня", False, 0, 1)]
    # the next step changes nothing — a person is taken in once
    assert events.sync_participants(conn, at(THU, "10:00") + timedelta(seconds=30)) == []
    # Боря switched to «Работаю» while the event runs — he joins at the next step
    working(conn, borya)
    assert events.sync_participants(conn, at(THU, "12:00")) == [ev["id"]]
    me = events.view(conn, ev, anya, at(THU, "12:00"))
    assert me["participants"] == 2 and me["with_result"] == 0 and me["my"]["participating"]
    assert me["my"]["joined_at"] == "2026-10-15T10:00:00+03:00" and me["my"]["elapsed_min"] == 120
    # a finished event takes nobody in
    over(conn)
    working(conn, make_user(first="Оля"))
    assert events.sync_participants(conn, at(THU, "19:01")) == []


def test_the_scheduler_takes_people_in(conn, make_user):
    (owner,), (anya,) = the_team(conn, make_user, 1)
    ev = event(conn, owner)
    n = FakeNotifier(conn)
    assert "event_participants" not in run(jobs.tick(conn, n, at(THU, "09:59")))
    assert "event_participants" in run(jobs.tick(conn, n, at(THU, "10:00")))
    assert not [name for name in run(jobs.tick(conn, n, at(THU, "10:00") + timedelta(seconds=30)))
                if name.startswith("event_participants")]


def test_an_event_takes_in_only_its_own_people(conn, team):
    t = team
    north = event(conn, t["trainer"], network_id=t["north"]["id"])
    chosen = event(conn, t["owner"], audience=[t["a"]["id"], t["b"]["id"]])
    assert sorted(events.sync_participants(conn, at(THU, "10:00"))) == sorted([north["id"], chosen["id"]])

    def took(ev):
        return {p["user_id"] for p in events.participants(conn, ev["id"])}

    assert took(north) == {t["trainer"]["id"], t["a"]["id"], t["b"]["id"]}
    assert took(chosen) == {t["a"]["id"], t["b"]["id"]}


# ---------------------------------------------------------------- for whom the event is


def test_an_event_for_chosen_people_is_seen_by_them_and_their_manager(conn, team, make_user):
    t = team
    outsider = person(conn, make_user, "Гоша", t["north"]["id"])  # of the same network, not chosen
    ev = event(conn, t["trainer"], audience=[t["a"]["id"], t["b"]["id"]])
    now = at(THU, "11:00")
    assert [e["id"] for e in events.visible(conn, t["a"], now)] == [ev["id"]]
    assert events.visible(conn, outsider, now) == [] and events.visible(conn, t["other"], now) == []
    assert [e["id"] for e in events.visible(conn, t["trainer"], now)] == [ev["id"]]  # the maker
    assert [e["id"] for e in events.visible(conn, t["owner"], now)] == [ev["id"]]
    assert events.readable(conn, t["a"], ev["id"])["id"] == ev["id"]
    assert events.readable(conn, t["trainer"], ev["id"])["id"] == ev["id"]
    with pytest.raises(svc.ServiceError) as e:
        events.readable(conn, outsider, ev["id"])
    assert e.value.status == 404
    with pytest.raises(svc.ServiceError) as e:  # and can't send a result either
        events.submit(conn, outsider, ev["id"], 30, "p", svc.new_key(), now=now)
    assert e.value.code == "not_found"
    # rights: the maker edits it, the other network's trainer doesn't
    fresh = events.get(conn, ev["id"])
    with pytest.raises(svc.ServiceError) as e:
        events.update(conn, t["other"], ev["id"], fresh["version"], {"title": "Чужое"}, svc.new_key(), now=at(THU, "09:00"))
    assert e.value.status == 403
    assert events.update(conn, t["trainer"], ev["id"], fresh["version"], {"title": "Для двоих"}, svc.new_key(),
                         now=at(THU, "09:00")).changed == ["title"]
    # the view says for whom the event is
    view = events.view(conn, events.get(conn, ev["id"]), t["a"], now)
    assert view["audience"] == {"kind": "people", "count": 2}
    north = event(conn, t["trainer"], network_id=t["north"]["id"])
    assert events.view(conn, north, t["a"], now)["audience"] == {"kind": "network", "count": 0}
    assert events.view(conn, event(conn, t["owner"]), t["a"], now)["audience"] == {"kind": "all", "count": 0}


def test_chosen_people_are_only_those_the_maker_manages(conn, team, make_user):
    t = team
    south_person = person(conn, make_user, "Юра", t["south"]["id"])
    with pytest.raises(svc.ServiceError) as e:  # a trainer chooses among their own people only
        event(conn, t["trainer"], audience=[t["a"]["id"], south_person["id"]])
    assert e.value.status == 403
    with pytest.raises(svc.ServiceError) as e:  # either a network or chosen people
        event(conn, t["trainer"], network_id=t["north"]["id"], audience=[t["a"]["id"]])
    assert e.value.code == "bad_audience"
    with pytest.raises(svc.ServiceError) as e:
        event(conn, t["trainer"], audience=[10 ** 6])
    assert e.value.status == 404
    with pytest.raises(svc.ServiceError) as e:
        event(conn, t["trainer"], audience=["a"])
    assert e.value.code == "bad_audience"
    # the owner chooses anyone, a person taken twice counts once
    ev = event(conn, t["owner"], audience=[t["a"]["id"], south_person["id"], t["a"]["id"]])
    assert events.audience_ids(ev) == [t["a"]["id"], south_person["id"]]
    assert events.audience_ids(event(conn, t["owner"])) == []


def test_an_event_for_chosen_people_is_announced_to_them_alone(conn, team, https):
    t = team
    ev = event(conn, t["owner"], audience=[t["a"]["id"], t["b"]["id"]])
    n = Bot(conn)
    run(n.event_created(ev))
    assert {chat for chat, _, _ in n.buttons} == {t["a"]["telegram_id"], t["b"]["telegram_id"]}
    assert all("Событие для выбранного круга" in text and link_of(markup, ev) for _, text, markup in n.buttons)


def test_app_link_opens_the_event(https):
    assert notify.app_link(open="event", id=7) == "https://app.example/?v=2&open=event&id=7"


# ---------------------------------------------------------------- time and pace


def test_a_result_carries_its_time_and_pace(conn, make_user):
    (owner,), (anya, borya, vika) = the_team(conn, make_user)
    ev = event(conn, owner, mode="accumulative", target=None)
    events.sync_participants(conn, at(THU, "10:00"))
    morning = events.view(conn, ev, anya, at(THU, "11:12"))["my"]
    assert morning["participating"] and morning["elapsed_min"] == 72 and morning["pace"] is None
    first, _ = events.submit(conn, anya, ev["id"], 24, "p", svc.new_key(), now=at(THU, "12:00"))
    assert first["submitted_at"] == "2026-10-15T12:00:00+03:00"
    events.review(conn, owner, first["id"], True, None, svc.new_key(), now=at(THU, "12:05"))
    me = events.view(conn, events.get(conn, ev["id"]), anya, at(THU, "13:00"))["my"]
    assert (me["elapsed_min"], me["pace"], me["has_result"]) == (180, 12.0, True)  # «Вы в событии 3 ч · 12 шт./час»
    assert (me["entries"][0]["elapsed_min"], me["entries"][0]["pace"]) == (120, 12.0)  # 24 pieces in 2 hours
    row = events.leaderboard(conn, events.get(conn, ev["id"]))[0]
    assert (row["user_id"], row["score"], row["elapsed_min"], row["pace"]) == (anya["id"], 24, 120, 12.0)
    # a result right after the start isn't «three hundred an hour»: the pace counts from at least five minutes
    quick = confirm(conn, owner, borya, ev, 10, at(THU, "10:02"))
    row = next(r for r in events.leaderboard(conn, events.get(conn, ev["id"])) if r["user_id"] == borya["id"])
    assert (row["elapsed_min"], row["pace"]) == (2, 120.0)
    assert events.get_entry(conn, quick["id"])["status"] == "confirmed"
    # a result under review isn't counted yet
    later, _ = events.submit(conn, anya, ev["id"], 6, "p", svc.new_key(), now=at(THU, "14:00"))
    assert later["status"] == "pending_review"
    row = events.leaderboard(conn, events.get(conn, ev["id"]))[0]
    assert (row["score"], row["pace"]) == (30, 12.0)
    # after the finish the time in the event stops at its end
    over(conn)
    assert events.view(conn, events.get(conn, ev["id"]), anya, at(THU, "20:00"))["my"]["elapsed_min"] == 480


def test_the_summary_names_the_best_pace_and_the_fastest(conn, make_user):
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    # the race: Аня sent 31 pieces in an hour and a half, Боря 30 pieces in three hours; the manager confirmed
    # Боря first — he is the first winner, but «быстрее всех» is Аня: the time counts to the submission
    ev = event(conn, owner, max_winners=2)
    events.sync_participants(conn, at(THU, "10:00"))
    first, _ = events.submit(conn, anya, ev["id"], 31, "p", svc.new_key(), now=at(THU, "11:30"))
    assert events.view(conn, events.get(conn, ev["id"]), anya, at(THU, "12:00"))["summary"] is None  # nothing yet
    second, _ = events.submit(conn, borya, ev["id"], 30, "p", svc.new_key(), now=at(THU, "13:00"))
    events.review(conn, owner, second["id"], True, None, svc.new_key(), now=at(THU, "14:05"))
    events.review(conn, owner, first["id"], True, None, svc.new_key(), now=at(THU, "14:10"))
    view = events.view(conn, events.get(conn, ev["id"]), anya, at(THU, "14:15"))
    assert [r["name"].split()[1] for r in view["leaderboard"] if r["winner"]] == ["Боря", "Аня"]  # confirmed in order
    assert view["summary"]["took_part"] == 2 and view["summary"]["participants"] == 2
    assert view["summary"]["best_pace"] == {"user_id": anya["id"], "name": "Петров Аня", "short_name": "Аня П.",
                                            "pace": 20.7}
    assert view["summary"]["fastest"] == {"user_id": anya["id"], "name": "Петров Аня", "short_name": "Аня П.", "minutes": 90}
    # «кто больше»: only the pace, there is no first to the goal
    total = event(conn, owner, mode="accumulative", target=None, title="Кто больше")
    events.sync_participants(conn, at(THU, "10:00"))
    confirm(conn, owner, anya, total, 40, at(THU, "12:00"))
    over(conn)
    summary = events.view(conn, events.get(conn, total["id"]))["summary"]
    assert summary["fastest"] is None and summary["best_pace"]["pace"] == 20.0 and summary["took_part"] == 1


# ---------------------------------------------------------------- reminders


def test_half_an_hour_before_the_start_the_event_is_announced_once(conn, make_user, https):
    (owner,), (anya, resting_one) = the_team(conn, make_user, 2)
    resting(conn, resting_one)
    ev = event(conn, owner, prize="Наушники", prize_type="Подарок")
    n = Bot(conn)
    assert "event_start_soon" not in run(jobs.tick(conn, n, at(THU, "09:29")))
    assert "event_start_soon" in run(jobs.tick(conn, n, at(THU, "09:30")))
    assert "event_start_soon" not in run(jobs.tick(conn, n, at(THU, "09:31")))  # once
    sent = [(chat, text, markup) for chat, text, markup in n.buttons if "стартует" in text]
    assert [chat for chat, _, _ in sent] == [anya["telegram_id"]]
    assert "Сегодня в 10:00 стартует" in sent[0][1] and "Гонка до 30\u00a0шт." in sent[0][1] and "Наушники" in sent[0][1]
    assert link_of(sent[0][2], ev)
    # the start moved — the reminder comes again half an hour before the new time
    fresh = events.get(conn, ev["id"])
    events.update(conn, owner, ev["id"], fresh["version"], {"starts_at": at(THU, "14:00"), "ends_at": at(THU, "20:00")},
                  svc.new_key(), now=at(THU, "09:31"))
    assert "event_start_soon" in run(jobs.tick(conn, n, at(THU, "13:30")))
    assert any("Сегодня в 14:00 стартует" in text for _, text, _ in n.buttons)


def test_quarter_of_an_hour_before_the_finish_those_without_a_result_are_reminded(conn, make_user, https):
    (owner,), (anya, borya, late) = the_team(conn, make_user)
    resting(conn, late)
    ev = event(conn, owner, mode="accumulative", target=None)
    events.sync_participants(conn, at(THU, "10:00"))
    confirm(conn, owner, anya, ev, 10, at(THU, "12:00"))
    n = Bot(conn)
    assert "event_ends_soon" not in run(jobs.tick(conn, n, at(THU, "17:44")))
    assert "event_ends_soon" in run(jobs.tick(conn, n, at(THU, "17:46")))
    sent = [(chat, text, markup) for chat, text, markup in n.buttons if "Осталось" in text]
    assert [chat for chat, _, _ in sent] == [borya["telegram_id"]]  # not the one with a result, not the one resting
    assert "Осталось 14\u00a0минут" in sent[0][1] and sent[0][2].inline_keyboard[0][0].text == "🏁 Отправить результат"
    assert link_of(sent[0][2], ev)
    assert "event_ends_soon" not in run(jobs.tick(conn, n, at(THU, "17:50")))  # once
    # someone who switched to «Работаю» late is told the true time left
    working(conn, late)
    events.sync_participants(conn, at(THU, "17:50"))
    assert "event_ends_soon" in run(jobs.tick(conn, n, at(THU, "17:51")))
    sent = [(chat, text, markup) for chat, text, markup in n.buttons if "Осталось" in text]
    assert len(sent) == 2 and sent[1][0] == late["telegram_id"] and "Осталось 9\u00a0минут" in sent[1][1]


# ---------------------------------------------------------------- the wheel of fortune


def test_the_wheel_takes_those_who_reached_the_threshold(conn, make_user, https):
    (owner,), (anya, borya, vika) = the_team(conn, make_user)
    ev = wheel(conn, owner, prize="Наушники", prize_type="Подарок")
    assert events.rule(ev) == "Колесо удачи: порог 20\u00a0шт." and "попадают в колесо" in events.how_to_win(ev)
    events.sync_participants(conn, at(THU, "10:00"))
    with pytest.raises(svc.ServiceError) as e:
        events.submit(conn, anya, ev["id"], 19, "p", svc.new_key(), now=at(THU, "12:00"))
    assert e.value.code == "below_target" and "Порог колеса — 20 шт." in e.value.message
    entry, _ = events.submit(conn, anya, ev["id"], 20, "p", svc.new_key(), now=at(THU, "12:00"))
    assert not events.view(conn, ev, anya, at(THU, "12:01"))["my"]["in_raffle"]  # not until it is confirmed
    result = events.review(conn, owner, entry["id"], True, None, svc.new_key(), now=at(THU, "12:05"))
    fresh = events.get(conn, ev["id"])
    me = events.view(conn, fresh, anya, at(THU, "12:06"))["my"]
    assert me["in_raffle"] and not me["can_submit"] and not me["winner"]
    with pytest.raises(svc.ServiceError) as e:  # one place in the wheel is enough
        events.submit(conn, anya, ev["id"], 25, "p", svc.new_key(), now=at(THU, "12:07"))
    assert e.value.code == "already_in_raffle"
    confirm(conn, owner, borya, ev, 25, at(THU, "13:00"))
    low, _ = events.submit(conn, vika, ev["id"], 20, "p", svc.new_key(), now=at(THU, "13:30"))
    events.review(conn, owner, low["id"], False, "Скрин не тот", svc.new_key(), now=at(THU, "13:35"))
    fresh = events.get(conn, ev["id"])
    assert events.wheel_ids(conn, fresh) == sorted([anya["id"], borya["id"]])
    board = events.view(conn, fresh, now=at(THU, "14:00"))["leaderboard"]
    assert [r["name"].split()[1] for r in board if r["in_raffle"]] == ["Аня", "Боря"]  # by who reached it first
    r = state(conn, ev, at(THU, "14:00"))
    assert r["state"] == "entries" and r["wheel"] == 2 and not r["can_invite"] and not r["can_spin"]
    assert "Заявки ещё принимаются" in r["why"]
    # the person learns they are in the wheel
    n = Bot(conn)
    run(n.event_reviewed(result, owner))
    assert "Вы в колесе удачи события" in n.buttons[-1][1] and link_of(n.buttons[-1][2], fresh)


def test_the_people_are_called_up_and_the_wheel_is_turned_and_turned_again(conn, make_user, https):
    (owner,), people = the_team(conn, make_user)
    ids = {u["id"] for u in people}
    ev = wheel(conn, owner)
    for i, u in enumerate(people):
        confirm(conn, owner, u, ev, 20 + i, at(THU, "12:00") + timedelta(minutes=30 * i))
    over(conn)
    t = at(THU, "20:00")
    r = state(conn, ev, t)
    assert r["state"] == "ready" and r["can_invite"] and not r["can_spin"] and r["winner"] is None
    with pytest.raises(svc.ServiceError) as e:  # nobody was called — nobody would see the wheel
        events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t)
    assert e.value.code == "not_invited"
    n = Bot(conn)
    called, called_people, changed = events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    assert changed and {u["id"] for u in called_people} == ids
    run(n.event_raffle_invite(called, called_people))
    sent = [(chat, markup) for chat, text, markup in n.buttons if "Розыгрыш прямо сейчас" in text]
    assert {chat for chat, _ in sent} == {u["telegram_id"] for u in people}
    assert all(m.inline_keyboard[0][0].text == "🎡 Смотреть розыгрыш" and link_of(m, ev) for _, m in sent)
    r = state(conn, ev, t)
    assert r["state"] == "invited" and r["why"] == "Людей позвали — крутите, когда соберутся"
    assert r["can_spin"] and not r["can_invite"] and r["raffle_at"] is None
    # the turn: eight seconds on every screen alike
    _, spin, changed = events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t + timedelta(seconds=1))
    assert changed and spin["spin"] == 1 and spin["spun_by"] == owner["telegram_id"] and spin["winner_id"] in ids
    r = state(conn, ev, t + timedelta(seconds=3))
    assert r["state"] == "spinning" and r["spins"] == 1 and not r["can_spin"] and r["winner"]["user_id"] == spin["winner_id"]
    # while the wheel turns its winner is a secret: no crown on the board, no line in the history
    assert r["history"] == [] and r["prize_paid"] is False and r["prize_amount"] is None
    mid = events.view(conn, events.get(conn, ev["id"]), svc.get_user(conn, spin["winner_id"]), now=t + timedelta(seconds=3))
    assert not any(row["winner"] for row in mid["leaderboard"]) and mid["winners_count"] == 0
    assert mid["my"]["winner"] is False and mid["summary"] is not None
    assert r["spun_at"] == "2026-10-15T20:00:01+03:00" and r["spin_ends_at"] == "2026-10-15T20:00:09+03:00"
    with pytest.raises(svc.ServiceError) as e:  # nobody starts a second turn while the wheel is turning
        events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t + timedelta(seconds=3))
    assert e.value.code == "spinning"
    r = state(conn, ev, t + timedelta(seconds=9))
    assert r["state"] == "done" and r["can_spin"] and r["spins"] == 1 and [h["spin"] for h in r["history"]] == [1]
    view = events.view(conn, events.get(conn, ev["id"]), now=t + timedelta(seconds=9))
    assert [row["user_id"] for row in view["leaderboard"] if row["winner"]] == [spin["winner_id"]]
    assert view["winners_count"] == 1
    assert view["summary"]["fastest"]["minutes"] == 120  # Аня confirmed the threshold at noon
    # a re-spin leaves the former winner out — a new person; the history keeps both
    _, again, changed = events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t + timedelta(seconds=10))
    assert changed and again["winner_id"] in ids - {spin["winner_id"]}
    r = state(conn, ev, t + timedelta(seconds=20))
    assert [(h["spin"], h["user_id"], h["by_hand"]) for h in r["history"]] == [
        (1, spin["winner_id"], True), (2, again["winner_id"], True)]
    assert r["winner"]["user_id"] == again["winner_id"] and r["spins"] == 2
    # the same request repeated (a retry) doesn't turn the wheel twice
    k = key()
    _, third, changed = events.raffle_spin(conn, owner, ev["id"], True, k, now=t + timedelta(seconds=22))
    assert changed and third["spin"] == 3
    repeated = events.raffle_spin(conn, owner, ev["id"], True, k, now=t + timedelta(seconds=23))
    assert not repeated[2] and repeated[1]["spin"] == 3 and repeated[0]["raffle_spin"] == 3
    # the people aren't called twice within ten minutes
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t + timedelta(minutes=5))
    assert e.value.code == "already_invited" and state(conn, ev, t + timedelta(minutes=5))["can_invite"] is False
    _, _, changed = events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t + timedelta(minutes=10))
    assert changed


def test_the_winners_bonus_is_paid_once_and_goes_to_the_finance_journal(conn, make_user):
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    ids = {anya["id"], borya["id"]}
    ev = wheel(conn, owner)
    for u in (anya, borya):
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    over(conn)
    t = at(THU, "20:00")
    events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    _, spin, _ = events.raffle_spin(conn, owner, ev["id"], False, key(), now=t + timedelta(seconds=1))
    winner_id, other_id = spin["winner_id"], next(iter(ids - {spin["winner_id"]}))
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, owner, ev["id"], 0, key())
    assert e.value.code == "bad_amount"
    first_key = key()
    result = events.raffle_bonus(conn, owner, ev["id"], 1500, first_key)
    assert result["changed"] and result["tx"]["type"] == "bonus" and result["tx"]["status"] == "active"
    assert (result["tx"]["user_id"], result["tx"]["amount"]) == (winner_id, 1500)
    assert result["tx"]["reason"] == "Победа в колесе удачи — событие «Колесо»"
    r = state(conn, ev, t + timedelta(seconds=10))
    assert r["prize_paid"] is True and r["prize_amount"] == 1500
    # the same request repeated (a slip, a retry) — quietly, without a second bonus
    again = events.raffle_bonus(conn, owner, ev["id"], 1500, first_key)
    assert not again["changed"] and again["tx"]["id"] == result["tx"]["id"]
    # another request with another sum — the person has already been paid for this event
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, owner, ev["id"], 9999, key())
    assert e.value.code == "already_paid"
    # the wheel came onto the other person: while it turns, the former winner's bonus isn't passed off as theirs
    _, second, _ = events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t + timedelta(seconds=12))
    assert second["winner_id"] == other_id
    r = state(conn, ev, t + timedelta(seconds=14))
    assert r["state"] == "spinning" and r["winner"]["user_id"] == other_id
    assert r["prize_paid"] is False and r["prize_amount"] is None and [h["spin"] for h in r["history"]] == [1]
    r = state(conn, ev, t + timedelta(seconds=21))
    assert r["prize_paid"] is False and r["prize_amount"] is None and [h["spin"] for h in r["history"]] == [1, 2]
    events.raffle_bonus(conn, owner, ev["id"], 1500, key())
    # the wheel came back onto the first one (everybody has won — the wheel takes everyone) — paid already
    third = second
    for i in range(30):  # two people in the wheel: it lands on the first one within a few turns
        third = events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(),
                                   now=t + timedelta(seconds=24 + 12 * i))[1]
        if third["winner_id"] == winner_id:
            break
    assert third["winner_id"] == winner_id
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, owner, ev["id"], 100, key())
    assert e.value.code == "already_paid"
    assert conn.execute("SELECT COUNT(*) FROM event_prizes WHERE event_id = ?", (ev["id"],)).fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM financial_transactions WHERE type = 'bonus'").fetchone()[0] == 2
    # a person without the right to pay — refused, nothing is remembered
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, anya, ev["id"], 100, key())
    assert e.value.status == 403
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, owner, ev["id"], 10 ** 9, key())
    assert e.value.code == "bad_amount"


def test_the_wheel_spins_by_itself_when_the_timer_ends(conn, make_user):
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    ids = {anya["id"], borya["id"]}
    ev = wheel(conn, owner, raffle_auto_min=5)
    for u in (anya, borya):
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    over(conn)
    t = at(THU, "20:00")
    called, people, _ = events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    assert called["raffle_at"] == "2026-10-15T20:05:00+03:00"
    r = state(conn, ev, t)
    assert r["state"] == "invited" and r["auto_min"] == 5 and r["raffle_at"] == "2026-10-15T20:05:00+03:00"
    assert events.raffle_due(conn, t + timedelta(minutes=4)) == []
    n = FakeNotifier(conn)
    assert "event_raffle" in run(jobs.tick(conn, n, t + timedelta(minutes=5)))
    fresh = events.get(conn, ev["id"])
    assert fresh["raffle_spin"] == 1 and fresh["raffle_at"] is None and fresh["raffle_winner_id"] in ids
    assert events.last_spin(conn, ev["id"])["spun_by"] is None
    r = state(conn, ev, t + timedelta(minutes=5, seconds=9))
    assert r["state"] == "done" and r["history"][0]["by_hand"] is False
    winner = svc.get_user(conn, fresh["raffle_winner_id"])
    assert any(chat == winner["telegram_id"] and "Колесо удачи выбрало вас" in text for chat, text in n.sent)
    assert "event_raffle" not in run(jobs.tick(conn, n, t + timedelta(minutes=6)))  # once
    # a new call after the wheel has turned doesn't set the timer again — the re-spin waits for the hand
    called, _, _ = events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t + timedelta(minutes=11))
    assert called["raffle_at"] is None
    assert events.raffle_due(conn, t + timedelta(minutes=17)) == []


def test_a_turn_by_hand_before_the_timer_cancels_the_timer(conn, make_user):
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    ev = wheel(conn, owner, raffle_auto_min=5)
    for u in (anya, borya):
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    over(conn)
    t = at(THU, "20:00")
    events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t + timedelta(minutes=1))
    assert events.get(conn, ev["id"])["raffle_at"] is None
    assert events.raffle_due(conn, t + timedelta(minutes=6)) == []
    assert events.get(conn, ev["id"])["raffle_spin"] == 1


def test_former_winners_are_left_out_until_they_ran_out(conn, make_user):
    (owner,), people = the_team(conn, make_user)
    ids = {u["id"] for u in people}
    ev = wheel(conn, owner)
    for u in people:
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    over(conn)
    t = at(THU, "20:00")
    events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    winners = [events.raffle_spin(conn, owner, ev["id"], True, key(), now=t + timedelta(seconds=12 * i))[1]["winner_id"]
               for i in range(1, 5)]
    assert set(winners[:3]) == ids  # three turns — three different people
    assert winners[3] in ids  # everybody has won once — the wheel takes everyone again
    # with the box unticked the former winners stay in, everybody may win any time
    loose = [events.raffle_spin(conn, owner, ev["id"], False, key(), now=t + timedelta(seconds=60 + 12 * i))[1]["winner_id"]
             for i in range(4)]
    assert set(loose) <= ids and len(events.view(conn, events.get(conn, ev["id"]))["raffle"]["history"]) == 8


def test_nobody_reached_the_threshold(conn, make_user):
    (owner,), (anya,) = the_team(conn, make_user, 1)
    ev = wheel(conn, owner)
    events.sync_participants(conn, at(THU, "10:00"))
    low, _ = events.submit(conn, anya, ev["id"], 20, "p", svc.new_key(), now=at(THU, "12:00"))
    events.review(conn, owner, low["id"], False, "Скрин не тот", svc.new_key(), now=at(THU, "12:05"))
    over(conn)
    r = state(conn, ev, at(THU, "19:00"))
    assert r["state"] == "empty" and "никто не дошёл" in r["why"] and not r["can_invite"] and not r["can_spin"]
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=at(THU, "19:00"))
    assert e.value.code == "nobody"
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=at(THU, "19:00"))
    assert e.value.code == "nobody"
    n = FakeNotifier(conn)
    run(n.event_finished(events.get(conn, ev["id"])))
    assert any("розыгрыша не будет" in text for _, text in n.sent)


def test_the_wheel_speaks_of_the_end_and_the_winner(conn, make_user, https):
    (owner,), (anya,) = the_team(conn, make_user, 1)
    ev = wheel(conn, owner, prize="Наушники", prize_type="Подарок")
    confirm(conn, owner, anya, ev, 20, at(THU, "12:00"))
    over(conn)
    n = Bot(conn)
    run(n.event_finished(events.get(conn, ev["id"])))
    assert "В колесе удачи: 1 сотрудник" in n.sent[-1][1] and link_of(n.buttons[-1][2], ev)
    t = at(THU, "20:00")
    called, _, _ = events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    _, spin, _ = events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=t)
    started = time.monotonic()
    run(n.event_raffle_won(events.get(conn, ev["id"]), spin, wait=0.3))  # the message waits for the wheel to stop
    assert time.monotonic() - started >= 0.3 and events.spin_left(spin) == 0  # that turn is long over by the real clock
    text, markup = n.buttons[-1][1], n.buttons[-1][2]
    assert "Колесо удачи выбрало вас" in text and "Наушники" in text and link_of(markup, called)
    tags = conn.execute("SELECT tags FROM archive_log ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert tags == "событие,розыгрыш"


def test_what_a_wheel_event_may_and_may_not_change(conn, make_user):
    (owner,), (anya,) = the_team(conn, make_user, 1)
    ev = wheel(conn, owner, raffle_auto_min=5)
    fresh = events.get(conn, ev["id"])
    res = events.update(conn, owner, ev["id"], fresh["version"], {"raffle_auto_min": 10}, svc.new_key(), now=at(THU, "09:00"))
    assert res.changed == ["raffle_auto_min"] and res.event["raffle_auto_min"] == 10
    with pytest.raises(svc.ServiceError) as e:
        events.update(conn, owner, ev["id"], res.event["version"], {"raffle_auto_min": 0}, svc.new_key(), now=at(THU, "09:00"))
    assert e.value.code == "bad_auto"
    assert events.update(conn, owner, ev["id"], res.event["version"], {"raffle_auto_min": None}, svc.new_key(),
                         now=at(THU, "09:00")).event["raffle_auto_min"] is None  # the timer off — only by hand
    with pytest.raises(svc.ServiceError) as e:  # the wheel isn't turned while entries are still taken
        events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=at(THU, "12:00"))
    assert e.value.code == "not_finished"
    events.sync_participants(conn, at(THU, "10:00"))
    confirm(conn, owner, anya, ev, 20, at(THU, "12:00"))
    with pytest.raises(svc.ServiceError) as e:  # the threshold doesn't move under a confirmed result
        events.update(conn, owner, ev["id"], events.get(conn, ev["id"])["version"], {"target": 50}, svc.new_key(),
                      now=at(THU, "13:00"))
    assert e.value.code == "has_winners"
    over(conn)
    events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=at(THU, "20:00"))
    events.raffle_spin(conn, owner, ev["id"], True, svc.new_key(), now=at(THU, "20:00"))
    with pytest.raises(svc.ServiceError) as e:  # after a turn the event isn't restarted — repeat it as a new one
        events.update(conn, owner, ev["id"], events.get(conn, ev["id"])["version"], {"ends_at": at(THU, "23:00")},
                      svc.new_key(), now=at(THU, "20:01"))
    assert e.value.code == "raffle_spun"
    race = event(conn, owner, title="Гонка")
    over(conn)
    with pytest.raises(svc.ServiceError) as e:  # an ordinary event has no wheel
        events.raffle_invite(conn, owner, race["id"], svc.new_key(), now=at(THU, "20:00"))
    assert e.value.code == "not_raffle"
    with pytest.raises(svc.ServiceError) as e:
        events.raffle_bonus(conn, owner, race["id"], 100, key())
    assert e.value.code == "no_winner"
    with pytest.raises(svc.ServiceError) as e:
        event(conn, owner, mode="raffle", target=None)
    assert e.value.code == "target_required"


# ---------------------------------------------------------------- the API


def test_the_api_takes_the_audience_and_carries_the_wheel(client, conn, team, make_user):
    t = team
    outsider = person(conn, make_user, "Гоша", t["north"]["id"])
    real = now_local()
    start, end = real - timedelta(hours=1), real + timedelta(hours=1)
    owner_h = headers(999, "Саня", "Владелец", "boss")

    def h(user):
        return headers(user["telegram_id"], user["first_name"], user["last_name"], user["username"])

    r = client.post("/api/admin/events", headers=owner_h, json={
        "title": "Колесо", "mode": "raffle", "target": 20, "starts_at": start.isoformat(timespec="minutes"),
        "ends_at": end.isoformat(timespec="minutes"), "audience": [t["a"]["id"], t["b"]["id"]], "raffle_auto_min": 5,
        "idempotency_key": key()})
    assert r.status_code == 200, r.text
    ev_id = r.json()["event"]["id"]
    assert r.json()["event"]["raffle"]["state"] == "entries"
    assert r.json()["event"]["audience"] == {"kind": "people", "count": 2}
    # the feed and the event: the chosen see it; the network's trainer — read-only, they didn't make it;
    # another person gets «не найдено»
    assert [e["id"] for e in client.get("/api/events", headers=h(t["a"])).json()["items"]] == [ev_id]
    assert client.get("/api/events", headers=h(outsider)).json()["items"] == []
    assert client.get("/api/events", headers=h(t["other"])).json()["items"] == []
    assert client.get(f"/api/events/{ev_id}", headers=h(t["a"])).status_code == 200
    assert client.get(f"/api/events/{ev_id}", headers=h(t["trainer"])).status_code == 200
    assert client.get(f"/api/events/{ev_id}", headers=h(outsider)).status_code == 404
    confirm(conn, t["owner"], t["a"], {"id": ev_id}, 20, real - timedelta(minutes=30))
    confirm(conn, t["owner"], t["b"], {"id": ev_id}, 25, real - timedelta(minutes=20))
    version = events.get(conn, ev_id)["version"]
    r = client.patch(f"/api/admin/events/{ev_id}", headers=owner_h, json={
        "version": version, "ends_at": (real - timedelta(minutes=1)).isoformat(timespec="minutes"), "idempotency_key": key()})
    assert r.status_code == 200, r.text
    assert r.json()["finished"] and r.json()["event"]["raffle"]["state"] == "ready"
    item = next(i for i in client.get("/api/admin/events", headers=h(t["trainer"])).json()["items"] if i["id"] == ev_id)
    assert item["audience_people"] == [{"id": t["a"]["id"], "name": svc.full_name(t["a"])},
                                       {"id": t["b"]["id"], "name": svc.full_name(t["b"])}]
    assert item["can_manage"] is False and item["raffle"]["can_invite"]  # the trainer looks, the maker acts
    # the wheel is the maker's business: the network's trainer and the other network's trainer are refused
    for stranger in (t["trainer"], t["other"]):
        r = client.post(f"/api/admin/events/{ev_id}/raffle/invite", headers=h(stranger), json={"idempotency_key": key()})
        assert r.status_code == 403, r.text
    invite_key = key()
    r = client.post(f"/api/admin/events/{ev_id}/raffle/invite", headers=owner_h, json={"idempotency_key": invite_key})
    assert r.status_code == 200, r.text
    assert r.json()["event"]["raffle"]["raffle_at"]  # the timer is armed
    r = client.post(f"/api/admin/events/{ev_id}/raffle/spin", headers=owner_h, json={"idempotency_key": key()})
    assert r.status_code == 200, r.text
    assert r.json()["event"]["raffle"]["winner"]["user_id"] in {t["a"]["id"], t["b"]["id"]}
    assert r.json()["event"]["raffle"]["raffle_at"] is None
    r = client.post(f"/api/admin/events/{ev_id}/raffle/spin", headers=owner_h, json={"idempotency_key": key()})
    assert r.status_code == 409 and r.json()["code"] == "spinning"
    r = client.post(f"/api/admin/events/{ev_id}/raffle/bonus", headers=owner_h, json={"amount": 2000, "idempotency_key": key()})
    assert r.status_code == 200, r.text
    assert r.json()["tx"]["amount"] == 2000
    # the wheel is still turning: the screens don't learn of the winner and the bonus until it stops
    assert r.json()["event"]["raffle"]["prize_paid"] is False and r.json()["event"]["raffle"]["history"] == []
    assert not any(row["winner"] for row in r.json()["event"]["leaderboard"])
    conn.execute("UPDATE events SET raffle_spun_at = ? WHERE id = ?",
                 ((events.now_local() - timedelta(seconds=20)).isoformat(timespec="seconds"), ev_id))
    stopped = client.get(f"/api/events/{ev_id}", headers=h(t["a"])).json()["event"]
    assert stopped["raffle"]["state"] == "done" and stopped["raffle"]["prize_paid"] is True
    assert len(stopped["raffle"]["history"]) == 1 and stopped["winners_count"] == 1
    r = client.post(f"/api/admin/events/{ev_id}/raffle/bonus", headers=owner_h, json={"amount": 1, "idempotency_key": key()})
    assert r.status_code == 409 and r.json()["code"] == "already_paid"
    # an employee doesn't reach the wheel
    assert client.post(f"/api/admin/events/{ev_id}/raffle/spin", headers=h(t["a"]),
                       json={"idempotency_key": key()}).status_code == 403
    # a repeated request with the same key doesn't call the people twice; a new one — not within ten minutes
    k = key()
    assert client.post(f"/api/admin/events/{ev_id}/raffle/invite", headers=owner_h,
                       json={"idempotency_key": k}).status_code == 409
    again = client.post(f"/api/admin/events/{ev_id}/raffle/invite", headers=owner_h, json={"idempotency_key": invite_key})
    assert again.status_code == 200 and again.json()["changed"] is False
    # the chosen person opens the event and sees the wheel and their own card
    mine = client.get(f"/api/events/{ev_id}", headers=h(t["a"])).json()["event"]
    assert mine["raffle"]["spins"] == 1 and mine["raffle"]["prize_paid"] is True
    assert mine["raffle"]["state"] == "done"
    assert mine["my"]["in_raffle"] is True and mine["participants"] == 2


def test_the_pending_card_carries_the_time_and_the_pace(conn, make_user):
    (owner,), (anya,) = the_team(conn, make_user, 1)
    ev = event(conn, owner, mode="accumulative", target=None)
    events.sync_participants(conn, at(THU, "10:00"))
    entry, _ = events.submit(conn, anya, ev["id"], 18, "p", svc.new_key(), now=at(THU, "11:30"))
    card = events.pending_entries(conn, owner)[0]
    assert card["id"] == entry["id"] and (card["elapsed_min"], card["pace"]) == (90, 12.0)
