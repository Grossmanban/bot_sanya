"""Local stand: the Mini App in an ordinary browser — the API, the built frontend and a demo database in one process,
with a stub of Telegram.WebApp, so the app opens outside Telegram exactly as the staff see it.

    python scripts/stand.py            # from backend/; the image or FRONTEND_DIST must hold the built frontend

Open http://127.0.0.1:8090/?as=employee (also `trainer`, `owner`); the person is remembered by the browser.
STAND_ADMIN=1 adds a fourth person — an administrator (`?as=admin`): «Настройки» without the owner's groups, «Фонд» closed.
Nothing here touches production: the bot token is a dummy, polling is off, the database is a temporary file.
In Docker — the image built from the repository Dockerfile:

    docker build -t bot_sanya-stand .
    docker run -d --name stand -p 127.0.0.1:8090:8090 bot_sanya-stand python scripts/stand.py

The demo data (seed) is counted from today, so the picture is the same on any weekday; tests/test_stand.py keeps
it working after changes to the schedule rules.
"""

import asyncio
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

from app import (achievements, app_settings, calllist, contacts, duels, events, finance, fund, limits, lp, media,  # noqa: E402
                 networks, payouts, recruiting, reports, training, violations)
from app import services as svc  # noqa: E402
from app.api import create_app  # noqa: E402
from app.auth import sign_init_data  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import connect  # noqa: E402
from app.notify import Notifier  # noqa: E402
from app.timeutil import now_local, week_start  # noqa: E402

# the three people the stand can be opened as (their Telegram objects)
PEOPLE = {
    "owner": {"id": 999, "first_name": "Саня", "last_name": "Владелец", "username": "boss"},
    "trainer": {"id": 1006, "first_name": "Вера", "last_name": "Кузнецова", "username": "vera_k"},
    "employee": {"id": 1001, "first_name": "Артём", "last_name": "Соколов", "username": "artem_s"},
}
# the fourth one, only with STAND_ADMIN=1 (11.12): the trainer has no «Настройки» at all, so the view without the
# owner's groups («Ставки и расчёты», «Финансовая система») can be looked at only as an administrator
ADMIN = {"id": 1010, "first_name": "Игорь", "last_name": "Смирнов", "username": "igor_s"}


class SilentBot:
    """The stand's «bot»: answers every send and remembers nothing."""

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None, disable_web_page_preview=None, **kw):
        return SimpleNamespace(message_id=1)

    async def send_document(self, chat_id, document, caption=None, **kw):
        return SimpleNamespace(message_id=1)

    async def send_photo(self, chat_id, photo, caption=None, **kw):
        return SimpleNamespace(message_id=1)


def seed(conn, admin: bool = False) -> dict:
    """A plausible week around today: two worked days, a shift today without a report, one tomorrow, a day off,
    a full day with a pending request, two shifts next week. The team fills the day limit (120): two days ago and
    the day after tomorrow are full, yesterday and today are nearly full. Returns the three people (with `admin` —
    and the administrator)."""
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
    fund_demo(conn, owner, day)                                              # «Фонд»: the owner's finance section
    fund_auto_demo(conn, owner, {"pyotr": pyotr, "dmitry": dmitry, "nikita": piters[0]}, day)  # its automatic sources
    conn.commit()
    # fresh rows: the seed changed the three after creating them (status, role, the employee's norm)
    people = {name: svc.get_user(conn, u["id"]) for name, u in (("owner", owner), ("trainer", vera), ("employee", artem))}
    if admin:
        people["admin"] = add_admin(conn)
    return people


def add_admin(conn) -> dict:
    """The stand's administrator (STAND_ADMIN=1): settings without the owner's groups, no rates, «Фонд» is closed."""
    user, _ = svc.create_registration(conn, ADMIN["id"], ADMIN["username"], ADMIN["first_name"], ADMIN["last_name"])
    user, _ = svc.decide_registration(conn, user["id"], True, 999)
    conn.execute("UPDATE users SET work_status = 'working', work_status_at = ?, notify_reminders = 1, role = 'admin' "
                 "WHERE id = ?", (svc.now_iso(), user["id"]))
    conn.commit()
    return svc.get_user(conn, user["id"])


