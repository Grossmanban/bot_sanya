"""Scheduled messages: reminders, auto roster, fact requests, weekly report, DB backup.

Runs inside the main process. Every daily/weekly job is claimed in job_runs before it
sends anything, so a restart never sends it twice; a job only fires within a few hours
after its time, so a server that was down overnight doesn't spam stale messages.
"""

import asyncio
import logging
import sqlite3
import tempfile
from datetime import date, datetime, time, timedelta
from html import escape
from pathlib import Path

from aiogram.types import InlineKeyboardMarkup

from . import alice, app_settings, broadcasts, digest, duels, events, export, goals, groups, notify, ocr, polls, products, recruiting, reports, violations, waves
from . import backup as backup_kit
from . import services as svc
from .config import settings
from .db import transaction
from .notify import Notifier
from .timeutil import ddmm_wd, now_iso, now_local, week_dates

log = logging.getLogger(__name__)
WINDOW = timedelta(hours=3)


def _due(now: datetime, hhmm: str) -> bool:
    t = time.fromisoformat(hhmm)
    start = now.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
    return start <= now < start + WINDOW


def claim(conn: sqlite3.Connection, job: str, run_date: date) -> bool:
    with transaction(conn):
        cur = conn.execute(
            "INSERT OR IGNORE INTO job_runs (job, run_date, ran_at) VALUES (?, ?, ?)", (job, run_date.isoformat(), now_iso())
        )
    return cur.rowcount == 1


def _open_app() -> InlineKeyboardMarkup | None:
    from .bot import open_app_keyboard  # bot imports notify; import lazily to keep modules independent

    return open_app_keyboard()


