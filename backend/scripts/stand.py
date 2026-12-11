"""Local stand: the Mini App in an ordinary browser — the API, the built frontend and a demo database in one process,
with a stub of Telegram.WebApp, so the app opens outside Telegram exactly as the staff see it.

    python scripts/stand.py            # from backend/; the image or FRONTEND_DIST must hold the built frontend

Open http://127.0.0.1:8090/?as=employee (also `trainer`, `owner`); the person is remembered by the browser.
Nothing here touches production: the bot token is a dummy, polling is off, the database is a temporary file.
In Docker — the image built from the repository Dockerfile:

    docker build -t bot_sanya-stand .
    docker run -d --name stand -p 127.0.0.1:8090:8090 bot_sanya-stand python scripts/stand.py

The demo data (seed) is counted from today, so the picture is the same on any weekday; tests/test_stand.py keeps
it working after changes to the schedule rules.
"""

import json
import os
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

if __name__ == "__main__":
    # the stand's dummy environment — before the app is imported. Imported by a test, the module leaves the
    # environment alone (conftest has set its own).
    WORK = Path(tempfile.mkdtemp(prefix="bot-sanya-stand-"))
    os.environ["BOT_TOKEN"] = "123456:STAND-TOKEN"
    os.environ["ADMIN_IDS"] = "999"
    os.environ["RUN_BOT"] = "0"
    os.environ["DB_PATH"] = str(WORK / "stand.db")
    os.environ["MEDIA_DIR"] = str(WORK / "media")
    os.environ.setdefault("FRONTEND_DIST", str(BACKEND.parent / "frontend" / "out"))

import uvicorn  # noqa: E402

from app import achievements, app_settings, calllist, contacts, duels, events, limits, lp, networks, reports, training, violations  # noqa: E402
from app import services as svc  # noqa: E402
from app.api import create_app  # noqa: E402
from app.auth import sign_init_data  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import connect  # noqa: E402
from app.notify import Notifier  # noqa: E402
from app.timeutil import week_start  # noqa: E402

# the three people the stand can be opened as (their Telegram objects)
PEOPLE = {
    "owner": {"id": 999, "first_name": "Саня", "last_name": "Владелец", "username": "boss"},
    "trainer": {"id": 1006, "first_name": "Вера", "last_name": "Кузнецова", "username": "vera_k"},
    "employee": {"id": 1001, "first_name": "Артём", "last_name": "Соколов", "username": "artem_s"},
}


class SilentBot:
    """The stand's «bot»: answers every send and remembers nothing."""

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None, **kw):
        return SimpleNamespace(message_id=1)

    async def send_document(self, chat_id, document, caption=None, **kw):
        return SimpleNamespace(message_id=1)

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        return SimpleNamespace(message_id=1)


