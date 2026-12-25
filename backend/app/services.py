"""Business rules. Every mutation runs in one transaction and is idempotent by key.

Shift lifecycle (one row per user per date):

    (none) --create--> active                       (future date)
    (none) --create--> awaiting_approval            (today: urgent, admin decides)
    awaiting_approval --admin--> active | rejected_by_admin
    (none) --pre-declare--> pre_declared_off --clear--> (none)
    active --cancel--> cancelled --restore--> restored --final cancel--> finally_cancelled

A cancelled shift is a day off («Беру выходной»): the day counts as marked and colleagues see it as off.

Changing a shift yourself (ТЗ 27.10, §15–18), Moscow time, for each shift's own date D:
    before 22:00 on D−1 (the settings' daily mark deadline) — anything: «Работаю»/«Выходной», the volume, the time,
        the point, «Беру выходной» and back, as often as needed;
    22:00 – 00:00 — only the time and the point (as often as needed); the volume and the status are fixed;
    from 00:00 of D — nothing (except an urgent booking for today); «Связаться с администратором» instead.
"""

import json
import re
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import permissions as perms
from . import pricing
from .config import settings
from .db import transaction
from .timeutil import now_iso, now_local, today_local, week_dates

ACTIVE = ("active", "restored")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_VOLUME = 10_000
MAX_LOCATION = 100
MAX_PENALTY = 1_000_000
BOOKING_WEEKS_AHEAD = 1
BUSY = ("active", "restored", "awaiting_approval")
# a day off: declared ahead, or the shift given up («Беру выходной»)
DAY_OFF = ("pre_declared_off", "cancelled", "finally_cancelled")
# soft-deleted rows: kept as history, invisible everywhere else
DEAD = ("withdrawn", "removed")
LIVE = f"status NOT IN {DEAD}"  # statuses that take a place at a point


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 400, code: str = "error", data: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.data = data or {}  # 18.12: extra fields of the error answer (the recognition budget with ocr_limit)


@dataclass
class Result:
    shift: dict | None
    changed: bool
    event: str | None = None


# ---------------------------------------------------------------- helpers


def new_key() -> str:
    return str(uuid.uuid4())


def fresh_anon_no(conn: sqlite3.Connection) -> int:
    """LADDER: a stable random anonymous number for the protected leaderboard (not the real id)."""
    import random

    while True:
        n = random.randint(100, 999_999)
        if not conn.execute("SELECT 1 FROM users WHERE ladder_anon_no = ?", (n,)).fetchone():
            return n


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    if "grants_json" in d:
        d["grants"] = sorted(json.loads(d.pop("grants_json") or "[]"))
    return d


def format_name(last: str, first: str, middle: str = "") -> str:
    """19.11: the display format everywhere — the last name first, then the first name, then the initial of
    the patronymic: «Иванов Александр А.»; without a patronymic — «Иванов Александр»."""
    parts = [p for p in ((last or "").strip(), (first or "").strip()) if p]
    middle = (middle or "").strip()
    if middle:
        parts.append(f"{middle[0].upper()}.")
    return " ".join(parts)


def full_name(user: dict) -> str:
    """19.11: «Фамилия Имя О.» everywhere, one style for the people who came through the questionnaire and the
    people who registered before it. The questionnaire keeps «Имя Отчество» in first_name (submit splits the raw
    ФИО after the first word), the older accounts have the patronymic in middle_name — both render the same way."""
    first = (user.get("first_name") or "").split()
    middle = (user.get("middle_name") or "").strip() or (first[1] if len(first) > 1 else "")
    return format_name(user.get("last_name") or "", first[0] if first else "", middle)


def given_name(user: dict) -> str:
    """19.11: what the person is called by — the first word of first_name (the questionnaires keep
    «Имя Отчество» there); without one — the last name, so a text never addresses an empty name."""
    parts = (user.get("first_name") or "").split()
    return parts[0] if parts else (user.get("last_name") or "").strip()


def short_name(user: dict) -> str:
    """08.12: «Имя Ф.» — the employee-facing display (leaderboard, colleagues, profiles); the admin screens
    keep full_name. The given name and the surname's first letter; without a surname — just the given name."""
    last = (user.get("last_name") or "").strip()
    return f"{given_name(user)} {last[0].upper()}." if last else given_name(user)


def short_fio(text: str) -> str:
    """A questionnaire's raw «Фамилия Имя Отчество» → «Имя Ф.» (the referrals list)."""
    parts = (text or "").split()
    if len(parts) < 2:
        return (text or "").strip()
    return f"{parts[1]} {parts[0][0].upper()}."


def fio_text(text: str) -> str:
    """A questionnaire's raw «Фамилия Имя Отчество» → «Фамилия Имя О.» — display only, the stored text stays."""
    parts = (text or "").split()
    if len(parts) <= 2:
        return (text or "").strip()
    return format_name(parts[0], parts[1], parts[2])


def _check_key(key: str) -> str:
    if not isinstance(key, str) or not (8 <= len(key) <= 64):
        raise ServiceError("Некорректный ключ запроса", 422, "bad_idempotency_key")
    return key


def _seen(conn: sqlite3.Connection, key: str) -> bool:
    return conn.execute("SELECT 1 FROM event_logs WHERE idempotency_key = ?", (key,)).fetchone() is not None


def log_event(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    actor_id: int,
    event_type: str,
    key: str,
    shift_id: int | None = None,
    old: dict | None = None,
    new: dict | None = None,
    description: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO event_logs
           (shift_id, user_id, actor_id, event_type, old_value, new_value, idempotency_key, description, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            shift_id,
            user_id,
            actor_id,
            event_type,
            json.dumps(old, ensure_ascii=False) if old is not None else None,
            json.dumps(new, ensure_ascii=False) if new is not None else None,
            key,
            description,
            now_iso(),
        ),
    )


def shortfall(shift: dict) -> int:
    """How many units short of the plan (0 if the plan was met or there is no fact yet)."""
    if shift.get("status") not in ACTIVE or shift.get("fact_volume") is None or not shift.get("volume"):
        return 0
    return max(0, shift["volume"] - shift["fact_volume"])


def shortfall_percent(shift: dict) -> int:
    return round(100 * shift["fact_volume"] / shift["volume"]) if shift.get("volume") and shift.get("fact_volume") is not None else 0


def _snapshot(shift: dict) -> dict:
    return {k: shift.get(k) for k in ("status", "start_time", "end_time", "volume", "location", "penalty_amount", "fact_volume")}


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ServiceError("Некорректная дата", 422, "bad_date") from exc


def validate_payload(start_time, end_time, volume, location, location_required: bool = True) -> dict:
    if not isinstance(start_time, str) or not TIME_RE.match(start_time):
        raise ServiceError("Укажите время начала в формате ЧЧ:ММ", 422, "bad_start_time")
    if not isinstance(end_time, str) or not TIME_RE.match(end_time):
        raise ServiceError("Укажите время окончания в формате ЧЧ:ММ", 422, "bad_end_time")
    if end_time <= start_time:
        raise ServiceError("Время «До» должно быть позже «С»", 422, "bad_time_range")
    if isinstance(volume, bool) or not isinstance(volume, int) or volume <= 0:
        raise ServiceError("Объём — целое число больше нуля", 422, "bad_volume")
    if volume > MAX_VOLUME:
        raise ServiceError(f"Объём не может быть больше {MAX_VOLUME}", 422, "bad_volume")
    location = (location or "").strip() if isinstance(location, str) else ""
    # 19.11: with «Запретить самостоятельно выбирать точку» the day is booked without one — the manager
    # puts the person on a point later («Распределение по точкам»)
    if not location and location_required:
        raise ServiceError("Укажите точку", 422, "bad_location")
    if len(location) > MAX_LOCATION:
        raise ServiceError("Слишком длинное название точки", 422, "bad_location")
    return {"start_time": start_time, "end_time": end_time, "volume": volume, "location": location or None}


# ---------------------------------------------------------------- users


# ТЗ 28.10 В32: the network a person leads is networks.trainer_id — the one definition of «тренер сети»
_GRANTS_JSON = "(SELECT json_group_array(g.capability) FROM user_grants g WHERE g.user_id = u.id) AS grants_json"
_USER = f"""SELECT u.*, (SELECT n.id FROM networks n WHERE n.trainer_id = u.id AND n.status = 'active'
                        ORDER BY n.id LIMIT 1) AS led_network_id, {_GRANTS_JSON} FROM users u"""


def get_user_by_tg(conn: sqlite3.Connection, telegram_id: int) -> dict | None:
    return _row(conn.execute(f"{_USER} WHERE u.telegram_id = ?", (telegram_id,)).fetchone())


def get_user(conn: sqlite3.Connection, user_id: int) -> dict | None:
    return _row(conn.execute(f"{_USER} WHERE u.id = ?", (user_id,)).fetchone())


def touch_username(conn: sqlite3.Connection, user: dict, username: str | None) -> dict:
    if user["username"] != username:
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (username, user["id"]))
        user = {**user, "username": username}
    return user


def refresh_username(conn: sqlite3.Connection, actor: dict, user_id: int, fetched: str | None,
                     key: str) -> tuple[dict, bool]:
    """25.12 (ТЗ «Пешеходы» №6): «Обновить юзернейм» в карточке «Команды». Telegram переспрашивается в
    маршруте (get_chat) — сюда приходит готовое значение; пишем через touch_username и журналируем смену.
    Право «Профили», у тренера — свои люди. Идемпотентность по ключу запроса."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get_user(conn, user_id), False
        actor = _fresh_actor(conn, actor)
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if not perms.can(actor, "profiles", user):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        old = user["username"]
        user = touch_username(conn, user, fetched)
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="USERNAME_REFRESHED", key=key,
                  old={"username": old}, new={"username": fetched})
    return user, old != fetched


def remind_username(conn: sqlite3.Connection, actor: dict, user_id: int, key: str) -> dict:
    """25.12 (ТЗ «Пешеходы» №6): «Напомнить про username» — the journal marks the attempt; the notification
    itself is sent by the route after the transaction (notifier.spawn, как в training.decide)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get_user(conn, user_id)
        actor = _fresh_actor(conn, actor)
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if not perms.can(actor, "profiles", user):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="USERNAME_REMINDER_SENT", key=key,
                  new={"username": user["username"]})
    return get_user(conn, user_id)


def ensure_admin(conn, telegram_id: int, first_name: str, last_name: str, username: str | None) -> dict | None:
    """Admins from ADMIN_IDS get an approved admin account without a registration request."""
    if telegram_id not in settings.admin_ids:
        return get_user_by_tg(conn, telegram_id)
    with transaction(conn):
        user = get_user_by_tg(conn, telegram_id)
        if user is None:
            conn.execute(
                """INSERT INTO users (telegram_id, username, first_name, last_name, status, role,
                                      created_at, decided_at, welcome_sent, ladder_anon_no)
                   VALUES (?, ?, ?, ?, 'approved', 'admin', ?, ?, 1, ?)""",
                (telegram_id, username, first_name or "Админ", last_name or "", now_iso(), now_iso(), fresh_anon_no(conn)),
            )
        elif user["role"] != "admin" or user["status"] != "approved":
            conn.execute(
                "UPDATE users SET role = 'admin', status = 'approved', welcome_sent = 1 WHERE id = ?", (user["id"],)
            )
    return get_user_by_tg(conn, telegram_id)


def admin_telegram_ids(conn: sqlite3.Connection) -> list[int]:
    """Owners and admins (trainers get notifications only about their network)."""
    ids = {
        r[0]
        for r in conn.execute(
            "SELECT telegram_id FROM users WHERE role = 'admin' AND status = 'approved' AND account_state != 'blocked'"
        )
    }
    return sorted(ids | set(settings.admin_ids))


def owner_telegram_ids() -> list[int]:
    return sorted(settings.admin_ids)


def onboarding_telegram_ids(conn: sqlite3.Connection) -> list[int]:
    """Who decides questionnaires and training: owners, admins and people with the personal onboarding grant."""
    return sorted(granted_telegram_ids(conn, "registrations") | set(admin_telegram_ids(conn)))


def training_confirm_telegram_ids(conn: sqlite3.Connection) -> list[int]:
    """18.12 (ТЗ онбординга §16): who confirms the training and the exit into the team — the onboarding people and
    the holders of the personal right «Подтверждение обучения и выхода»; the cards they decide go to them too."""
    return sorted(set(onboarding_telegram_ids(conn)) | granted_telegram_ids(conn, "training_confirm"))