async def tick(conn: sqlite3.Connection, notifier: Notifier, now: datetime | None = None) -> list[str]:
    """Run whatever is due. Returns the names of jobs that ran (for logs and tests)."""
    now = now or now_local()
    today = now.date()
    cfg = app_settings.get_all(conn)
    ran: list[str] = []

    async def daily(name: str, enabled: bool, at: str, fn, weekday: int | None = None):
        if not enabled or (weekday is not None and now.weekday() != weekday) or not _due(now, at):
            return
        if claim(conn, name, today):
            ran.append(name)
            try:
                await fn()
            except Exception:
                log.exception("job %s failed", name)

    async def safe(name: str, fn, *args):
        """10.12: one periodic job failing must not starve the ones after it — before, an error in the middle of the
        tick (one notice, one task) threw the rest out of it, every tick again. The error is logged, the tick goes on."""
        try:
            return await fn(*args)
        except Exception:
            log.exception("job %s failed", name)
            ran.append(f"{name}:failed")
            return None

    def plain(name: str, fn, *args):
        """The same for the steps that only read or write the database — they return a value, not a coroutine."""
        try:
            return fn(*args)
        except Exception:
            log.exception("job %s failed", name)
            ran.append(f"{name}:failed")
            return None

    await daily("eve_reminder", cfg["eve_reminder_enabled"], cfg["eve_reminder_time"],
                lambda: eve_reminders(conn, notifier, today + timedelta(days=1)))
    await daily("auto_raspred", cfg["auto_raspred_enabled"], cfg["auto_raspred_time"],
                lambda: auto_raspred(conn, notifier, today + timedelta(days=1)))
    await daily("week_reminder", cfg["week_reminder_enabled"], cfg["week_reminder_time"],
                lambda: week_reminders(conn, notifier, today), weekday=cfg["week_reminder_weekday"])
    await daily("weekly_report", cfg["weekly_report_enabled"], cfg["weekly_report_time"],
                lambda: weekly_report(conn, notifier, today), weekday=0)
    common = cfg["weekly_attendance_quota"] if cfg["attendance_check_enabled"] else 0
    await daily("attendance_check", common > 0 or violations.has_personal_norms(conn),
                cfg["attendance_check_time"], lambda: attendance_check(conn, notifier, today, common), weekday=0)
    # 01.12 LADDER: Monday — evaluate the past week, form promotion/demotion recommendations, snapshot ranks
    await daily("ladder_weekly", cfg["ladder_enabled"], "09:00",
                lambda: ladder_weekly(conn, notifier, today), weekday=0)
    # 01.12 LADDER: push status tags to the Telegram groups (needs the bot's can_manage_tags right)
    await daily("ladder_tags", cfg["ladder_enabled"] and cfg["ladder_group_tags"], "09:30",
                lambda: groups.sync_tags(conn, notifier.bot, notifier))
    # 01.12 LADDER: a met achievement condition becomes a claim to confirm (every ~5 min)
    if cfg["ladder_enabled"] and _every(conn, "achievement_detect", now, minutes=5):
        from . import achievements

        for c in achievements.detect(conn):
            ran.append("achievement")
            await safe("achievement", notifier.achievement_claim_new, c)
    await daily("daily_mark_reminder", cfg["daily_mark_enabled"], cfg["daily_mark_reminder_time"],
                lambda: notifier.mark_reminders(violations.unmarked(conn, today + timedelta(days=1)), today + timedelta(days=1),
                                                cfg["daily_mark_deadline"]))
    await daily("daily_mark_check", cfg["daily_mark_enabled"], cfg["daily_mark_deadline"],
                lambda: unmarked_check(conn, notifier, today + timedelta(days=1)))
    await daily("backup", cfg["backup_enabled"], cfg["backup_time"], lambda: backup(conn, notifier))
    await daily("global_actual_evening", cfg["global_actual_evening_enabled"], cfg["global_actual_evening_time"],
                lambda: notifier.global_actual_reminder(today, morning=False))
    await daily("global_actual_morning", cfg["global_actual_morning_enabled"], cfg["global_actual_morning_time"],
                lambda: notifier.global_actual_reminder(today - timedelta(days=1), morning=True))
    await daily("report_digest", cfg["report_digest_enabled"], cfg["report_digest_time"],
                lambda: report_digest(conn, notifier, today, cfg["report_digest_to"]))
    since = reports_since(conn, today)
    if cfg["fact_request_enabled"] and await safe("fact_request", fact_requests, conn, notifier, now,
                                                  cfg["fact_request_delay"], since):
        ran.append("fact_request")
    if cfg["report_reminder_enabled"] and await safe("report_reminder", report_reminders, conn, notifier, now,
                                                     cfg["report_reminder_lead"], since):
        ran.append("report_reminder")
    if await safe("no_show", no_shows, conn, notifier, now, since):
        ran.append("no_show")
    # 25.12 (ТЗ «Пешеходы» №10): напоминания о промежуточных скриншотах — каждые N часов от начала смены
    # (0 — выкл.) и итоговый скриншот за день в своё время; получателям решать нечего — это служебные сводки
    if cfg["workcheck_remind_every_hours"] and await safe("workcheck_remind", workcheck_reminders, conn, notifier,
                                                          now, cfg["workcheck_remind_every_hours"]):
        ran.append("workcheck_remind")
    await daily("workcheck_final", bool(cfg["workcheck_final_time"]), cfg["workcheck_final_time"] or "23:59",
                lambda: workcheck_final(conn, notifier, today))
    # ТЗ 28.10 §14: an urgent request for a day that has passed can't be decided any more — it closes by itself
    for shift in svc.expire_urgent(conn, today):
        ran.append("urgent_expired")
        await safe("urgent_expired", notifier.urgent_expired, shift)
    # 01.12: an approved over-limit exception nobody used by the end of its date expires (once)
    from . import limits

    for _ in limits.expire_approved(conn, now):
        ran.append("limit_expired")
    for event in events.finish_due(conn, now):
        ran.append("event_finished")
        if event["visibility"] != "hidden":  # a hidden event finishes quietly
            await safe("event_finished", notifier.event_finished, event)
    # 10.12 (просьба заказчика): everyone who may take part and is working joins an event by themselves when it
    # starts — nobody has to open it and press anything
    if plain("event_participants", events.sync_participants, conn, now):
        ran.append("event_participants")
    # 10.12: «Сегодня в 14:00 стартует…» half an hour before the start, «Осталось 15 минут» before the finish
    for event in plain("event_start_soon", events.starting_soon, conn, now) or []:
        ran.append("event_start_soon")
        await safe("event_start_soon", notifier.event_start_soon, event)
    for event, people in plain("event_ends_soon", events.ending_soon, conn, now) or []:
        ran.append("event_ends_soon")
        await safe("event_ends_soon", notifier.event_ends_soon, event, people, now)
    # 10.12: the wheels of fortune whose time has come spin by themselves
    for event, spin in plain("event_raffle_due", events.raffle_due, conn, now) or []:
        ran.append("event_raffle")
        # the winner's message waits for the wheel to stop on the screens (by the real clock)
        await safe("event_raffle", notifier.event_raffle_won, event, spin, events.spin_left(spin))
    # 10.12: «Дуэль» — an offer nobody answered in time expires; the duels whose time or result has come are
    # counted and their stake applied; a duel on an event falls with it
    for duel, what, moved in plain("duels_due", duels.due, conn, now) or []:
        ran.append(f"duel_{what}")
        if what == "finished":
            await safe("duel_finished", notifier.duel_finished, duel, moved)
        else:  # expired — nobody answered in time; cancelled — by the arranger or with its event
            await safe(f"duel_{what}", notifier.duel_closed, duel, what)
    # 19.11: a broadcast's read deadline passed — the unread ones get the fine the author set (once per broadcast)
    for done in await safe("ack_fine", broadcasts.enforce_deadlines, conn, notifier, now) or []:
        ran.append(f"ack_fine:{done['broadcast']}x{done['fined']}")
    # 11.12: «Опрос» — a poll whose deadline has come closes once (results_sent) and the results go out
    for poll in plain("polls_due", polls.due, conn, now) or []:
        ran.append(f"poll_closed:{poll['id']}")
        notices = plain("poll_rewards", polls.settle_rewards, conn, poll) or []
        await safe("poll_closed", notifier.poll_results, poll, notices)
    # 11.12 (финансы владельца, этап 2): догон сверки фонда с выплатами, штрафами и рефералами — не чаще раза в 5 минут
    if cfg["finance_enabled"] and cfg["finance_mod_calc"] and _every(conn, "fund_catch_up", now, minutes=5):
        from . import fund

        if await safe("fund_catch_up", fund.sync_events, conn, notifier, None):
            ran.append("fund_catch_up")
    # 11.12 (фонд, этап 3): сборы с прошедшим сроком закрываются сами — не чаще раза в минуту
    if cfg["finance_enabled"] and cfg["finance_mod_collections"] and _every(conn, "fund_collections_due", now, minutes=1):
        from . import fund_collections

        for c in await safe("fund_collection_closed", fund_collections.close_due, conn, notifier, now) or []:
            ran.append(f"fund_collection_closed:{c['id']}")
    # 11.12 (фонд, этап 4): подписки — продление/завершение периодов и льготные сроки (раз в минуту),
    # приостановка за неработающих и снятие при возвращении (раз в 5 минут)
    if cfg["finance_enabled"] and cfg["finance_mod_subscriptions"]:
        from . import fund_subscriptions

        if _every(conn, "fund_subscriptions_due", now, minutes=1):
            for d in await safe("subscription_renew", fund_subscriptions.renew_due, conn, notifier, now) or []:
                ran.append(f"subscription_{d['action']}")
            for d in await safe("subscription_grace", fund_subscriptions.grace_due, conn, notifier, now) or []:
                ran.append(f"subscription_{d['action']}")
        if _every(conn, "fund_subscriptions_work", now, minutes=5):
            for d in await safe("subscription_work", fund_subscriptions.sync_work_status, conn, notifier, now) or []:
                ran.append(f"subscription_{d['action']}")
    # 19.11: grouped staff notifications — each chat's queued notices go as one digest at most once per the
    # configured interval; during the quiet hours they only accumulate and come right after they end
    if not digest.quiet_now(conn, now) and _every(conn, "digest_flush", now, minutes=int(cfg["staff_digest_every_min"])):
        messaged = await safe("digest", digest.flush, conn, notifier, now) or 0
        if messaged:
            ran.append(f"digest:{messaged}")
    # recruiting: training reminders and trainees who reached a stage (each once)
    for application, kind in recruiting.training_reminders(conn, now):
        ran.append("training_reminder")
        await safe("training_reminder", notifier.training_reminder, application, kind)
    for application in recruiting.reached(conn):
        ran.append("stage_reached")
        await safe("stage_reached", notifier.stage_reached, application)
    # 18.12 (ТЗ онбординга §9): the request to actualize the questionnaire — a reminder after 24 h, then repeats
    # every reply_reminder_hours (at most refresh_remind_max), «Просрочено» after reply_overdue_hours without an
    # answer; nothing is deleted and nobody is refused by itself
    to_remind, _ = plain("refresh_due", recruiting.refresh_due, conn, now) or ([], 0)
    for application in to_remind:
        ran.append("refresh_reminder")
        delivered = await safe("refresh_reminder", notifier.refresh_reminder, application)
        if delivered is not None:  # 25.12 (ТЗ «Пешеходы» №3): what Telegram said about the reminder stays recorded
            recruiting.refresh_delivered_mark(conn, application["id"], bool(delivered))
    # 18.12 (ТЗ онбординга §5, §9): the invitations on a date — the same time control: a reminder after 24 h (each
    # once), «Просрочено» after 48 h; only those whose message reached the candidate, nothing is decided by itself
    to_remind, _ = plain("wave_due", waves.due, conn, now) or ([], 0)
    for invitation in to_remind:
        ran.append("wave_reminder")
        await safe("wave_reminder", notifier.training_invite_reminder, invitation)
    # ТЗ 27.10 §26–27: the daily check of both groups, and personal invitations when someone reaches a group
    if notifier.bot is not None and any(groups.chat(conn, k) for k in groups.KINDS):
        await daily("groups_check", True, cfg["groups_check_time"], lambda: groups.check(conn, notifier.bot))
        if _every(conn, "groups_auto", now, minutes=10):
            for _ in await safe("group_invite", groups.auto_invites, conn, notifier.bot, notifier.group_invited) or []:
                ran.append("group_invite")
    # ТЗ 27.10 §36: an execution whose photos didn't reach the group is sent again (never left as «sent»)
    # 18.11: the products are switched off — no retries, no queries (tasks stay as they are)
    if notifier.bot is not None and products.PRODUCTS_ENABLED and _every(conn, "alice_retry", now, minutes=10):
        for task_id in alice.to_retry(conn):
            task = await safe("alice_sent", alice.deliver, conn, notifier.bot, task_id, notifier)
            if task and task["status"] == "moderation":
                ran.append("alice_sent")
    try:
        done = goals.check_completions(conn, today, now)
    except Exception:
        log.exception("job goals failed")
        done = []
    if done:
        ran.append("goals")
        await safe("goals", notifier.goals_completed, done)
    # 18.12: the recognition pause is over — the owners are told so (the step itself never waits on the network)
    if await safe("ocr_pause", ocr_pause, conn, notifier):
        ran.append("ocr_resumed")
    return ran


