"""«Обзвон» (10.12, просьба заказчика): обзвон команды перед рабочим днём.

Проблема заказчика: чтобы узнать, выйдет ли человек завтра, приходилось открывать профиль каждого в Telegram
и звонить вручную — и нигде не было видно, кому уже звонили и что ответили. «Обзвон» — один список на день:
люди всех сетей или одной, с подтверждёнными номерами (contacts). Нажатие на номер начинает звонок, нажатие на
результат записывает его («Выйдет», «Не выйдет», «Перезвонить», «Не берёт», «Неверный номер»), «В график» ставит
человека в расписание на тот же день — временем, точкой и объёмом. Результаты хранятся по человеку и дню:
последний — текущий статус, все попытки остаются в истории.
Права — как у графика («schedule»): тренер обзванивает свою сеть, инструктор — своих людей."""

from datetime import date, timedelta

from . import contacts as contacts_mod
from . import permissions as perms
from . import services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event, validate_payload


RESULTS = ("yes", "no", "later", "no_answer", "wrong")
TITLES = {
    "yes": "Выйдет",
    "no": "Не выйдет",
    "later": "Перезвонить",
    "no_answer": "Не берёт",
    "wrong": "Неверный номер",
}
IN_SCHEDULE = (*svc.ACTIVE, "awaiting_approval")  # the person is going to work that day
MAX_NOTE = 200
ASK_GAP_MIN = 10  # «Попросить номер» goes to one person not oftener than this


def audience(conn, actor: dict) -> list[dict]:
    """Whom the caller may call: active members of the team in their scope (the rule of «Команда»), without
    themselves — a trainer gets their network, an instructor the people assigned to them."""
    people = [u for u in svc.team(conn)
              if u["status"] == "approved" and u["account_state"] != "blocked" and not u["hidden_at"]]
    if not (perms.sees_everyone(actor) or perms.has_grant(actor, "schedule")):
        people = [u for u in people if perms.manages(actor, u)]
    return [u for u in people if u["id"] != actor["id"]]


def latest(conn, user_id: int, day: str) -> dict | None:
    row = conn.execute("SELECT * FROM call_log WHERE user_id = ? AND call_date = ? AND cleared_at IS NULL "
                       "ORDER BY id DESC LIMIT 1", (user_id, day)).fetchone()
    return dict(row) if row else None


def clear_wrong(conn, user_id: int) -> int:
    """«Неверный номер» перестаёт быть текущим статусом дня: человек указал номера заново (заявка) или руководитель
    вписал их сам. Строки звонков остаются в истории с пометкой cleared_at. Вызывается внутри транзакции изменения
    контактов (profiles._request для вида contacts и contacts._apply)."""
    cur = conn.execute("UPDATE call_log SET cleared_at = ? WHERE user_id = ? AND result = 'wrong' AND cleared_at IS NULL",
                       (svc.now_iso(), user_id))
    return cur.rowcount


def day_view(conn, actor: dict, day: date) -> dict:
    """Everything for the list of one day, in three queries: the people, their shifts and calls of that day."""
    people = audience(conn, actor)
    ids = [u["id"] for u in people]
    shifts: dict[int, dict] = {}
    calls: dict[int, dict] = {}
    attempts: dict[int, int] = {}
    pending: set[int] = set()
    if ids:
        marks = ",".join("?" * len(ids))
        for r in conn.execute(f"""SELECT * FROM shifts WHERE shift_date = ? AND status NOT IN ('withdrawn','removed')
                                  AND user_id IN ({marks})""", (day.isoformat(), *ids)):
            shifts[r["user_id"]] = dict(r)
        for r in conn.execute(f"SELECT * FROM call_log WHERE call_date = ? AND user_id IN ({marks}) ORDER BY id",
                              (day.isoformat(), *ids)):
            attempts[r["user_id"]] = attempts.get(r["user_id"], 0) + 1
            if r["cleared_at"] is None:  # сброшенный «неверный номер» остаётся в истории, но не статус дня
                calls[r["user_id"]] = dict(r)
        for r in conn.execute(f"SELECT user_id FROM profile_requests WHERE kind = 'contacts' AND status = 'pending' "
                              f"AND user_id IN ({marks})", ids):
            pending.add(r["user_id"])
    return {"users": people, "shifts": shifts, "calls": calls, "attempts": attempts, "contacts_pending": pending,
            "contacts": contacts_mod.map_of(conn, ids), "results": TITLES}