def create_registration(conn, telegram_id: int, username: str | None, first_name: str, last_name: str) -> tuple[dict, bool]:
    first_name, last_name = first_name.strip()[:100], last_name.strip()[:100]
    if not first_name or not last_name:
        raise ServiceError("Нужны имя и фамилия", 422, "bad_name")
    with transaction(conn):
        existing = get_user_by_tg(conn, telegram_id)
        if existing is not None:
            return existing, False
        cur = conn.execute(
            """INSERT INTO users (telegram_id, username, first_name, last_name, created_at, ladder_anon_no)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (telegram_id, username, first_name, last_name, now_iso(), fresh_anon_no(conn)),
        )
        log_event(conn, user_id=cur.lastrowid, actor_id=telegram_id, event_type="REGISTRATION_REQUESTED", key=new_key())
    return get_user(conn, cur.lastrowid), True


def is_candidate(conn, user_id: int) -> bool:
    """A pending person with an open questionnaire: decided in «Онбординг», not in «Команда» (ТЗ 28.10 §14).
    An archived questionnaire (25.12, ТЗ «Пешеходы» №3) is out of the pipeline — it doesn't keep the status."""
    return conn.execute("SELECT 1 FROM applications WHERE user_id = ? AND status IN ('new','scheduled') "
                        "AND archived_at IS NULL", (user_id,)).fetchone() is not None


def candidates(conn, user_ids) -> set[int]:
    """is_candidate for many people at once («Команда»): who of them has an open questionnaire."""
    ids = sorted(set(user_ids))
    if not ids:
        return set()
    return {r[0] for r in conn.execute(
        f"SELECT DISTINCT user_id FROM applications WHERE status IN ('new','scheduled') AND archived_at IS NULL "
        f"AND user_id IN ({','.join('?' * len(ids))})",
        ids)}


CANDIDATE = "Это кандидат с анкетой — решение принимается в «Онбординге»"


def decide_registration(conn, user_id: int, approve: bool, admin_tg: int) -> tuple[dict, bool]:
    with transaction(conn):
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if user["status"] != "pending":
            return user, False
        if is_candidate(conn, user_id):
            raise ServiceError(CANDIDATE, 409, "candidate")
        conn.execute(
            """UPDATE users SET status = ?, decided_at = ?, decided_by = ?, work_status = 'not_working',
                                work_status_at = decided_at, notify_reminders = 0 WHERE id = ?""",
            ("approved" if approve else "rejected", now_iso(), admin_tg, user_id),
        )
        log_event(
            conn,
            user_id=user_id,
            actor_id=admin_tg,
            event_type="REGISTRATION_APPROVED" if approve else "REGISTRATION_REJECTED",
            key=new_key(),
        )
    return get_user(conn, user_id), True


def claim_welcome(conn, user_id: int) -> bool:
    """True exactly once per user: whoever claims it sends the welcome message."""
    with transaction(conn):
        cur = conn.execute("UPDATE users SET welcome_sent = 1 WHERE id = ? AND welcome_sent = 0", (user_id,))
    return cur.rowcount == 1


def set_work_status(conn, actor: dict, work_status: str, key: str, user_id: int | None = None) -> dict:
    """«Работаю»/«Не работаю» (18.11): the person themself can't touch the toggle — their superiors do.
    The instructor switches the people assigned to them, the trainer — anyone in their network,
    the admin/owner — anyone; the staff may still switch their own status."""
    if work_status not in ("working", "not_working"):
        raise ServiceError("Некорректный статус", 422, "bad_work_status")
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get_user(conn, user_id if user_id is not None else actor["id"])
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id) if user_id is not None else actor
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if target["id"] == actor["id"]:
            if not perms.is_staff(actor):
                raise ServiceError("Статус «Работаю» переключает ваш тренер или инструктор", 403, "forbidden")
        elif not perms.can(actor, "work_status", target):
            raise ServiceError("Статус работы переключает только тот, кто стоит над сотрудником", 403, "forbidden")
        if work_status == "working" and target["account_state"] == "paused":
            raise ServiceError("Аккаунт на паузе: статус «Работаю» включит администратор, сняв паузу", 403, "paused")
        if target["work_status"] != work_status:
            # the customer: «Не работаю» switches the bot's reminders off, «Работаю» — on
            conn.execute(
                "UPDATE users SET work_status = ?, work_status_at = ?, notify_reminders = ? WHERE id = ?",
                (work_status, now_iso(), int(work_status == "working"), target["id"]),
            )
            log_event(
                conn,
                user_id=target["id"],
                actor_id=actor["telegram_id"],
                event_type="WORK_STATUS_CHANGED",
                key=key,
                old={"work_status": target["work_status"]},
                new={"work_status": work_status},
            )
    return get_user(conn, target["id"])


def set_schedule_exempt(conn, actor: dict, user_id: int, on: bool, key: str) -> tuple[dict, int]:
    """01.12: «Не требовать график» — the schedule-marking system leaves the person alone (no «День»
    highlighting, no mark reminders, no unmarked/norm violations). Only a superior switches it (work_status
    right), never the person themself. Turning it on waives their pending unmarked days; booked shifts keep
    their usual rules. Returns (user, cleared)."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target, 0
        if target["id"] == actor["id"]:
            raise ServiceError("Освобождение от графика включает руководитель", 409, "self")
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        if not perms.can(actor, "work_status", target):
            raise ServiceError("Освобождает от графика только тот, кто стоит над сотрудником", 403, "forbidden")
        cleared = 0
        if bool(target["schedule_exempt"]) != on:
            conn.execute("UPDATE users SET schedule_exempt = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="SCHEDULE_EXEMPT_SET",
                      key=key, old={"schedule_exempt": bool(target["schedule_exempt"])}, new={"schedule_exempt": on})
            if on:
                rows = [dict(r) for r in conn.execute(
                    "SELECT id FROM attendance_violations WHERE user_id = ? AND kind = 'unmarked' AND status = 'pending'",
                    (user_id,))]
                for v in rows:
                    conn.execute(
                        """UPDATE attendance_violations SET status = 'waived', resolution_admin_id = ?,
                               resolution_comment = ?, resolved_at = ? WHERE id = ? AND status = 'pending'""",
                        (actor["id"], "Не требует графика", now_iso(), v["id"]))
                    log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="VIOLATION_WAIVED",
                              key=new_key(), new={"violation": v["id"], "auto": True}, description="Не требует графика")
                cleared = len(rows)
    return get_user(conn, user_id), cleared


def set_assign_exempt(conn, actor: dict, user_id: int, on: bool, key: str) -> dict:
    """09.12: «Не показывать в распределении» — the person disappears from «Смены → Распределение» for everyone,
    themselves included, and assigning them there is refused. Their shifts, «День» and history stay untouched.
    A superior switches it (work_status right); a staff member may also switch it for themselves."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        # себе — можно: владелец убирает себя из распределения сам
        scope = None if target["id"] == actor["id"] else target
        if not perms.can(actor, "work_status", scope):
            raise ServiceError("Убирает из распределения только тот, кто стоит над сотрудником", 403, "forbidden")
        if bool(target["assign_exempt"]) != on:
            conn.execute("UPDATE users SET assign_exempt = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="ASSIGN_EXEMPT_SET",
                      key=key, old={"assign_exempt": bool(target["assign_exempt"])}, new={"assign_exempt": on})
    return get_user(conn, user_id)


def set_rating_exempt(conn, actor: dict, user_id: int, on: bool, key: str) -> dict:
    """09.12: «Не учитывать в рейтинге» — the person is out of the LADDER leaderboard and rank snapshots.
    Their status, LP and history stay untouched. A superior switches it (work_status right); a staff member
    may also switch it for themselves. Hidden members are out of the rating regardless of this flag."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        # себе — можно: владелец убирает себя из рейтинга сам
        scope = None if target["id"] == actor["id"] else target
        if not perms.can(actor, "work_status", scope):
            raise ServiceError("Убирает из рейтинга только тот, кто стоит над сотрудником", 403, "forbidden")
        if bool(target["rating_exempt"]) != on:
            conn.execute("UPDATE users SET rating_exempt = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="RATING_EXEMPT_SET",
                      key=key, old={"rating_exempt": bool(target["rating_exempt"])}, new={"rating_exempt": on})
    return get_user(conn, user_id)


def set_analytics_exempt(conn, actor: dict, user_id: int, on: bool, key: str) -> dict:
    """10.12: «Не включать в аналитику» — человек вне аналитики целиком (список людей, командные итоги, экспорт).
    Переключает руководитель (право work_status), себе — можно. Скрытые и заблокированные исключены и без флага."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        scope = None if target["id"] == actor["id"] else target
        if not perms.can(actor, "work_status", scope):
            raise ServiceError("Убирает из аналитики только тот, кто стоит над сотрудником", 403, "forbidden")
        if bool(target["analytics_exempt"]) != on:
            conn.execute("UPDATE users SET analytics_exempt = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="ANALYTICS_EXEMPT_SET",
                      key=key, old={"analytics_exempt": bool(target["analytics_exempt"])}, new={"analytics_exempt": on})
    return get_user(conn, user_id)


def set_payout_exempt(conn, actor: dict, user_id: int, on: bool, key: str) -> dict:
    """12.12: «Не учитывать в выплатах» — человек вообще не появляется в мастере выплат (список, «Заполнить
    по фото», фиксация); долги и история выплат остаются. Переключает руководитель (право work_status),
    себе — можно (владелец убирает себя сам)."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        scope = None if target["id"] == actor["id"] else target
        if not perms.can(actor, "work_status", scope):
            raise ServiceError("Убирает из выплат только тот, кто стоит над сотрудником", 403, "forbidden")
        if bool(target["payout_exempt"]) != on:
            conn.execute("UPDATE users SET payout_exempt = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="PAYOUT_EXEMPT_SET",
                      key=key, old={"payout_exempt": bool(target["payout_exempt"])}, new={"payout_exempt": on})
    return get_user(conn, user_id)


def set_limits_history(conn, actor: dict, user_id: int, on: bool, key: str) -> dict:
    """11.12: «Показывать объём прошлых дней» — в «Графике» у этого человека прошедшие дни показывают принятый
    факт против лимита («Сделано 430 из 400»), а день «выполнено/заполнено» получает цифры. Только отображение:
    резерв, блокировка записи и исключения не меняются. Переключает тот, кто стоит над сотрудником (право
    work_status); себе — можно (владелец включает себе сам)."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        target = get_user(conn, user_id)
        if target is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return target
        if target["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        scope = None if target["id"] == actor["id"] else target
        if not perms.can(actor, "work_status", scope):
            raise ServiceError("Включает только тот, кто стоит над сотрудником", 403, "forbidden")
        if bool(target["limits_history"]) != on:
            conn.execute("UPDATE users SET limits_history = ? WHERE id = ?", (int(on), user_id))
            log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LIMITS_HISTORY_SET",
                      key=key, old={"limits_history": bool(target["limits_history"])}, new={"limits_history": on})
    return get_user(conn, user_id)


def status_days(user: dict, today: date | None = None) -> int | None:
    """How many days the person has had their current work status (since work_status_at)."""
    since = user.get("work_status_at") or user.get("decided_at") or user.get("created_at")
    if not since:
        return None
    return max(0, ((today or today_local()) - date.fromisoformat(since[:10])).days)


def is_owner(user: dict) -> bool:
    """Owners are the ADMIN_IDS from config (Super Admin)."""
    return perms.is_owner(user)


def team(conn) -> list[dict]:
    rows = conn.execute(
        f"""SELECT u.*, {_GRANTS_JSON} FROM users u
           ORDER BY CASE u.status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END,
                    u.role = 'employee', u.first_name, u.last_name"""
    ).fetchall()
    return [_row(r) for r in rows]


def set_role(conn, actor: dict, user_id: int, role: str, key: str) -> tuple[dict, bool]:
    if role not in ("admin", "trainer", "instructor", "employee"):
        raise ServiceError("Некорректная роль", 422, "bad_role")
    if not is_owner(actor):
        raise ServiceError("Назначать роли может только владелец", 403, "owner_only")
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if _seen(conn, key):
            return user, False
        if is_owner(user):
            raise ServiceError("Владельцу роль не меняется", 409, "owner")
        if user["status"] != "approved":
            raise ServiceError("Сначала откройте человеку доступ", 409, "not_approved")
        if user["role"] == role:
            return user, False
        if role == "trainer" and user["network_id"] is not None:
            # ТЗ 28.10 В32: a trainer is the head of their network (networks.trainer_id) — one per network
            lead = conn.execute("SELECT trainer_id FROM networks WHERE id = ? AND status = 'active'",
                                (user["network_id"],)).fetchone()
            if lead is not None and lead[0] not in (None, user_id):
                raise ServiceError("У этой сети уже есть тренер — смените его в «Сетях»", 409, "network_has_trainer")
            if lead is not None:
                conn.execute("UPDATE networks SET trainer_id = ? WHERE id = ?", (user_id, user["network_id"]))
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        if role != "trainer":  # no longer leads a network
            conn.execute("UPDATE networks SET trainer_id = NULL WHERE trainer_id = ?", (user_id,))
        if role != "instructor":  # their people go back to the trainer — nobody is left without a lead (ТЗ 27.10 §23)
            conn.execute("UPDATE users SET instructor_id = NULL WHERE instructor_id = ?", (user_id,))
        if role != "employee":  # staff aren't assigned to an instructor
            conn.execute("UPDATE users SET instructor_id = NULL WHERE id = ?", (user_id,))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="ROLE_CHANGED", key=key,
                  old={"role": user["role"]}, new={"role": role})
    return get_user(conn, user_id), True


def set_access(conn, actor: dict, user_id: int, allow: bool, key: str) -> tuple[dict, bool]:
    """Decide a registration request (pending), or reopen a declined one. Closing access is block/pause."""
    _check_key(key)
    with transaction(conn):
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if _seen(conn, key):
            return user, False
        if user["status"] == "approved":
            if allow:
                return user, False
            raise ServiceError("У сотрудника уже есть доступ: используйте паузу или блокировку", 409, "use_block")
        target = "approved" if allow else "rejected"
        if user["status"] == target:
            return user, False
        if user["status"] == "pending" and is_candidate(conn, user_id):
            raise ServiceError(CANDIDATE, 409, "candidate")
        conn.execute(
            """UPDATE users SET status = ?, decided_at = ?, decided_by = ?, work_status = 'not_working',
                                work_status_at = decided_at, notify_reminders = 0 WHERE id = ?""",
            (target, now_iso(), actor["telegram_id"], user_id),
        )
        event = {
            ("pending", True): "REGISTRATION_APPROVED",
            ("pending", False): "REGISTRATION_REJECTED",
            ("rejected", True): "ACCESS_REOPENED",
        }[(user["status"], allow)]
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type=event, key=key,
                  old={"status": user["status"]}, new={"status": target})
    return get_user(conn, user_id), True


def _fresh_actor(conn, actor: dict) -> dict:
    """Permissions are checked against the current DB row, never a stale copy."""
    fresh = get_user(conn, actor["id"]) if actor.get("id") else None
    if fresh is None or fresh["status"] != "approved" or fresh["account_state"] == "blocked":
        raise ServiceError("Нет доступа", 403, "forbidden")
    return fresh


def grants_of(user: dict) -> list[str]:
    return sorted(user.get("grants") or [])


def granted_telegram_ids(conn: sqlite3.Connection, capability: str) -> set[int]:
    """Active people holding a personal grant of the capability (30.11) — notification recipients."""
    return {
        r[0]
        for r in conn.execute(
            """SELECT u.telegram_id FROM users u JOIN user_grants g ON g.user_id = u.id AND g.capability = ?
               WHERE u.status = 'approved' AND u.account_state != 'blocked'""",
            (capability,),
        )
    }