async def ocr_pause(conn: sqlite3.Connection, notifier: Notifier) -> bool:
    """18.12 (просьба владельца: «чтоб при КД уведомляло в боте»): перерыв в распознавании кончился. Перерыв своего
    счётчика виден по часам — сообщение сразу. Замок OpenCode длинный и неизвестно насколько: по часам о нём не
    узнаешь, поэтому планировщик сам спрашивает модель пустяковым вопросом в фоне (ocr.probe_lock) и сообщает, когда
    она ответила, — владельцу не приходится пробовать и получать отказы. True — сообщение отправлено этим шагом."""
    if not ocr.configured():
        return False
    view = ocr.pause_ended(conn)
    if view is not None:
        await notifier.ocr_resumed(view)
        return True
    if ocr.probe_due(conn):  # the claim is taken here — the next tick will not start a second probe

        async def probe() -> None:
            lifted = await ocr.probe_lock(conn)
            if lifted:
                await notifier.ocr_resumed(lifted, lock=True)

        notifier.spawn(probe())
    return False


def _every(conn, name: str, now: datetime, minutes: int) -> bool:
    """A job that runs at most every N minutes (kept in the database, so restarts don't rerun it)."""
    last = app_settings.get_raw(conn, f"last:{name}")
    if last and datetime.fromisoformat(last) > now - timedelta(minutes=minutes):
        return False
    app_settings.set_raw(conn, f"last:{name}", now.isoformat(timespec="seconds"))
    return True