def seed(conn) -> dict:
    """A plausible week around today: two worked days, a shift today without a report, one tomorrow, a day off,
    a full day with a pending request, two shifts next week. The team fills the day limit (120): two days ago and
    the day after tomorrow are full, yesterday and today are nearly full. Returns the three people."""
    today = svc.today_local()

    def day(n: int) -> date:
        return today + timedelta(days=n)

    def at(d: date, hhmm: str) -> datetime:
        h, m = map(int, hhmm.split(":"))
        return datetime(d.year, d.month, d.day, h, m, tzinfo=settings.tz)

    owner = svc.ensure_admin(conn, 999, "Саня", "Владелец", "boss")

    def person(tg: int, first: str, last: str, username: str, role: str | None = None) -> dict:
        user, _ = svc.create_registration(conn, tg, username, first, last)
        user, _ = svc.decide_registration(conn, user["id"], True, 999)
        conn.execute("UPDATE users SET work_status = 'working', work_status_at = ?, notify_reminders = 1, "
                     "decided_at = '2026-01-01T10:00:00', role = COALESCE(?, role) WHERE id = ?",
                     (svc.now_iso(), role, user["id"]))
        return svc.get_user(conn, user["id"])

    vera = person(1006, "Вера", "Кузнецова", "vera_k", role="trainer")
    artem = person(1001, "Артём", "Соколов", "artem_s")
    pyotr = person(1002, "Пётр", "Ильин", "pyotr_i")
    olga = person(1003, "Ольга", "Морозова", "olga_m")
    dmitry = person(1004, "Дмитрий", "Ковалёв", "dmitry_k")
    maria = person(1005, "Мария", "Лебедева", "maria_l")

    svc.create_point(conn, owner, "Азия", None,
                     {"tiers": [{"from": 21, "amount": 500}, {"from": 28, "amount": 1000}], "days": [0, 1, 2]})
    svc.create_point(conn, owner, "ТЦ «Галерея»", None)
    europa = svc.create_point(conn, owner, "Европа", None)
    app_settings.update(conn, {"team_limits_enabled": True, "team_daily_limit": 120, "ladder_enabled": True})
    # with «Обучение» the trainer has five tabs in the bottom menu — the case of BUG-9 stays on the stand
    training.set_access(conn, owner, vera["id"], True, svc.new_key())

    def shift(user: dict, d: date, start: str, end: str, volume: int, location: str) -> dict:
        # booked «the day before at noon» — before the deadline, whatever the real clock says
        return svc.create_shift(conn, user, d, {"start_time": start, "end_time": end, "volume": volume, "location": location},
                                svc.new_key(), now=at(d - timedelta(days=1), "12:00")).shift

    def worked(user: dict, s: dict, fact: int) -> None:
        d = date.fromisoformat(s["shift_date"])
        reports.submit(conn, user, s["id"], fact, "photo-file-id", "app", svc.new_key(), now=at(d, "23:30"))
        reports.review(conn, owner, s["id"], "approve", svc.new_key())

    # the demo employee's days
    worked(artem, shift(artem, day(-2), "17:00", "23:00", 15, "Азия"), 15)
    worked(artem, shift(artem, day(-1), "10:00", "16:00", 20, "ТЦ «Галерея»"), 24)
    shift(artem, day(0), "10:00", "16:00", 15, "Азия")
    shift(artem, day(1), "10:00", "16:00", 20, "ТЦ «Галерея»")
    svc.pre_declare_off(conn, artem, day(2), svc.new_key(), now=at(day(1), "12:00"))
    shift(artem, day(7), "17:00", "23:00", 15, "Азия")
    shift(artem, day(9), "10:00", "16:00", 20, "Европа")

    # the team around them
    shift(pyotr, day(-2), "10:00", "16:00", 40, "ТЦ «Галерея»")
    shift(olga, day(-2), "10:00", "16:00", 40, "Европа")
    shift(maria, day(-2), "12:00", "18:00", 25, "ТЦ «Галерея»")          # 15 + 105 — full
    shift(pyotr, day(-1), "10:00", "16:00", 40, "ТЦ «Галерея»")
    shift(olga, day(-1), "17:00", "23:00", 40, "Азия")
    shift(dmitry, day(-1), "12:00", "18:00", 15, "Европа")               # 20 + 95 — five left
    shift(pyotr, day(0), "17:00", "23:00", 40, "Азия")
    shift(olga, day(0), "12:00", "18:00", 40, "Европа")
    shift(vera, day(0), "12:00", "18:00", 20, "ТЦ «Галерея»")            # 15 + 100 — five left
    shift(maria, day(1), "17:00", "23:00", 30, "Азия")                   # 20 + 30
    shift(vera, day(2), "12:00", "18:00", 25, "ТЦ «Галерея»")
    shift(pyotr, day(3), "10:00", "16:00", 40, "ТЦ «Галерея»")
    shift(olga, day(3), "12:00", "18:00", 40, "Европа")
    shift(dmitry, day(3), "17:00", "23:00", 40, "Азия")                  # full — the employee asks to go out
    limits.create_request(conn, artem, day(3), 15, "Очень нужно выйти в этот день", svc.new_key())
    shift(olga, day(4), "12:00", "18:00", 30, "Европа")

    # 11.12: the points' statistics — eight weeks of outings on different weekdays, none nearer than two weeks (the
    # team limits of this week, the past one and the next stay as they are): «Азия» is strong on Fridays, so-so on
    # Tuesdays, weak on Sundays and was worked on a Monday once only; «Галерея» is the most popular point; «Европа»
    # is rated by hand and has the general limit of three with one person on Sundays. The demo employee is not
    # among the workers — his own picture in «График» stays as it is
    def last(weekday: int, back: int) -> date:
        return today - timedelta(days=(today.weekday() - weekday) % 7 or 7) - timedelta(weeks=back)

    def outing(user: dict, d: date, location: str, fact: int, plan: int = 20) -> None:
        stamp = at(d, "10:00").isoformat()
        conn.execute("INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status, "
                     "created_at, updated_at, fact_volume, report_state) "
                     "VALUES (?, ?, '10:00', '16:00', ?, ?, 'active', ?, ?, ?, 'approved')",
                     (user["id"], d.isoformat(), plan, location, stamp, stamp, fact))

    workers = (pyotr, olga, dmitry, maria, vera)
    for back in range(2, 10):
        for i, who in enumerate(workers[:4]):
            outing(who, last(4, back), "Азия", 19 + i % 2)        # Fridays: 95–100 % — «хорошая» by the system
        for i, who in enumerate(workers[1:4]):
            outing(who, last(1, back), "Азия", 15 + i)           # Tuesdays: 75–85 % — «средняя»
        for i, who in enumerate(workers[:3]):
            outing(who, last(6, back), "Азия", 10 + i)           # Sundays: 50–60 % — «плохая»
        if back == 6:
            for who in workers[3:]:                              # one Monday in eight weeks — too little to rate
                outing(who, last(0, back), "Азия", 20)
        for i, who in enumerate(workers):                        # Saturdays: the most popular point
            outing(who, last(5, back), "ТЦ «Галерея»", 20 + i)
            if i < 2:
                outing(who, last(2, back), "ТЦ «Галерея»", 18)   # Wednesdays
        for i, who in enumerate(workers[2:]):                    # Thursdays
            outing(who, last(3, back), "Европа", 17 + i)
    svc.update_point(conn, owner, europa["id"], {"capacity": 3, "capacity_days": {"6": 1},
                                                 "rating": {"0": "good", "3": "avg", "6": "bad"}})
    # 10.12: «Норма выходов» in the week card — the employee has a personal norm of two and meets it on any weekday
    # (the «closed» picture); the trainer keeps the common norm of three with two shifts of the week booked — the
    # «still to book» one
    violations.set_norm(conn, owner, artem["id"], 2, svc.new_key())
    # the rating has something to look at: balances come from real manual LP ops (the journal is alive),
    # statuses are set directly — the stand runs no weekly evaluation
    for who, status, total in ((owner, "PRIME", 860), (vera, "HUSTLER", 610), (pyotr, "CHAMP", 470),
                               (olga, "GRINDER", 310), (artem, "GRINDER", 275), (dmitry, "BROKE", 90)):
        lp.op(conn, owner, who["id"], "award", None, "Демо стенда", total, "Демо-баланс рейтинга", None, svc.new_key())
        conn.execute("UPDATE users SET ladder_status = ? WHERE id = ?", (status, who["id"]))
    lp.op(conn, owner, artem["id"], "deduct", None, "Дисциплина", 10, "Опоздание на смену", None, svc.new_key())
    # the rating shows how a place moved against last week's snapshot — the Monday job writes that snapshot
    # (ladder.snapshot_ranks); here last week's order differs from today's, so the arrows have something to say:
    # the owner gained 400 LP this week and passed two, Olga passed Artyom, he lost 10 for being late
    last_week = ((vera, 610), (pyotr, 470), (owner, 460), (artem, 275), (olga, 240), (dmitry, 90), (maria, 0))
    prev_ws = (week_start(today) - timedelta(days=7)).isoformat()
    for place, (who, total) in enumerate(last_week, start=1):
        conn.execute("INSERT INTO ladder_rank_snapshots (user_id, week_start, place, lp_total) VALUES (?, ?, ?, ?)",
                     (who["id"], prev_ws, place, total))
    catalog = []
    for title, rarity, icon in (("Неделя без опозданий", "rare", "star"), ("План перевыполнен ×3", "epic", "zap"),
                                ("Наставник новичка", "common", "trophy")):
        ach, _ = achievements.create_achievement(conn, owner, {"title": title, "rarity": rarity, "icon": icon,
                                                                 "condition_type": "manual",
                                                                 "description": "Демо-достижение стенда"},
                                                  svc.new_key())
        catalog.append(ach["id"])
    for ach_id, who in ((0, owner), (1, owner), (2, owner), (1, pyotr), (2, pyotr), (0, olga), (1, artem), (0, vera), (2, vera)):
        claim, _ = achievements.create_manual_claim(conn, owner, catalog[ach_id], who["id"], "Демо стенда", svc.new_key())
        achievements.decide_claim(conn, owner, claim["id"], True, None, svc.new_key())
    # the header shows the person's network beside the wordmark — as it does for real people
    net = networks.create(conn, owner, "Москва", svc.new_key())
    conn.execute("UPDATE users SET network_id = ?", (net["id"],))

    # 10.12: contacts for calls and «Обзвон». A second network gives the filter something to divide; the numbers
    # are written directly (the owner's way — as after a call), one person has none yet, one request waits for
    # a call; tomorrow's list is called through halfway
    north = networks.create(conn, owner, "Питер", svc.new_key())
    piters = [person(tg, first, last, username) for tg, first, last, username in
              ((1007, "Никита", "Орлов", "nikita_o"), (1008, "Полина", "Захарова", "polina_z"), (1009, "Семён", "Волков", "semen_v"))]
    # the three are here for the call list only — out of the rating, so its picture stays the same
    conn.execute("UPDATE users SET network_id = ?, rating_exempt = 1 WHERE id IN (?, ?, ?)",
                 (north["id"], *(u["id"] for u in piters)))
    # the trainer has no number yet — her profile shows the request to add one
    numbers = ((artem, "+7 900 123-45-67", "+7 902 765-43-21"), (pyotr, "+7 905 222-33-44", None),
               (olga, "+7 906 111-22-33", None), (dmitry, "+7 909 333-44-55", None),
               *zip(piters, ("+7 921 555-66-77", "+7 931 666-77-88", "+7 951 777-88-99"), (None, None, None)))
    for who, main, spare in numbers:
        extra = [{"phone": spare, "label": "Запасной"}] if spare else []
        contacts.admin_save(conn, owner, who["id"], {"contacts": [{"phone": main}, *extra]}, svc.new_key())
    contacts.submit(conn, dmitry, {"contacts": [{"phone": "+7 909 333-44-55"},
                                                 {"phone": "+7 985 000-11-22", "label": "Новый"}]}, svc.new_key())
    for who, result, note in ((artem, "yes", "Придёт к 09:45"), (maria, "no", "Заболел"), (pyotr, "later", "Перезвонить после 18:00"),
                              (olga, "no_answer", None), (vera, "yes", None), (piters[0], "no_answer", "Занято")):
        calllist.mark(conn, owner, who["id"], day(1), result, note, None, svc.new_key())
    # 10.12: events — a live «who makes more» with results, time and pace and two entries waiting for a review;
    # one for three chosen people tomorrow; two wheels of fortune: one has closed and waits to be called up and
    # turned, the other has been turned — the demo employee is its winner and has got his bonus
    now = svc.now_local().replace(second=0, microsecond=0)

    def made(title: str, mode: str, start: datetime, end: datetime, **kw) -> dict:
        return events.create(conn, owner, title=title, mode=mode, starts_at=start, ends_at=end, key=svc.new_key(), **kw)

    def scored(ev: dict, who: dict, value: int, moment: datetime, ok: bool = True) -> None:
        entry, _ = events.submit(conn, who, ev["id"], value, "photo-file-id", svc.new_key(), now=moment)
        events.review(conn, owner, entry["id"], ok, None if ok else "Скрин не тот", svc.new_key(),
                      now=moment + timedelta(minutes=3))

    start = now - timedelta(hours=2, minutes=10)
    live = made("Дневной марафон", "accumulative", start, now + timedelta(hours=2, minutes=50),
                prize="Наушники", prize_type="Подарок", description="Кто сделает больше всех за смену — забирает приз.")
    events.sync_participants(conn, start)
    scored(live, artem, 24, start + timedelta(hours=2))                    # two hours in the event — 12 шт./час
    scored(live, pyotr, 40, start + timedelta(hours=1, minutes=30))
    scored(live, olga, 18, start + timedelta(hours=2, minutes=5))
    for who, value, ago in ((dmitry, 14, 2), (maria, 9, 5)):                # under review — the cards for the staff
        events.submit(conn, who, live["id"], value, "photo-file-id", svc.new_key(), now=now - timedelta(minutes=ago))
    made("Смена лидеров", "first_to_reach", at(day(1), "10:00"), at(day(1), "18:00"), target=30,
         prize="На 1000 ₽", prize_type="Сертификат", audience=[artem["id"], pyotr["id"], olga["id"]],
         description="Гонка для троих: кто первым сделает 30 шт. и подтвердит скриншот.")

    turned = made("Колесо удачи: вечерняя смена", "raffle", at(day(-2), "14:00"), at(day(-2), "22:00"), target=20,
                  prize="Премия 1 000 ₽", prize_type="Деньги")
    events.sync_participants(conn, at(day(-2), "14:00"))
    for who, value, hhmm in ((artem, 22, "16:10"), (pyotr, 28, "17:30"), (olga, 21, "19:00"), (maria, 26, "20:15")):
        scored(turned, who, value, at(day(-2), hhmm))
    events.finish_due(conn, at(day(-2), "23:00"))
    evening = at(day(-2), "22:30")
    events.raffle_invite(conn, owner, turned["id"], svc.new_key(), now=evening)
    for i in range(4):  # the wheel turns until it lands on the demo employee — the winner's card is the picture
        _, spin, _ = events.raffle_spin(conn, owner, turned["id"], True, svc.new_key(), now=evening + timedelta(minutes=2 * i))
        if spin["winner_id"] == artem["id"]:
            break
    events.raffle_bonus(conn, owner, turned["id"], 1000, svc.new_key())
    waiting = made("Колесо удачи: дневная смена", "raffle", at(day(-1), "10:00"), at(day(-1), "18:00"), target=20,
                   prize="Наушники", prize_type="Подарок", raffle_auto_min=3)
    events.sync_participants(conn, at(day(-1), "10:00"))
    for who, value, hhmm in ((artem, 25, "12:20"), (pyotr, 20, "13:40"), (olga, 34, "15:05")):
        scored(waiting, who, value, at(day(-1), hhmm))
    scored(waiting, dmitry, 20, at(day(-1), "16:00"), ok=False)            # the screenshot wasn't accepted — out of the wheel
    events.finish_due(conn, at(day(-1), "19:00"))
    # 10.12: «Дуэль» — the demo employee is in six. A race that waits for his own answer; one by entries where he can
    # send a result right now (10 to 13); one by yesterday's report (he leads 24:0); one by entries with a fine at
    # stake (his last result is on check); one tied to the live event (he is behind); and one he won the day before
    # yesterday — a text prize, no money
    def duel(title: str, one: dict, two: dict, made: datetime, **kw) -> dict:
        return duels.create(conn, owner, title=title, user_a=one["id"], user_b=two["id"], key=svc.new_key(), now=made,
                            **kw)

    def sent(duel: dict, who: dict, value: int, moment: datetime) -> None:
        entry, _ = duels.submit(conn, who, duel["id"], value, "photo-file-id", svc.new_key(), moment)
        duels.review(conn, owner, entry["id"], True, None, svc.new_key(), moment + timedelta(minutes=3))

    won = duel("Дуэль дня", artem, maria, at(day(-2), "16:00"), source=duels.ENTRIES, format=duels.MOST,
               stake_type=duels.PRIZE, stake_text="энергетик", starts_at=at(day(-2), "17:00"),
               ends_at=at(day(-2), "22:00"), description="Кто сделает больше за вечер. Проигравший приносит победителю энергетик.")
    for who, hhmm in ((maria, "16:10"), (artem, "16:20")):
        duels.accept(conn, who, won["id"], svc.new_key(), at(day(-2), hhmm))
    for who, value, hhmm in ((artem, 12, "18:00"), (maria, 9, "18:30"), (artem, 11, "20:00"), (maria, 10, "21:00")):
        sent(won, who, value, at(day(-2), hhmm))
    duels.due(conn, at(day(-2), "22:20"))                                   # 23 to 19 — the prize is his
    tied = duel("Дуэль на марафоне", artem, pyotr, now, source=duels.EVENT, format=duels.MOST, event_id=live["id"],
                stake_type=duels.NONE, description="Считается подтверждённое в «Дневном марафоне». Сдавать ничего не нужно.")
    sparring = duel("Вечерний спарринг", artem, dmitry, start - timedelta(minutes=15), source=duels.ENTRIES,
                    format=duels.MOST, stake_type=duels.FINE, stake_amount=5, starts_at=start,
                    ends_at=now + timedelta(hours=2, minutes=50), description="Кто сделает больше до конца дня.")
    race = duel("Гонка до 30", maria, artem, now, source=duels.ENTRIES, format=duels.FIRST, target=30,
                stake_type=duels.NONE, starts_at=now + timedelta(hours=3), ends_at=now + timedelta(hours=8),
                description="Кто первым сделает 30 шт. и подтвердит скриншот.")
    by_report = duel("Вчерашний отчёт", pyotr, artem, now, source=duels.REPORT, format=duels.MOST, report_date=day(-1),
                     ends_at=at(day(1), "23:59"), stake_type=duels.NONE,
                     description="Считается принятый отчёт за смену. Сдавать ничего не нужно.")
    sprint = duel("Утренний спурт", olga, artem, now - timedelta(hours=1, minutes=15), source=duels.ENTRIES,
                  format=duels.MOST, stake_type=duels.NONE, starts_at=now - timedelta(hours=1),
                  ends_at=now + timedelta(minutes=55), description="Кто больше сделает за отведённое время.")
    for who, minutes in ((dmitry, 12), (artem, 8)):                         # both said yes before the start
        duels.accept(conn, who, sparring["id"], svc.new_key(), start - timedelta(minutes=minutes))
    for who, value, minutes in ((artem, 8, 105), (dmitry, 6, 95), (artem, 10, 50), (dmitry, 8, 40)):
        sent(sparring, who, value, start + timedelta(minutes=minutes))       # 18 to 14
    duels.submit(conn, artem, sparring["id"], 7, "photo-file-id", svc.new_key(),
                 start + timedelta(minutes=125))                            # on check — the card for the staff
    for who, minutes in ((olga, 70), (artem, 68)):
        duels.accept(conn, who, sprint["id"], svc.new_key(), now - timedelta(minutes=minutes))
    for who, value, minutes in ((olga, 13, 40), (artem, 10, 20)):
        sent(sprint, who, value, now - timedelta(minutes=minutes))           # 13 to 10 — he may send again
    for who in (pyotr, artem):                                              # the event duel and the report one are on
        duels.accept(conn, who, tied["id"], svc.new_key(), now)
        duels.accept(conn, who, by_report["id"], svc.new_key(), now)
    duels.accept(conn, maria, race["id"], svc.new_key(), now)               # the employee hasn't answered yet
    conn.commit()
    # fresh rows: the seed changed the three after creating them (status, role, the employee's norm)
    return {name: svc.get_user(conn, u["id"]) for name, u in (("owner", owner), ("trainer", vera), ("employee", artem))}


