"""18.12 (ТЗ онбординга §5): приглашения на дату — «волна».

The staff choose a date (the time and the place are optional), the candidates whose questionnaire has that weekday
among «Удобных дни», and the trainers of the date — everyone chosen gets one personal message with «Я могу» /
«Я не могу». The message goes to all who fit, whatever the number of seats: the seats are a recommendation for the
final choice (the next stage), not a limit on the audience.

The wave is one row; every candidate of it is one invitation (UNIQUE (wave, application) — a repeated request makes
no duplicates). The answer is kept per date: the first press fixes the answer and its exact time, the same answer
again changes nothing, «могу» → «не могу» may be changed until the final choice (the previous answer and the number
of changes stay), an answer after the choice goes to the history only. «Не могу» does not take the candidate out of
the onboarding, and answers to different dates do not touch each other.

Time control — the same settings as the questionnaire request (24 h / 48 h): a reminder, then «Просрочено» (a mark
for the staff; nothing is deleted or decided by itself). A message the bot could not deliver is not lost: the
invitation stays «не доставлено», and «Повторить недоставленным» sends it again — the time counts from the real send.
A wave that lost its messages to a restart is told by the process start (STARTED_AT): what is still unsent from an
earlier process was interrupted, not «still going».

18.12 (ТЗ онбординга §6): the candidates come by their rating (`rating.py` — counted here, stored nowhere): the ⭐ ones
first, as on every onboarding list, then the higher rating; an equal one — the newest questionnaire (the wizard) or who
answered earlier (those who said «могу» — the screen can switch to the pure answer time). The rating helps to choose
and does not choose: any candidate can be invited or taken.

The final choice (ТЗ онбординга §3.2, §5) — «Сформировать список» (`select`): every chosen candidate gets the usual
training assignment with a trainer named for them, their invitation becomes `selected`; those who agreed and were not
taken — `not_selected` and a short message; the wave is no longer `sent`, so answers after it go to the history only.
«Закрыть без выбора» (`close`) makes the wave `closed` — nobody is scheduled, those who agreed get the same message.
"""

import json
import sqlite3
from collections import Counter
from datetime import date, datetime, time, timedelta
from html import escape

from . import app_settings, recruiting, templates, training
from . import permissions as perms
from . import rating
from . import services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import WEEKDAY_RU, msk_datetime, now_iso, now_local

STARTED_AT = now_iso()
ANSWERS = {"can": "Я могу", "cannot": "Я не могу"}
STATUS = {"invited": "Приглашён", "can": "Может", "cannot": "Не может", "selected": "Выбран", "not_selected": "Не выбран"}
MAX_CANDIDATES = 300
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря")
COUNTS = ("total", "delivered", "sending", "undelivered", "can", "cannot", "waiting", "overdue", "selected", "not_selected",
          "left")
# the invitation's candidate is still in the onboarding — reminders, the overdue mark and the repeat go to them only;
# an archived questionnaire (25.12, ТЗ «Пешеходы» №3) is out of the onboarding, as with a refusal
_ACTIVE = """EXISTS (SELECT 1 FROM applications a JOIN users u ON u.id = a.user_id
                              WHERE a.id = i.application_id AND a.status IN ('new', 'scheduled')
                                AND a.archived_at IS NULL AND u.account_state = 'active')"""


# ---------------------------------------------------------------- dates and texts


def day_text(day: str) -> str:
    """«25 декабря» — the date as the messages and the screens name it."""
    d = date.fromisoformat(day)
    return f"{d.day} {MONTHS[d.month - 1]}"


def weekday_text(day: str) -> str:
    return WEEKDAY_RU[date.fromisoformat(day).weekday()].lower()


def values(day: str, at: str | None, location: str | None, name: str = "") -> dict[str, str]:
    """What the placeholders of the invitation texts get. {время} and {место} come with their punctuation and are
    empty when the wave has neither — the sentence stays whole."""
    return {"имя": name, "дата": day_text(day), "день_недели": weekday_text(day),
            "время": f" в {at}" if at else "", "место": f", «{escape(location)}»" if location else ""}


def preview_text(conn: sqlite3.Connection, day: str, at: str | None, location: str | None) -> str:
    """The invitation as the candidate will read it (plain text, the first name as in the questionnaire)."""
    from .notify import plain

    return plain(templates.render(conn, "training_invite", **values(day, at, location, "Имя")))


def _time(value: str | None) -> str | None:
    if not value or not str(value).strip():
        return None
    try:
        return time.fromisoformat(value).strftime("%H:%M")
    except (TypeError, ValueError) as exc:
        raise ServiceError("Время — в формате ЧЧ:ММ", 422, "bad_time") from exc


def _when(day: str, at: str | None, location: str | None) -> str:
    """«25 декабря (четверг) в 12:00, «Азия»» — what is known about the training; the place is escaped for the bot."""
    return day_text(day) + f" ({weekday_text(day)})" + (f" в {at}" if at else "") + (f", «{escape(location)}»" if location else "")