def reports_since(conn, today: date) -> date:
    """Reports became mandatory on the day this version first ran: older shifts never turn into no-shows."""
    raw = app_settings.get_raw(conn, "reports_since")
    if raw is None:
        app_settings.set_raw(conn, "reports_since", today.isoformat())
        return today
    return date.fromisoformat(raw)


async def run_scheduler(conn: sqlite3.Connection, notifier: Notifier, interval: int = 30) -> None:
    log.info("scheduler started")
    while True:
        try:
            ran = await tick(conn, notifier)
            if ran:
                log.info("jobs ran: %s", ", ".join(ran))
        except Exception:
            log.exception("scheduler tick failed")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------- jobs


async def eve_reminders(conn, notifier: Notifier, day: date) -> int:
    rows = [
        dict(r)
        for r in conn.execute(
            f"""SELECT s.*, u.telegram_id, u.first_name, u.last_name FROM shifts s JOIN users u ON u.id = s.user_id
                WHERE s.shift_date = ? AND s.status IN {svc.ACTIVE} AND s.reminded_at IS NULL
                  AND u.status = 'approved' AND u.notify_reminders = 1 AND u.hidden_at IS NULL""",
            (day.isoformat(),),
        )
    ]
    everyone = svc.active_shifts_on(conn, day)
    sent = 0
    for s in rows:
        conn.execute("UPDATE shifts SET reminded_at = ? WHERE id = ?", (now_iso(), s["id"]))
        # 19.11: a shift may be assigned by its point alone — no time (and no volume) yet; or booked without
        # a point («Запретить самостоятельно выбирать точку») — the manager assigns it later
        when = f"{s['start_time']}–{s['end_time']}" if s["start_time"] else "время уточняется"
        mates = [m for m in everyone if s["location"] and m["id"] != s["id"]
                 and (m["location"] or "").casefold() == s["location"].casefold()]
        text = (
            f"🔔 Завтра, {ddmm_wd(day)}, у тебя выход\n"
            f"<b>{when}</b>"
            + (f", точка «{escape(s['location'])}»" if s["location"] else "")
            + (f", план {s['volume']} шт." if s["volume"] else "")
        )
        if not s["location"]:
            text += "\nТочку назначит ваш тренер или инструктор."
        if mates:
            text += "\nНа точке также: " + ", ".join(
                f"{escape(m['first_name'])} {m['start_time']}–{m['end_time']}" if m["start_time"]
                else f"{escape(m['first_name'])} (время уточняется)" for m in mates)
        sent += await notifier.send(s["telegram_id"], text, _open_app())
    return sent