def init_data() -> dict[str, str]:
    """Signed Telegram init data for each of the three people — what the stub hands to the app."""
    return {role: sign_init_data(person, settings.bot_token) for role, person in PEOPLE.items()}


STUB = """<script>(function () {
  var init = %s, people = %s;
  var as = new URLSearchParams(location.search).get("as");
  if (as) { try { localStorage.setItem("stand-as", as); } catch (e) {} }
  else { try { as = localStorage.getItem("stand-as"); } catch (e) {} }
  if (!init[as]) as = "employee";
  var noop = function () {};
  window.Telegram = { WebApp: {
    initData: init[as], initDataUnsafe: { user: people[as], start_param: "" },
    colorScheme: window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light",
    version: "8.0", platform: "ios",
    ready: noop, expand: noop, close: noop, isVersionAtLeast: function () { return true; },
    setHeaderColor: noop, setBackgroundColor: noop, onEvent: noop, offEvent: noop,
    openTelegramLink: function (url) { window.open(url, "_blank"); },
    requestWriteAccess: function (cb) { cb(true); },
    enableClosingConfirmation: noop, disableClosingConfirmation: noop, disableVerticalSwipes: noop,
    HapticFeedback: { notificationOccurred: noop, impactOccurred: noop, selectionChanged: noop },
    BackButton: { show: noop, hide: noop, onClick: noop, offClick: noop },
  } };
})();</script>"""