def _target(conn, actor: dict, user_id: int) -> dict:
    target = svc.get_user(conn, user_id)
    if (target is None or target["status"] != "approved" or target["account_state"] == "blocked"
            or target["hidden_at"] or target["id"] == actor["id"]):
        raise ServiceError("Сотрудник не найден", 404, "not_found")
    if not perms.can(actor, "schedule", target):
        raise ServiceError("Нет прав на этого сотрудника", 403, "forbidden")
    return target


def _check_day(day: date) -> None:
    if day < svc.today_local():
        raise ServiceError("Прошедший день — только для просмотра", 409, "past_date")


def start(conn, actor: dict, user_id: int, day: date, contact_id: int | None, key: str) -> dict | None:
    """A tap on the number: the attempt is written at once — back in the app the card asks how the call went."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return latest(conn, user_id, day.isoformat())
        actor = _fresh_actor(conn, actor)
        _target(conn, actor, user_id)
        _check_day(day)
        conn.execute("INSERT INTO call_log (user_id, caller_id, call_date, contact_id, started_at) VALUES (?, ?, ?, ?, ?)",
                     (user_id, actor["id"], day.isoformat(), contact_id, svc.now_iso()))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="CALL_STARTED", key=key,
                  new={"day": day.isoformat()})
    return latest(conn, user_id, day.isoformat())


def mark(conn, actor: dict, user_id: int, day: date, result: str, note: str | None, contact_id: int | None,
         key: str) -> tuple[dict | None, dict | None]:
    """The outcome of the call: the day's open attempt gets it, otherwise a new line is written. «Неверный номер»
    also takes the number off the person (when the caller may) — they get a request for a working one.
    Returns (the day's last line, the removed contact or None)."""
    if result not in RESULTS:
        raise ServiceError("Неизвестный результат звонка", 422, "bad_result")
    note = " ".join((note or "").split())[:MAX_NOTE] or None
    _check_key(key)
    removed = None
    with transaction(conn):
        if _seen(conn, key):
            return latest(conn, user_id, day.isoformat()), None
        actor = _fresh_actor(conn, actor)
        _target(conn, actor, user_id)
        _check_day(day)
        if result == "wrong":
            if contact_id is None:
                raise ServiceError("Укажите, какой номер оказался неверным", 422, "contact_required")
            try:
                removed = contacts_mod._remove(conn, actor, user_id, contact_id, "Неверный номер при обзвоне", svc.new_key())
            except ServiceError as exc:
                if exc.code != "forbidden":  # a caller without the right keeps the number, the result is still kept
                    raise
        stamp = svc.now_iso()
        open_row = conn.execute("""SELECT id FROM call_log WHERE user_id = ? AND call_date = ? AND result IS NULL
                                   ORDER BY id DESC LIMIT 1""", (user_id, day.isoformat())).fetchone()
        if open_row is not None:
            conn.execute("""UPDATE call_log SET result = ?, note = ?, decided_at = ?, caller_id = COALESCE(caller_id, ?),
                            contact_id = COALESCE(?, contact_id) WHERE id = ?""",
                         (result, note, stamp, actor["id"], contact_id, open_row[0]))
        else:
            conn.execute("""INSERT INTO call_log (user_id, caller_id, call_date, contact_id, started_at, result, note,
                               decided_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                         (user_id, actor["id"], day.isoformat(), contact_id, stamp, result, note, stamp))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="CALL_RESULT", key=key,
                  new={"day": day.isoformat(), "result": result, "note": note})
    return latest(conn, user_id, day.isoformat()), removed


def history(conn, user_id: int, limit: int = 30) -> list[dict]:
    """The person's calls, newest first (the callers' names are added by the route)."""
    return [dict(r) for r in conn.execute(
        "SELECT * FROM call_log WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))]


def ask_number(conn, actor: dict, user_id: int, key: str) -> dict | None:
    """«Попросить номер» on the card of someone without a number: the person gets a personal message in the bot
    asking for the contacts. Only someone without a confirmed number, and not oftener than once in ASK_GAP_MIN
    minutes — a double tap sends one message. Returns the person the route writes to; None — the request was
    a repeat, nothing is sent again."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return None
        target = _target(conn, actor, user_id)
        if contacts_mod.listing(conn, user_id):
            raise ServiceError("У человека уже есть номер для связи", 409, "has_contacts")
        if conn.execute("SELECT 1 FROM profile_requests WHERE user_id = ? AND kind = 'contacts' AND status = 'pending'",
                        (user_id,)).fetchone():
            raise ServiceError("Человек уже указал номер — заявка ждёт решения", 409, "contacts_pending")
        since = (svc.clock() - timedelta(minutes=ASK_GAP_MIN)).isoformat(timespec="seconds")
        recent = conn.execute("""SELECT 1 FROM event_logs WHERE user_id = ? AND event_type = 'CONTACTS_ASKED'
                                 AND created_at >= ?""", (user_id, since)).fetchone()
        if recent:
            raise ServiceError("Уже просили номер — следующее напоминание можно отправить через 10 минут", 409,
                               "asked_recently")
        actor = _fresh_actor(conn, actor)
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="CONTACTS_ASKED", key=key)
    return target