def set_grants(conn, actor: dict, user_id: int, changes: dict[str, bool], key: str) -> tuple[dict, list[str], bool]:
    """The personal permissions from «Команда» (30.11): any capability except roles/grants, acting on the
    whole team like an admin's. A partial map — only the sent keys change. Owners and admins set them."""
    _check_key(key)
    bad = sorted(set(changes) - perms.GRANTABLE)
    if bad:
        raise ServiceError("Это право личным разрешением не выдать", 422, "bad_capability")
    if not changes:
        raise ServiceError("Нечего менять", 422, "empty")
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "grants"):
            raise ServiceError("Разрешения меняет владелец и администраторы", 403, "forbidden")
        if any(c in perms.OWNER_ONLY_GRANTS for c in changes) and not is_owner(actor):
            raise ServiceError("Это право выдаёт только владелец", 403, "owner_only")
        user = get_user(conn, user_id)
        if user is None or user["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        if _seen(conn, key):
            return user, grants_of(user), False
        if is_owner(user):
            raise ServiceError("Владельцу разрешения не нужны", 409, "owner")
        if user["id"] == actor["id"]:
            raise ServiceError("Себе разрешения не выдают", 409, "self")
        if user["account_state"] == "blocked":
            raise ServiceError("Заблокированному разрешения не выдают", 409, "blocked")
        before = grants_of(user)
        for capability, on in changes.items():
            if on:
                conn.execute(
                    "INSERT OR IGNORE INTO user_grants (user_id, capability, granted_at, granted_by) VALUES (?, ?, ?, ?)",
                    (user_id, capability, now_iso(), actor["telegram_id"]),
                )
            else:
                conn.execute("DELETE FROM user_grants WHERE user_id = ? AND capability = ?", (user_id, capability))
        user = get_user(conn, user_id)
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="GRANTS_CHANGED", key=key,
                  old=before, new=grants_of(user))
    return user, grants_of(user), True


def set_account_state(conn, actor: dict, user_id: int, state: str, reason: str | None, key: str) -> tuple[dict, bool]:
    """active / paused (owner, admin, own trainer; reason required) / blocked (owner only)."""
    if state not in ("active", "paused", "blocked"):
        raise ServiceError("Некорректное состояние", 422, "bad_state")
    reason = (reason or "").strip() or None
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if _seen(conn, key):
            return user, False
        if user["status"] != "approved":
            raise ServiceError("Сначала примите заявку", 409, "not_approved")
        if is_owner(user):
            raise ServiceError("Владельца нельзя поставить на паузу или заблокировать", 409, "owner")
        if user["id"] == actor["id"]:
            raise ServiceError("Нельзя менять состояние своего аккаунта", 409, "self")
        current = user["account_state"]
        if "blocked" in (state, current) and not perms.can(actor, "block"):
            raise ServiceError("Блокировать и разблокировать может только владелец", 403, "owner_only")
        if not perms.can(actor, "pause", user):
            raise ServiceError("Нет прав на этого сотрудника", 403, "forbidden")
        if state == "paused" and not reason:
            raise ServiceError("Укажите причину паузы", 422, "reason_required")
        if state == "blocked" and not reason:  # ТЗ 28.10 §2, В2: a block always says why
            raise ServiceError("Укажите причину блокировки", 422, "reason_required")
        if current == state:
            return user, False
        conn.execute(
            """UPDATE users SET account_state = ?, state_reason = ?, state_changed_at = ?, state_changed_by = ?,
                                work_status = CASE WHEN ? = 'active' THEN work_status ELSE 'not_working' END,
                                work_status_at = CASE WHEN ? != 'active' AND work_status = 'working' THEN ?
                                                      ELSE work_status_at END,
                                notify_reminders = CASE WHEN ? = 'active' THEN notify_reminders ELSE 0 END,
                                role = CASE WHEN ? = 'blocked' THEN 'employee' ELSE role END
               WHERE id = ?""",
            (state, reason if state != "active" else None, now_iso(), actor["telegram_id"], state, state, now_iso(), state,
             state, user_id),
        )
        removed = 0
        if state == "blocked":
            conn.execute("UPDATE networks SET trainer_id = NULL WHERE trainer_id = ?", (user_id,))
            # 01.12: the cascade — today's and future records with neither a report nor a fine become
            # `removed` (the soft-delete: kept in the base and the journal, invisible in every list and
            # report). Past shifts, submitted reports and fined shifts stay — that history is untouched.
            stamp = now_iso()
            for row in conn.execute(
                """SELECT * FROM shifts WHERE user_id = ? AND shift_date >= ?
                   AND status NOT IN ('withdrawn','removed') AND report_state IS NULL
                   AND penalty_amount IS NULL AND shortfall_penalty IS NULL""",
                (user_id, today_local().isoformat())).fetchall():
                conn.execute("UPDATE shifts SET status = 'removed', updated_at = ? WHERE id = ?", (stamp, row["id"]))
                log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="SHIFT_REMOVED_BY_ADMIN",
                          key=f"{key}:rm:{row['id']}", shift_id=row["id"],
                          old={**_snapshot(dict(row)), "date": row["shift_date"]},
                          description=f"Блокировка аккаунта: {reason}")
                removed += 1
        event = {"paused": "ACCOUNT_PAUSED", "blocked": "ACCOUNT_BLOCKED", "active": "ACCOUNT_ACTIVATED"}[state]
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type=event, key=key,
                  old={"account_state": current},
                  new={"account_state": state, **({"removed_shifts": removed} if state == "blocked" else {})},
                  description=reason)
    return get_user(conn, user_id), True


def set_user_hidden(conn, actor: dict, user_id: int, on: bool, key: str) -> tuple[dict, bool]:
    """01.12: «Скрыт из команды» for any approved member, blocked or not — out of the team counts, broadcasts,
    reminders and the payout wizard, under «Скрытые» below. Access to the bot/app stays. An owner may be hidden
    only by an owner; unblocking no longer unhides."""
    _check_key(key)
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        user = get_user(conn, user_id)
        if user is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if _seen(conn, key):
            return user, False
        if user["status"] != "approved":
            raise ServiceError("Скрывать можно только принятых в команду", 409, "not_approved")
        if user["id"] == actor["id"]:
            raise ServiceError("Нельзя скрыть свой аккаунт", 409, "self")
        if perms.is_owner(user) and not perms.is_owner(actor):
            raise ServiceError("Владельца может скрыть только владелец", 403, "owner_only")
        if bool(user["hidden_at"]) == on:
            return user, False
        conn.execute("UPDATE users SET hidden_at = ?, hidden_by = ? WHERE id = ?",
                     (now_iso() if on else None, actor["id"] if on else None, user_id))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="MEMBER_HIDDEN",
                  key=key, old={"hidden": bool(user["hidden_at"])}, new={"hidden": bool(on)})
    return get_user(conn, user_id), True


# 18.12 (ТЗ онбординга §14): the person's own rows — they go with the account (WHERE user_id = ?). The order matters
# where the person's rows point at each other: a claim — before its LP transaction, a limit request — before its shift.
# test_account_delete walks every foreign key to users against this map: a new table must be written in here.
_OWN_ROWS = (
    "shift_change_requests", "reports", "attendance_violations", "financial_transactions",
    # 25.12 (ТЗ «Пешеходы» №15): payout_marks points at payout_items — it goes first
    "payout_marks", "payout_items",
    "payment_profile_log", "payment_profiles", "payout_draft_files", "payout_drafts",
    "broadcast_deliveries", "broadcast_replies", "event_entries",
    "event_participants", "duel_entries", "product_access", "group_members", "group_invites", "training_access",
    "manual_access", "manual_progress", "profile_requests", "user_grants", "user_contacts", "call_log",
    "ladder_achievement_claims", "ladder_weeks", "ladder_status_history", "ladder_recommendations",
    "ladder_exceptions", "ladder_rank_snapshots", "lp_transactions", "limit_requests", "quality_marks",
    "poll_votes", "instructor_requests", "contact_requests", "lazy_conversions", "lazy_writes", "work_checks",
    "shop_accruals",  # 25.12 (ТЗ «Пешеходы» №11): баланс единиц магазина уходит с человеком
)


def delete_account(conn, actor: dict, user_id: int, key: str) -> tuple[bool, bool]:
    """01.12: full account deletion — the person and every record of theirs (shifts, reports, money, questionnaires,
    links, grants) disappear for good; other people's references to them are nulled. The journal keeps one
    ACCOUNT_DELETED entry under the actor. Afterwards a fresh referral link registers the person from scratch.
    Returns (deleted, changed).
    18.12 (ТЗ онбординга §14): only the owner — a granted delete_accounts is ignored; career, LP, limits, quality,
    polls and instructor requests go with the account; requests the person made on other people's applications stay
    in those candidates' history without the initiator; the journal keeps the internal id and the counters of the
    removed rows — no name, no Telegram id."""
    _check_key(key)
    try:
        with transaction(conn):
            actor = _fresh_actor(conn, actor)
            if not perms.can(actor, "delete_accounts"):
                raise ServiceError("Удалять аккаунты может только владелец", 403, "forbidden")
            if _seen(conn, key):
                return True, False
            user = get_user(conn, user_id)
            if user is None:
                raise ServiceError("Пользователь не найден", 404, "not_found")
            if perms.is_owner(user):
                raise ServiceError("Владельца удалить нельзя", 409, "owner")
            if user["id"] == actor["id"]:
                raise ServiceError("Нельзя удалить свой аккаунт", 409, "self")
            tg = user["telegram_id"]
            counted = (*_OWN_ROWS, "collection_participants", "subscription_members", "shifts", "applications",
                       "event_logs", "invite_links", "goals", "alice_tasks", "training_invitations")
            snapshot = {
                "user_id": user_id, "status": user["status"], "account_state": user["account_state"],
                "removed": {t: n for t in counted if (n := conn.execute(
                    f"SELECT COUNT(*) FROM {t} WHERE user_id = ?", (user_id,)).fetchone()[0])},
            }
            if n := conn.execute("SELECT COUNT(*) FROM training_day_trainers WHERE trainer_id = ?", (user_id,)).fetchone()[0]:
                snapshot["removed"]["training_day_trainers"] = n  # the dates he was ready to teach on (ТЗ онбординга §4)
            if n := conn.execute("SELECT COUNT(*) FROM training_wave_trainers WHERE trainer_id = ?", (user_id,)).fetchone()[0]:
                snapshot["removed"]["training_wave_trainers"] = n  # the waves he taught in (ТЗ онбординга §5)
            mine_apps = "(SELECT id FROM applications WHERE user_id = ?)"
            mine_tx = "(SELECT id FROM financial_transactions WHERE user_id = ?)"
            mine_links = "(SELECT id FROM invite_links WHERE user_id = ?)"
            # 18.12 (ТЗ онбординга §5): his invitations go with the questionnaire; the waves stay — without him
            conn.execute(f"DELETE FROM training_invitations WHERE user_id = ? OR application_id IN {mine_apps}",
                         (user_id, user_id))
            # training tree first (request_messages → requests → cancellations/messages → applications)
            conn.execute(f"""DELETE FROM request_messages WHERE request_id IN (
                SELECT id FROM training_requests WHERE application_id IN {mine_apps})""", (user_id,))
            conn.execute(f"DELETE FROM training_requests WHERE application_id IN {mine_apps}", (user_id,))
            # his requests on other people's applications stay in those candidates' history (ТЗ §15) — without him
            conn.execute("UPDATE training_requests SET initiator_id = NULL WHERE initiator_id = ?", (user_id,))
            conn.execute(f"DELETE FROM training_cancellations WHERE application_id IN {mine_apps}", (user_id,))
            conn.execute(f"DELETE FROM candidate_messages WHERE application_id IN {mine_apps}", (user_id,))
            # 25.12 (ТЗ «Пешеходы» №8): the actualization cycles go with the questionnaires
            conn.execute(f"DELETE FROM refresh_history WHERE application_id IN {mine_apps}", (user_id,))
            conn.execute("DELETE FROM applications WHERE user_id = ?", (user_id,))
            # other people's rows pointing at his money (referral bonuses on their applications, linked transactions)
            conn.execute(f"UPDATE applications SET stage1_bonus_tx = NULL WHERE stage1_bonus_tx IN {mine_tx}", (user_id,))
            conn.execute(f"UPDATE applications SET stage2_bonus_tx = NULL WHERE stage2_bonus_tx IN {mine_tx}", (user_id,))
            conn.execute(f"UPDATE financial_transactions SET linked_tx_id = NULL WHERE linked_tx_id IN {mine_tx}", (user_id,))
            conn.execute(f"""UPDATE attendance_violations SET linked_fine_transaction_id = NULL
                             WHERE linked_fine_transaction_id IN {mine_tx}""", (user_id,))
            # 10.12: записи колеса указывают на победителя и на проводку бонуса — уходят раньше и человека, и его денег
            conn.execute("DELETE FROM event_prizes WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM event_raffles WHERE winner_id = ?", (user_id,))
            # 18.12: the last spin's winner is forgotten — the wheel can be spun again
            conn.execute("UPDATE events SET raffle_winner_id = NULL WHERE raffle_winner_id = ?", (user_id,))
            # 18.12 (финансы, этапы 3–4): участия в сборах и периоды подписок ссылаются на проводки денег — уходят раньше них
            conn.execute("DELETE FROM collection_participants WHERE user_id = ?", (user_id,))
            conn.execute("""DELETE FROM subscription_periods WHERE member_id IN (
                SELECT id FROM subscription_members WHERE user_id = ?)""", (user_id,))
            conn.execute("DELETE FROM subscription_members WHERE user_id = ?", (user_id,))
            # 25.12 (№7): конвертации копилки ссылаются на проводку штрафа, списания — на конвертацию: раньше обеих
            conn.execute("DELETE FROM lazy_writes WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM lazy_conversions WHERE user_id = ?", (user_id,))
            # 10.12: дуэль уходит вместе с участником — сопернику остаётся то, что ставка уже перевела
            conn.execute("DELETE FROM duel_entries WHERE duel_id IN (SELECT id FROM duels WHERE user_a = ? OR user_b = ?)",
                         (user_id, user_id))
            conn.execute("DELETE FROM duels WHERE user_a = ? OR user_b = ?", (user_id, user_id))
            # the cards of his event entries (event_entry_messages → event_entries)
            conn.execute("DELETE FROM event_entry_messages WHERE entry_id IN (SELECT id FROM event_entries WHERE user_id = ?)",
                         (user_id,))
            for table in _OWN_ROWS:
                conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM training_day_trainers WHERE trainer_id = ?", (user_id,))  # ready-for-a-date marks
            # 18.12 (ТЗ онбординга §5): the waves keep their lists and answers — without him as a trainer or the author
            conn.execute("DELETE FROM training_wave_trainers WHERE trainer_id = ?", (user_id,))
            conn.execute("UPDATE training_invitations SET trainer_id = NULL WHERE trainer_id = ?", (user_id,))
            conn.execute("UPDATE training_waves SET created_by = NULL WHERE created_by = ?", (user_id,))
            conn.execute("UPDATE call_log SET caller_id = NULL WHERE caller_id = ?", (user_id,))  # his calls stay, without the name
            # 18.12: the owner's fund ledger keeps its sums — an accrual only forgets whose payout it came from
            conn.execute("UPDATE fund_accruals SET user_id = NULL WHERE user_id = ?", (user_id,))
            conn.execute("UPDATE collections SET organizer_id = NULL WHERE organizer_id = ?", (user_id,))
            conn.execute("UPDATE poll_options SET suggested_by = NULL WHERE suggested_by = ?", (user_id,))
            conn.execute("DELETE FROM alice_photos WHERE task_id IN (SELECT id FROM alice_tasks WHERE user_id = ?)", (user_id,))
            for table in ("alice_tasks", "alice_qr_assign", "alice_topics"):
                conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM goal_participants WHERE user_id = ? OR goal_id IN (SELECT id FROM goals WHERE user_id = ?)",
                         (user_id, user_id))
            conn.execute("DELETE FROM goal_days WHERE goal_id IN (SELECT id FROM goals WHERE user_id = ?)", (user_id,))
            conn.execute("DELETE FROM goals WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM shifts WHERE user_id = ?", (user_id,))  # event_logs.shift_id sets itself NULL
            # links and telegram-keyed traces — a fresh link must find nothing of this person
            conn.execute(f"DELETE FROM referral_hits WHERE referrer_id = ? OR telegram_id = ? OR link_id IN {mine_links}",
                         (user_id, tg, user_id))
            conn.execute(f"DELETE FROM invite_uses WHERE user_id = ? OR telegram_id = ? OR link_id IN {mine_links}",
                         (user_id, tg, user_id))
            conn.execute(f"UPDATE invite_links SET replaced_by = NULL WHERE replaced_by IN {mine_links}", (user_id,))
            conn.execute("DELETE FROM invite_links WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM access_attempts WHERE telegram_id = ?", (tg,))
            # other people's references to the person
            conn.execute("UPDATE users SET referrer_id = NULL WHERE referrer_id = ?", (user_id,))
            conn.execute("UPDATE users SET instructor_id = NULL WHERE instructor_id = ?", (user_id,))
            conn.execute("UPDATE networks SET trainer_id = NULL WHERE trainer_id = ?", (user_id,))
            conn.execute("UPDATE applications SET referrer_id = NULL WHERE referrer_id = ?", (user_id,))
            conn.execute("UPDATE applications SET trainer_id = NULL WHERE trainer_id = ?", (user_id,))
            conn.execute("UPDATE attendance_violations SET resolution_admin_id = NULL WHERE resolution_admin_id = ?", (user_id,))
            conn.execute("DELETE FROM event_logs WHERE user_id = ?", (user_id,))
            # 18.12: in other people's journals his actions stay, without him — 0 is the journal's «no actor»
            conn.execute("UPDATE event_logs SET actor_id = 0 WHERE actor_id = ?", (tg,))
            conn.execute("DELETE FROM notify_queue WHERE chat_id = ?", (tg,))  # digests queued for him are not sent
            log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="ACCOUNT_DELETED", key=key,
                      old=snapshot, description=f"Удалён аккаунт № {user_id} вместе со всеми данными человека")
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    except sqlite3.IntegrityError:
        # 18.12: a reference _OWN_ROWS and the lines above don't know yet — the whole deletion rolls back
        raise ServiceError("Аккаунт не удалён: в базе остались связанные записи, ничего не изменилось", 409, "linked")
    return True, True


