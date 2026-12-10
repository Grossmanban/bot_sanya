"""10.12: «Дуэль» — один на один по согласию обоих: вызов, ответ, результат, ставка, права и тумблеры."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import duels, events, finance, jobs, lifecycle, reports
from app import permissions as perms
from app import services as svc
from app.api import create_app
from app.notify import Notifier
from app.timeutil import now_local

from .test_api import headers, key
from .test_events_rework import Bot, confirm, event, over, https, the_team, wheel  # noqa: F401 — the fixture `https`
from .test_features import P, THU, at, approved, report, run, shift
from .test_lifecycle import team  # noqa: F401 — the fixture: the owner, two networks, a trainer, people
from .test_violations import person


def duel(conn, actor, a, b, when=None, **kw):
    """A race to 30 by entries, 10:00–18:00 on THU, without a stake — made at nine in the morning."""
    base = dict(title="Спарринг", source="entries", format="first", target=30, stake_type="none", user_a=a["id"],
                user_b=b["id"], starts_at=at(THU, "10:00"), ends_at=at(THU, "18:00"), key=svc.new_key())
    return duels.create(conn, actor, **{**base, **kw}, now=when or at(THU, "09:00"))


def both_yes(conn, d, a, b, when=None):
    """Both rivals pressed «Принять» — the duel is on."""
    when = when or at(THU, "09:10")
    duels.accept(conn, a, d["id"], svc.new_key(), now=when)
    return duels.accept(conn, b, d["id"], svc.new_key(), now=when)[0]


def send(conn, user, d, value, when):
    return duels.submit(conn, user, d["id"], value, "shot", svc.new_key(), now=when)[0]


def check(conn, actor, entry, ok=True, when=None):
    return duels.review(conn, actor, entry["id"], ok, None if ok else "Скриншот не читается", svc.new_key(),
                        now=when or at(THU, "12:00"))


def money(conn, user_id):
    return [dict(r) for r in conn.execute(
        "SELECT * FROM financial_transactions WHERE user_id = ? ORDER BY id", (user_id,))]


def due(conn, when):
    return [(x["id"], what) for x, what, _ in duels.due(conn, when)]


def plain(text: str) -> str:
    """The backend keeps a number and its word together with a non-breaking space — here they read as usual."""
    return text.replace("\u00a0", " ")


# ---------------------------------------------------------------- consent


def test_a_duel_is_on_only_when_both_said_yes(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = duel(conn, t["owner"], a, b, stake_type="fine", stake_amount=3)
    assert d["status"] == "offered" and d["accept_until"] == "2026-10-15T10:00:00+03:00"  # the answer — until the start
    v = duels.view(conn, d, a, now=at(THU, "09:30"))
    assert v["phase"] == "offered" and v["my"]["can_answer"] and v["b"]["name"] == "Боря П."  # a rival: «Имя Ф.»
    assert plain(v["stake"]["line"]) == "Проигравший — штраф 3 шт."
    assert plain(v["rule"]) == "Кто первым сделает 30 шт. — по заявкам"
    d, changed = duels.accept(conn, a, d["id"], svc.new_key(), now=at(THU, "09:31"))
    assert changed and d["status"] == "offered" and d["accepted_a_at"] and not d["accepted_b_at"]
    v = duels.view(conn, d, b, now=at(THU, "09:31"))
    assert v["my"]["can_answer"] and v["my"]["rival_accepted"] and not v["my"]["accepted"]
    d, changed = duels.accept(conn, b, d["id"], svc.new_key(), now=at(THU, "09:32"))
    assert changed and d["status"] == "active"
    v = duels.view(conn, d, a, now=at(THU, "09:33"))
    assert v["phase"] == "upcoming" and not v["my"]["can_answer"] and not v["my"]["can_submit"]
    # the same answer has nothing left to answer; a manager sees the full names
    with pytest.raises(svc.ServiceError, match="больше не ждёт"):
        duels.accept(conn, a, d["id"], svc.new_key(), now=at(THU, "09:34"))
    assert duels.view(conn, d, t["owner"], now=at(THU, "09:34"))["a"]["name"] == "Петров Аня"
    # the trainer of a network the rivals don't belong to sees nothing
    with pytest.raises(svc.ServiceError) as denied:
        duels.view(conn, d, t["other"], now=at(THU, "09:34"))
    assert denied.value.status == 404


def test_a_refusal_or_silence_and_there_is_no_duel(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = duel(conn, t["owner"], a, b, stake_type="fine", stake_amount=3)
    duels.accept(conn, a, d["id"], svc.new_key(), now=at(THU, "09:31"))
    d, changed = duels.decline(conn, b, d["id"], "duel-decline-1", now=at(THU, "09:32"))
    assert changed and d["status"] == "declined" and d["reason"] == "Отказ: Петров Боря"
    with pytest.raises(svc.ServiceError, match="больше не ждёт"):
        duels.accept(conn, a, d["id"], svc.new_key(), now=at(THU, "09:33"))
    # a repeated request changes nothing; a new one has nothing to refuse any more
    assert duels.decline(conn, b, d["id"], "duel-decline-1", now=at(THU, "09:33"))[1] is False
    with pytest.raises(svc.ServiceError, match="больше не ждёт"):
        duels.decline(conn, b, d["id"], svc.new_key(), now=at(THU, "09:33"))
    # silence: the offer lived until the start — then the duel expired; either way nobody is fined
    quiet = duel(conn, t["owner"], a, b, stake_type="fine", stake_amount=3)
    assert due(conn, at(THU, "09:59")) == []
    # a late «yes» (before the scheduler's step) is refused too — the time to answer is over
    with pytest.raises(svc.ServiceError, match="Время на ответ"):
        duels.accept(conn, a, quiet["id"], svc.new_key(), now=at(THU, "10:01"))
    assert due(conn, at(THU, "10:00")) == [(quiet["id"], "expired")]
    assert money(conn, a["id"]) == [] and money(conn, b["id"]) == []
    # a duel on an event that is already running waits for the answer until the event's finish…
    running = event(conn, t["owner"], mode="accumulative", starts_at=at(THU, "08:00"), ends_at=at(THU, "18:00"))
    d = duel(conn, t["owner"], a, b, source="event", event_id=running["id"])
    assert d["accept_until"] == "2026-10-15T18:00:00+03:00" and d["starts_at"] == running["starts_at"]
    # …but never longer than a day
    long_run = event(conn, t["owner"], mode="accumulative", starts_at=at(THU, "08:00"),
                     ends_at=at(THU, "18:00") + timedelta(days=2))
    d = duel(conn, t["owner"], a, b, source="event", event_id=long_run["id"])
    assert d["accept_until"] == "2026-10-16T09:00:00+03:00"


def test_what_stays_in_the_lists(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = duel(conn, t["owner"], a, b)
    now = at(THU, "09:30")
    assert [x["id"] for x in duels.mine(conn, a, now=now)] == [d["id"]]
    assert duels.mine(conn, t["owner"], now=now) == []  # the arranger isn't a rival — theirs are in the admin list
    assert [x["id"] for x in duels.managed(conn, t["trainer"])] == [d["id"]] and duels.managed(conn, t["other"]) == []
    assert [x["id"] for x in duels.managed(conn, t["admin"])] == [d["id"]]
    # a duel that didn't take place stays in the lists for a day, a finished one — as long as the events' feed
    due(conn, at(THU, "10:00"))
    assert [x["id"] for x in duels.mine(conn, a, now=at(THU, "18:00"))] == [d["id"]]
    assert duels.mine(conn, a, now=at(THU, "10:01") + timedelta(days=1)) == []
    d = both_yes(conn, duel(conn, t["owner"], a, b), a, b)
    check(conn, t["owner"], send(conn, a, d, 30, at(THU, "11:00")), when=at(THU, "11:05"))
    days = lifecycle.hide_after_days(conn)
    assert [x["id"] for x in duels.mine(conn, b, now=at(THU, "11:05") + timedelta(days=days - 1))] == [d["id"]]
    assert duels.mine(conn, b, now=at(THU, "11:06") + timedelta(days=days)) == []


# ---------------------------------------------------------------- results by entries


def test_first_to_reach_by_entries_and_the_fine(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = both_yes(conn, duel(conn, t["owner"], a, b, stake_type="fine", stake_amount=3), a, b)
    with pytest.raises(svc.ServiceError, match="не началась"):
        duels.submit(conn, a, d["id"], 30, "shot", svc.new_key(), now=at(THU, "09:40"))
    with pytest.raises(svc.ServiceError, match="дойдёте"):
        duels.submit(conn, a, d["id"], 12, "shot", svc.new_key(), now=at(THU, "11:00"))
    entry, changed = duels.submit(conn, a, d["id"], 30, "shot", svc.new_key(), now=at(THU, "11:00"))
    assert changed and entry["status"] == "pending_review" and entry["attempt"] == 1
    v = duels.view(conn, d, a, now=at(THU, "11:01"))
    assert v["my"]["pending"] and v["my"]["score"] == 0  # nothing is counted until it is checked
    assert v["entries"][0]["elapsed_min"] == 60 and not v["my"]["can_submit"]
    with pytest.raises(svc.ServiceError, match="на проверке"):
        duels.submit(conn, a, d["id"], 31, "shot", svc.new_key(), now=at(THU, "11:02"))
    # a turned down result doesn't count, the reason is kept, the rival may send again
    turned_down = check(conn, t["trainer"], entry, ok=False, when=at(THU, "11:03"))
    assert turned_down.changed and turned_down.finished is None and duels.get(conn, d["id"])["status"] == "active"
    assert duels.view(conn, d, a, now=at(THU, "11:03"))["entries"][0]["reason"] == "Скриншот не читается"
    with pytest.raises(svc.ServiceError) as decided:
        check(conn, t["owner"], entry)
    # who decided and when — the name of the trainer and the time of her tap
    assert decided.value.message.startswith("Уже решено: ❌ Отклонено — ") and decided.value.message.endswith(" в 11:03")
    entry = send(conn, a, d, 30, at(THU, "11:04"))
    # the trainer of the rivals' network may check; the trainer of another network may not
    with pytest.raises(svc.ServiceError) as denied:
        duels.review(conn, t["other"], entry["id"], True, None, svc.new_key(), now=at(THU, "11:05"))
    assert denied.value.status == 403
    result = duels.review(conn, t["trainer"], entry["id"], True, None, svc.new_key(), now=at(THU, "11:05"))
    assert result.changed and result.finished and result.finished["winner_id"] == a["id"]
    d = duels.get(conn, d["id"])
    assert d["status"] == "finished" and d["result"] == "win" and d["finished_at"] == "2026-10-15T11:05:00+03:00"
    v = duels.view(conn, d, b, now=at(THU, "11:06"))
    assert v["my"]["lost"] and v["phase"] == "finished" and v["entries"] == []  # a rival sees only their own results
    # the stake moved by itself — the loser's fine, once
    settled = duels.apply_stake(conn, d)
    assert settled["changed"] and settled["error"] is None
    fine = money(conn, b["id"])[-1]
    assert (fine["type"], fine["status"], fine["pieces"]) == ("fine", "active", 3) and "Спарринг" in fine["reason"]
    assert money(conn, a["id"]) == []
    assert duels.apply_stake(conn, duels.get(conn, d["id"]))["changed"] is False
    assert due(conn, at(THU, "19:00")) == [] and len(money(conn, b["id"])) == 1
    assert plain(duels.stake_outcome(conn, duels.get(conn, d["id"]))) == "Штраф 3 шт. — начислен"
    # it is over: no result, no cancellation
    with pytest.raises(svc.ServiceError):
        duels.submit(conn, b, d["id"], 30, "shot", svc.new_key(), now=at(THU, "11:07"))
    with pytest.raises(svc.ServiceError, match="уже завершена"):
        duels.cancel(conn, t["owner"], d["id"], None, svc.new_key(), now=at(THU, "11:07"))


def test_who_makes_more_is_counted_when_the_time_is_up(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    d = both_yes(conn, duel(conn, owner, a, b, format="most", stake_type="transfer", stake_amount=1000), a, b)
    assert duels.rule(conn, d) == "Кто больше сделает за период — по заявкам"
    check(conn, owner, send(conn, a, d, 10, at(THU, "11:00")), when=at(THU, "11:05"))
    check(conn, owner, send(conn, a, d, 5, at(THU, "12:00")), when=at(THU, "12:05"))
    check(conn, owner, send(conn, b, d, 12, at(THU, "13:00")), when=at(THU, "13:05"))
    v = duels.view(conn, d, a, now=at(THU, "14:00"))
    assert (v["my"]["score"], v["my"]["rival_score"]) == (15, 12) and v["my"]["can_submit"]  # confirmed entries add up
    with pytest.raises(svc.ServiceError, match="вышло"):
        duels.submit(conn, a, d["id"], 9, "shot", svc.new_key(), now=at(THU, "18:00"))
    assert due(conn, at(THU, "18:09")) == []  # the timer and ten minutes to check the last results
    assert due(conn, at(THU, "18:10")) == [(d["id"], "finished")]
    d = duels.get(conn, d["id"])
    assert d["winner_id"] == a["id"] and d["result"] == "win"
    won, lost = money(conn, a["id"])[-1], money(conn, b["id"])[-1]
    assert (won["type"], won["amount"]) == ("bonus", 1000) and (lost["type"], lost["amount"]) == ("deduction", 1000)
    assert "Петров Боря" in won["reason"] and "Петров Аня" in lost["reason"]
    assert plain(duels.stake_outcome(conn, d)) == "Перевод 1 000 ₽ победителю — начислен"
    assert due(conn, at(THU, "19:00")) == [] and len(money(conn, a["id"])) == 1 and len(money(conn, b["id"])) == 1


def test_a_result_on_check_at_the_finish_waits_for_the_decision(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    d = both_yes(conn, duel(conn, owner, a, b, format="most", stake_type="fine", stake_amount=2), a, b)
    check(conn, owner, send(conn, a, d, 10, at(THU, "11:00")))
    send(conn, b, d, 12, at(THU, "17:59"))  # still on check when the time is up
    assert due(conn, at(THU, "18:10")) == []  # it may change everything — the finish waits for the check
    # …three days at most: what nobody checked is left out
    assert due(conn, at(THU, "18:10") + timedelta(days=3)) == [(d["id"], "finished")]
    assert duels.get(conn, d["id"])["winner_id"] == a["id"]
    # checked in time — the duel is over by that very decision
    d = both_yes(conn, duel(conn, owner, a, b, format="most"), a, b)
    check(conn, owner, send(conn, a, d, 10, at(THU, "11:00")))
    send(conn, b, d, 12, at(THU, "17:59"))
    result = duels.review(conn, owner, duels.entries(conn, d["id"])[-1]["id"], True, None, svc.new_key(),
                          now=at(THU, "18:20"))
    assert result.finished and result.finished["winner_id"] == b["id"]
    assert result.finished["finished_at"] == "2026-10-15T18:20:00+03:00"


def test_a_draw_and_a_race_nobody_won_apply_no_stake(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    d = both_yes(conn, duel(conn, owner, a, b, format="most", stake_type="fine", stake_amount=3), a, b)
    check(conn, owner, send(conn, a, d, 8, at(THU, "11:00")))
    check(conn, owner, send(conn, b, d, 8, at(THU, "12:00")))
    assert due(conn, at(THU, "18:10")) == [(d["id"], "finished")]
    d = duels.get(conn, d["id"])
    assert (d["status"], d["result"], d["winner_id"], d["stake_tx"]) == ("finished", "draw", None, "[]")
    assert duels.stake_outcome(conn, d) == "Ставка не применяется"
    # a race where nobody got a confirmed result before the finish
    d = both_yes(conn, duel(conn, owner, a, b, stake_type="prize", stake_text="энергетик"), a, b)
    assert duels.stake_line(d) == "Проигравший — энергетик"
    send(conn, a, d, 30, at(THU, "17:50"))
    check(conn, owner, duels.entries(conn, d["id"])[0], ok=False, when=at(THU, "17:55"))
    assert due(conn, at(THU, "18:10")) == [(d["id"], "finished")]
    d = duels.get(conn, d["id"])
    assert d["result"] == "none" and d["winner_id"] is None and d["stake_tx"] == "[]"
    assert duels.stake_outcome(conn, d) == "Ставка не применяется"
    assert money(conn, a["id"]) == [] and money(conn, b["id"]) == []


def test_results_need_the_status_working(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = both_yes(conn, duel(conn, t["owner"], a, b), a, b)
    conn.execute("UPDATE users SET work_status = 'not_working' WHERE id = ?", (a["id"],))
    a = svc.get_user(conn, a["id"])
    v = duels.view(conn, d, a, now=at(THU, "12:00"))
    assert v["my"]["not_working"] and not v["my"]["can_submit"]
    with pytest.raises(svc.ServiceError) as refused:
        duels.submit(conn, a, d["id"], 30, "shot", svc.new_key(), now=at(THU, "12:00"))
    assert refused.value.code == "not_working"


# ---------------------------------------------------------------- results by reports and by an event


def test_a_duel_by_the_shift_report(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    sa, sb = shift(conn, a, day=THU), shift(conn, b, day=THU)
    d = duel(conn, owner, a, b, source="report", format="most", report_date=THU, ends_at=at(THU, "23:00"))
    assert duels.rule(conn, d) == "Кто больше сделает за период — по отчёту за 15.10"
    assert d["accept_until"] == "2026-10-15T23:00:00+03:00" and d["starts_at"] == "2026-10-15T00:00+03:00"
    d = both_yes(conn, d, a, b)
    with pytest.raises(svc.ServiceError, match="сдавать ничего не нужно"):
        duels.submit(conn, a, d["id"], 30, "shot", svc.new_key(), now=at(THU, "11:00"))
    report(conn, a, sa, 40, at(THU, "19:30"))  # sent — on check
    approved(conn, b, sb, 35)                  # sent and accepted
    assert due(conn, at(THU, "20:00")) == []   # Аня's report is still on check — the finish waits
    v = duels.view(conn, d, a, now=at(THU, "20:00"))
    assert v["my"]["pending"] and v["my"]["score"] == 0 and v["my"]["rival_score"] == 35
    reports.review(conn, owner, sa["id"], "approve", svc.new_key())
    assert due(conn, at(THU, "20:05")) == [(d["id"], "finished")]  # both accepted: counted at once
    d = duels.get(conn, d["id"])
    assert d["winner_id"] == a["id"] and d["finished_at"] == "2026-10-15T20:05:00+03:00"


def test_a_race_by_the_report(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    sa, sb = shift(conn, a, day=THU), shift(conn, b, day=THU)
    d = both_yes(conn, duel(conn, owner, a, b, source="report", format="first", target=40, report_date=THU,
                            ends_at=at(THU, "23:00")), a, b)
    approved(conn, b, sb, 30)  # accepted — short of the goal: the race goes on
    assert due(conn, at(THU, "20:00")) == [] and duels.view(conn, d, b, now=at(THU, "20:00"))["my"]["score"] == 30
    approved(conn, a, sa, 40)  # the goal is reached — over the moment it is accepted
    assert due(conn, at(THU, "20:05")) == [(d["id"], "finished")] and duels.get(conn, d["id"])["winner_id"] == a["id"]
    # both reach the goal between two ticks: the one accepted earlier wins
    fri = THU + timedelta(days=1)
    sa, sb = shift(conn, a, day=fri), shift(conn, b, day=fri)
    d = both_yes(conn, duel(conn, owner, a, b, when=at(fri, "09:00"), source="report", format="first", target=40,
                            report_date=fri, ends_at=at(fri, "23:00")), a, b, when=at(fri, "09:10"))
    approved(conn, b, sb, 45, at(fri, "19:30"))
    approved(conn, a, sa, 40, at(fri, "19:31"))
    assert due(conn, at(fri, "20:00")) == [(d["id"], "finished")] and duels.get(conn, d["id"])["winner_id"] == b["id"]
    # accepted at one and the same moment: the bigger fact wins; the same fact — a draw
    sat = THU + timedelta(days=2)
    sa, sb = shift(conn, a, day=sat), shift(conn, b, day=sat)
    d = both_yes(conn, duel(conn, owner, a, b, when=at(sat, "09:00"), source="report", format="first", target=40,
                            report_date=sat, ends_at=at(sat, "23:00")), a, b, when=at(sat, "09:10"))
    approved(conn, b, sb, 40, at(sat, "19:30"))
    approved(conn, a, sa, 45, at(sat, "19:31"))
    conn.execute("UPDATE reports SET reviewed_at = (SELECT reviewed_at FROM reports WHERE shift_id = ?) WHERE shift_id = ?",
                 (sb["id"], sa["id"]))
    assert due(conn, at(sat, "20:00")) == [(d["id"], "finished")] and duels.get(conn, d["id"])["winner_id"] == a["id"]
    sun = THU + timedelta(days=3)
    sa, sb = shift(conn, a, day=sun), shift(conn, b, day=sun)
    d = both_yes(conn, duel(conn, owner, a, b, when=at(sun, "09:00"), source="report", format="first", target=40,
                            report_date=sun, ends_at=at(sun, "23:00"), stake_type="fine", stake_amount=1), a, b,
                 when=at(sun, "09:10"))
    approved(conn, b, sb, 40, at(sun, "19:30"))
    approved(conn, a, sa, 40, at(sun, "19:31"))
    conn.execute("UPDATE reports SET reviewed_at = (SELECT reviewed_at FROM reports WHERE shift_id = ?) WHERE shift_id = ?",
                 (sb["id"], sa["id"]))
    assert due(conn, at(sun, "20:00")) == [(d["id"], "finished")]
    d = duels.get(conn, d["id"])
    assert d["result"] == "draw" and d["winner_id"] is None and money(conn, a["id"]) == [] and money(conn, b["id"]) == []
    # nobody reached the goal before the finish — no winner, no stake
    mon = THU + timedelta(days=4)
    sa, sb = shift(conn, a, day=mon), shift(conn, b, day=mon)
    d = both_yes(conn, duel(conn, owner, a, b, when=at(mon, "09:00"), source="report", format="first", target=40,
                            report_date=mon, ends_at=at(mon, "23:00"), stake_type="fine", stake_amount=1), a, b,
                 when=at(mon, "09:10"))
    approved(conn, b, sb, 20, at(mon, "19:30"))
    assert due(conn, at(mon, "23:05")) == []
    assert due(conn, at(mon, "23:10")) == [(d["id"], "finished")]
    d = duels.get(conn, d["id"])
    assert d["result"] == "none" and money(conn, b["id"]) == []


def test_a_duel_on_an_event_is_counted_with_the_event(conn, team, make_user):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    ev = event(conn, owner, mode="accumulative", starts_at=at(THU, "10:00"), ends_at=at(THU, "18:00"))
    d = both_yes(conn, duel(conn, owner, a, b, source="event", event_id=ev["id"], format="first", target=5), a, b)
    assert d["format"] == "most" and d["target"] is None  # by an event — always whoever has more
    assert d["starts_at"] == ev["starts_at"] and d["ends_at"] == ev["ends_at"]
    assert duels.rule(conn, d) == "Кто больше сделает за период — по событию «Гонка»"
    confirm(conn, owner, a, ev, 14, at(THU, "12:00"))
    confirm(conn, owner, b, ev, 9, at(THU, "13:00"))
    assert due(conn, at(THU, "18:05")) == []  # the event still takes results — so runs the duel
    over(conn)                                # the scheduler closed the event: the timer and its buffer are over
    assert due(conn, at(THU, "19:00")) == [(d["id"], "finished")] and duels.get(conn, d["id"])["winner_id"] == a["id"]
    # an event cancelled — the duel on it is cancelled too, with no stake
    ev2 = event(conn, owner, mode="accumulative", starts_at=at(THU, "10:00"), ends_at=at(THU, "18:00"))
    d2 = both_yes(conn, duel(conn, owner, a, b, source="event", event_id=ev2["id"], stake_type="fine",
                             stake_amount=2), a, b)
    events.cancel(conn, owner, ev2["id"], svc.new_key())
    assert due(conn, at(THU, "12:00")) == [(d2["id"], "cancelled")] and duels.get(conn, d2["id"])["status"] == "cancelled"
    assert money(conn, a["id"]) == [] and money(conn, b["id"]) == []
    # not just anyone is put into an event duel: only those the event is open to
    vika = person(conn, make_user, "Вика", t["north"]["id"])
    closed = event(conn, owner, mode="accumulative", audience=[a["id"], b["id"]], starts_at=at(THU, "10:00"),
                   ends_at=at(THU, "20:00"))
    with pytest.raises(svc.ServiceError, match="Петров Вика не участвует"):
        duel(conn, owner, a, vika, source="event", event_id=closed["id"])
    # …and only an event that still runs or is yet to start
    for gone in (ev["id"], ev2["id"]):
        with pytest.raises(svc.ServiceError) as gone_err:
            duel(conn, owner, a, b, source="event", event_id=gone)
        assert gone_err.value.code == "no_event"
    assert [e["id"] for e in duels.event_options(conn, owner, now=at(THU, "12:00"))] == [closed["id"]]


# ---------------------------------------------------------------- who may, and the toggles


def test_who_may_arrange_a_duel_and_for_whom(conn, team, make_user):
    t = team
    a, b = t["a"], t["b"]
    instr = person(conn, make_user, "Игорь", t["north"]["id"], "instructor")
    vika = person(conn, make_user, "Вика", t["north"]["id"])
    olya = person(conn, make_user, "Оля", t["south"]["id"])
    conn.executemany("UPDATE users SET instructor_id = ? WHERE id = ?", [(instr["id"], u["id"]) for u in (a, vika)])
    # a trainer — their network; an instructor — their own people
    with pytest.raises(svc.ServiceError, match="которыми вы руководите"):
        duel(conn, t["trainer"], a, olya)
    duel(conn, t["trainer"], a, b, stake_type="fine", stake_amount=2)
    with pytest.raises(svc.ServiceError, match="которыми вы руководите"):
        duel(conn, instr, a, b)
    mine = duel(conn, instr, a, vika)
    assert duels.can_manage(conn, instr, mine)
    # the toggle «вся команда» widens a trainer's circle; a manager isn't put into a duel
    svc.set_grants(conn, t["owner"], t["trainer"]["id"], {"duels_all": True}, key())
    duel(conn, t["trainer"], a, olya)
    with pytest.raises(svc.ServiceError, match="руководитель"):
        duel(conn, t["admin"], a, t["trainer"])
    # a plain employee arranges nothing; the toggle «может устраивать» alone gives no one to choose
    with pytest.raises(svc.ServiceError, match="Недостаточно прав"):
        duel(conn, a, b, olya)
    svc.set_grants(conn, t["owner"], a["id"], {"duels": True}, key())
    with pytest.raises(svc.ServiceError, match="которыми вы руководите"):
        duel(conn, a, b, olya)
    # both toggles — a duel between any two; nobody puts themselves in; money stakes aren't for an employee
    svc.set_grants(conn, t["owner"], a["id"], {"duels_all": True}, key())
    me = svc.get_user(conn, a["id"])
    assert me["grants"] == ["duels", "duels_all"] and {"duels", "duels_all"} <= set(perms.capabilities(me))
    assert perms.GRANT_CATALOG["duels"][0] == "Дуэли — может устраивать"
    assert perms.GRANT_CATALOG["duels_all"][0] == "Дуэли — вся команда"
    assert perms.GRANT_CATALOG["all_people"][0] == "События и цели — вся команда"
    duel(conn, me, b, olya)
    with pytest.raises(svc.ServiceError, match="Штраф ставит"):
        duel(conn, me, b, olya, stake_type="fine", stake_amount=1)
    with pytest.raises(svc.ServiceError, match="владелец и администратор"):
        duel(conn, me, b, olya, stake_type="transfer", stake_amount=100)
    # …nor a transfer for a trainer (Аня now holds the toggles — two other employees stand in); an admin may
    with pytest.raises(svc.ServiceError, match="владелец и администратор"):
        duel(conn, t["trainer"], vika, b, stake_type="transfer", stake_amount=500)
    duel(conn, t["admin"], vika, b, stake_type="transfer", stake_amount=500)


def test_a_trainers_fine_waits_for_an_approval(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = both_yes(conn, duel(conn, t["trainer"], a, b, stake_type="fine", stake_amount=3), a, b)
    check(conn, t["trainer"], send(conn, a, d, 30, at(THU, "11:00")), when=at(THU, "11:05"))
    settled = duels.apply_stake(conn, duels.get(conn, d["id"]))
    assert settled["changed"] and money(conn, b["id"])[-1]["status"] == "pending_admin_approval"
    assert plain(duels.stake_outcome(conn, duels.get(conn, d["id"]))) == "Штраф 3 шт. — на согласовании"
    approved_by_owner = finance.decide(conn, t["owner"], money(conn, b["id"])[-1]["id"], True, None, key())
    assert approved_by_owner.changed
    assert plain(duels.stake_outcome(conn, duels.get(conn, d["id"]))) == "Штраф 3 шт. — начислен"


def test_the_stake_is_applied_by_hand_when_the_arranger_is_gone(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    d = both_yes(conn, duel(conn, t["trainer"], a, b, stake_type="fine", stake_amount=3), a, b)
    svc.set_account_state(conn, owner, t["trainer"]["id"], "blocked", "Уволен", key())
    check(conn, owner, send(conn, a, d, 30, at(THU, "11:00")), when=at(THU, "11:05"))  # the owner checks now
    settled = duels.apply_stake(conn, duels.get(conn, d["id"]))
    assert settled["error"] and not settled["changed"] and money(conn, b["id"]) == []
    d = duels.get(conn, d["id"])
    assert duels.stake_outcome(conn, d) == f"Ставка не начислена: {d['stake_error']}" and "владелец" in d["stake_error"]
    # the scheduler doesn't knock on a closed door every tick; a rival can't; the owner can — and once
    assert due(conn, at(THU, "19:00")) == []
    with pytest.raises(svc.ServiceError) as denied:
        duels.stake(conn, b, d["id"], key())
    assert denied.value.status == 403
    result = duels.stake(conn, owner, d["id"], "stake-by-hand-1")
    assert result["changed"] and money(conn, b["id"])[-1]["status"] == "active"
    assert plain(duels.stake_outcome(conn, duels.get(conn, d["id"]))) == "Штраф 3 шт. — начислен"
    assert duels.stake(conn, owner, d["id"], "stake-by-hand-1")["changed"] is False
    with pytest.raises(svc.ServiceError, match="уже начислена"):
        duels.stake(conn, owner, d["id"], "stake-by-hand-2")
    assert len(money(conn, b["id"])) == 1


def test_the_arranger_calls_the_duel_off(conn, team):
    t = team
    a, b = t["a"], t["b"]
    d = both_yes(conn, duel(conn, t["trainer"], a, b, stake_type="fine", stake_amount=3), a, b)
    pending = send(conn, b, d, 30, at(THU, "11:00"))  # a result is on check…
    with pytest.raises(svc.ServiceError) as denied:
        duels.cancel(conn, t["other"], d["id"], None, svc.new_key(), now=at(THU, "12:00"))
    assert denied.value.status == 403
    d, changed = duels.cancel(conn, t["trainer"], d["id"], "Передумали", svc.new_key(), now=at(THU, "12:00"))
    assert changed and d["status"] == "cancelled" and d["reason"] == "Передумали"
    assert due(conn, at(THU, "19:00")) == [] and money(conn, b["id"]) == []
    with pytest.raises(svc.ServiceError, match="уже завершена"):
        duels.cancel(conn, t["owner"], d["id"], None, svc.new_key(), now=at(THU, "12:01"))
    # …but a cancelled duel checks nothing and fines nobody
    with pytest.raises(svc.ServiceError, match="завершена"):
        duels.review(conn, t["owner"], pending["id"], True, None, svc.new_key(), now=at(THU, "12:02"))
    assert duels.pending_entries(conn, t["owner"]) == [] and money(conn, b["id"]) == []


def test_the_same_request_makes_one_duel_and_a_wrong_one_makes_none(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    same = dict(title="Спарринг", source="entries", format="first", target=30, stake_type="none", user_a=a["id"],
                user_b=b["id"], starts_at=at(THU, "10:00"), ends_at=at(THU, "18:00"), key="duel-same-request-1")
    made = duels.create(conn, owner, **same, now=at(THU, "09:00"))
    assert duels.create(conn, owner, **same, now=at(THU, "09:01"))["id"] == made["id"]

    def bad(change, code):
        with pytest.raises(svc.ServiceError) as err:
            duels.create(conn, owner, **{**same, "key": svc.new_key(), **change}, now=at(THU, "09:00"))
        assert err.value.code == code, err.value.message

    bad({"user_a": b["id"]}, "bad_rival")                      # one and the same person
    bad({"user_a": 999_999}, "bad_rival")
    bad({"user_b": owner["id"]}, "bad_rival")
    bad({"starts_at": at(THU, "07:00")}, "bad_range")          # in the past
    bad({"ends_at": at(THU, "10:00")}, "bad_range")
    bad({"target": 0}, "target_required")
    bad({"source": "magic"}, "bad_source")
    bad({"stake_type": "magic"}, "bad_stake")
    bad({"stake_type": "prize"}, "stake_text")                 # what the winner gets isn't written
    bad({"stake_type": "fine", "stake_amount": 0}, "bad_units")
    bad({"stake_type": "transfer", "stake_amount": 5_000_000}, "bad_amount")
    bad({"source": "report", "report_date": THU + timedelta(days=1), "ends_at": at(THU, "23:00")}, "bad_date")
    assert [x["id"] for x in duels.mine(conn, a, now=at(THU, "09:02"))] == [made["id"]]


# ---------------------------------------------------------------- the scheduler and the bot


def test_the_scheduler_runs_the_duels_and_the_bot_tells_people(conn, team, https):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    n = Bot(conn)
    d = duel(conn, owner, a, b, stake_type="fine", stake_amount=3, description="До <b>18:00</b>")
    run(n.duel_created(d))
    offered = [(chat, text, markup) for chat, text, markup in n.buttons if "Вас вызывают на дуэль" in text]
    assert sorted(chat for chat, _, _ in offered) == sorted([a["telegram_id"], b["telegram_id"]])
    chat, text, markup = next(x for x in offered if x[0] == b["telegram_id"])
    text = plain(text)
    assert "Против: Аня П." in text and "Ставка: Проигравший — штраф 3 шт." in text and "До <b>18:00</b>" in text
    button = markup.inline_keyboard[0][0]
    assert button.text == "⚔️ Ответить на вызов" and button.web_app.url.endswith(f"open=duel&id={d['id']}")
    # an offer nobody answered: the scheduler closes it at the start and tells the people
    assert not [x for x in run(jobs.tick(conn, n, at(THU, "09:59"))) if x.startswith("duel_")]
    assert "duel_expired" in run(jobs.tick(conn, n, at(THU, "10:00")))
    assert sum("не состоялась" in text for _, text in n.sent) == 3  # both rivals and the arranger
    # yes, yes: the arranger learns of the first, both — that the duel is on
    n = Bot(conn)
    d = duel(conn, owner, a, b, stake_type="fine", stake_amount=3)
    duels.accept(conn, a, d["id"], svc.new_key(), now=at(THU, "09:10"))
    d, _ = duels.accept(conn, b, d["id"], svc.new_key(), now=at(THU, "09:11"))
    run(n.duel_answered(d, b, refused=False))
    assert sum("действует" in text for _, text in n.sent) == 2
    assert [(chat, text) for chat, text in n.sent if "согласие" in text] == [(999, "✅ Дуэль «Спарринг»: Петров Боря — согласие.")]
    # a refusal: the arranger and the other rival learn the duel is off
    n = Bot(conn)
    d = duel(conn, owner, a, b)
    run(n.duel_answered(d, b, refused=True))
    assert sorted(chat for chat, _ in n.sent) == sorted([999, a["telegram_id"]]) and "отказ" in n.sent[0][1]
    # a result waits for the check: the arranger gets the card; the rival — the decision
    d = both_yes(conn, duel(conn, owner, a, b, format="most", stake_type="fine", stake_amount=3), a, b)
    entry = send(conn, a, d, 10, at(THU, "11:00"))
    n = Bot(conn)
    run(n.duel_entry(entry))
    assert any(chat == 999 and "Заявка в дуэли" in text for chat, text in n.sent)
    checked = check(conn, owner, entry, when=at(THU, "11:05"))
    n = Bot(conn)
    run(n.duel_entry_reviewed(checked, owner))
    assert n.sent[0][0] == a["telegram_id"] and "Засчитано 10 шт." in n.sent[0][1]
    # the time is up: the scheduler counts the duel, moves the stake and announces the result — once
    n = Bot(conn)
    assert "duel_finished" in run(jobs.tick(conn, n, at(THU, "18:10")))
    # two duels ended by this tick: the race from the «yes, yes» part (nobody sent a result) and this one
    nobody = [(chat, text) for chat, text in n.sent if "До цели никто не дошёл" in text]
    done = [(chat, text) for chat, text in n.sent if "Победитель: Петров Аня" in text]
    assert {chat for chat, _ in nobody} == {a["telegram_id"], b["telegram_id"], 999}
    assert all("Ставка не применяется" in text for _, text in nobody)
    assert {chat for chat, _ in done} == {a["telegram_id"], b["telegram_id"], 999}
    assert all("Победитель: Петров Аня" in text and "Штраф 3 шт. — начислен" in plain(text) for _, text in done)
    assert sum(chat == b["telegram_id"] and "Вам назначен штраф" in text for chat, text in n.sent) == 1
    n = Bot(conn)
    assert not [x for x in run(jobs.tick(conn, n, at(THU, "18:40"))) if x.startswith("duel_")]
    assert not [1 for _, text in n.sent if "Дуэль" in text or "штраф" in text]


# ---------------------------------------------------------------- the app


def as_user(user: dict) -> dict:
    """A signed request of this person (the names don't matter: an existing account isn't renamed)."""
    return headers(user["telegram_id"])


def test_the_app_takes_the_answer_the_result_and_the_check(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    client = TestClient(create_app(conn, Notifier(None, conn)))
    ha, hb, ho = as_user(a), as_user(b), as_user(owner)
    now = now_local().replace(tzinfo=None)  # the Mini App sends local (Moscow) time without a zone
    body = {"title": "Спарринг", "user_a": a["id"], "user_b": b["id"], "source": "entries", "format": "first",
            "target": 30, "stake_type": "fine", "stake_amount": 3, "starts_at": now.isoformat(timespec="minutes"),
            "ends_at": (now + timedelta(hours=2)).isoformat(timespec="minutes"), "idempotency_key": key()}
    # a plain employee doesn't arrange duels; a trainer of another network doesn't choose these two
    assert client.post("/api/admin/duels", json=body, headers=ha).status_code == 403
    assert client.post("/api/admin/duels", json=body, headers=as_user(t["other"])).status_code == 403
    r = client.post("/api/admin/duels", json=body, headers=ho)
    assert r.status_code == 200, r.text
    d = r.json()["duel"]
    assert d["status"] == "offered" and plain(d["stake"]["line"]) == "Проигравший — штраф 3 шт."
    assert d["a"]["name"] == "Петров Аня"
    # the same request again — the same duel, not a second one
    assert client.post("/api/admin/duels", json=body, headers=ho).json()["duel"]["id"] == d["id"]
    me = client.get("/api/me", headers=ha).json()
    assert me["duels"] == 1 and me["events"] == 0
    assert client.get("/api/me", headers=ho).json()["duels"] == 0
    listed = client.get("/api/duels", headers=hb).json()["items"]
    assert len(listed) == 1 and listed[0]["my"]["can_answer"] and listed[0]["a"]["name"] == "Аня П."
    assert client.get(f"/api/duels/{d['id']}", headers=ho).json()["duel"]["can_manage"] is True
    assert client.get(f"/api/duels/{d['id']}", headers=as_user(t["other"])).status_code == 404
    # yes, yes — on
    k = key()
    assert client.post(f"/api/duels/{d['id']}/accept", json={"idempotency_key": k}, headers=ha).json()["changed"] is True
    assert client.post(f"/api/duels/{d['id']}/accept", json={"idempotency_key": k}, headers=ha).json()["changed"] is False
    assert client.post(f"/api/duels/{d['id']}/accept", json={"idempotency_key": key()}, headers=hb).json()["duel"][
        "status"] == "active"
    # the result: below the goal it doesn't go; with a screenshot it waits for the check
    jpeg = b"\xff\xd8\xff\xe0" + b"1" * 64
    r = client.post(f"/api/duels/{d['id']}/entries?value=12&idempotency_key={key()}", content=jpeg, headers=ha)
    assert r.status_code == 409 and r.json()["code"] == "below_target"
    k = key()
    r = client.post(f"/api/duels/{d['id']}/entries?value=30&idempotency_key={k}", content=jpeg, headers=ha)
    assert r.status_code == 200 and r.json()["changed"] is True, r.text
    r2 = client.post(f"/api/duels/{d['id']}/entries?value=30&idempotency_key={k}", content=jpeg, headers=ha)
    assert r2.status_code == 200 and r2.json()["changed"] is False
    listing = client.get("/api/admin/duels", headers=ho).json()
    assert [p["value"] for p in listing["pending"]] == [30] and listing["events"] == []
    assert client.get(listing["pending"][0]["photo_url"]).content == jpeg
    assert client.get(listing["pending"][0]["photo_url"].replace("/duel_entry/", "/event/")).status_code == 403
    assert client.get("/api/admin/pending", headers=ho).json()["duels_pending"] == 1
    assert client.get("/api/admin/pending", headers=as_user(t["other"])).json()["duels_pending"] == 0
    # checked — the duel is over, the fine is on the loser, nothing waits any more
    r = client.post(f"/api/admin/duel-entries/{listing['pending'][0]['id']}/review",
                    json={"approve": True, "idempotency_key": key()}, headers=ho)
    assert r.status_code == 200, r.text
    assert r.json()["duel"]["result"] == "win"
    assert plain(r.json()["duel"]["stake_outcome"]) == "Штраф 3 шт. — начислен"
    assert client.get("/api/admin/pending", headers=ho).json()["duels_pending"] == 0
    assert client.post(f"/api/admin/duels/{d['id']}/cancel", json={"idempotency_key": key()}, headers=ho).status_code == 409
    assert client.get("/api/duels", headers=hb).json()["items"][0]["my"]["lost"] is True


def test_the_app_takes_a_duel_off_and_a_report_duel_in(conn, team):
    t = team
    owner, a, b = t["owner"], t["a"], t["b"]
    client = TestClient(create_app(conn, Notifier(None, conn)))
    ht, ho = as_user(t["trainer"]), as_user(owner)
    now = now_local().replace(tzinfo=None)
    body = {"title": "Вечерний спурт", "user_a": a["id"], "user_b": b["id"], "stake_type": "prize",
            "stake_text": "энергетик", "starts_at": now.isoformat(timespec="minutes"),
            "ends_at": (now + timedelta(hours=3)).isoformat(timespec="minutes"), "idempotency_key": key()}
    d = client.post("/api/admin/duels", json=body, headers=ht).json()["duel"]
    assert d["stake"] == {"type": "prize", "amount": None, "text": "энергетик", "line": "Проигравший — энергетик"}
    r = client.post(f"/api/admin/duels/{d['id']}/cancel", json={"reason": "Перенесли на завтра", "idempotency_key": key()},
                    headers=ht)
    assert r.status_code == 200 and r.json()["duel"]["status"] == "cancelled" and r.json()["changed"] is True
    assert client.post(f"/api/admin/duels/{d['id']}/cancel", json={"idempotency_key": key()}, headers=ht).status_code == 409
    # a duel by tonight's reports: the day is chosen, the finish — by hand
    day = now.date().isoformat()
    today = now.date()
    svc.create_shift(conn, a, today, dict(P), svc.new_key(), today=today)  # a shift tonight
    body = {"title": "По отчётам", "user_a": a["id"], "user_b": b["id"], "source": "report", "format": "most",
            "report_date": day, "ends_at": (now + timedelta(hours=6)).isoformat(timespec="minutes"), "idempotency_key": key()}
    wrong = client.post("/api/admin/duels", json={**body, "report_date": "завтра"}, headers=ho)
    assert wrong.status_code == 422 and wrong.json()["code"] == "bad_date"
    tomorrow = client.post("/api/admin/duels", json={**body, "report_date": (now.date() + timedelta(days=1)).isoformat()},
                           headers=ho)
    assert tomorrow.status_code == 422 and tomorrow.json()["code"] == "bad_date"
    d = client.post("/api/admin/duels", json=body, headers=ho).json()["duel"]
    assert d["source"] == "report" and d["report_date"] == day and d["rule"].endswith(f"по отчёту за {day[8:10]}.{day[5:7]}")
    v = client.get(f"/api/duels/{d['id']}", headers=as_user(a)).json()["duel"]
    assert v["my"]["can_answer"] and not v["my"]["can_submit"]  # nothing is sent here


# ---------------------------------------------------------------- an account is deleted


def test_an_account_is_deleted_with_the_duels_and_the_wheel_behind_it(conn, make_user):
    """The records of a duellist, of a wheel's winner and of a prize's owner point at the person: deleting the
    account must not stumble over them."""
    (owner,), (anya, borya) = the_team(conn, make_user, 2)
    ev = wheel(conn, owner)
    for u in (anya, borya):
        confirm(conn, owner, u, ev, 20, at(THU, "12:00"))
    events.sync_participants(conn, at(THU, "10:00"))  # both are the event's participants
    over(conn)
    t = at(THU, "20:00")
    events.raffle_invite(conn, owner, ev["id"], svc.new_key(), now=t)
    _, spin, _ = events.raffle_spin(conn, owner, ev["id"], False, key(), now=t + timedelta(seconds=1))
    winner_id = spin["winner_id"]
    events.raffle_bonus(conn, owner, ev["id"], 1500, key())
    # a duel where the stake already moved money
    d = both_yes(conn, duel(conn, owner, anya, borya, stake_type="transfer", stake_amount=500), anya, borya)
    check(conn, owner, send(conn, anya, d, 30, at(THU, "11:00")), when=at(THU, "11:05"))
    duels.apply_stake(conn, duels.get(conn, d["id"]))
    assert money(conn, borya["id"])[-1]["type"] == "deduction" and money(conn, anya["id"])[-1]["type"] == "bonus"
    # the wheel's winner is a participant, a duellist and the owner of the bonus — all at once
    winner_id = spin["winner_id"]
    other_id = next(iter({anya["id"], borya["id"]} - {winner_id}))
    before = {t["id"]: t["type"] for t in money(conn, other_id)}
    assert svc.delete_account(conn, owner, winner_id, key()) == (True, True)
    assert svc.get_user(conn, winner_id) is None and conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT COUNT(*) FROM duels").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM duel_entries").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM event_participants").fetchone()[0] == 1
    assert {t["id"]: t["type"] for t in money(conn, other_id)} == before  # the other one keeps all of their money