async def auto_raspred(conn, notifier: Notifier, day: date) -> None:
    data = svc.raspred(conn, day)
    await notifier.to_admins(escape(data["text"]))


async def week_reminders(conn, notifier: Notifier, today: date) -> int:
    nxt = week_dates(1, today)
    users = [
        dict(r)
        for r in conn.execute(
            """SELECT u.* FROM users u
               WHERE u.status = 'approved' AND u.work_status = 'working' AND u.notify_reminders = 1
                 AND u.hidden_at IS NULL AND u.schedule_exempt = 0
                 AND NOT EXISTS (SELECT 1 FROM shifts s WHERE s.user_id = u.id AND s.shift_date BETWEEN ? AND ?
                                 AND s.status NOT IN ('withdrawn','removed'))""",
            (nxt[0].isoformat(), nxt[-1].isoformat()),
        )
    ]
    sent = 0
    for u in users:
        sent += await notifier.send(
            u["telegram_id"],
            f"🗓 Отметь график на следующую неделю ({nxt[0]:%d.%m}–{nxt[-1]:%d.%m}): когда выходишь и когда выходной.",
            _open_app(),
        )
    return sent


def _open_shifts(conn, since: date, extra: str) -> list[dict]:
    """Held shifts since `since` that still have no report, joined with the employee."""
    return [
        dict(r)
        for r in conn.execute(
            f"""SELECT s.*, u.telegram_id FROM shifts s JOIN users u ON u.id = s.user_id
                WHERE s.status IN {svc.ACTIVE} AND s.start_time IS NOT NULL AND s.report_state IS NULL
                  AND s.shift_date >= ? AND u.status = 'approved' AND u.account_state != 'blocked'
                  AND u.hidden_at IS NULL {extra}""",
            (since.isoformat(),),
        )
    ]