def list_users(conn, statuses=("approved",)) -> list[dict]:
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(
        f"SELECT u.*, {_GRANTS_JSON} FROM users u WHERE u.status IN ({marks}) ORDER BY u.first_name, u.last_name",
        tuple(statuses),
    ).fetchall()
    return [_row(r) for r in rows]


# ---------------------------------------------------------------- shifts: reads


def get_shift(conn, shift_id: int) -> dict | None:
    return _row(conn.execute("SELECT * FROM shifts WHERE id = ?", (shift_id,)).fetchone())


def get_user_shift_on(conn, user_id: int, day: date) -> dict | None:
    return _row(
        conn.execute(f"SELECT * FROM shifts WHERE user_id = ? AND shift_date = ? AND {LIVE}", (user_id, day.isoformat())).fetchone()
    )


def day_totals(conn, day: date) -> tuple[int, int]:
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM(volume), 0) FROM shifts WHERE shift_date = ? AND status IN {ACTIVE}",
        (day.isoformat(),),
    ).fetchone()
    return row[0], row[1]


def active_shifts_on(conn, day: date) -> list[dict]:
    rows = conn.execute(
        f"""SELECT s.*, u.first_name, u.last_name, u.username, u.telegram_id, u.network_id, u.instructor_id
            FROM shifts s JOIN users u ON u.id = s.user_id
            WHERE s.shift_date = ? AND s.status IN {ACTIVE}
            ORDER BY s.start_time, u.first_name""",
        (day.isoformat(),),
    ).fetchall()
    return [dict(r) for r in rows]


def shifts_on(conn, day: date) -> list[dict]:
    rows = conn.execute(
        """SELECT s.*, u.first_name, u.last_name, u.username, u.telegram_id
           FROM shifts s JOIN users u ON u.id = s.user_id
           WHERE s.shift_date = ? AND s.status NOT IN ('withdrawn','removed')
           ORDER BY s.start_time IS NULL, s.start_time, u.first_name""",
        (day.isoformat(),),
    ).fetchall()
    return [dict(r) for r in rows]


SCHEDULE = {"deadline": "22:00"}  # daily_mark_deadline from the settings; app_settings keeps it in sync


def mark_deadline(day: date) -> datetime:
    """The deadline the day before the shift (22:00 by default): from then on the schedule for `day` is fixed."""
    hour, minute = map(int, SCHEDULE["deadline"].split(":"))
    return datetime.combine(day - timedelta(days=1), time(hour, minute), tzinfo=settings.tz)


def clock(today: date | None = None, now: datetime | None = None) -> datetime:
    """The moment rules are checked against: `now`, else the real time — moved to `today` noon when a caller
    passes another day (tests and back-dated jobs)."""
    if now is not None:
        return now.astimezone(settings.tz) if now.tzinfo else now.replace(tzinfo=settings.tz)
    real = now_local()
    return real if today is None or real.date() == today else datetime.combine(today, time(12), tzinfo=settings.tz)


def phase(day: date, now: datetime) -> str:
    """open — change anything; late — 22:00–00:00, only the time and the point; started — the day has come; past."""
    if now.date() > day:
        return "past"
    if now.date() == day:
        return "started"
    return "open" if now < mark_deadline(day) else "late"


def _after_deadline(what: str) -> ServiceError:
    return ServiceError(f"После {SCHEDULE['deadline']} накануне смены {what} нельзя — напишите администратору",
                        409, "after_deadline")


def _location_bonus_view(conn, shift: dict, day: date) -> dict | None:
    """The allowance block of a serialized shift: the steps as of the shift's date (weekday_ok honest),
    how much is paid so far and the next step to reach. None — the point has no allowance."""
    point = _point_named(conn, shift["location"]) if shift.get("location") else None
    if point is None:
        return None
    bonus = parse_point_bonus(point["bonus"])
    if not bonus["tiers"]:
        return None
    paid = shift.get("fact_volume") or 0
    tiers = bonus["tiers"]
    return {
        "point": point["name"],
        "tiers": tiers,
        "days": bonus["days"],
        "weekday_ok": day.weekday() in bonus["days"],
        "paid_now": paid,
        # the first step above what is paid so far (None — every step is already covered)
        "next": next((t for t in tiers if t["from"] > paid), None),
        "reached": next((t for t in reversed(tiers) if paid >= t["from"]), None),
    }


def serialize_shift(shift: dict | None, today: date, conn: sqlite3.Connection | None = None,
                    now: datetime | None = None, staff: bool = False) -> dict | None:
    """conn adds the report block (state, deadline, last attempt); `now` — see clock().
    Without `staff` a fine counted in units shows no rubles (ТЗ 27.10 §19); an old fine keeps them."""
    if shift is None:
        return None
    day = date.fromisoformat(shift["shift_date"])
    past = day < today
    status = shift["status"]
    volume = shift["volume"]
    reported = bool(shift.get("report_state"))
    when = phase(day, clock(today, now))
    changeable = not past and not reported and status in ACTIVE
    data = {
        "id": shift["id"],
        "date": shift["shift_date"],
        "status": status,
        "start_time": shift["start_time"],
        "end_time": shift["end_time"],
        "volume": volume,
        "location": shift["location"],
        "edit_count": shift["edit_count"],
        "is_urgent": bool(shift["is_urgent"]),
        "penalty_amount": shift["penalty_amount"],
        "admin_locked": bool(shift["admin_locked"]),
        # a report was sent: the shift stays as reported (changes — through an admin)
        # the schedule's phase for this date: open → late (22:00–00:00) → started → past
        "phase": when,
        "deadline": mark_deadline(day).isoformat(timespec="minutes"),
        "can_edit": changeable and when in ("open", "late"),
        "volume_open": changeable and when == "open",  # from the deadline only the time and the point change
        "can_cancel": changeable and when == "open",
        "can_restore": status == "cancelled" and not shift["admin_locked"] and when == "open",
        "can_clear_off": status == "pre_declared_off" and when == "open",
        # after the deadline: a message to the admins instead of a change
        "can_contact_admin": when in ("late", "started") and status in (*BUSY, *DAY_OFF),
        "fact_volume": shift.get("fact_volume"),
        "report_state": shift.get("report_state"),
        "shortfall": shortfall(shift),
        "shortfall_status": shift.get("shortfall_status"),
        "shortfall_penalty": shift.get("shortfall_penalty"),
    }
    # the person's own rates (personal / network / common) when the database is at hand
    own = None
    if conn is not None:
        from . import rates as rates_mod

        own = rates_mod.for_user(conn, shift["user_id"])
    if shift.get("training"):
        # a trainee's training shift is not paid
        data.update(training=True, rate=0, expected_pay=0, lazy=False)
        if shift.get("fact_volume") is not None:
            data["fact_pay"] = 0
    elif volume:
        data.update(
            rate=pricing.calculate_rate(volume, own), expected_pay=pricing.expected_pay(volume, own),
            lazy=pricing.is_lazy(volume, own)
        )
    if shift.get("fact_volume") is not None and not shift.get("training"):
        data["fact_pay"] = pricing.expected_pay(shift["fact_volume"], own, shift.get("volume"))
    if conn is not None:
        # 19.11: the point's allowance as of this shift's date — the day sheet shows the plate, the
        # «до бонуса» progress and the «+ надбавка при N+ шт» line in the earnings plan
        badge = _location_bonus_view(conn, shift, day)
        if badge is not None:
            data["location_bonus"] = badge
        from . import reports  # reports builds on this module

        data["report"] = reports.view(conn, shift)
        if shift.get("shortfall_status") == "fined":  # the employee sees units, not rubles (ТЗ 27.10 §19)
            fine = (data["report"] or {}).get("fine_units")
            data["shortfall_units"] = fine if fine is not None else next(
                (t["pieces"] for t in _shift_fines(conn, shift["id"])), None)
        if not staff:
            report = data["report"]
            if report and report.get("fine_units"):
                report["fine"] = None
            if report and report.get("fine_pending_units"):
                report["fine_pending"] = None
            if data.get("shortfall_units"):
                data["shortfall_penalty"] = None
    return data


def week_view(conn, user: dict, offset: int, today: date | None = None, hide_names: bool = False,
              hide_times: bool = False, hide_locations: bool = False) -> dict:
    """What employees don't see about colleagues: names («Коллега», ТЗ №9), shift times, points (08.12).
    The three toggles are independent; staff always see everything."""
    today = today or today_local()
    days = week_dates(offset, today)
    first, last = days[0].isoformat(), days[-1].isoformat()
    mine = {
        r["shift_date"]: dict(r)
        for r in conn.execute(
            f"SELECT * FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {LIVE}", (user["id"], first, last)
        )
    }
    others: dict[str, list[dict]] = {}
    for r in conn.execute(
        f"""SELECT s.shift_date, s.status, s.start_time, s.end_time, s.location, u.first_name, u.last_name
            FROM shifts s JOIN users u ON u.id = s.user_id
            WHERE s.shift_date BETWEEN ? AND ? AND s.user_id != ?
              AND s.status IN {(*ACTIVE, *DAY_OFF)}
            ORDER BY s.start_time IS NULL, s.start_time, u.first_name""",
        (first, last, user["id"]),
    ):
        others.setdefault(r["shift_date"], []).append(dict(r))
    load: dict[str, dict[str, int]] = {}
    for r in conn.execute(
        f"""SELECT shift_date, location, COUNT(*) AS n FROM shifts
            WHERE shift_date BETWEEN ? AND ? AND status IN {BUSY} GROUP BY shift_date, location""",
        (first, last),
    ):
        load.setdefault(r["shift_date"], {})[r["location"]] = r["n"]
    # 11.12: the limit in force on each of the days — a weekday's own, else the general one
    points = list_points(conn)
    own_limits = [parse_capacity_days(p.get("capacity_days")) for p in points]
    limits_by_day: dict[str, dict[str, int]] = {}
    for d in days:
        row: dict[str, int] = {}
        for p, own in zip(points, own_limits):
            if own.get(d.weekday(), p["capacity"]):
                row[p["name"]] = own.get(d.weekday(), p["capacity"])
        limits_by_day[d.isoformat()] = row
    result = []
    for d in days:
        iso = d.isoformat()
        colleagues, off = [], []
        for c in others.get(iso, []):
            name = "Коллега" if hide_names else short_name(c)
            if hide_names:
                c = {**c, "first_name": ""}
            if c["status"] in DAY_OFF:
                off.append({"name": name, "first_name": c["first_name"]})
            else:
                colleagues.append(
                    {
                        "name": name,
                        "first_name": c["first_name"],
                        "start_time": None if hide_times else c["start_time"],
                        "end_time": None if hide_times else c["end_time"],
                        "location": None if hide_locations else c["location"],
                    }
                )
        result.append(
            {
                "date": iso,
                # ТЗ 27.10 §15–16: what can still be done for this date and until when
                "phase": phase(d, clock(today)),
                "deadline": mark_deadline(d).isoformat(timespec="minutes"),
                "weekday": d.weekday(),
                "is_past": d < today,
                "is_today": d == today,
                "my_shift": serialize_shift(mine.get(iso), today, conn),
                "colleagues": colleagues,
                "colleagues_off": off,
                "names_hidden": hide_names,
                "times_hidden": hide_times,
                "locations_hidden": hide_locations,
                "points_load": {} if hide_locations else load.get(iso, {}),
                "points_limit": {} if hide_locations else limits_by_day[iso],
            }
        )
    from . import limits as limits_mod
    from . import violations

    return {"offset": offset, "start": first, "end": last, "today": today.isoformat(), "days": result,
            "limits": limits_mod.week_limits(conn, user, days),
            # 10.12 (этап 6 дорожной карты): «как в прошлый раз» — a new booking starts from this
            "last_shift": last_shift_template(conn, user["id"], today),
            # 10.12: «Норма выходов» — the week's booked exits against the norm (None — the person has no norm)
            "norm": violations.week_progress(conn, user, days[0], days[-1], today)}