def receipt_png(variant: int = 0) -> bytes:
    """A «receipt» picture for the stand — a white sheet with grey text lines (no Pillow here, so the PNG is made
    by hand). The stand's bot is a stub, so a receipt is stored as a local file and goes through the real route."""
    import struct
    import zlib

    width, height = 360, 480
    widths = (296, 184, 248, 132, 264, 208, 160, 288, 120, 232, 176, 256, 144)
    dark, grey, light = b"\x1f\x29\x37", b"\x3a\x44\x50", b"\x9a\xa3\xad"
    rows = []
    for y in range(height):
        row = bytearray(b"\xff" * (width * 3))
        bar = None                                   # (ink, from, to) of a horizontal stroke
        if 28 <= y < 48:                             # the shop's name
            bar = dark, 32, 32 + (232 if variant == 0 else 176)
        elif 60 <= y < 66:                           # the line under it
            bar = light, 32, 328
        elif y >= 92 and (y - 92) % 30 < 9 and y < 360:   # the lines of the check
            bar = grey, 32, 32 + widths[((y - 92) // 30 + variant * 5) % len(widths)]
        elif 392 <= y < 404:                         # the total
            bar = dark, 32, 328
        if bar:
            ink, x0, x1 = bar
            row[x0 * 3:x1 * 3] = ink * (x1 - x0)
        if 428 <= y < 462:                           # the barcode: strokes of two widths
            for x in range(40 + variant * 4, 320, 8):
                thick = 4 if (x // 8 + variant) % 3 else 2
                row[x * 3:(x + thick) * 3] = dark * thick
        rows.append(b"\x00" + bytes(row))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))


def fund_demo(conn, owner: dict, day) -> None:
    """11.12 (ТЗ финансовой системы): «Фонд» on the stand — switched on, tasks in every state, expenses of every
    status, two checks and a correction. Everything is made by the real logic (fund.py), so the balances and the
    audit are true; then the stamps are moved back — the history is two months long, not one minute."""
    key = svc.new_key
    fund.update_settings(conn, owner, {"finance_enabled": True, "finance_reserve_target": 150_000,
                                       "finance_big_expense": 30_000}, key())
    sources = {s["kind"]: s for s in fund.sources_view(conn)["items"]}
    loan = fund.add_source(conn, owner, "Возврат займа", key())["source"]

    def top_up(source: dict, amount: int, paid: int | None = None, note: str | None = None) -> dict:
        """A manual accrual in a task of its own — paid in full, in part or not at all."""
        task = fund.add_accrual(conn, owner, source["id"], amount, None, "task", key())["task"]
        if paid:
            fund.pay_task(conn, owner, task["id"], paid, note, key())
        return task

    top_up(sources["manual"], 250_000, 250_000, "Перевод с карты")
    top_up(loan, 120_000, 120_000)
    top_up(sources["manual"], 7_500)                                         # ждёт взноса
    top_up(sources["manual"], 4_200)                                         # и ещё одна — их можно объединить
    duplicate = top_up(sources["manual"], 3_000)
    fund.annul_task(conn, owner, duplicate["id"], "Дубликат: этот взнос уже учтён", key())

    def sub(category: str, title: str) -> dict:
        return fund.add_subcategory(conn, owner, category, title, key())["subcategory"]

    rent, services, gear = sub("ops", "Аренда"), sub("ops", "Сервисы"), sub("ops", "Оборудование")
    parties, trips, gifts = sub("team", "Корпоративы"), sub("team", "Поездки"), sub("team", "Подарки")
    urgent, unforeseen = sub("reserve", "Срочный ремонт"), sub("reserve", "Непредвиденное")

    def expense(title: str, category: str, amount: int, when: date, status: str = "posted", **fields) -> dict:
        return fund.create_expense(conn, owner, {"title": title, "category": category, "amount": amount,
                                                 "expense_date": when.isoformat(), "status": status, **fields}, key())["expense"]

    receipt, receipt2 = media.save_local(receipt_png(0), "png"), media.save_local(receipt_png(1), "png")
    expense("Аренда офиса", "ops", 45_000, day(-15), subcategory_id=rent["id"], comment="Декабрь", media=[receipt])
    expense("Серверы и сервисы", "ops", 8_400, day(-13), subcategory_id=services["id"], description="VPS, домены, подписки")
    expense("Премия команде", "team", 20_000, day(-12))
    equipment = expense("Оборудование для точки", "ops", 24_000, day(-11), subcategory_id=gear["id"], media=[receipt, receipt2])
    fund.refund_expense(conn, owner, equipment["id"], 6_000, "Часть заказа вернули", key())
    expense("Корпоратив", "team", 35_000, day(-9), subcategory_id=parties["id"])
    wrong = expense("Повторный счёт за интернет", "ops", 5_000, day(-8))
    fund.annul_expense(conn, owner, wrong["id"], "Счёт оплачен дважды", key())
    expense("Ноутбук для стажёра", "ops", 62_000, day(-6), subcategory_id=gear["id"])      # крупный — above the threshold
    expense("Ремонт автомобиля", "reserve", 15_000, day(-5), subcategory_id=urgent["id"])
    stationery = expense("Канцелярия", "ops", 1_800, day(-3))
    fund.hide_expense(conn, owner, stationery["id"], True, key())
    expense("Подарки к Новому году", "team", 12_000, day(4), status="draft", subcategory_id=gifts["id"])
    expense("Поездка в Петербург", "team", 48_000, day(6), status="planned", subcategory_id=trips["id"])
    # yesterday the queue was collected into one task and paid in part; one accrual is still waiting in the queue
    for source, amount in ((sources["manual"], 12_000), (loan, 8_000)):
        fund.add_accrual(conn, owner, source["id"], amount, None, "queue", key())
    partial = fund.create_task(conn, owner, None, None, key())["task"]
    fund.pay_task(conn, owner, partial["id"], 15_000, None, key())
    fund.add_accrual(conn, owner, sources["manual"]["id"], 2_300, "До конца месяца", "queue", key())
    fund.reconcile(conn, owner, fund.balances(conn)["total"], "Сверка в конце месяца", key())
    first_inflow = conn.execute("SELECT id FROM fund_ops WHERE kind = 'inflow' ORDER BY id LIMIT 1").fetchone()[0]
    fund.correct_op(conn, owner, first_inflow, -350, "Опечатка во взносе: внесено на 350 ₽ меньше", key())
    fund.reconcile(conn, owner, fund.balances(conn)["total"] - 350, None, key())         # the last check: a shortage

    # The stamps go back in time, so the story reads as one history — the audit is listed by its number, and the
    # dates must not go forward again on the way down. From the oldest: the switch, the shares and the source
    # (70 days), the tasks of the first top-ups (one every four days), the kinds of expenses, the expenses of the
    # last three weeks, yesterday's collection of the queue, today's two checks with a correction between them.
    # `back` moves one value by the number of days: a payment with its task, an operation of an expense with the
    # expense's date.
    now = now_local()                                                          # the clock the rows are stamped with

    def back(table: str, column: str, days) -> None:
        for (row_id,) in conn.execute(f"SELECT id FROM {table} ORDER BY id").fetchall():
            value = conn.execute(f"SELECT {column} FROM {table} WHERE id = ?", (row_id,)).fetchone()[0]
            if value:
                moment = datetime.fromisoformat(value) - timedelta(days=days(row_id))
                conn.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", (moment.isoformat(timespec="seconds"), row_id))

    def age_of(table: str, row_id: int) -> float:
        """How many days ago the row was — after its own stamp has been moved back."""
        return (now - datetime.fromisoformat(conn.execute(f"SELECT created_at FROM {table} WHERE id = ?", (row_id,)).fetchone()[0])).total_seconds() / 86_400

    def expense_age(row_id: int) -> float:
        """An expense's rows take the expense's date (a planned future expense was entered two days and a half ago)."""
        return max(2.5, (day(0) - date.fromisoformat(conn.execute(
            "SELECT expense_date FROM fund_expenses WHERE id = ?", (row_id,)).fetchone()[0])).days)

    tasks = [r[0] for r in conn.execute("SELECT id FROM fund_tasks ORDER BY id")]
    task_age = {task_id: 34 - 4 * i for i, task_id in enumerate(tasks)}    # №1 — 34 days ago, the fifth one — 18
    task_age[tasks[-1]] = 1                                                 # the last one was collected from the queue yesterday
    for column in ("created_at", "updated_at", "closed_at"):
        back("fund_tasks", column, lambda row_id: task_age[row_id])
    # the lines of a task's history move with the task — they are kept inside the task itself
    for task_id, created, history in conn.execute("SELECT id, created_at, history FROM fund_tasks").fetchall():
        shift = now - datetime.fromisoformat(created)
        lines = json.loads(history or "[]")
        for line in lines:
            line["at"] = (datetime.fromisoformat(line["at"]) - shift).isoformat(timespec="seconds")
        conn.execute("UPDATE fund_tasks SET history = ? WHERE id = ?", (json.dumps(lines, ensure_ascii=False), task_id))

    def accrual_age(row_id: int) -> float:
        task_id = conn.execute("SELECT task_id FROM fund_accruals WHERE id = ?", (row_id,)).fetchone()[0]
        return age_of("fund_tasks", task_id) if task_id else 0.5            # without a task — today, half a day ago

    back("fund_accruals", "created_at", accrual_age)
    back("fund_payments", "created_at", lambda row_id: age_of("fund_tasks", conn.execute(
        "SELECT task_id FROM fund_payments WHERE id = ?", (row_id,)).fetchone()[0]))
    for column in ("created_at", "updated_at", "posted_at", "annulled_at"):
        back("fund_expenses", column, expense_age)
    back("fund_refunds", "created_at", lambda row_id: expense_age(conn.execute(          # the day after the expense
        "SELECT expense_id FROM fund_refunds WHERE id = ?", (row_id,)).fetchone()[0]) - 1)

    def op_age(row_id: int) -> float:
        payment, expense_id, kind = conn.execute(
            "SELECT payment_id, expense_id, kind FROM fund_ops WHERE id = ?", (row_id,)).fetchone()
        if payment:
            return age_of("fund_payments", payment)
        if not expense_id:
            return 0                                                            # the correction — today's
        if kind == "refund":                                                    # the day the money came back
            return age_of("fund_refunds", conn.execute(
                "SELECT id FROM fund_refunds WHERE expense_id = ?", (expense_id,)).fetchone()[0])
        return expense_age(expense_id)

    back("fund_ops", "created_at", op_age)
    back("fund_source_rules", "created_at", lambda row_id: 70)              # both checks are today's — their stamps stay

    # A line of the audit is dated by what it tells about, after that row was moved back. Lines about one thing at
    # one moment keep their order, a minute apart. The switch and the source are the oldest, two and a half months
    # ago; the kinds of expenses were entered after the first top-ups and before the first of them.
    def stamp(table: str, row_id, column: str = "created_at") -> datetime:
        return datetime.fromisoformat(conn.execute(f"SELECT {column} FROM {table} WHERE id = ?", (row_id,)).fetchone()[0])

    def audit_moment(action: str, entity: str, entity_id) -> datetime:
        if entity == "task":
            return stamp("fund_tasks", entity_id, "created_at" if action == "task_created" else "updated_at")
        if entity == "accrual":
            return stamp("fund_accruals", entity_id)
        if entity == "expense":
            if action == "expense_refunded":
                return stamp("fund_refunds", conn.execute(
                    "SELECT id FROM fund_refunds WHERE expense_id = ?", (entity_id,)).fetchone()[0])
            return stamp("fund_expenses", entity_id, "created_at" if action == "expense_created" else "updated_at")
        if entity == "op":
            return stamp("fund_ops", entity_id)
        if entity == "reconciliation":
            return stamp("fund_reconciliations", entity_id)
        if entity == "subcategory":
            return now - timedelta(days=17, minutes=-entity_id)
        if entity in ("settings", "split"):
            return now - timedelta(days=70)
        if entity == "source":
            return now - timedelta(days=70, minutes=-entity_id)
        return now - timedelta(days=1)

    turns: dict[tuple[datetime, str, int], int] = {}
    for row_id, action, entity, entity_id in conn.execute(
            "SELECT id, action, entity, entity_id FROM fund_audit ORDER BY id").fetchall():
        moment = audit_moment(action, entity, entity_id)
        turn = turns.get((moment, entity, entity_id), 0)
        turns[(moment, entity, entity_id)] = turn + 1
        conn.execute("UPDATE fund_audit SET created_at = ? WHERE id = ?",
                     ((moment + timedelta(minutes=turn)).isoformat(timespec="seconds"), row_id))


def fund_auto_demo(conn, owner: dict, who: dict, day) -> None:
    """11.12 (этап 2 «Фонда»): the automatic sources on the stand. A real payout of a past week (the fund's
    reconciliation takes the laziness tax of a lazy day, the company's part of a fine closed by the payout and a
    confirmed referral stage — from what has already happened), its task paid in full, then the payout annulled —
    the task needs a check; the second payout of the same week already waits for its top-up, and the referral
    accrual waits in the queue. Everything is made by the real logic (payouts, finance, recruiting,
    fund.sync_events), so the accruals and the audit are true. The fund's events are today's: their stamps are not
    moved back (they follow the manual story of `fund_demo`). `who` — Пётр and Дмитрий (the payout), Никита (the
    invited)."""
    key = svc.new_key

    def sync(scope: dict) -> None:
        asyncio.run(fund.sync_events(conn, None, scope))

    fund.update_settings(conn, owner, {"finance_mod_calc": True, "finance_mod_payouts": True,
                                       "finance_mod_fines": True, "finance_mod_referrals": True,
                                       "finance_mod_notify": True}, key())
    pyotr, dmitry, nikita = who["pyotr"], who["dmitry"], who["nikita"]
    for u in (pyotr, dmitry):  # approved payment details — the payout goes only to them
        conn.execute("""INSERT OR IGNORE INTO payment_profiles (user_id, phone, bank, recipient, updated_at, updated_by)
                        VALUES (?, '+79000000000', 'Сбербанк', ?, datetime('now'), 999)""",
                     (u["id"], f"{u['last_name']} {u['first_name']}"))
    # three months ago at the warehouse — an empty week of the seed (its outings end with the tenth week back),
    # so the schedule's own picture (this week, the past one, the points' statistics) stays as it is; «Склад» is
    # not a point, so the points do not count it. Tuesday was a lazy day for both: the team was given the whole
    # plan, they made less
    monday = week_start(day(0)) - timedelta(weeks=12)
    week_end = monday + timedelta(days=6)

    def went(user: dict, offset: int, fact: int) -> None:
        stamp = datetime(monday.year, monday.month, monday.day, 10, 0, tzinfo=settings.tz) + timedelta(days=offset)
        conn.execute("INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status, "
                     "created_at, updated_at, fact_volume, report_state) "
                     "VALUES (?, ?, '10:00', '16:00', 20, 'Склад', 'active', ?, ?, ?, 'approved')",
                     (user["id"], (monday + timedelta(days=offset)).isoformat(), stamp.isoformat(timespec="seconds"),
                      stamp.isoformat(timespec="seconds"), fact))

    for user, days in ((pyotr, ((1, 10), (2, 22), (3, 20), (5, 25))), (dmitry, ((1, 8), (2, 24), (4, 21)))):
        for offset, fact in days:
            went(user, offset, fact)
    lazy_day = (monday + timedelta(days=1)).isoformat()
    issued = conn.execute("SELECT COALESCE(SUM(volume), 0) FROM shifts WHERE shift_date = ? "
                          "AND status NOT IN ('withdrawn','removed') AND start_time IS NOT NULL", (lazy_day,)).fetchone()[0]
    conn.execute("INSERT INTO day_actuals (day, actual, plan, met, set_by, set_at) VALUES (?, ?, ?, 1, 999, ?) "
                 "ON CONFLICT(day) DO UPDATE SET actual = excluded.actual, plan = excluded.plan",
                 (lazy_day, issued, issued, datetime(monday.year, monday.month, monday.day, 20, 0, tzinfo=settings.tz)
                  .isoformat(timespec="seconds")))
    # the fine the payout will close: 3 units, 100 ₽ of it is the customer's fine (not for the fund)
    finance.create(conn, owner, pyotr["id"], "fine", None, "Опоздание на смену", key(), units=3,
                   customer_amount=100, event_date=date.fromisoformat(lazy_day))
    # the referral: Пётр invited Никита; the first stage of the internship is confirmed (no bonus to the referrer)
    invited_at = datetime(monday.year, monday.month, monday.day, 12, 0, tzinfo=settings.tz) - timedelta(days=20)
    cur = conn.execute("""INSERT INTO applications (user_id, status, full_name, age, metro, min_days, training_days,
                         communication, referrer_id, consent_at, created_at)
                         VALUES (?, 'internship', ?, 25, 'Пионерская', 3, '[1, 3]', 8, ?, ?, ?)""",
                        (nikita["id"], svc.full_name(nikita), pyotr["id"], invited_at.isoformat(timespec="seconds"),
                         invited_at.isoformat(timespec="seconds")))
    conn.execute("UPDATE users SET referrer_id = ? WHERE id = ?", (pyotr["id"], nikita["id"]))
    recruiting.confirm_stage(conn, owner, cur.lastrowid, 1, 40, 0, key())
    sync({"application": cur.lastrowid})

    title = f"Зарплата {monday:%d.%m}–{week_end:%d.%m}"
    choices = lambda amounts: [{"user_id": u["id"], "include": True, "amount": a} for u, a in amounts]  # noqa: E731
    first = payouts.commit(conn, owner, title, monday, week_end, payouts.Rates.from_dict(None), None,
                           choices(((pyotr, 11_000), (dmitry, 11_500))), [], [], key())
    sync({"batch": first["id"]})
    task = next(t for t in fund.tasks_view(conn, "open")["items"] if first["id"] in (t["payout_ids"] or []))
    fund.pay_task(conn, owner, task["id"], task["left"], "Налог на лень и штраф за прошлую неделю", key())
    # the payout is annulled after the money came in: its accruals expect nothing now — the task needs a check
    payouts.annul(conn, owner, first["id"], "Сумма введена неверно — зафиксирую выплату заново", False, key())
    sync({"batch": first["id"]})
    # the same week again, with the right sums: new accruals and a new task waiting for the top-up
    second = payouts.commit(conn, owner, title, monday, week_end, payouts.Rates.from_dict(None), None,
                            choices(((pyotr, 12_000), (dmitry, 11_500))), [], [], key())
    sync({"batch": second["id"]})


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
    with_admin = os.environ.get("STAND_ADMIN") == "1"
    seed(conn, admin=with_admin)
    if with_admin:
        PEOPLE["admin"] = ADMIN  # the stub signs the init data of exactly these people
    # the «New Year mood» is on on the stand so that it can be looked at (STAND_SNOW=0 turns it off); the seed
    # itself leaves it off — the tests check that it is off by default
    if os.environ.get("STAND_SNOW", "1") != "0":
        app_settings.update(conn, {"festive_theme": True})
    app = StandApp(create_app(conn, Notifier(SilentBot(), conn), "stand_bot"), stub_script())
    host, port = os.environ.get("STAND_HOST", "0.0.0.0"), int(os.environ.get("STAND_PORT", "8090"))
    who = "trainer, owner, admin" if with_admin else "trainer, owner"
    print(f"stand: http://127.0.0.1:{port}/?as=employee  ({who}) · demo database in {WORK}", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
