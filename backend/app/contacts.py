"""Контакты для связи (10.12, просьба заказчика): по каким номерам руководителю дозвониться до человека.

Зачем: чтобы узнать номер сотрудника, приходилось открывать его профиль в Telegram — а номер там виден, только
если человек сам добавил вас в контакты. Теперь человек указывает номера сам: «Профиль → Контакты для связи».

Как у профиля и реквизитов (ТЗ 28.10 §7): изменение — заявка. Руководитель звонит по номеру, убеждается, что это
тот человек, и подтверждает — номера появляются в «Команде» и в «Обзвоне»; до решения действуют прежние. Решают по
праву «contacts»: владелец и администраторы — всем, тренер и инструктор — своим людям. Номер обязателен: без
подтверждённого номера человек попадает в напоминание о заполнении, а в «Обзвоне» стоит в группе «Нет номера».
Первый номер — основной, по нему звонят первым; запасных — до четырёх (по основному не дозвонились — звонят по
запасному). «Неверный номер» в «Обзвоне» снимает номер, и человек получает просьбу указать актуальный."""

import json
import re
import sqlite3

from . import payouts
from . import permissions as perms
from . import services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso

KIND = "contacts"
MAX_CONTACTS = 5
MAX_LABEL = 40
PHONE_RE = re.compile(r"\+7\d{10}|\+[1-9]\d{7,14}")


def normalize(raw) -> str:
    """«8 900 123-45-67», «9001234567», «+7 900…» — один вид, +7…; номер другой страны остаётся с своим кодом."""
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    phone = "+" + digits
    if not PHONE_RE.fullmatch(phone):
        raise ServiceError("Телефон в формате +7 900 123-45-67", 422, "bad_phone")
    return phone


def pretty(phone: str) -> str:
    if re.fullmatch(r"\+7\d{10}", phone):
        return payouts.pretty_phone(phone)
    d = phone[1:]
    if len(d) in (12, 13):
        cut = 2 if len(d) == 12 else 3
        return f"+{d[:3]} {d[3:3 + cut]} {d[3 + cut:3 + cut + 3]}-{d[-4:-2]}-{d[-2:]}"
    return phone


def public(row: dict) -> dict:
    return {"id": row["id"], "phone": row["phone"], "pretty": pretty(row["phone"]), "label": row["label"],
            "primary": row["position"] == 0, "tel": f"tel:{row['phone']}"}