# ---------------------------------------------------------------- who fits the date


def pool(conn: sqlite3.Connection, day: str) -> list[dict]:
    """Whom the date can be offered to: active candidates whose «Удобные дни» have that weekday — and who is not
    already assigned to this very date. The newest first, like the onboarding lists."""
    weekday = date.fromisoformat(day).weekday()
    rows = conn.execute("""SELECT a.* FROM applications a JOIN users u ON u.id = a.user_id
                           WHERE a.status IN ('new', 'scheduled') AND a.hidden_at IS NULL AND a.archived_at IS NULL
                             AND u.account_state = 'active'
                             AND (a.training_date IS NULL OR a.training_date != ?)
                           ORDER BY a.id DESC LIMIT 300""", (day,)).fetchall()
    out = []
    for r in rows:
        a = dict(r)
        if weekday in recruiting._days(a):
            out.append(a)
    return out


def _invited_on(conn: sqlite3.Connection, day: str) -> dict[int, dict]:
    """The invitations still in work on the date, by application — the same date may have more than one wave."""
    return {r["application_id"]: {"id": r["id"], "wave_id": r["wave_id"], "status": r["status"], "answer": r["answer"]}
            for r in conn.execute("""SELECT i.id, i.wave_id, i.application_id, i.status, i.answer FROM training_invitations i
                                     JOIN training_waves w ON w.id = i.wave_id
                                     WHERE w.training_date = ? AND w.status = 'sent' ORDER BY i.id""", (day,))}


def _first(c: dict) -> tuple:
    """The order of the candidates (ТЗ онбординга §6): the ⭐ ones first — «назначат в первую очередь» stands above
    the rating, as on every onboarding list — then the higher rating, an equal one — the newest questionnaire."""
    return (not c.get("priority"), -((c.get("rating") or {}).get("score") or 0), -c["id"])


def wizard(conn: sqlite3.Connection, day: str | None = None) -> dict:
    """The material of a new wave on the date: who fits it (and who is already invited on it or has training on
    another date) — by the rating, each with it and its explanation; the trainers of the date list with their load,
    the time and the place of the last wave; whether the filter «опыт в продажах» is offered."""
    day = training._day(day)
    if date.fromisoformat(day) < now_local().date():
        raise ServiceError("Дата уже прошла", 422, "past_date")
    invited = _invited_on(conn, day)
    candidates = []
    for a in pool(conn, day):
        view = recruiting.view(conn, a)
        view["training_on"] = a["training_date"]  # the training already assigned — on another date
        view["invited"] = invited.get(a["id"])
        candidates.append(view)
    candidates.sort(key=_first)
    last = conn.execute("""SELECT training_time, training_location FROM training_waves
                           WHERE training_time IS NOT NULL OR training_location IS NOT NULL ORDER BY id DESC LIMIT 1""").fetchone()
    return {"date": day, "date_text": day_text(day), "weekday": weekday_text(day),
            "time": last["training_time"] if last else None, "location": last["training_location"] if last else None,
            "candidates": candidates, "trainers": training.day_view(conn, day)["trainers"],
            "points": [p["name"] for p in svc.list_points(conn)],
            "sales": rating.sales_offered(recruiting.directions(conn))}


# ---------------------------------------------------------------- the wave goes out


def _again(conn, key: str) -> tuple[dict, list[int]]:
    row = conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'WAVE_SENT' AND idempotency_key = ?",
                       (key,)).fetchone()
    if row is None:  # the key was used by another action
        raise ServiceError("Запрос с таким ключом уже выполнен", 409, "seen")
    new = json.loads(row["new_value"])
    return wave_view(conn, new["wave"]), new["candidates"]