async def fact_requests(conn, notifier: Notifier, now: datetime, delay_min: int, since: date) -> int:
    """ТЗ 3.2: after the shift the bot asks for the report (fact + screenshot)."""
    sent = 0
    for s in _open_shifts(conn, max(since, now.date() - timedelta(days=1)), "AND s.fact_asked_at IS NULL"):
        if now < reports.shift_end(s) + timedelta(minutes=delay_min) or now >= reports.deadline(s):
            continue
        conn.execute("UPDATE shifts SET fact_asked_at = ? WHERE id = ?", (now_iso(), s["id"]))
        sent += await notifier.send(
            s["telegram_id"],
            f"Смена {notify.shift_place(s)} закончилась.\nНапиши фактический объём и пришли скриншот результата. "
            f"План был {s['volume']} шт. Сдать до {reports.deadline(s):%H:%M %d.%m}.",
            notify.report_keyboard(s),
        )
    return sent


async def report_reminders(conn, notifier: Notifier, now: datetime, lead_min: int, since: date) -> int:
    """ТЗ 3.3 step 1: a warning some time before the deadline (lead set by admins)."""
    sent = 0
    for s in _open_shifts(conn, since, "AND s.report_reminded_at IS NULL"):
        due = reports.deadline(s)
        if not (due - timedelta(minutes=lead_min) <= now < due) or now < reports.shift_end(s):
            continue
        conn.execute("UPDATE shifts SET report_reminded_at = ? WHERE id = ?", (now_iso(), s["id"]))
        sent += await notifier.report_reminder(s, f"{due:%H:%M}")
    return sent


async def no_shows(conn, notifier: Notifier, now: datetime, since: date) -> int:
    """ТЗ 3.3 step 2: no report by the deadline → no_show, to manual review with notifications."""
    marked = 0
    for s in _open_shifts(conn, since, ""):
        if now < reports.deadline(s):
            continue
        shift = reports.mark_no_show(conn, s["id"], now)
        if shift:
            marked += 1
            # 19.11: «без штрафов» — the shift is excused by mark_no_show itself, no review card for anyone
            if not shift["shortfall_status"]:
                await notifier.no_show(shift)
    return marked


def _todays_shifts(conn, day: date) -> list[dict]:
    """Held shifts of `day` with the employee joined — the people the work-check reminders are about."""
    return [
        dict(r)
        for r in conn.execute(
            f"""SELECT s.*, u.telegram_id FROM shifts s JOIN users u ON u.id = s.user_id
                WHERE s.shift_date = ? AND s.status IN {svc.ACTIVE} AND s.start_time IS NOT NULL
                  AND u.status = 'approved' AND u.account_state != 'blocked' AND u.hidden_at IS NULL""",
            (day.isoformat(),),
        )
    ]