def last_shift_template(conn, user_id: int, today: date | None = None) -> dict | None:
    """10.12: the person's latest shift that has a time and a volume — the template of a next booking (time,
    point and volume are filled in at once). The cancelled ones count too: the habit is what matters, not the
    outcome. Null for a person without such shifts — the form keeps its plain defaults."""
    row = conn.execute(
        """SELECT shift_date, start_time, end_time, location, volume FROM shifts
           WHERE user_id = ? AND shift_date <= ? AND start_time IS NOT NULL AND volume > 0 AND training = 0
             AND status NOT IN ('withdrawn', 'removed')
           ORDER BY shift_date DESC, id DESC LIMIT 1""",
        (user_id, (today or today_local()).isoformat())).fetchone()
    return {"date": row["shift_date"], "start_time": row["start_time"], "end_time": row["end_time"],
            "location": row["location"], "volume": row["volume"]} if row else None


def history(conn, user: dict, weeks_back: int, today: date | None = None) -> list[dict]:
    today = today or today_local()
    weeks = []
    for offset in range(-1, -weeks_back - 1, -1):
        days = week_dates(offset, today)
        rows = conn.execute(
            f"SELECT * FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {LIVE} ORDER BY shift_date",
            (user["id"], days[0].isoformat(), days[-1].isoformat()),
        ).fetchall()
        if rows:
            weeks.append(
                {
                    "start": days[0].isoformat(),
                    "end": days[-1].isoformat(),
                    "shifts": [serialize_shift(dict(r), today) for r in rows],
                }
            )
    return weeks


def report_fine_reason(s: dict) -> str:
    """Why a report-related fine (shortfall_* columns) was given."""
    if s.get("report_state") == "no_show":
        head = "Неявка: отчёт не сдан"
    elif s.get("fact_volume") is not None and s.get("volume") and s["fact_volume"] < s["volume"]:
        head = f"Не выполнена норма: план {s['volume']}, факт {s['fact_volume']} шт."
    else:
        head = "Отчёт отклонён"
    return f"{head.rstrip('.')}. {s['report_note']}" if s.get("report_note") else head


def user_penalties(conn, user_id: int) -> list[dict]:
    """The employee's own fines (a trainer's fine is shown only once an owner approved it)."""
    from . import finance

    out = []
    for tx in finance.journal(conn, user_id=user_id, types=("fine",),
                              statuses=("draft", "active", "paid", "offset", "cancelled")):
        out.append({"id": tx["shift_id"] or -tx["id"], "tx_id": tx["id"], "kind": tx["source"], "shift_date": tx["event_date"],
                    "penalty_amount": tx["amount"], "reason": tx["reason"], "status": tx["status"]})
    return out


# ---------------------------------------------------------------- shifts: employee mutations


def require_working(user: dict, what: str = "Запись в график недоступна") -> None:
    """ТЗ 28.10 §9: a work action needs both the right and «Работаю» (checked on the server, the status field only)."""
    if user.get("account_state") == "paused":
        reason = f": {user['state_reason']}" if user.get("state_reason") else ""
        raise ServiceError(f"Аккаунт на паузе{reason}. {what}", 403, "paused")
    if user["work_status"] != "working":
        raise ServiceError("Сначала включите статус «Работаю» в профиле", 403, "not_working")


_require_working = require_working


def _require_bookable(day: date, today: date) -> None:
    if day < today:
        raise ServiceError("Нельзя записаться на прошедшую дату", 409, "past_date")
    if day > week_dates(BOOKING_WEEKS_AHEAD, today)[-1]:
        raise ServiceError("Запись открыта только на текущую и следующую неделю", 409, "too_far")


def _own_shift(conn, user: dict, shift_id: int, today: date) -> dict:
    shift = get_shift(conn, shift_id)
    if shift is None or shift["user_id"] != user["id"]:
        raise ServiceError("Смена не найдена", 404, "not_found")
    if date.fromisoformat(shift["shift_date"]) < today:
        raise ServiceError("Эта дата уже прошла", 409, "past_date")
    return shift


def _shift_fines(conn, shift_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT * FROM financial_transactions WHERE shift_id = ? AND type = 'fine' AND source IN ('report','no_show')
           AND status NOT IN ('cancelled','rejected') ORDER BY id DESC""", (shift_id,))]


def _require_no_report(shift: dict) -> None:
    """A report was sent: the plan it was checked against stays; changes go through an admin."""
    if shift.get("report_state"):
        raise ServiceError("По этой смене уже сдан отчёт — изменить или отменить её может администратор", 409, "has_report")


def create_shift(conn, user: dict, day: date, payload: dict, key: str, today: date | None = None,
                 now: datetime | None = None) -> Result:
    """Before the deadline — a shift; from 00:00 of the day itself — an urgent request the admins decide."""
    now = clock(today, now)
    today = now.date()
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_user_shift_on(conn, user["id"], day), False)
        user = get_user(conn, user["id"])
        _require_working(user)
        _require_bookable(day, today)
        if get_user_shift_on(conn, user["id"], day) is not None:
            raise ServiceError("На эту дату у вас уже есть запись", 409, "already_exists")
        # 19.11: «Запретить самостоятельно выбирать точку» — a plain employee books the day without a point
        locked = point_locked_for(conn, user)
        data = validate_payload(**payload, location_required=not locked)
        if locked and data["location"]:
            raise ServiceError("Выбор точки недоступен: точку назначит ваш тренер или инструктор", 403, "point_locked")
        if phase(day, now) == "late":
            raise ServiceError(f"После {SCHEDULE['deadline']} записаться на завтра нельзя. С 00:00 можно попроситься "
                               "на сегодня — срочной записью", 409, "after_deadline")
        data["location"] = check_point(conn, day, data["location"])
        from . import limits as limits_mod  # local: limits builds on services

        exception = limits_mod.check_team_limit(conn, user, day, data["volume"])
        urgent = day == today
        status = "awaiting_approval" if urgent else "active"
        now = now_iso()
        # a trainee's shifts are training ones while the goal is not covered yet (18.11): above the first
        # `internship_units` pieces the shifts pay as usual (the customer's module 3)
        from . import recruiting as recruiting_mod

        training = recruiting_mod.shift_is_training(conn, user)
        cur = conn.execute(
            """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status,
                                   is_urgent, created_at, updated_at, training)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], day.isoformat(), data["start_time"], data["end_time"], data["volume"], data["location"],
             status, int(urgent), now, now, int(training)),
        )
        if exception is not None:  # the approved over-limit exception is one-time — consumed by this booking
            limits_mod.consume_exception(conn, exception, cur.lastrowid, user["telegram_id"], key)
        event = "SHIFT_URGENT_REQUESTED" if urgent else "SHIFT_CREATED"
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type=event, key=key,
                  shift_id=cur.lastrowid, new={**data, "status": status, "date": day.isoformat()})
    return Result(get_shift(conn, cur.lastrowid), True, event)


def _guard_point_lock(conn, user: dict, shift: dict, data: dict) -> None:
    """19.11: with «Запретить самостоятельно выбирать точку» a plain employee doesn't manage the point: what
    was assigned stays (also when the form sends none — the person may not even see the list), and naming
    another one is refused — that is the manager's job («Распределение по точкам»)."""
    if not point_locked_for(conn, user):
        return
    if not data["location"]:
        data["location"] = shift["location"]
    elif data["location"].casefold() != (shift["location"] or "").casefold():
        raise ServiceError("Выбор точки недоступен: точку назначит ваш тренер или инструктор", 403, "point_locked")


def edit_shift(conn, user: dict, shift_id: int, payload: dict, key: str, today: date | None = None,
               now: datetime | None = None) -> Result:
    """Before the deadline — anything; 22:00–00:00 — the time and the point only; from 00:00 — nothing."""
    now = clock(today, now)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_shift(conn, shift_id), False)
        user = get_user(conn, user["id"])
        shift = _own_shift(conn, user, shift_id, now.date())
        data = validate_payload(**payload, location_required=not point_locked_for(conn, user))
        _guard_point_lock(conn, user, shift, data)
        if shift["status"] not in ACTIVE:
            raise ServiceError("Изменить можно только активную смену", 409, "bad_status")
        _require_working(user)  # «Не работаю»: cancelling stays possible, editing doesn't (В27)
        _require_no_report(shift)
        when = phase(date.fromisoformat(shift["shift_date"]), now)
        if when not in ("open", "late"):
            raise ServiceError("День смены уже наступил — изменения через администратора", 409, "day_started")
        if when == "late" and data["volume"] != shift["volume"]:
            raise ServiceError(f"После {SCHEDULE['deadline']} объём не меняется — только время и точка", 409, "volume_locked")
        data["location"] = check_point(conn, date.fromisoformat(shift["shift_date"]), data["location"], exclude=shift_id)
        if data["volume"] != shift["volume"]:
            from . import limits as limits_mod

            limits_mod.check_team_limit(conn, user, date.fromisoformat(shift["shift_date"]), data["volume"],
                                        exclude_shift_id=shift_id)
        conn.execute(
            """UPDATE shifts SET start_time = ?, end_time = ?, volume = ?, location = ?,
                                 edit_count = edit_count + 1, updated_at = ? WHERE id = ?""",
            (data["start_time"], data["end_time"], data["volume"], data["location"], now_iso(), shift_id),
        )
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="SHIFT_EDITED_BY_USER",
                  key=key, shift_id=shift_id, old=_snapshot(shift), new=data)
    return Result(get_shift(conn, shift_id), True, "SHIFT_EDITED_BY_USER")


def cancel_shift(conn, user: dict, shift_id: int, key: str, today: date | None = None,
                 now: datetime | None = None) -> Result:
    """«Беру выходной»: the shift is cancelled and the day is a day off. Only before the deadline."""
    now = clock(today, now)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_shift(conn, shift_id), False)
        shift = _own_shift(conn, user, shift_id, now.date())
        _require_no_report(shift)
        if shift["status"] not in ACTIVE:
            raise ServiceError("Эту смену нельзя отменить", 409, "bad_status")
        if phase(date.fromisoformat(shift["shift_date"]), now) != "open":
            raise _after_deadline("взять выходной")
        stamp = now_iso()
        conn.execute("UPDATE shifts SET status = 'cancelled', cancelled_at = ?, updated_at = ? WHERE id = ?",
                     (stamp, stamp, shift_id))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="SHIFT_CANCELLED", key=key,
                  shift_id=shift_id, old=_snapshot(shift), new={"status": "cancelled"})
    return Result(get_shift(conn, shift_id), True, "SHIFT_CANCELLED")


def restore_shift(conn, user: dict, shift_id: int, payload: dict, key: str, today: date | None = None,
                  now: datetime | None = None) -> Result:
    """«Передумал, выйду»: back to work on a day taken off — before the deadline, as often as needed."""
    now = clock(today, now)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_shift(conn, shift_id), False)
        user = get_user(conn, user["id"])
        shift = _own_shift(conn, user, shift_id, now.date())
        data = validate_payload(**payload, location_required=not point_locked_for(conn, user))
        _guard_point_lock(conn, user, shift, data)
        _require_working(user)
        if shift["status"] != "cancelled" or shift["admin_locked"]:
            raise ServiceError("Эту смену нельзя восстановить", 409, "cannot_restore")
        if phase(date.fromisoformat(shift["shift_date"]), now) != "open":
            raise _after_deadline("вернуться в график")
        data["location"] = check_point(conn, date.fromisoformat(shift["shift_date"]), data["location"], exclude=shift_id)
        from . import limits as limits_mod

        limits_mod.check_team_limit(conn, user, date.fromisoformat(shift["shift_date"]), data["volume"])
        stamp = now_iso()
        conn.execute(
            """UPDATE shifts SET status = 'active', start_time = ?, end_time = ?, volume = ?, location = ?,
                                 restored_at = ?, updated_at = ? WHERE id = ?""",
            (data["start_time"], data["end_time"], data["volume"], data["location"], stamp, stamp, shift_id),
        )
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="SHIFT_RESTORED", key=key,
                  shift_id=shift_id, old=_snapshot(shift), new={**data, "status": "active"})
    return Result(get_shift(conn, shift_id), True, "SHIFT_RESTORED")


def pre_declare_off(conn, user: dict, day: date, key: str, today: date | None = None,
                    now: datetime | None = None) -> Result:
    now = clock(today, now)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_user_shift_on(conn, user["id"], day), False)
        user = get_user(conn, user["id"])
        _require_working(user)
        _require_bookable(day, now.date())
        if get_user_shift_on(conn, user["id"], day) is not None:
            raise ServiceError("На эту дату у вас уже есть запись", 409, "already_exists")
        if phase(day, now) != "open":
            raise _after_deadline("отметить выходной")
        stamp = now_iso()
        cur = conn.execute(
            """INSERT INTO shifts (user_id, shift_date, status, created_at, updated_at)
               VALUES (?, ?, 'pre_declared_off', ?, ?)""",
            (user["id"], day.isoformat(), stamp, stamp),
        )
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="PRE_DECLARED_OFF_SET",
                  key=key, shift_id=cur.lastrowid, new={"date": day.isoformat()})
    return Result(get_shift(conn, cur.lastrowid), True, "PRE_DECLARED_OFF_SET")


def expire_urgent(conn, today: date) -> list[dict]:
    """Urgent requests «на сегодня» nobody decided by the end of that day: closed as not confirmed (once)."""
    out = []
    with transaction(conn):
        for row in conn.execute("SELECT * FROM shifts WHERE status = 'awaiting_approval' AND shift_date < ?",
                                (today.isoformat(),)).fetchall():
            conn.execute("UPDATE shifts SET status = 'rejected_by_admin', updated_at = ? WHERE id = ? AND status = 'awaiting_approval'",
                         (now_iso(), row["id"]))
            log_event(conn, user_id=row["user_id"], actor_id=0, event_type="SHIFT_URGENT_EXPIRED", key=new_key(),
                      shift_id=row["id"], old={"status": "awaiting_approval"}, new={"status": "rejected_by_admin"})
            out.append(get_shift(conn, row["id"]))
    return out