def create(conn: sqlite3.Connection, actor: dict, day: str | None, at: str | None, location: str | None,
           application_ids: list[int], trainers: list[tuple[int, int | None]], key: str) -> tuple[dict, list[int], bool]:
    """«Отправить»: the wave, its trainers (the same list becomes the ready list of the date) and one invitation per
    candidate — all at once; the API sends the messages and records the delivery. Returns (the wave, the applications
    of the invitations to send, created)."""
    _check_key(key)
    day = training._day(day)
    if date.fromisoformat(day) < now_local().date():
        raise ServiceError("Дата уже прошла", 422, "past_date")
    at = _time(at)
    location = recruiting._text(location, "Место") if location and str(location).strip() else None
    wanted = training._wanted(trainers)
    ids = list(dict.fromkeys(application_ids))
    if not ids:
        raise ServiceError("Выберите хотя бы одного кандидата", 422, "nobody")
    with transaction(conn):
        if _seen(conn, key):
            wave, again = _again(conn, key)
            return wave, again, False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "training_waves"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        fitting = {a["id"]: a["user_id"] for a in pool(conn, day)}
        if [i for i in ids if i not in fitting]:
            raise ServiceError("Часть анкет больше не подходит на эту дату — обновите экран", 409, "not_available")
        if [i for i in wanted if i not in {u["id"] for u in training.day_pool(conn, day)}]:
            raise ServiceError("На дату отмечают владельцев, тренеров и тех, у кого есть доступ к «Обучению»",
                               422, "bad_trainer")
        stamp = now_iso()
        wave_id = conn.execute("""INSERT INTO training_waves (training_date, training_time, training_location, status,
                                                                 created_by, created_at)
                                  VALUES (?, ?, ?, 'sent', ?, ?)""", (day, at, location, actor["id"], stamp)).lastrowid
        conn.executemany("INSERT INTO training_wave_trainers (wave_id, trainer_id, recommended) VALUES (?, ?, ?)",
                         [(wave_id, i, r) for i, r in sorted(wanted.items())])
        # the wave's trainers are the ready list of the date (the «Обучающие» tab shows the same)
        current = {i: r for i, r in conn.execute(
            "SELECT trainer_id, recommended FROM training_day_trainers WHERE training_date = ?", (day,))}
        if wanted and wanted != current:
            training._save_day_list(conn, actor, day, wanted, svc.new_key())
        conn.executemany("""INSERT INTO training_invitations (wave_id, application_id, user_id, status, invited_at)
                            VALUES (?, ?, ?, 'invited', ?)""", [(wave_id, i, fitting[i], stamp) for i in ids])
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="WAVE_SENT", key=key,
                  new={"wave": wave_id, "date": day, "time": at, "location": location, "candidates": ids,
                       "trainers": sorted(wanted.items())},
                  description=f"приглашение на обучение {day[8:10]}.{day[5:7]}: {len(ids)} кандидатам")
    return wave_view(conn, wave_id), ids, True


async def deliver(conn: sqlite3.Connection, notifier, wave_id: int, application_ids: list[int] | None = None) -> int:
    """Sends the wave's messages that have not gone out yet (all of them, or the named candidates' ones) one by one
    and records what Telegram said for each: delivered, and the real moment of the send — the time counts from it.
    What a failure leaves unsent is marked «не доставлено», never left hanging."""
    marks = f" AND i.application_id IN ({','.join('?' * len(application_ids))})" if application_ids else ""
    rows = [dict(r) for r in conn.execute(f"""SELECT i.id, i.application_id, i.user_id, w.training_date, w.training_time,
                                                  w.training_location
                                             FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id
                                             WHERE i.wave_id = ? AND i.status = 'invited' AND i.delivered IS NOT 1
                                               AND i.answered_at IS NULL{marks}""", (wave_id, *(application_ids or [])))]
    sent = 0
    try:
        for r in rows:
            at = now_iso()
            ok = bool(await notifier.training_invite(r))
            with transaction(conn):
                conn.execute("""UPDATE training_invitations SET invited_at = ?, delivered = ?
                                WHERE id = ? AND status = 'invited' AND answered_at IS NULL""", (at, int(ok), r["id"]))
            sent += int(ok)
    finally:
        with transaction(conn):
            conn.execute("""UPDATE training_invitations SET delivered = 0
                            WHERE wave_id = ? AND status = 'invited' AND delivered IS NULL""", (wave_id,))
    return sent


def _unsent(conn, wave_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM training_invitations WHERE wave_id = ? AND delivered IS NULL",
                        (wave_id,)).fetchone()[0]