def listing(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return [public(dict(r)) for r in conn.execute(
        "SELECT * FROM user_contacts WHERE user_id = ? ORDER BY position, id", (user_id,))]


def map_of(conn: sqlite3.Connection, user_ids) -> dict[int, list[dict]]:
    """The contacts of many people in one query («Команда», «Обзвон»)."""
    ids = sorted(set(user_ids))
    if not ids:
        return {}
    out: dict[int, list[dict]] = {}
    for r in conn.execute(
            f"SELECT * FROM user_contacts WHERE user_id IN ({','.join('?' * len(ids))}) ORDER BY user_id, position, id",
            ids):
        out.setdefault(r["user_id"], []).append(public(dict(r)))
    return out


def has_any(conn: sqlite3.Connection, user_ids) -> set[int]:
    """Which of the people have at least one confirmed number."""
    ids = sorted(set(user_ids))
    if not ids:
        return set()
    return {r[0] for r in conn.execute(
        f"SELECT DISTINCT user_id FROM user_contacts WHERE user_id IN ({','.join('?' * len(ids))})", ids)}


def form(raw: dict) -> dict:
    """The form checked: 1–5 numbers, no repeats, the first is the main one; a label is optional."""
    items = (raw or {}).get("contacts")
    if not isinstance(items, list) or not items:
        raise ServiceError("Укажите хотя бы один номер телефона", 422, "required")
    if len(items) > MAX_CONTACTS:
        raise ServiceError(f"Не больше {MAX_CONTACTS} номеров", 422, "too_many")
    contacts, seen = [], set()
    for item in items:
        if isinstance(item, str):
            item = {"phone": item}
        if not isinstance(item, dict):
            raise ServiceError("Телефон в формате +7 900 123-45-67", 422, "bad_phone")
        phone = normalize(item.get("phone"))
        if phone in seen:
            raise ServiceError(f"Номер {pretty(phone)} указан дважды", 422, "duplicate_phone")
        seen.add(phone)
        label = " ".join(str(item.get("label") or "").split())[:MAX_LABEL] or None
        contacts.append({"phone": phone, "label": label})
    return {"contacts": contacts}


def current(conn: sqlite3.Connection, user_id: int) -> dict:
    return {"contacts": [{"phone": c["phone"], "label": c["label"]} for c in listing(conn, user_id)]}


def state(conn: sqlite3.Connection, user_id: int) -> dict:
    """complete / incomplete / pending / rejected — like the profile and the payment details."""
    from . import profiles

    last = profiles.request_of(conn, user_id, KIND)
    if last and last["status"] == "pending":
        status = "pending"
    elif last and last["status"] == "rejected":
        status = "rejected"
    else:
        row = conn.execute("SELECT 1 FROM user_contacts WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
        status = "complete" if row else "incomplete"
    return {"status": status, "reason": last["reason"] if last and last["status"] == "rejected" else None}


def view(conn: sqlite3.Connection, user: dict, seen: bool = False) -> dict:
    """The employee's contacts screen. 25.12 (ТЗ «Пешеходы» №16): `seen` — the person opened the form from the
    notification or the banner; their active replacement request flips «Отправлен» → «Ждёт номер» then."""
    from . import profiles

    if seen:
        open_replacement(conn, user)
    last = profiles.request_of(conn, user["id"], KIND)
    return {"contacts": listing(conn, user["id"]), "state": state(conn, user["id"]),
            "pending": profiles.public_request(conn, last) if last and last["status"] == "pending" else None,
            "rejected": profiles.public_request(conn, last) if last and last["status"] == "rejected" else None,
            "replacement": request_view(conn, active_replacement(conn, user["id"])),
            "max": MAX_CONTACTS}


def request_data(r: dict) -> tuple[dict, dict | None]:
    """The request's new and old numbers with the usual spelling — for the reviewer's card."""
    def with_pretty(text: str) -> dict:
        data = json.loads(text)
        return {**data, "contacts": [{**c, "pretty": pretty(c["phone"])} for c in data["contacts"]]}

    return with_pretty(r["data"]), with_pretty(r["old"]) if r["old"] else None


def _apply(conn: sqlite3.Connection, user_id: int, data: dict, actor_tg: int, method: str, key: str) -> None:
    old = [c["phone"] for c in listing(conn, user_id)]
    stamp = now_iso()
    conn.execute("DELETE FROM user_contacts WHERE user_id = ?", (user_id,))
    for i, c in enumerate(data["contacts"]):
        conn.execute("INSERT INTO user_contacts (user_id, phone, label, position, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                     (user_id, c["phone"], c["label"], i, stamp, actor_tg))
    log_event(conn, user_id=user_id, actor_id=actor_tg, event_type="CONTACTS_CHANGED", key=key,
              old={"contacts": old}, new={"contacts": [c["phone"] for c in data["contacts"]]}, description=method)
    from . import calllist

    calllist.clear_wrong(conn, user_id)  # номера обновились — «неверный номер» в «Обзвоне» больше не висит
    close_replacement(conn, user_id, actor_tg)  # 25.12 (№16): заявка на замену закрыта — номера подтверждены


# ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №16): запрос замены номера

REQUEST_TITLES = {"sent": "Отправлен", "waiting": "Ждёт номер", "done": "Выполнен", "cancelled": "Отменён"}
ACTIVE_REQUESTS = ("sent", "waiting")


def _target_of(conn: sqlite3.Connection, actor: dict, user_id: int) -> dict:
    """The person a manager asks — the scope of «Команды»/обзвона (perms.can по праву contacts, как _may_decide)."""
    target = svc.get_user(conn, user_id)
    if target is None:
        raise ServiceError("Пользователь не найден", 404, "not_found")
    if not perms.can(actor, KIND, target):
        raise ServiceError("Недостаточно прав", 403, "forbidden")
    return target


def active_replacement(conn: sqlite3.Connection, user_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM contact_requests WHERE user_id = ? AND status IN ('sent','waiting') "
                       "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
    return dict(row) if row else None


def request_view(conn: sqlite3.Connection, r: dict | None) -> dict | None:
    if r is None:
        return None
    by = svc.get_user_by_tg(conn, r.get("requested_by") or 0)
    return {"id": r["id"], "user_id": r["user_id"], "status": r["status"], "status_label": REQUEST_TITLES[r["status"]],
            "reason": r["reason"], "created_at": r["created_at"], "seen_at": r["seen_at"], "decided_at": r["decided_at"],
            "cancelled_at": r["cancelled_at"], "requested_by": svc.full_name(by) if by else None}


def replacement_history(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return [request_view(conn, dict(r)) for r in conn.execute(
        "SELECT * FROM contact_requests WHERE user_id = ? ORDER BY id DESC LIMIT 50", (user_id,))]


def create_replacement(conn: sqlite3.Connection, actor: dict, user_id: int, reason: str | None, key: str) -> tuple[dict, bool]:
    """«Запросить замену номера» из карточки человека: разрешена и когда номер есть, и когда его нет (§23);
    активная заявка одна — повтор 409 already_requested; сама не истекает."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            made = conn.execute("SELECT new_value FROM event_logs WHERE idempotency_key = ?", (key,)).fetchone()
            rid = (json.loads(made[0] or "{}") or {}).get("request") if made else None
            row = conn.execute("SELECT * FROM contact_requests WHERE id = ?", (rid,)).fetchone() if rid else None
            return (dict(row) if row else None), False
        actor = _fresh_actor(conn, actor)
        target = _target_of(conn, actor, user_id)
        if active_replacement(conn, user_id) is not None:
            raise ServiceError("Запрос на замену номера уже отправлен", 409, "already_requested")
        reason = " ".join((reason or "").split())[:200] or None
        cur = conn.execute(
            "INSERT INTO contact_requests (user_id, requested_by, status, reason, created_at) VALUES (?, ?, 'sent', ?, ?)",
            (user_id, actor["telegram_id"], reason, now_iso()))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="CONTACT_REPLACEMENT_REQUESTED",
                  key=key, new={"request": cur.lastrowid, "reason": reason})
        row = dict(conn.execute("SELECT * FROM contact_requests WHERE id = ?", (cur.lastrowid,)).fetchone())
    return row, True


def cancel_replacement(conn: sqlite3.Connection, actor: dict, request_id: int, key: str) -> tuple[dict, bool]:
    """«Отменить» — руководитель забирает свой запрос; решённая или отменённая остаётся как есть."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM contact_requests WHERE id = ?", (request_id,)).fetchone()
            return (dict(row) if row else {}), False
        actor = _fresh_actor(conn, actor)
        row = conn.execute("SELECT * FROM contact_requests WHERE id = ?", (request_id,)).fetchone()
        if row is None:
            raise ServiceError("Запрос не найден", 404, "not_found")
        _target_of(conn, actor, row["user_id"])
        if row["status"] not in ACTIVE_REQUESTS:
            return dict(row), False
        conn.execute("UPDATE contact_requests SET status = 'cancelled', cancelled_by = ?, cancelled_at = ? WHERE id = ?",
                     (actor["telegram_id"], now_iso(), request_id))
        log_event(conn, user_id=row["user_id"], actor_id=actor["telegram_id"], event_type="CONTACT_REPLACEMENT_CANCELLED",
                  key=key, new={"request": request_id})
        row = dict(conn.execute("SELECT * FROM contact_requests WHERE id = ?", (request_id,)).fetchone())
    return row, True


def open_replacement(conn: sqlite3.Connection, user: dict) -> None:
    """Сотрудник открыл «Контакты для связи» из уведомления или плашки: «Отправлен» → «Ждёт номер».
    Вызывается из /me/contacts (там транзакции нет — пометка одна строка, журнал идёт рядом)."""
    active = active_replacement(conn, user["id"])
    if active is None or active["status"] != "sent":
        return
    with transaction(conn):
        conn.execute("UPDATE contact_requests SET status = 'waiting', seen_at = ? WHERE id = ?", (now_iso(), active["id"]))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="CONTACT_REPLACEMENT_SEEN",
                  key=svc.new_key(), new={"request": active["id"]})


def close_replacement(conn: sqlite3.Connection, user_id: int, actor_tg: int) -> None:
    """Номера подтверждены (заявка сотрудника одобрена или руководитель вписал сам) — активная заявка
    закрывается сама («Выполнен»). Вызывается внутри транзакции _apply."""
    active = active_replacement(conn, user_id)
    if active is None:
        return
    conn.execute("UPDATE contact_requests SET status = 'done', decided_at = ? WHERE id = ?", (now_iso(), active["id"]))
    log_event(conn, user_id=user_id, actor_id=actor_tg, event_type="CONTACT_REPLACEMENT_DONE",
              key=svc.new_key(), new={"request": active["id"]})


def submit(conn: sqlite3.Connection, user: dict, raw: dict, key: str) -> tuple[dict, bool]:
    from . import profiles

    data = form(raw)
    if data == current(conn, user["id"]):
        raise ServiceError("Изменений нет", 422, "no_changes")
    return profiles._request(conn, user, KIND, data, current(conn, user["id"]), key)


def admin_save(conn: sqlite3.Connection, actor: dict, user_id: int, raw: dict, key: str) -> dict:
    """A manager with the right writes the numbers at once (learned by phone, a typo fixed) — the person's
    waiting or rejected request is settled by that."""
    data = form(raw)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return state(conn, user_id)
        actor = _fresh_actor(conn, actor)
        target = svc.get_user(conn, user_id)
        if target is None:
            raise ServiceError("Пользователь не найден", 404, "not_found")
        if not perms.can(actor, KIND, target):
            raise ServiceError("Номера сотрудников правят владелец, администраторы, тренер и инструктор", 403, "forbidden")
        conn.execute("UPDATE profile_requests SET status = 'stale', decided_at = ? WHERE user_id = ? AND kind = ? "
                     "AND status IN ('pending','rejected')", (now_iso(), user_id, KIND))
        _apply(conn, user_id, data, actor["telegram_id"], "изменено руководителем", key)
    return state(conn, user_id)


def remove(conn: sqlite3.Connection, actor: dict, user_id: int, contact_id: int, reason: str, key: str) -> dict | None:
    """One number off (обзвон: «Неверный номер»). Returns the removed contact, None — the key was already seen."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return None
        return _remove(conn, actor, user_id, contact_id, reason, key)


def _remove(conn: sqlite3.Connection, actor: dict, user_id: int, contact_id: int, reason: str, key: str) -> dict:
    """Inside a transaction (the call list marks the result and takes the number off in one)."""
    actor = _fresh_actor(conn, actor)
    target = svc.get_user(conn, user_id)
    if target is None:
        raise ServiceError("Пользователь не найден", 404, "not_found")
    if not perms.can(actor, KIND, target):
        raise ServiceError("Номер удаляет владелец, администратор, тренер или инструктор", 403, "forbidden")
    row = conn.execute("SELECT * FROM user_contacts WHERE id = ? AND user_id = ?", (contact_id, user_id)).fetchone()
    if row is None:
        raise ServiceError("Номер не найден", 404, "not_found")
    conn.execute("DELETE FROM user_contacts WHERE id = ?", (contact_id,))
    log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="CONTACT_REMOVED", key=key,
              old={"contacts": [row["phone"]]}, description=reason)
    for i, r in enumerate(conn.execute("SELECT id FROM user_contacts WHERE user_id = ? ORDER BY position, id",
                                       (user_id,)).fetchall()):  # the first of the rest becomes the main one
        conn.execute("UPDATE user_contacts SET position = ? WHERE id = ?", (i, r["id"]))
    return public(dict(row))