async def workcheck_reminders(conn, notifier: Notifier, now: datetime, every_hours: float) -> int:
    """25.12 (ТЗ «Пешеходы» №10): каждые N часов от начала смены руководителям — «Промежуточный скриншот».
    Одно напоминание на человека на интервал: интервал закрепляется в job_runs (workcheck_remind:<shift>:<k>),
    так что рестарт не спамит. Получатели — владельцы, админы и тренер/инструктор человека (to_managers);
    уведомление информационное — уважает «Группировать в сводку»."""
    if not every_hours or every_hours <= 0:
        return 0  # выключено
    sent = 0
    for s in _todays_shifts(conn, now.date()):
        start = reports.shift_start(s)
        if now < start:
            continue
        interval = int((now - start).total_seconds() // (every_hours * 3600))
        if interval < 1 or not claim(conn, f"workcheck_remind:{s['id']}:{interval}", now.date()):
            continue
        user = svc.get_user(conn, s["user_id"])
        await notifier.to_managers(user, f"📸 Промежуточный скриншот: {escape(svc.full_name(user))}, смена с {s['start_time']}.",
                                   category="workchecks")
        sent += 1
    return sent


async def workcheck_final(conn, notifier: Notifier, day: date) -> int:
    """25.12: в workcheck_final_time — напоминание об итоговом скриншоте за день (информационное, тем же
    получателям: владельцы, тренеры и инструкторы людей, стоящих в смене)."""
    sent = 0
    for s in _todays_shifts(conn, day):
        user = svc.get_user(conn, s["user_id"])
        await notifier.to_managers(
            user, f"📸 Итоговый скриншот за день: {escape(svc.full_name(user))}, смена {s['start_time']}–{s['end_time']}. "
                  "Загрузите замер в карточке человека.",
            category="workchecks")
        sent += 1
    return sent


async def report_digest(conn, notifier: Notifier, today: date, audience: str) -> int:
    """Admins learn who hasn't reported for today yet and what waits for review.
    audience: owners | admins (owners + admins) | staff (+ trainers, each about their network)."""
    missing = reports.queue(conn, "missing", today)
    waiting = reports.queue(conn, "review")
    no_show = reports.queue(conn, "no_show")
    if not (missing or waiting or no_show):
        return 0
    recipients = set(svc.owner_telegram_ids()) if audience == "owners" else set(svc.admin_telegram_ids(conn))
    trainers = []
    if audience == "staff":
        trainers = [dict(r) for r in conn.execute(
            """SELECT * FROM users WHERE role IN ('trainer', 'instructor') AND status = 'approved'
               AND account_state != 'blocked' AND network_id IS NOT NULL""")]

    def text(only: set[int] | None) -> str | None:
        m = [x for x in missing if only is None or x["user_id"] in only]
        w = [x for x in waiting if only is None or x["user_id"] in only]
        n = [x for x in no_show if only is None or x["user_id"] in only]
        if not (m or w or n):
            return None
        lines = [f"📋 <b>Отчёты за {ddmm_wd(today)}</b>"]
        if m:
            lines.append(f"\nНе сдали ({len(m)}):")
            lines += [f"• {escape(x['name'])} — {x['start_time']}–{x['end_time']}, до {x['deadline'][11:16]}" for x in m]
        if w:
            lines.append(f"\n📝 Ждут проверки: {len(w)}")
        if n:
            lines.append(f"🚫 Неявки без решения: {len(n)}")
        return "\n".join(lines)

    sent = 0
    full = text(None)
    for chat in recipients:
        sent += await notifier.send(chat, full, _open_app())
    for t in trainers:
        own = {r[0] for r in conn.execute(
            """SELECT u.id FROM users u JOIN networks n ON n.id = u.network_id
               WHERE n.trainer_id = ? AND n.status = 'active' AND u.id != ?""", (t["id"], t["id"]))
               } if t["role"] == "trainer" else {r[0] for r in conn.execute("SELECT id FROM users WHERE instructor_id = ?", (t["id"],))}
        body = text(own)
        if body and t["telegram_id"] not in recipients:
            sent += await notifier.send(t["telegram_id"], body, _open_app())
    return sent


def weekly_summary(conn, today: date) -> tuple[str, date, date]:
    days = week_dates(-1, today)
    start, end = days[0], days[-1]
    lines, plan_total, fact_total = [], 0, 0
    users = conn.execute(
        "SELECT DISTINCT user_id FROM shifts WHERE shift_date BETWEEN ? AND ? AND status NOT IN ('withdrawn','removed')", (start.isoformat(), end.isoformat())
    ).fetchall()
    for (user_id,) in users:
        st = svc.stats(conn, user_id, start, end)
        t = st["totals"]
        if not t["active_shifts"] and not t["penalties"]:
            continue
        plan_total += t["active_volume"]
        fact_total += t["fact_volume"]
        line = f"{escape(st['user']['name'])}: {t['active_shifts']} {notify.plural(t['active_shifts'], 'выход', 'выхода', 'выходов')}, план {t['active_volume']}, факт {t['fact_volume']} шт."
        if t["fact_missing"]:
            line += f" (без факта: {t['fact_missing']})"
        if t["shortfall_shifts"]:
            line += f", ⚠️ не по норме: {t['shortfall_shifts']} (−{t['shortfall_volume']} шт.)"
        if t["penalties"]:
            line += f", штрафы {t['penalties']} ₽"
        lines.append(line)
    head = f"📊 <b>Итоги недели {start:%d.%m}–{end:%d.%m}</b>\n"
    if not lines:
        return head + "Выходов не было.", start, end
    return head + "\n".join(lines) + f"\n\nВсего: план {plan_total}, факт {fact_total} шт.", start, end


async def weekly_report(conn, notifier: Notifier, today: date) -> None:
    text, start, end = weekly_summary(conn, today)
    data = export.build_xlsx(conn, start, end)
    for admin_id in svc.admin_telegram_ids(conn):
        await notifier.send(admin_id, text)
        await notifier.send_document(admin_id, data, export.export_filename(start, end))


async def attendance_check(conn, notifier: Notifier, today: date, common: int) -> int:
    """ТЗ 12.4: Monday — people below their weekly norm of work days get a violation to decide on."""
    created = violations.scan(conn, common, today)
    if created:
        await notifier.violations_found(created)
    return len(created)


async def ladder_weekly(conn, notifier: Notifier, today: date) -> int:
    from . import ladder

    created = ladder.weekly_job(conn, today)
    ladder.snapshot_ranks(conn, week_dates(0, today)[0])
    for rec in created:
        await notifier.ladder_recommendation_new(rec)
    return len(created)


async def unmarked_check(conn, notifier: Notifier, day: date) -> int:
    """At the deadline: «Работаю» without a shift or a day off tomorrow → a violation to decide on."""
    created = violations.scan_unmarked(conn, day)
    if created:
        await notifier.violations_found(created)
    return len(created)


async def backup(conn, notifier: Notifier) -> None:
    """04:00: one archive a day to the owners — the database, the code of the deployed version, the manual and
    the restore tool (09.12, app/backup.py); a copy stays in <data>/backups (the newest 7) for `deploy/restore.sh
    latest`. Until a deploy through install.sh has left the code archive — the plain database file, as before."""
    if settings.db_path == ":memory:" or not settings.admin_ids:
        return
    backups = Path(settings.db_path).parent / "backups"
    now = now_local()
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / f"bot-{now:%Y%m%d}.db"
        dst = sqlite3.connect(target)
        with dst:
            conn.backup(dst)
        dst.close()
        data = target.read_bytes()
        bundle = await asyncio.to_thread(backup_kit.load_code, backups)
        if bundle is None:
            name, caption = target.name, "💾 Резервная копия базы. Храните этот файл в надёжном месте."
        else:
            code, commit = bundle
            host = backup_kit.host_of(settings.webapp_url)
            data, name = await asyncio.to_thread(backup_kit.build, data, code, commit, host, now, backups)
            caption = backup_kit.caption(name, commit, host, f"{now:%d.%m.%Y}")
    for owner in sorted(settings.admin_ids):
        await notifier.send_document(owner, data, name, caption)