def resend(conn: sqlite3.Connection, actor: dict, wave_id: int, key: str) -> list[int]:
    """«Повторить недоставленным»: the invitations the bot could not deliver (and those a restart interrupted) go
    out again, their time count starts over. A wave still being sent is left alone."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return []
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "training_waves"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        wave = conn.execute("SELECT * FROM training_waves WHERE id = ?", (wave_id,)).fetchone()
        if wave is None:
            raise ServiceError("Волна не найдена", 404, "not_found")
        if wave["status"] != "sent":
            raise ServiceError("По этой волне список уже сформирован — приглашения не рассылают", 409, "bad_status")
        if wave["created_at"] >= STARTED_AT and _unsent(conn, wave_id):
            raise ServiceError("Отправка ещё идёт — подождите", 409, "sending")
        ids = [r[0] for r in conn.execute(f"""SELECT i.application_id FROM training_invitations i
                                               WHERE i.wave_id = ? AND i.status = 'invited' AND i.delivered IS NOT 1
                                                 AND i.answered_at IS NULL AND {_ACTIVE} ORDER BY i.id""", (wave_id,))]
        if not ids:
            raise ServiceError("Недоставленных нет", 409, "nobody")
        conn.execute(f"""UPDATE training_invitations SET reminded_at = NULL, overdue_at = NULL
                          WHERE wave_id = ? AND application_id IN ({','.join('?' * len(ids))})""", (wave_id, *ids))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="WAVE_RESENT", key=key,
                  new={"wave": wave_id, "candidates": ids},
                  description=f"приглашение повторно: {len(ids)} недоставленным")
    return ids


# ---------------------------------------------------------------- the final choice (ТЗ онбординга §3.2, §5)


def _options(conn: sqlite3.Connection, wave_id: int, day: str) -> list[dict]:
    """Whom the chosen ones are assigned to at the final choice: the wave's trainers with their recommended seats as
    they were, and next to them those marked ready for the date since; nobody — everyone who can be marked on the
    date, a seat each. With the load on the date each."""
    seats = {r["trainer_id"]: r["recommended"] for r in conn.execute(
        "SELECT trainer_id, recommended FROM training_day_trainers WHERE training_date = ?", (day,))}
    own = [(r["trainer_id"], r["recommended"]) for r in conn.execute(
        "SELECT trainer_id, recommended FROM training_wave_trainers WHERE wave_id = ? ORDER BY trainer_id", (wave_id,))]
    for trainer_id, recommended in own:
        seats[trainer_id] = recommended
    mine = {trainer_id for trainer_id, _ in own}
    ids = [trainer_id for trainer_id, _ in own] + [i for i in sorted(seats) if i not in mine]
    if not ids:
        ids = [u["id"] for u in training.day_pool(conn, day)]
        seats = dict.fromkeys(ids, training.DEFAULT_RECOMMENDED)
    loads = training.loads_on(conn, day)
    out = []
    for trainer_id in ids:
        who = svc.get_user(conn, trainer_id)
        out.append({"id": trainer_id, "name": svc.full_name(who) if who else "—", "recommended": seats[trainer_id],
                    "current": loads.get(trainer_id, 0)})
    return out


def _wave(conn, wave_id: int) -> dict:
    row = conn.execute("SELECT * FROM training_waves WHERE id = ?", (wave_id,)).fetchone()
    if row is None:
        raise ServiceError("Волна не найдена", 404, "not_found")
    return dict(row)


def select(conn: sqlite3.Connection, actor: dict, wave_id: int, at: str | None, location: str | None,
           chosen: list[tuple[int, int]], force: bool, key: str) -> tuple[dict, list[dict], list[int], bool]:
    """«Сформировать список» — the final choice of the wave (ТЗ онбординга §3.2, §5; the owner's decisions of 18.12).
    Every chosen candidate — those who said «могу» and anyone else still without an answer — gets the usual training
    assignment (`training._schedule`: the same record, confirmations, reminders and history) with a trainer named for
    them; their invitation becomes `selected`. «Я могу» is the candidate's confirmation when the invitation named the
    same time and place (decision 2); otherwise the candidate confirms with the usual button. Those who agreed and
    were not taken become `not_selected` and get a short message (decision 6); those without an answer stay as they
    are. The wave is no longer `sent`, so the answers after the choice go to the history only (decision 8). A trainer
    past the recommended seats is 409 `trainer_overloaded` without `force` — nothing is written at all.
    Returns (the wave, the taken — {application_id, previous, by_answer}, the not taken, created)."""
    _check_key(key)
    at = _time(at)
    if not at:
        raise ServiceError("Укажите время обучения", 422, "bad_time")
    location = recruiting._text(location, "Место") if location and str(location).strip() else None
    if not location:
        raise ServiceError("Укажите место обучения", 422, "required")
    picks = list(dict.fromkeys((a, t) for a, t in chosen))
    if not picks:
        raise ServiceError("Выберите хотя бы одного кандидата", 422, "nobody")
    if len({a for a, _ in picks}) != len(picks):
        raise ServiceError("Один кандидат выбран дважды", 422, "bad_choice")
    with transaction(conn):
        if _seen(conn, key):
            return wave_view(conn, wave_id), [], [], False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "training_waves"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        w = _wave(conn, wave_id)
        if w["status"] != "sent":
            raise ServiceError("По этой волне список уже сформирован или она закрыта", 409, "bad_status")
        day = w["training_date"]
        if date.fromisoformat(day) < now_local().date():
            raise ServiceError("Дата уже прошла", 422, "past_date")
        rows = {r["application_id"]: dict(r) for r in conn.execute(
            "SELECT * FROM training_invitations WHERE wave_id = ?", (wave_id,))}
        apps = {}
        for app_id, _ in picks:
            r = rows.get(app_id)
            app = recruiting.get(conn, app_id)
            user = svc.get_user(conn, r["user_id"]) if r else None
            if (r is None or r["status"] not in ("can", "invited") or app is None or app["status"] not in recruiting.OPEN
                    or user is None or user["account_state"] != "active"):
                raise ServiceError("Кто-то из выбранных больше не подходит на эту дату — обновите экран", 409, "not_available")
            apps[app_id] = app
        # the seats — for all the chosen at once, before anything is written
        seats = {o["id"]: o for o in _options(conn, wave_id, day)}
        for trainer_id, n in Counter(t for _, t in picks).items():
            seat = seats.get(trainer_id) or {"current": 0, "recommended": training.DEFAULT_RECOMMENDED}
            if seat["current"] + n > seat["recommended"] and not force:
                who = svc.full_name(svc.get_user(conn, trainer_id))
                raise ServiceError(f"На {day[8:10]}.{day[5:7]} у {who} уже {seat['current']} {training._candidates(seat['current'])}, "
                                   f"выбирается ещё {n}, рекомендуется {seat['recommended']}: превысить можно кнопкой "
                                   "«Всё равно сформировать»", 409, "trainer_overloaded")
        stamp = now_iso()
        conn.execute("UPDATE training_waves SET training_time = ?, training_location = ?, status = 'selected' WHERE id = ?",
                     (at, location, wave_id))
        taken = []
        for app_id, trainer_id in picks:
            r = rows[app_id]
            previous = training._schedule(conn, actor, apps[app_id], date.fromisoformat(day), at, location, trainer_id,
                                          svc.new_key(), True)
            by_answer = r["status"] == "can" and (w["training_time"], w["training_location"]) == (at, location)
            if by_answer:  # the decision of 18.12, question 2: the answer was the confirmation
                conn.execute("UPDATE applications SET training_confirmed_at = ? WHERE id = ?", (stamp, app_id))
            conn.execute("UPDATE training_invitations SET status = 'selected', selected_at = ?, trainer_id = ? WHERE id = ?",
                         (stamp, trainer_id, r["id"]))
            taken.append({"application_id": app_id, "previous": previous, "by_answer": by_answer})
        rest = []
        for app_id, r in rows.items():
            if r["status"] == "can" and app_id not in apps:
                conn.execute("UPDATE training_invitations SET status = 'not_selected' WHERE id = ?", (r["id"],))
                rest.append(app_id)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="WAVE_SELECTED", key=key,
                  new={"wave": wave_id, "date": day, "time": at, "location": location, "chosen": [list(p) for p in picks],
                       "not_selected": rest},
                  description=f"окончательный выбор на обучение {day[8:10]}.{day[5:7]}: выбрано {len(picks)}, не выбрано {len(rest)}")
    return wave_view(conn, wave_id), taken, rest, True


def close(conn: sqlite3.Connection, actor: dict, wave_id: int, key: str) -> tuple[dict, list[int], bool]:
    """«Закрыть без выбора»: this wave takes nobody — nothing is scheduled; those who agreed become `not_selected` and
    get the same short message, those without an answer stay as they are; the wave is `closed`. A wave with a choice
    made is not closed — it is already `selected`. Returns (the wave, the not taken, closed)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return wave_view(conn, wave_id), [], False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "training_waves"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        w = _wave(conn, wave_id)
        if w["status"] != "sent":
            raise ServiceError("По этой волне список уже сформирован или она закрыта", 409, "bad_status")
        rest = [r[0] for r in conn.execute(
            "SELECT application_id FROM training_invitations WHERE wave_id = ? AND status = 'can' ORDER BY id", (wave_id,))]
        conn.execute("UPDATE training_invitations SET status = 'not_selected' WHERE wave_id = ? AND status = 'can'", (wave_id,))
        conn.execute("UPDATE training_waves SET status = 'closed' WHERE id = ?", (wave_id,))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="WAVE_CLOSED", key=key,
                  new={"wave": wave_id, "date": w["training_date"], "not_selected": rest},
                  description=f"волна закрыта без выбора: не выбрано {len(rest)}")
    return wave_view(conn, wave_id), rest, True