def stub_script() -> str:
    return STUB % (json.dumps(init_data()), json.dumps(PEOPLE, ensure_ascii=False))


class StandApp:
    """The app itself, with the Telegram stub put into every HTML page — after the SDK tag in <head>, so the stub wins."""

    def __init__(self, app, script: str):
        self.app = app
        self.script = script.encode()

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else "x"
        if scope["type"] != "http" or path.startswith("/api/") or "." in path.rsplit("/", 1)[-1]:
            return await self.app(scope, receive, send)
        start: dict = {}
        chunks: list[bytes] = []

        async def capture(message):
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body" and message.get("body"):
                chunks.append(message["body"])

        await self.app(scope, receive, capture)
        headers = [(k, v) for k, v in start.get("headers", []) if k.lower() not in (b"content-length", b"content-encoding")]
        body = b"".join(chunks)
        if any(k.lower() == b"content-type" and b"text/html" in v for k, v in headers):
            body = body.replace(b"</head>", self.script + b"</head>", 1)
        headers.append((b"content-length", str(len(body)).encode()))
        await send({"type": "http.response.start", "status": start.get("status", 200), "headers": headers})
        await send({"type": "http.response.body", "body": body})


def main() -> None:
    conn = connect(os.environ["DB_PATH"])
    seed(conn)
    # the «New Year mood» is on on the stand so that it can be looked at (STAND_SNOW=0 turns it off); the seed
    # itself leaves it off — the tests check that it is off by default
    if os.environ.get("STAND_SNOW", "1") != "0":
        app_settings.update(conn, {"festive_theme": True})
    app = StandApp(create_app(conn, Notifier(SilentBot(), conn), "stand_bot"), stub_script())
    host, port = os.environ.get("STAND_HOST", "0.0.0.0"), int(os.environ.get("STAND_PORT", "8090"))
    print(f"stand: http://127.0.0.1:{port}/?as=employee  (trainer, owner) · demo database in {WORK}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