def admin_mark_day(conn, admin: dict, user_id: int, day: date, kind: str, payload: dict | None, key: str,
                   today: date | None = None) -> Result:
    """«День» (customer, 28.10): a manager marks someone who hasn't marked the day — a day off or a shift — in one
    tap, right from the list of the unmarked. Not for past days; the person's own record always wins."""
    if kind not in ("off", "shift"):
        raise ServiceError("Выходной или смена", 422, "bad_kind")
    _check_key(key)
    today = today or today_local()
    data = validate_payload(**(payload or {})) if kind == "shift" else None
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_user_shift_on(conn, user_id, day), False)
        admin = _fresh_actor(conn, admin)
        user = get_user(conn, user_id)
        if user is None or user["status"] != "approved" or user["account_state"] == "blocked":
            raise ServiceError("Сотрудник не найден или заблокирован", 404, "not_found")
        if not perms.can(admin, "schedule", user):
            raise ServiceError("Нет прав на этого сотрудника", 403, "forbidden")
        if day < today:
            raise ServiceError("Прошедший день отметить нельзя", 409, "past_date")
        existing = get_user_shift_on(conn, user_id, day)
        if existing is not None and existing["status"] == "rejected_by_admin":
            # ТЗ 29.10 §5: a declined / expired urgent request isn't a mark — the person is listed as unmarked, so the
            # manager's mark replaces that row (it stays in the history as withdrawn) instead of a dead-end 409
            conn.execute("UPDATE shifts SET status = 'withdrawn', updated_at = ? WHERE id = ?", (now_iso(), existing["id"]))
            log_event(conn, user_id=user_id, actor_id=admin["telegram_id"], event_type="SHIFT_WITHDRAWN", key=new_key(),
                      shift_id=existing["id"], old={"status": "rejected_by_admin"}, new={"status": "withdrawn"})
        elif existing is not None:
            raise ServiceError("У сотрудника уже есть запись на этот день — обновите список", 409, "already_exists")
        stamp = now_iso()
        if kind == "off":
            cur = conn.execute("""INSERT INTO shifts (user_id, shift_date, status, created_at, updated_at)
                                  VALUES (?, ?, 'pre_declared_off', ?, ?)""", (user_id, day.isoformat(), stamp, stamp))
            event = "ADMIN_DAY_OFF_SET"
        else:
            data["location"] = check_point(conn, day, data["location"])
            from . import recruiting as recruiting_mod

            training = recruiting_mod.shift_is_training(conn, user)
            cur = conn.execute(
                """INSERT INTO shifts (user_id, shift_date, start_time, end_time, volume, location, status, is_urgent,
                                       created_at, updated_at, training)
                   VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?)""",
                (user_id, day.isoformat(), data["start_time"], data["end_time"], data["volume"], data["location"],
                 stamp, stamp, int(training)))
            event = "ADMIN_SHIFT_CREATED"
        log_event(conn, user_id=user_id, actor_id=admin["telegram_id"], event_type=event, key=key,
                  shift_id=cur.lastrowid, new={"date": day.isoformat(), **(data or {})})
    return Result(get_shift(conn, cur.lastrowid), True, event)


def clear_pre_declare_off(conn, user: dict, shift_id: int, key: str, today: date | None = None,
                          now: datetime | None = None) -> Result:
    now = clock(today, now)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Result(None, False)
        shift = _own_shift(conn, user, shift_id, now.date())
        if shift["status"] != "pre_declared_off":
            raise ServiceError("День не отмечен как нерабочий", 409, "bad_status")
        if phase(date.fromisoformat(shift["shift_date"]), now) != "open":
            raise _after_deadline("выйти вместо выходного")
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="PRE_DECLARED_OFF_CLEARED",
                  key=key, shift_id=shift_id, old={"date": shift["shift_date"], "status": "pre_declared_off"})
        conn.execute("UPDATE shifts SET status = 'withdrawn', updated_at = ? WHERE id = ?", (now_iso(), shift_id))
    return Result(None, True, "PRE_DECLARED_OFF_CLEARED")


MAX_CONTACT = 500


def contact_admin(conn, user: dict, shift_id: int, text: str, key: str, today: date | None = None,
                  now: datetime | None = None) -> dict:
    """«Связаться с администратором» after the deadline: the shift doesn't change — an admin decides."""
    now = clock(today, now)
    text = " ".join((text or "").split())[:MAX_CONTACT]
    if len(text) < 3:
        raise ServiceError("Напишите, что случилось", 422, "text_required")
    _check_key(key)
    with transaction(conn):
        shift = _own_shift(conn, user, shift_id, now.date())
        if _seen(conn, key):
            return shift
        if phase(date.fromisoformat(shift["shift_date"]), now) == "open":
            raise ServiceError("До дедлайна смену можно изменить самому", 409, "still_open")
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="SHIFT_ADMIN_CONTACTED", key=key,
                  shift_id=shift_id, description=text)
    return shift


# ---------------------------------------------------------------- shifts: admin


def decide_urgent(conn, shift_id: int, approve: bool, admin_tg: int) -> Result:
    with transaction(conn):
        shift = get_shift(conn, shift_id)
        if shift is None:
            raise ServiceError("Смена не найдена", 404, "not_found")
        if shift["status"] != "awaiting_approval":
            return Result(shift, False)
        status = "active" if approve else "rejected_by_admin"
        conn.execute("UPDATE shifts SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso(), shift_id))
        event = "SHIFT_URGENT_APPROVED" if approve else "SHIFT_URGENT_REJECTED"
        log_event(conn, user_id=shift["user_id"], actor_id=admin_tg, event_type=event, key=new_key(),
                  shift_id=shift_id, old={"status": shift["status"]}, new={"status": status})
    return Result(get_shift(conn, shift_id), True, event)


def set_penalty(conn, shift_id: int, amount: int, admin_tg: int, override: bool = False) -> Result:
    if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0 or amount > MAX_PENALTY:
        raise ServiceError("Некорректная сумма штрафа", 422, "bad_penalty")
    with transaction(conn):
        shift = get_shift(conn, shift_id)
        if shift is None:
            raise ServiceError("Смена не найдена", 404, "not_found")
        if shift["status"] != "finally_cancelled":
            raise ServiceError("Штраф назначается только за окончательную отмену", 409, "bad_status")
        if shift["penalty_amount"] is not None and not override:
            return Result(shift, False)
        if shift["penalty_amount"] == amount:
            return Result(shift, False)
        conn.execute(
            "UPDATE shifts SET penalty_amount = ?, penalty_set_by = ?, penalty_set_at = ?, updated_at = ? WHERE id = ?",
            (amount, admin_tg, now_iso(), now_iso(), shift_id),
        )
        from . import finance

        finance.set_final_cancel_amount(conn, shift, amount, admin_tg)
        log_event(conn, user_id=shift["user_id"], actor_id=admin_tg, event_type="PENALTY_ASSIGNED", key=new_key(),
                  shift_id=shift_id, old={"penalty_amount": shift["penalty_amount"]},
                  new={"penalty_amount": amount})
    return Result(get_shift(conn, shift_id), True, "PENALTY_ASSIGNED")


def admin_edit_shift(conn, admin: dict, shift_id: int, changes: dict, key: str) -> Result:
    """changes: optional start_time/end_time/volume/location, action ('force_cancel'|'force_restore'),
    penalty_amount, and a required reason."""
    _check_key(key)
    reason = (changes.get("reason") or "").strip()
    if not reason:
        raise ServiceError("Укажите причину изменения", 422, "reason_required")
    with transaction(conn):
        if _seen(conn, key):
            return Result(get_shift(conn, shift_id), False)
        shift = get_shift(conn, shift_id)
        if shift is None:
            raise ServiceError("Смена не найдена", 404, "not_found")
        updates: dict = {}
        field_keys = ("start_time", "end_time", "volume", "location")
        if any(changes.get(k) is not None for k in field_keys):
            if shift["status"] == "pre_declared_off":
                raise ServiceError("У выходного дня нет времени и объёма", 409, "bad_status")
            merged = {k: changes.get(k) if changes.get(k) is not None else shift[k] for k in field_keys}
            data = validate_payload(**merged)
            updates.update({k: v for k, v in data.items() if v != shift[k]})
        action = changes.get("action")
        if action == "force_cancel":
            if shift["status"] not in (*ACTIVE, "awaiting_approval"):
                raise ServiceError("Отменить можно только активную смену", 409, "bad_status")
            updates.update(status="cancelled", cancelled_at=now_iso(), admin_locked=1)
        elif action == "force_restore":
            if shift["status"] not in ("cancelled", "finally_cancelled", "rejected_by_admin", "awaiting_approval"):
                raise ServiceError("Восстановить можно только отменённую смену", 409, "bad_status")
            if shift["start_time"] is None:
                raise ServiceError("У смены нет времени", 409, "bad_status")
            updates.update(status="active", admin_locked=0)
            if shift["status"] == "finally_cancelled":
                from . import finance

                finance.cancel_linked(conn, shift_id, ("final_cancel",), admin["telegram_id"], "Смена восстановлена")
                updates.update(penalty_amount=None)
        elif action not in (None, ""):
            raise ServiceError("Неизвестное действие", 422, "bad_action")
        penalty = changes.get("penalty_amount")
        if penalty is not None:
            if isinstance(penalty, bool) or not isinstance(penalty, int) or not 0 <= penalty <= MAX_PENALTY:
                raise ServiceError("Некорректная сумма штрафа", 422, "bad_penalty")
            if updates.get("status", shift["status"]) != "finally_cancelled":
                raise ServiceError("Штраф назначается только за окончательную отмену", 409, "bad_status")
            if penalty != shift["penalty_amount"]:
                updates.update(penalty_amount=penalty, penalty_set_by=admin["telegram_id"], penalty_set_at=now_iso())
        if not updates:
            raise ServiceError("Нет изменений", 422, "no_changes")
        if any(k in updates for k in field_keys):
            updates["edit_count"] = max(1, shift["edit_count"])
        updates["updated_at"] = now_iso()
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE shifts SET {sets} WHERE id = ?", (*updates.values(), shift_id))
        new = {k: v for k, v in updates.items()
               if k in (*field_keys, "status", "penalty_amount", "fact_volume", "shortfall_status", "shortfall_penalty")}
        log_event(conn, user_id=shift["user_id"], actor_id=admin["telegram_id"], event_type="SHIFT_EDITED_BY_ADMIN",
                  key=key, shift_id=shift_id, old=_snapshot(shift), new=new, description=reason)
        if updates.get("penalty_amount") is not None:
            from . import finance

            finance.set_final_cancel_amount(conn, get_shift(conn, shift_id), updates["penalty_amount"], admin["telegram_id"])
        if "penalty_amount" in updates:
            log_event(conn, user_id=shift["user_id"], actor_id=admin["telegram_id"], event_type="PENALTY_ASSIGNED",
                      key=new_key(), shift_id=shift_id, old={"penalty_amount": shift["penalty_amount"]},
                      new={"penalty_amount": updates["penalty_amount"]}, description=reason)
    return Result(get_shift(conn, shift_id), True, "SHIFT_EDITED_BY_ADMIN")


def admin_delete_shift(conn, admin: dict, shift_id: int, reason: str, key: str) -> Result:
    _check_key(key)
    reason = (reason or "").strip()
    if not reason:
        raise ServiceError("Укажите причину", 422, "reason_required")
    with transaction(conn):
        if _seen(conn, key):
            return Result(None, False)
        shift = get_shift(conn, shift_id)
        if shift is None:
            raise ServiceError("Смена не найдена", 404, "not_found")
        if shift["penalty_amount"] or shift["shortfall_penalty"]:
            raise ServiceError("У смены назначен штраф — сначала обнулите его", 409, "has_penalty")
        log_event(conn, user_id=shift["user_id"], actor_id=admin["telegram_id"], event_type="SHIFT_REMOVED_BY_ADMIN",
                  key=key, shift_id=shift_id, old={**_snapshot(shift), "date": shift["shift_date"]},
                  description=reason)
        conn.execute("UPDATE shifts SET status = 'removed', updated_at = ? WHERE id = ?", (now_iso(), shift_id))
    return Result({**shift, "status": "removed"}, True, "SHIFT_REMOVED_BY_ADMIN")


# ---------------------------------------------------------------- admin reports


def shift_plan_text(shift: dict) -> str:
    """«16:00–19:00, Европа, 20 шт.» — and honest for a shift whose time, point or volume is not set yet
    (19.11: «Распределение по точкам» creates a shift with the point alone — «время уточняется»)."""
    when = f"{shift['start_time']}–{shift['end_time']}" if shift.get("start_time") else "время уточняется"
    parts = [when]
    if shift.get("location"):
        parts.append(shift["location"])
    if shift.get("volume"):
        parts.append(f"{shift['volume']} шт.")
    return ", ".join(parts)


def shift_when_text(shift: dict) -> str:
    """The time of a shift, or «время уточняется» when it isn't set yet."""
    return f"{shift['start_time']}–{shift['end_time']}" if shift.get("start_time") else "время уточняется"


def raspred(conn, day: date, viewer: dict | None = None) -> dict:
    """The day's list for the work chat. A trainer (viewer) gets only their own network's people,
    an instructor only the people assigned to them."""
    shifts = active_shifts_on(conn, day)
    network = None
    if viewer is not None and not perms.sees_everyone(viewer) and not perms.has_grant(viewer, "raspred"):
        mine = viewer.get("network_id")
        shifts = [s for s in shifts if mine is not None and s["network_id"] == mine]
        if perms.role_of(viewer) == perms.INSTRUCTOR:
            shifts = [s for s in shifts if s["instructor_id"] == viewer["id"]]
        network = conn.execute("SELECT name FROM networks WHERE id = ?", (mine,)).fetchone() if mine else None
    lines = []
    for s in shifts:
        name = full_name(s)
        if s["username"]:
            name += f" (@{s['username']})"
        if s.get("training"):
            name += " — стажёр"
        # 19.11: a shift may have no time or volume yet (assigned by its point alone)
        parts = [shift_when_text(s), name]
        if s["volume"]:
            parts.append(f"{s['volume']} шт.")
        parts.append(s["location"] or "точка не назначена")
        lines.append(" — ".join(parts))
    total_volume = sum(s["volume"] or 0 for s in shifts)
    title = f" · сеть «{network[0]}»" if network else ""
    if shifts:
        text = (
            f"Распред на {day.strftime('%d.%m.%y')}{title}\n\n" + "\n".join(lines)
            + f"\n\nВсего сотрудников: {len(shifts)}\nОбщий плановый объём: {total_volume} шт."
        )
    else:
        text = f"Распред на {day.strftime('%d.%m.%y')}{title}\n\nВ этот день нет сотрудников в графике."
    # 19.12 (ТЗ индикации): сводка объёма дня — у тренера/инструктора по его сфере, лимит командный
    from . import limits  # local: limits builds on services
    ids = None
    if viewer is not None and not perms.sees_everyone(viewer) and not perms.has_grant(viewer, "raspred"):
        mine = viewer.get("network_id")
        if mine is None:
            ids = set()
        elif perms.role_of(viewer) == perms.INSTRUCTOR:
            ids = {r[0] for r in conn.execute("SELECT id FROM users WHERE network_id = ? AND instructor_id = ?",
                                              (mine, viewer["id"]))}
        else:
            ids = {r[0] for r in conn.execute("SELECT id FROM users WHERE network_id = ?", (mine,))}
    return {
        "date": day.isoformat(),
        "rows": [
            {
                "shift_id": s["id"],
                "name": full_name(s),
                "username": s["username"],
                "start_time": s["start_time"],
                "end_time": s["end_time"],
                "volume": s["volume"],
                "location": s["location"],
                "trainee": bool(s.get("training")),
            }
            for s in shifts
        ],
        "total_count": len(shifts),
        "total_volume": total_volume,
        "volume_summary": limits.summary_for_ids(conn, day, ids),
        "text": text,
    }


def stats(conn, user_id: int, date_from: date, date_to: date) -> dict:
    if date_to < date_from:
        raise ServiceError("Дата «по» раньше даты «с»", 422, "bad_range")
    if (date_to - date_from) > timedelta(days=370):
        raise ServiceError("Период не больше года", 422, "bad_range")
    user = get_user(conn, user_id)
    if user is None:
        raise ServiceError("Сотрудник не найден", 404, "not_found")
    rows = conn.execute(
        f"SELECT * FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {LIVE} ORDER BY shift_date",
        (user_id, date_from.isoformat(), date_to.isoformat()),
    ).fetchall()
    from . import rates as rates_mod

    own = rates_mod.for_user(conn, user_id)
    items, active_volume, cancelled_volume, penalties, pay = [], 0, 0, 0, 0
    fact_volume, fact_pay, fact_missing = 0, 0, 0
    short_shifts, short_volume, short_pending = 0, 0, 0
    for r in rows:
        s = dict(r)
        notes = []
        if s["training"]:
            notes.append("Учебная")
        elif s["volume"] and pricing.is_lazy(s["volume"], own):
            notes.append("Налог на лень")
        if s["is_urgent"]:
            notes.append("Срочная")
        if s["status"] == "finally_cancelled":
            notes.append(f"Штраф {s['penalty_amount']} ₽" if s["penalty_amount"] is not None else "Штраф не назначен")
        if s["status"] in ACTIVE:
            # 19.11: a shift assigned by its point alone has no volume yet
            active_volume += s["volume"] or 0
            if not s["training"] and s["volume"]:
                pay += pricing.expected_pay(s["volume"], own)
            if s["fact_volume"] is not None:
                fact_volume += s["fact_volume"]
                if not s["training"]:
                    fact_pay += pricing.expected_pay(s["fact_volume"], own, s["volume"])
            elif s["shift_date"] < today_local().isoformat():
                fact_missing += 1
        elif s["status"] in ("cancelled", "finally_cancelled") and s["volume"]:
            cancelled_volume += s["volume"]
        short = shortfall(s)
        if short:
            short_shifts += 1
            short_volume += short
            short_pending += not s["shortfall_status"]
            notes.append(
                f"Не по норме −{short}" + (f", штраф {s['shortfall_penalty']} ₽" if s["shortfall_status"] == "fined"
                                            else ", без штрафа" if s["shortfall_status"] == "waived" else "")
            )
        items.append(
            {
                "id": s["id"],
                "date": s["shift_date"],
                "status": s["status"],
                "start_time": s["start_time"],
                "end_time": s["end_time"],
                "volume": s["volume"],
                "location": s["location"],
                "rate": pricing.calculate_rate(s["volume"], own) if s["volume"] else None,
                "expected_pay": pricing.expected_pay(s["volume"], own) if s["volume"] and s["status"] in ACTIVE else None,
                "penalty_amount": s["penalty_amount"],
                "fact_volume": s["fact_volume"],
                "shortfall": short,
                "shortfall_status": s["shortfall_status"],
                "shortfall_penalty": s["shortfall_penalty"],
                "notes": ", ".join(notes),
            }
        )
    from . import finance

    penalties = finance.fines_total(conn, user_id, date_from, date_to)
    return {
        "user": {"id": user["id"], "name": full_name(user), "username": user["username"]},
        "from": date_from.isoformat(),
        "to": date_to.isoformat(),
        "items": items,
        "totals": {
            "shifts": len(items),
            "active_shifts": sum(1 for i in items if i["status"] in ACTIVE),
            "active_volume": active_volume,
            "cancelled_volume": cancelled_volume,
            "penalties": penalties,
            "expected_pay": pay,
            "fact_volume": fact_volume,
            "fact_pay": fact_pay,
            "fact_missing": fact_missing,
            "shortfall_shifts": short_shifts,
            "shortfall_volume": short_volume,
            "shortfall_pending": short_pending,
        },
    }


def penalty_log(conn, user_id: int | None, date_from: date | None, date_to: date | None) -> list[dict]:
    """Fines from the money ledger (every status), newest first."""
    from . import finance

    out = []
    for tx in finance.journal(conn, user_id=user_id, types=("fine",), date_from=date_from, date_to=date_to):
        out.append({"shift_id": tx["shift_id"], "tx_id": tx["id"], "kind": tx["source"], "date": tx["event_date"],
                    "user_id": tx["user_id"], "name": tx["name"], "username": tx["username"], "reason": tx["reason"],
                    "amount": tx["amount"], "status": tx["status"], "set_by": tx["decided_by"] or tx["created_by"],
                    "set_at": tx["decided_at"] or tx["created_at"]})
    return out


# ---------------------------------------------------------------- points (справочник точек)


def list_points(conn, include_inactive: bool = False) -> list[dict]:
    sql = "SELECT * FROM points" + ("" if include_inactive else " WHERE active = 1") + " ORDER BY active DESC, name"
    return [dict(r) for r in conn.execute(sql)]


def _validate_point(name, capacity) -> tuple[str, int | None]:
    name = (name or "").strip() if isinstance(name, str) else ""
    if not name or len(name) > MAX_LOCATION:
        raise ServiceError("Название точки: от 1 до 100 символов", 422, "bad_point")
    if capacity is not None and (isinstance(capacity, bool) or not isinstance(capacity, int) or not 1 <= capacity <= 1000):
        raise ServiceError("Лимит людей — число от 1", 422, "bad_capacity")
    return name, capacity


def _point_named(conn, name: str) -> dict | None:
    # SQLite's NOCASE only folds ASCII, so compare Cyrillic names in Python
    return next((p for p in list_points(conn, include_inactive=True) if p["name"].casefold() == name.casefold()), None)


# 19.11: «Надбавка за точку» — steps «от N оплаченных штук → R ₽ за день» acting on chosen weekdays
MAX_BONUS_STEPS = 5


def parse_point_bonus(raw) -> dict:
    """The point's allowance: tiers [{from, amount}] sorted by the threshold and days — the weekdays
    (0 = Monday) it acts on. Broken or missing data reads as «no allowance»."""
    if not raw:
        return {"tiers": [], "days": []}
    try:
        data = json.loads(raw)
        tiers = sorted(({"from": int(t["from"]), "amount": int(t["amount"])} for t in data.get("tiers", ())),
                       key=lambda t: t["from"])
        days = sorted({int(d) for d in data.get("days", ())})
    except (ValueError, TypeError, KeyError, AttributeError):
        return {"tiers": [], "days": []}
    return {"tiers": [t for t in tiers if t["from"] > 0 and t["amount"] > 0],
            "days": [d for d in days if 0 <= d <= 6]}


def validate_point_bonus(bonus) -> str | None:
    """The allowance from the editor: up to 5 steps «от N оплаченных штук → R ₽ за день» and the weekdays.
    An empty step list clears the allowance (None). Returns the JSON to store."""
    if bonus is None:
        return None
    if not isinstance(bonus, dict):
        raise ServiceError("Надбавка: ступени и дни недели", 422, "bad_bonus")
    tiers, days = bonus.get("tiers"), bonus.get("days")
    if not isinstance(tiers, list) or not isinstance(days, list):
        raise ServiceError("Надбавка: ступени и дни недели", 422, "bad_bonus")
    if len(tiers) > MAX_BONUS_STEPS:
        raise ServiceError(f"Ступеней надбавки — не больше {MAX_BONUS_STEPS}", 422, "bad_bonus")
    clean, seen = [], set()
    for t in tiers:
        if not isinstance(t, dict):
            raise ServiceError("Ступень: «от N штук → R ₽»", 422, "bad_bonus")
        start, amount = t.get("from"), t.get("amount")
        if isinstance(start, bool) or not isinstance(start, int) or not 1 <= start <= 1000:
            raise ServiceError("Порог ступени — оплаченные штуки от 1 до 1000", 422, "bad_bonus")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 1 <= amount <= 100_000:
            raise ServiceError("Сумма ступени — рубли от 1 до 100 000", 422, "bad_bonus")
        if start in seen:
            raise ServiceError(f"Две ступени с порогом {start}", 422, "bad_bonus")
        seen.add(start)
        clean.append({"from": start, "amount": amount})
    if any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in days):
        raise ServiceError("Дни недели: пн–вс", 422, "bad_bonus")
    if not clean:
        return None  # no steps — no allowance, whatever the days say
    clean.sort(key=lambda t: t["from"])
    return json.dumps({"tiers": clean, "days": sorted(set(days))}, ensure_ascii=False)