async def notify_choice(conn: sqlite3.Connection, notifier, wave_id: int, taken: list[dict], rest: list[int]) -> None:
    """The messages of the final choice, one by one: the taken — the training assignment (the trainer confirms as
    always, the candidate — by the answer or with the button), the not taken — the short message."""
    day, at, place = conn.execute("SELECT training_date, training_time, training_location FROM training_waves WHERE id = ?",
                                  (wave_id,)).fetchone()
    for t in taken:
        app = recruiting.get(conn, t["application_id"])
        if app and app["status"] == "scheduled":
            await notifier.training_selected(app, t["previous"], t["by_answer"])
    for app_id in rest:
        r = conn.execute("SELECT * FROM training_invitations WHERE wave_id = ? AND application_id = ?", (wave_id, app_id)).fetchone()
        if r:
            await notifier.training_not_selected({**dict(r), "training_date": day, "training_time": at, "training_location": place})


# ---------------------------------------------------------------- the time control (the scheduler's step)


def due(conn: sqlite3.Connection, now: datetime | None = None) -> tuple[list[dict], int]:
    """Each tick: who needs the reminder by now (each once — marked right away) and how many invitations became
    «Просрочено». Only the delivered ones, only while the date is still ahead and the candidate is in onboarding."""
    now = now or now_local()
    cfg = app_settings.get_all(conn)
    remind = (now - timedelta(hours=cfg["reply_reminder_hours"])).isoformat(timespec="seconds")
    expire = (now - timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
    # the wave is still open and its date is still ahead
    open_ = (f"FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id AND w.status = 'sent' "
             f"AND w.training_date >= ? WHERE i.status = 'invited' AND i.delivered = 1 AND {_ACTIVE}")
    with transaction(conn):
        to_remind = [dict(r) for r in conn.execute(f"""SELECT i.id, i.application_id, i.user_id, w.training_date, w.training_time,
                                                               w.training_location {open_} AND i.reminded_at IS NULL
                                                               AND i.invited_at <= ?""", (now.date().isoformat(), remind))]
        for r in to_remind:
            conn.execute("UPDATE training_invitations SET reminded_at = ? WHERE id = ?", (now_iso(), r["id"]))
        # the mark remembers when the time limit came, not when the scheduler noticed it
        late = [dict(r) for r in conn.execute(f"""SELECT i.id, i.invited_at {open_} AND i.overdue_at IS NULL
                                                   AND i.invited_at <= ?""", (now.date().isoformat(), expire))]
        for r in late:
            at = (datetime.fromisoformat(r["invited_at"])
                  + timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
            conn.execute("UPDATE training_invitations SET overdue_at = ? WHERE id = ?", (at, r["id"]))
    return to_remind, len(late)


# ---------------------------------------------------------------- the candidate's answer


def answer(conn: sqlite3.Connection, telegram_id: int, invitation_id: int, can: bool) -> tuple[dict, str]:
    """The buttons «Я могу» / «Я не могу». Returns (the invitation, what happened): saved — the first answer with its
    exact time; same — already recorded; changed — the answer was replaced (the previous one and the count stay);
    late — after the final choice: to the history only, the list is not touched."""
    want = "can" if can else "cannot"
    with transaction(conn):
        r = conn.execute("SELECT * FROM training_invitations WHERE id = ?", (invitation_id,)).fetchone()
        user = svc.get_user_by_tg(conn, telegram_id)
        if r is None or user is None or r["user_id"] != user["id"]:
            raise ServiceError("Приглашение не найдено", 404, "not_found")
        wave = conn.execute("SELECT * FROM training_waves WHERE id = ?", (r["wave_id"],)).fetchone()
        app = recruiting.get(conn, r["application_id"])
        if app is None or app["status"] not in recruiting.OPEN:
            raise ServiceError("Это приглашение больше не действует", 409, "gone")
        if r["answered_at"] is not None and r["answer"] == want:
            return invitation_view(conn, dict(r), dict(wave)), "same"  # nothing new — before or after the choice
        at = now_iso()
        if wave["status"] != "sent":
            conn.execute("UPDATE training_invitations SET late_answer = ?, late_answered_at = ? WHERE id = ?",
                         (want, at, invitation_id))
            what = "late"
        elif r["answered_at"] is None:
            conn.execute("""UPDATE training_invitations SET status = ?, answer = ?, answered_at = ?, first_answered_at = ?
                            WHERE id = ?""", (want, want, at, at, invitation_id))
            what = "saved"
        else:
            conn.execute("""UPDATE training_invitations SET status = ?, answer = ?, answered_at = ?, answer_prev = ?,
                            answer_changes = answer_changes + 1 WHERE id = ?""",
                         (want, want, at, r["answer"], invitation_id))
            what = "changed"
        log_event(conn, user_id=user["id"], actor_id=telegram_id, event_type="INVITATION_ANSWERED", key=svc.new_key(),
                  old={"answer": r["answer"]}, new={"invitation": invitation_id, "wave": wave["id"],
                                                    "date": wave["training_date"], "answer": want, "late": what == "late"},
                  description=f"ответ на приглашение: {ANSWERS[want]}" + (" (после выбора)" if what == "late" else ""))
        row = dict(conn.execute("SELECT * FROM training_invitations WHERE id = ?", (invitation_id,)).fetchone())
    return invitation_view(conn, row, dict(wave)), what


def reply_text(invitation: dict, what: str) -> str:
    """What the bot answers the candidate: the recorded answer in plain words (the place is escaped for the bot)."""
    if what == "late":
        return "Список на эту дату уже сформирован. Ваш ответ передан администратору."
    when = _when(invitation["date"], invitation["time"], invitation["location"])
    changed = "Ответ изменён. " if what == "changed" else ""
    if invitation["answer"] == "cannot":
        return (f"{changed}Записали: вы не можете приехать на обучение {when}.\n"
                "Вы остаётесь кандидатом — предложим обучение на другую дату. Если сможете приехать, нажмите «Я могу» "
                "в приглашении.")
    return (f"✅ {changed or 'Спасибо! '}Записали: вы можете приехать на обучение {when}.\n\n"
            "Окончательный список на дату формирует администратор — результат придёт отдельным сообщением. Если планы "
            "изменятся, нажмите «Я не могу» в приглашении.")


# ---------------------------------------------------------------- reading


def _hours(iso: str | None, now: datetime) -> tuple[float | None, str | None]:
    if not iso:
        return None, None
    hours = max(0.0, (now - datetime.fromisoformat(iso)).total_seconds() / 3600)
    return round(hours, 2), recruiting.wait_text(hours)


def invitation_view(conn: sqlite3.Connection, r: dict, wave: dict, now: datetime | None = None,
                    ended: dict | None = None) -> dict:
    """One invitation as the staff see it: the candidate, the answer with its exact time and how soon it came after
    the message, the changes, the reminder, the overdue mark, and whether the message reached the person. `ended` —
    how the training that came out of this invitation ended (a cancellation or a no-show later), if it did."""
    now = now or now_local()
    app = recruiting.get(conn, r["application_id"]) or {}
    user = svc.get_user(conn, r["user_id"]) or {}
    active = (app.get("status") in recruiting.OPEN and not app.get("archived_at")
              and user.get("account_state") == "active")
    hours, wait = _hours(r["invited_at"], now)
    answered = datetime.fromisoformat(r["answered_at"]) if r["answered_at"] else None
    overdue_hours, overdue_wait = _hours(r["overdue_at"], now)
    trainer = svc.get_user(conn, r["trainer_id"]) if r["trainer_id"] else None
    sending = r["delivered"] is None and wave["created_at"] >= STARTED_AT
    return {
        "id": r["id"], "wave_id": r["wave_id"], "application_id": r["application_id"],
        "date": wave["training_date"], "time": wave["training_time"], "location": wave["training_location"],
        # «Просрочено» is a mark of an invitation still without an answer
        "state": r["status"] if r["status"] != "invited" else "overdue" if r["overdue_at"] else "invited",
        "status": r["status"], "status_title": STATUS[r["status"]],
        "delivered": None if r["delivered"] is None else bool(r["delivered"]),
        "sending": sending,  # the message is on its way in this process
        "undelivered": bool(active and r["status"] == "invited" and not sending and r["delivered"] != 1),
        "active": active, "application_status": app.get("status"),
        "stage_title": training.stage(conn, app)[1] if app else None,
        "invited_at": r["invited_at"], "invited_text": msk_datetime(r["invited_at"]), "hours": hours, "wait": wait,
        "answer": r["answer"], "answer_title": ANSWERS.get(r["answer"]),
        "answered_at": r["answered_at"], "answered_text": msk_datetime(r["answered_at"]),
        "answer_minutes": round((answered - datetime.fromisoformat(r["invited_at"])).total_seconds() / 60, 1) if answered else None,
        "first_answered_at": r["first_answered_at"], "answer_prev": r["answer_prev"],
        "answer_prev_title": ANSWERS.get(r["answer_prev"]), "answer_changes": r["answer_changes"],
        "late_answer": r["late_answer"], "late_answer_title": ANSWERS.get(r["late_answer"]),
        "late_answered_at": r["late_answered_at"], "late_answered_text": msk_datetime(r["late_answered_at"]),
        "reminded": bool(r["reminded_at"]), "reminded_at": r["reminded_at"], "reminded_text": msk_datetime(r["reminded_at"]),
        "overdue_at": r["overdue_at"], "overdue_text": msk_datetime(r["overdue_at"]), "overdue_hours": overdue_hours,
        "overdue_wait": overdue_wait,
        "selected_at": r["selected_at"], "selected_text": msk_datetime(r["selected_at"]),
        "trainer": {"id": trainer["id"], "name": svc.full_name(trainer)} if trainer else None,
        "full_name": svc.fio_text(app.get("full_name") or "") or "—",
        "username": user.get("username"), "telegram_id": user.get("telegram_id"),
        "priority": bool(app.get("priority")), "experience": recruiting.experience_text(app) if app else None,
        # ТЗ онбординга §6 — with the explanation; the waiting counts by the questionnaire's own clock (as on the card)
        "rating": rating.rate(app) if app else None,
        # how the training of this choice ended later — a cancellation or a no-show (training_cancellations)
        "ended": {"kind": ended["kind"], "at": ended["at"], "text": msk_datetime(ended["at"]), "reason": ended["reason"]}
        if ended else None,
    }


def _tally(items: list[tuple]) -> dict[str, int]:
    """The counters of a wave from (status, delivered, overdue, active, sending) of its invitations."""
    out = dict.fromkeys(COUNTS, 0)
    for status, delivered, overdue, active, sending in items:
        out["total"] += 1
        out["waiting" if status == "invited" else status] += 1
        out["delivered"] += delivered is True
        out["sending"] += sending
        out["overdue"] += overdue
        out["left"] += not active
        out["undelivered"] += active and status == "invited" and not sending and delivered is not True
    return out


def _trainers(conn: sqlite3.Connection, wave_id: int, day: str) -> list[dict]:
    """The wave's trainers — the ready list of the date as it was — with the load on the date."""
    loads = training.loads_on(conn, day)
    return [{"id": t["trainer_id"], "name": svc.full_name(dict(t)), "recommended": t["recommended"],
             "current": loads.get(t["trainer_id"], 0)} for t in conn.execute(
        """SELECT t.trainer_id, t.recommended, u.first_name, u.last_name FROM training_wave_trainers t
           LEFT JOIN users u ON u.id = t.trainer_id WHERE t.wave_id = ? ORDER BY t.trainer_id""", (wave_id,))]


def _head(conn: sqlite3.Connection, w: dict, now: datetime) -> dict:
    who = svc.get_user(conn, w["created_by"]) if w["created_by"] else None
    hours, wait = _hours(w["created_at"], now)
    return {"id": w["id"], "date": w["training_date"], "date_text": day_text(w["training_date"]),
            "weekday": weekday_text(w["training_date"]), "time": w["training_time"], "location": w["training_location"],
            "status": w["status"], "created_at": w["created_at"], "sent_text": msk_datetime(w["created_at"]),
            "hours": hours, "wait": wait, "author": svc.full_name(who) if who else None}


def wave_view(conn: sqlite3.Connection, wave_id: int, now: datetime | None = None) -> dict:
    """One wave in full: the counters, the trainers, and the invitations by the answer — those who can by the rating
    (the ⭐ ones first, an equal rating — the earlier answer; ТЗ онбординга §6), each with the rating and its
    explanation; `options` and `seats` — whom the chosen are assigned to at the final choice and how many seats;
    the screen can switch the list to the pure answer time (ТЗ онбординга §5)."""
    now = now or now_local()
    row = conn.execute("SELECT * FROM training_waves WHERE id = ?", (wave_id,)).fetchone()
    if row is None:
        raise ServiceError("Волна не найдена", 404, "not_found")
    w = dict(row)
    raw = [dict(r) for r in conn.execute("SELECT * FROM training_invitations WHERE wave_id = ? ORDER BY id", (wave_id,))]
    ended = {}
    if raw:  # the latest end of each chosen one's training
        for c in conn.execute(f"""SELECT invitation_id, kind, at, reason FROM training_cancellations
                                   WHERE invitation_id IN ({','.join('?' * len(raw))}) ORDER BY id""", [r["id"] for r in raw]):
            ended[c["invitation_id"]] = dict(c)
    items = [invitation_view(conn, r, w, now, ended.get(r["id"])) for r in raw]
    options = _options(conn, wave_id, w["training_date"])
    return {**_head(conn, w, now), "trainers": _trainers(conn, wave_id, w["training_date"]),
            "options": options, "seats": sum(o["recommended"] for o in options),
            "counts": _tally([(i["status"], i["delivered"], i["state"] == "overdue", i["active"], i["sending"]) for i in items]),
            "can": sorted((i for i in items if i["status"] == "can"),
                          key=lambda i: (not i["priority"], -((i["rating"] or {}).get("score") or 0), i["answered_at"], i["id"])),
            "cannot": [i for i in items if i["status"] == "cannot"],
            "waiting": [i for i in items if i["status"] == "invited"],
            "rest": [i for i in items if i["status"] in ("selected", "not_selected")]}


def listing(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """The waves — the latest first — each with its counters and trainers; the invitations themselves are read one
    wave at a time (wave_view)."""
    now = now or now_local()
    out = []
    for row in conn.execute("SELECT * FROM training_waves ORDER BY id DESC LIMIT 50"):
        w = dict(row)
        items = [(status, None if delivered is None else bool(delivered), bool(overdue), bool(active),
                  delivered is None and w["created_at"] >= STARTED_AT)
                 for status, delivered, overdue, active in conn.execute(
                     f"SELECT i.status, i.delivered, i.overdue_at IS NOT NULL, {_ACTIVE} FROM training_invitations i "
                     "WHERE i.wave_id = ?", (w["id"],))]
        out.append({**_head(conn, w, now), "counts": _tally(items), "trainers": _trainers(conn, w["id"], w["training_date"])})
    return out


def pending_choices(conn: sqlite3.Connection) -> int:
    """The pill of «Приглашения»: those who said «могу» in the open waves and are not chosen yet."""
    return conn.execute("""SELECT COUNT(*) FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id
                           WHERE w.status = 'sent' AND i.status = 'can'""").fetchone()[0]


def of_application(conn: sqlite3.Connection, app_id: int) -> list[dict]:
    """The dates the candidate was invited on and how they answered — a line of the onboarding card (§5)."""
    return [{"wave_id": r["wave_id"], "date": r["training_date"], "time": r["training_time"], "location": r["training_location"],
             "status": r["status"], "answer_title": ANSWERS.get(r["answer"]), "overdue": bool(r["overdue_at"]),
             "changes": r["answer_changes"], "late_answer": r["late_answer"], "wave_status": r["wave_status"]}
            for r in conn.execute("""SELECT i.status, i.answer, i.overdue_at, i.answer_changes, i.late_answer, i.wave_id,
                                            w.training_date, w.training_time, w.training_location, w.status AS wave_status
                                     FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id
                                     WHERE i.application_id = ? ORDER BY w.training_date, i.id""", (app_id,))]