def to_schedule(conn, actor: dict, user_id: int, day: date, payload: dict, key: str) -> tuple[dict | None, bool]:
    """«В график»: the person is in the schedule for that day — a new shift, or the time, point and volume of the
    existing one. A day off or a cancellation agreed by phone gives way to the new shift; a final cancellation
    with a fine goes the usual way — «Вернуть в график» (the linked fine is cancelled with it).
    Returns (the shift, True — it was created, False — the existing one was corrected or nothing changed)."""
    data = validate_payload(**payload, location_required=False)
    _check_key(key)
    reason = "Договорились по телефону"
    with transaction(conn):
        if _seen(conn, key):
            return svc.get_user_shift_on(conn, user_id, day), False
        actor = _fresh_actor(conn, actor)
        _target(conn, actor, user_id)
        _check_day(day)
        existing = svc.get_user_shift_on(conn, user_id, day)
        stamp = svc.now_iso()
        if existing is not None and existing["status"] == "finally_cancelled":
            svc.admin_edit_shift(conn, actor, existing["id"], {"action": "force_restore", "reason": reason}, key)
            existing, key = svc.get_shift(conn, existing["id"]), svc.new_key()
        if existing is not None and existing["status"] in IN_SCHEDULE:
            changes = {k: v for k, v in data.items() if v is not None and v != existing[k]}
            if "location" in changes:  # the point must be a real one with room, as everywhere
                changes["location"] = svc.check_point(conn, day, data["location"], exclude=existing["id"])
            if not changes:
                return existing, False
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE shifts SET {sets}, edit_count = MAX(1, edit_count), updated_at = ? WHERE id = ?",
                         (*changes.values(), stamp, existing["id"]))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="SHIFT_EDITED_BY_ADMIN", key=key,
                      shift_id=existing["id"], old=svc._snapshot(existing), new=changes, description=reason)
            return svc.get_shift(conn, existing["id"]), False
        if existing is not None:  # a day off, a cancelled or a declined urgent request — kept as withdrawn
            conn.execute("UPDATE shifts SET status = 'withdrawn', updated_at = ? WHERE id = ?", (stamp, existing["id"]))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="SHIFT_WITHDRAWN",
                      key=svc.new_key(), shift_id=existing["id"], old={"status": existing["status"]},
                      new={"status": "withdrawn"}, description=reason)
        data["location"] = svc.check_point(conn, day, data["location"])
        from . import recruiting

        training = recruiting.shift_is_training(conn, svc.get_user(conn, user_id))
        cur = conn.execute(
            """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status, is_urgent,
                                   created_at, updated_at, training) VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?)""",
            (user_id, day.isoformat(), data["start_time"], data["end_time"], data["volume"], data["location"],
             stamp, stamp, int(training)))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="ADMIN_SHIFT_CREATED", key=key,
                  shift_id=cur.lastrowid, new={"date": day.isoformat(), **data}, description=reason)
    return svc.get_shift(conn, cur.lastrowid), True