def bonus_tier(bonus: dict, volume: int, weekday: int) -> dict | None:
    """The step this day has reached: the highest «от» the paid volume covers, on a weekday the allowance
    acts on. The reached step pays its sum in full — never stacked with the lower ones."""
    if weekday not in bonus.get("days", ()):
        return None
    reached = [t for t in bonus.get("tiers", ()) if volume >= t["from"]]
    return reached[-1] if reached else None


# 11.12: оценка точки по дням недели («хорошая / средняя / плохая») — hands of the manager; while the setting
# «Автоматическая оценка точек» is on the system's rating acts and this one waits (point_stats.py)
POINT_RATINGS = ("good", "avg", "bad")


def _weekday_map(raw, ok) -> dict[int, object]:
    """{"0": …} — the weekdays (0 = Monday) and their values; broken or missing data reads as empty."""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return {int(k): v for k, v in data.items() if 0 <= int(k) <= 6 and ok(v)}
    except (ValueError, TypeError, AttributeError):
        return {}


def parse_point_rating(raw) -> dict[int, str]:
    return _weekday_map(raw, lambda v: v in POINT_RATINGS)


def validate_point_rating(rating) -> str | None:
    """The ratings from the editor: {"0": "good"} — a weekday and «good» / «avg» / «bad»; null clears the day.
    None or an empty map clears them all. Returns the JSON to store."""
    if rating is None:
        return None
    if not isinstance(rating, dict):
        raise ServiceError("Оценки: дни недели и «хорошая», «средняя» или «плохая»", 422, "bad_rating")
    clean = {}
    for day, value in rating.items():
        if isinstance(day, bool) or not str(day).lstrip("-").isdigit() or not 0 <= int(day) <= 6:
            raise ServiceError("Дни недели: пн–вс", 422, "bad_rating")
        if value is None:
            continue
        if value not in POINT_RATINGS:
            raise ServiceError("Оценка — «хорошая», «средняя» или «плохая»", 422, "bad_rating")
        clean[int(day)] = value
    return json.dumps(clean) if clean else None


# 11.12: «Лимит по дням недели» — how many people may be put on the point on a weekday; a weekday without
# its own limit lives by the general one
def parse_capacity_days(raw) -> dict[int, int]:
    return _weekday_map(raw, lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 < v <= 1000)


def validate_capacity_days(raw) -> str | None:
    """The weekday limits from the editor: {"0": 3, "6": 5}; null clears the day, None or an empty map — all of them."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ServiceError("Лимиты по дням недели: пн–вс и число людей", 422, "bad_capacity_days")
    clean = {}
    for day, value in raw.items():
        if isinstance(day, bool) or not str(day).lstrip("-").isdigit() or not 0 <= int(day) <= 6:
            raise ServiceError("Дни недели: пн–вс", 422, "bad_capacity_days")
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1000:
            raise ServiceError("Лимит людей — число от 1", 422, "bad_capacity_days")
        clean[int(day)] = value
    return json.dumps(clean) if clean else None


def capacity_on(point: dict, day: date) -> int | None:
    """The limit in force on this day: the weekday's own one, else the general; None — no limit."""
    return parse_capacity_days(point.get("capacity_days")).get(day.weekday(), point["capacity"])


def public_point(p: dict) -> dict:
    """The point as the app sees it: the allowance parsed (steps sorted, weekdays normalised), the weekday limits too."""
    return {"id": p["id"], "name": p["name"], "capacity": p["capacity"], "active": bool(p["active"]),
            "bonus": parse_point_bonus(p.get("bonus")),
            "capacity_days": {str(d): n for d, n in sorted(parse_capacity_days(p.get("capacity_days")).items())}}


def point_locked_for(conn, user: dict) -> bool:
    """19.11: the setting «Запретить самостоятельно выбирать точку» binds plain employees only — managers
    (and everything in the admin screens) choose a point as before."""
    from . import app_settings  # local: app_settings imports services

    return perms.role_of(user) == perms.EMPLOYEE and bool(app_settings.get_all(conn)["shift_point_locked"])


def create_point(conn, admin: dict, name: str, capacity: int | None, bonus: dict | None = None,
                 rating: dict | None = None, capacity_days: dict | None = None) -> dict:
    """bonus (19.11): the point's allowance — {tiers: [{from, amount}], days: [0..6]}; None — none.
    rating / capacity_days (11.12): the manager's weekday ratings and the weekday limits ({weekday: value})."""
    name, capacity = _validate_point(name, capacity)
    bonus = validate_point_bonus(bonus)
    rating = validate_point_rating(rating)
    capacity_days = validate_capacity_days(capacity_days)
    with transaction(conn):
        if _point_named(conn, name):
            raise ServiceError("Такая точка уже есть", 409, "point_exists")
        cur = conn.execute("INSERT INTO points (name, capacity, created_at, bonus, rating, capacity_days) VALUES (?, ?, ?, ?, ?, ?)",
                           (name, capacity, now_iso(), bonus, rating, capacity_days))
        log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="POINT_CREATED", key=new_key(),
                  new={"name": name, "capacity": capacity, "bonus": parse_point_bonus(bonus),
                       "rating": parse_point_rating(rating), "capacity_days": parse_capacity_days(capacity_days)})
    return dict(conn.execute("SELECT * FROM points WHERE id = ?", (cur.lastrowid,)).fetchone())


def update_point(conn, admin: dict, point_id: int, changes: dict, today: date | None = None) -> dict:
    with transaction(conn):
        point = conn.execute("SELECT * FROM points WHERE id = ?", (point_id,)).fetchone()
        if point is None:
            raise ServiceError("Точка не найдена", 404, "not_found")
        point = dict(point)
        name = changes["name"] if "name" in changes and changes["name"] is not None else point["name"]
        capacity = changes["capacity"] if "capacity" in changes else point["capacity"]
        name, capacity = _validate_point(name, capacity)
        active = int(bool(changes["active"])) if changes.get("active") is not None else point["active"]
        # 19.11: the allowance steps and their weekdays (None — clear the allowance)
        bonus = validate_point_bonus(changes["bonus"]) if "bonus" in changes else point["bonus"]
        # 11.12: the weekday ratings and limits (None — clear)
        rating = validate_point_rating(changes["rating"]) if "rating" in changes else point["rating"]
        capacity_days = validate_capacity_days(changes["capacity_days"]) if "capacity_days" in changes else point["capacity_days"]
        clash = _point_named(conn, name)
        if clash and clash["id"] != point_id:
            raise ServiceError("Такая точка уже есть", 409, "point_exists")
        conn.execute("UPDATE points SET name = ?, capacity = ?, active = ?, bonus = ?, rating = ?, capacity_days = ? WHERE id = ?",
                     (name, capacity, active, bonus, rating, capacity_days, point_id))
        if name != point["name"]:
            # keep upcoming shifts pointing at the renamed point
            upcoming = conn.execute("SELECT id, location FROM shifts WHERE shift_date >= ?", ((today or today_local()).isoformat(),))
            ids = [r["id"] for r in upcoming if (r["location"] or "").casefold() == point["name"].casefold()]
            conn.executemany("UPDATE shifts SET location = ? WHERE id = ?", [(name, i) for i in ids])
        log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="POINT_UPDATED", key=new_key(),
                  old={"name": point["name"], "capacity": point["capacity"], "active": point["active"],
                       "bonus": parse_point_bonus(point["bonus"]), "rating": parse_point_rating(point["rating"]),
                       "capacity_days": parse_capacity_days(point["capacity_days"])},
                  new={"name": name, "capacity": capacity, "active": active, "bonus": parse_point_bonus(bonus),
                       "rating": parse_point_rating(rating), "capacity_days": parse_capacity_days(capacity_days)})
    return dict(conn.execute("SELECT * FROM points WHERE id = ?", (point_id,)).fetchone())


def check_point(conn, day: date, location: str, exclude: int | None = None) -> str:
    """With a points list configured, the location must be one of them and the point must have room — by the
    limit of that very weekday, if it has one (11.12). Returns the canonical point name. Without points, any
    location is accepted. None — a shift without a point yet (19.11: the manager assigns it later in «Распределение»)."""
    if not location:
        return location
    points = list_points(conn)
    if not points:
        return location
    point = next((p for p in points if p["name"].casefold() == location.casefold()), None)
    if point is None:
        raise ServiceError("Выберите точку из списка", 422, "unknown_point")
    limit = capacity_on(point, day)
    if limit:
        rows = conn.execute(
            f"SELECT location FROM shifts WHERE shift_date = ? AND status IN {BUSY} AND id != ?",
            (day.isoformat(), exclude or 0),
        )
        taken = sum(1 for r in rows if (r["location"] or "").casefold() == point["name"].casefold())
        if taken >= limit:
            raise ServiceError(f"На точке «{point['name']}» уже {taken} из {limit}", 409, "point_full")
    return point["name"]


# ---------------------------------------------------------------- fact after the shift


# ---------------------------------------------------------------- notifications preferences and broadcasts


def set_notify(conn, user: dict, enabled: bool) -> dict:
    """The reminders follow the status: on with «Работаю» (ТЗ 2.1), off with «Не работаю» (the customer)."""
    with transaction(conn):
        current = get_user(conn, user["id"])
        if not enabled and current["work_status"] == "working":
            raise ServiceError('Переведите статус "Не работаю", чтобы выключить напоминания', 409, "reminders_locked")
        if enabled and current["work_status"] != "working":
            raise ServiceError('Напоминания приходят, пока статус «Работаю»', 409, "reminders_off")
        conn.execute("UPDATE users SET notify_reminders = ? WHERE id = ?", (int(enabled), user["id"]))
    return get_user(conn, user["id"])


AUDIENCES = {
    "working": "Работают",
    "not_working": "Не работают",
    "admins": "Администраторы",
    # 18.11: whoever stands in the schedule that day — an active shift, the same rule the «Распред» uses
    "shift_today": "На смене сегодня",
    "shift_tomorrow": "Выходят завтра",
}
# a filter on top of the chosen people, not a group: only those who haven't marked tomorrow
UNMARKED = "unmarked_tomorrow"
AUDIENCE_LABELS = {**AUDIENCES, UNMARKED: "Не отметили график на завтра"}
MARKED = (*BUSY, *DAY_OFF)  # going (incl. waiting for approval) or a day off (incl. a given-up shift)


def marked_on(conn, day: date) -> set[int]:
    """Who has marked the day in the schedule: a shift or a day off."""
    return {r[0] for r in conn.execute(
        f"SELECT user_id FROM shifts WHERE shift_date = ? AND status IN {MARKED}", (day.isoformat(),))}


def broadcast_recipients(conn, audiences: list[str] | str, network_id: int | None = None,
                         user_ids: list[int] | None = None, actor: dict | None = None,
                         only_unmarked: date | None = None) -> list[dict]:
    """Union of the chosen groups, a network and hand-picked people, among people with access; each once.
    The Mini App sends only hand-picked people (a checklist), so they get exactly that list.
    A trainer reaches only their own network (ТЗ 7.1). only_unmarked: keep those with nothing on that day."""
    if isinstance(audiences, str):
        audiences = ["working", "not_working"] if audiences == "all" else [audiences]
    audiences = audiences or []
    if any(a not in AUDIENCES for a in audiences):
        raise ServiceError("Выберите, кому отправить", 422, "bad_audience")
    if not audiences and network_id is None and not user_ids:
        raise ServiceError("Выберите, кому отправить", 422, "bad_audience")
    rules = {
        "working": "work_status = 'working'",
        "not_working": "work_status = 'not_working'",
        "admins": "role = 'admin'",
        # «На смене сегодня» / «Выходят завтра»: an active shift on the day (active_shifts_on's rule);
        # the dates are the server's own — interpolated, never user input
        "shift_today": f"id IN (SELECT user_id FROM shifts WHERE shift_date = '{today_local().isoformat()}' AND status IN {ACTIVE})",
        "shift_tomorrow": f"id IN (SELECT user_id FROM shifts WHERE shift_date = '{(today_local() + timedelta(days=1)).isoformat()}' AND status IN {ACTIVE})",
    }
    parts = [f"({rules[a]})" for a in dict.fromkeys(audiences)]
    params: list = []
    if network_id is not None:
        parts.append("(network_id = ?)")
        params.append(network_id)
    if user_ids:
        parts.append(f"(id IN ({','.join('?' * len(user_ids))}))")
        params += list(user_ids)
    people = [dict(r) for r in conn.execute(
        f"""SELECT * FROM users WHERE status = 'approved' AND account_state != 'blocked' AND hidden_at IS NULL
            AND ({' OR '.join(parts)}) ORDER BY id""", params)]
    # who may write to everyone skips the network fence — owners, admins and personal grants (30.11: either broadcast grant)
    if actor is not None and not (perms.can(actor, "broadcast_all") or perms.has_grant(actor, "broadcast_network")):
        people = [u for u in people if perms.manages(actor, u)]
    if only_unmarked is not None:
        marked = marked_on(conn, only_unmarked)
        people = [u for u in people if u["id"] not in marked]
    return people


def prepare_message(html: str) -> tuple[str, str]:
    from .richtext import MAX_TEXT, sanitize

    clean, text = sanitize(html)
    if not text.strip():
        raise ServiceError("Напишите текст сообщения", 422, "empty")
    if len(text) > MAX_TEXT:
        raise ServiceError(f"Сообщение длиннее {MAX_TEXT} символов", 422, "too_long")
    return clean, text


def _insert_broadcast(conn, *, admin_tg: int, audience: str, text: str, clean: str, signed: bool,
                      recipients: int, media: str | None, require_ack: bool, network_id: int | None,
                      user_ids: list[int] | None, media_kind: str, allow_reply: bool, signature: str | None,
                      ack_deadline_min: int | None, ack_fine_units: int | None) -> dict:
    """The broadcasts INSERT, inside the CALLER's transaction (transaction is BEGIN IMMEDIATE, not nestable).
    Shared by create_broadcast and polls.create so a poll and its broadcast row commit atomically."""
    cur = conn.execute(
        """INSERT INTO broadcasts (author_id, audience, text, html, signed, recipients, created_at, media_file_id,
                                   require_ack, network_id, people, media_kind, allow_reply, signature,
                                   ack_deadline_min, ack_fine_units)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (admin_tg, audience, text, clean, int(signed or signature is not None), recipients, now_iso(),
         media, int(require_ack), network_id, json.dumps(user_ids) if user_ids else None,
         media_kind if media else "photo", int(allow_reply), signature, ack_deadline_min, ack_fine_units),
    )
    return dict(conn.execute("SELECT * FROM broadcasts WHERE id = ?", (cur.lastrowid,)).fetchone())


def create_broadcast(conn, admin: dict, audiences: list[str] | str, html: str, signed: bool = True,
                     network_id: int | None = None, user_ids: list[int] | None = None, require_ack: bool = False,
                     media: str | None = None, only_unmarked: date | None = None, media_kind: str = "photo",
                     allow_reply: bool = False, signature: str | None = None, ack_deadline_min: int | None = None,
                     ack_fine_units: int | None = None) -> tuple[dict, list[dict]]:
    """signature: the header decided by the author's role (notify.broadcast_signature); kept as sent.
    ack_deadline_min (19.11): how long one may press «✅ Я ознакомился» — the deadline turns the ack on by itself
    and, with ack_fine_units, everyone unread after it gets the fine automatically (jobs → broadcasts)."""
    if media_kind not in ("photo", "video"):
        raise ServiceError("Вложение — фото или видео", 422, "bad_media")
    if ack_deadline_min is not None:
        require_ack = True  # a deadline without the ack button makes no sense
        if isinstance(ack_deadline_min, bool) or not isinstance(ack_deadline_min, int) \
                or not 5 <= ack_deadline_min <= 60 * 24 * 30:
            raise ServiceError("Срок отметки — от 5 минут до 30 дней", 422, "bad_ack_deadline")
    if ack_fine_units is not None:
        if isinstance(ack_fine_units, bool) or not isinstance(ack_fine_units, int) or not 1 <= ack_fine_units <= 1000:
            raise ServiceError("Штраф за просрочку — целое число единиц от 1 до 1000", 422, "bad_units")
    else:
        ack_fine_units = None  # a deadline without a fine is allowed: the count stays, nobody is fined
    clean, text = prepare_message(html)
    if media and len(clean) > 4000:
        raise ServiceError("Слишком длинный текст", 422, "too_long")
    recipients = broadcast_recipients(conn, audiences, network_id, user_ids, admin, only_unmarked)
    if not recipients:
        raise ServiceError("Среди выбранных никого нет" if only_unmarked is None
                           else "Все выбранные уже отметили график на завтра", 422, "no_recipients")
    audience = ",".join(audiences) if isinstance(audiences, list) else audiences
    if only_unmarked is not None:
        audience = ",".join(x for x in (audience, UNMARKED) if x)
    with transaction(conn):
        row = _insert_broadcast(
            conn, admin_tg=admin["telegram_id"], audience=audience, text=text, clean=clean,
            signed=signed, recipients=len(recipients), media=media, require_ack=require_ack,
            network_id=network_id, user_ids=user_ids, media_kind=media_kind, allow_reply=allow_reply,
            signature=signature, ack_deadline_min=ack_deadline_min, ack_fine_units=ack_fine_units)
    return row, recipients


def list_broadcasts(conn, limit: int = 20, author_tg: int | None = None) -> list[dict]:
    """author_tg: only this person's broadcasts (trainers see their own)."""
    rows = conn.execute(
        """SELECT b.*, u.first_name, u.last_name,
                  (SELECT COUNT(*) FROM broadcast_deliveries d WHERE d.broadcast_id = b.id AND d.read_at IS NOT NULL) AS read,
                  (SELECT COUNT(DISTINCT r.user_id) FROM broadcast_replies r WHERE r.broadcast_id = b.id) AS replied,
                  (SELECT COUNT(*) FROM broadcast_deliveries d WHERE d.broadcast_id = b.id AND d.fined_at IS NOT NULL) AS fined,
                  p.id AS poll_id, p.status AS poll_status, p.deadline_at AS poll_deadline_at,
                  (SELECT COUNT(DISTINCT v.user_id) FROM poll_votes v WHERE v.poll_id = p.id) AS poll_voted
           FROM broadcasts b LEFT JOIN users u ON u.telegram_id = b.author_id
           LEFT JOIN polls p ON p.broadcast_id = b.id
           WHERE (? IS NULL OR b.author_id = ?) ORDER BY b.id DESC LIMIT ?""",
        (author_tg, author_tg, limit),
    )
    return [dict(r) for r in rows]


def broadcast_deliveries(conn, broadcast_id: int) -> list[dict]:
    return [{**dict(r), "name": full_name(dict(r))} for r in conn.execute(
        """SELECT d.*, u.first_name, u.last_name, u.username, u.telegram_id FROM broadcast_deliveries d
           JOIN users u ON u.id = d.user_id WHERE d.broadcast_id = ? ORDER BY d.read_at IS NOT NULL, u.first_name""",
        (broadcast_id,))]


def acknowledge(conn, broadcast_id: int, telegram_id: int) -> bool:
    """«Я ознакомился»: returns True the first time."""
    user = get_user_by_tg(conn, telegram_id)
    if user is None:
        return False
    cur = conn.execute("UPDATE broadcast_deliveries SET read_at = ? WHERE broadcast_id = ? AND user_id = ? AND read_at IS NULL",
                       (now_iso(), broadcast_id, user["id"]))
    return cur.rowcount == 1
