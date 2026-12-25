"""Recruiting and onboarding (the customer's module 3).

    referral link (t.me/<bot>?start=ref_<token>, see invites.py — it changes every hour; the chat with the bot
    opens first, so the bot can write; startapp=ref_<token> straight into the Mini App still counts)
      → the questionnaire in the Mini App (an application, status `new`)
      → staff assign a training: date, time, place, trainer (`scheduled`); the candidate confirms with a button;
        reminders the evening before and in the morning
      → «Начать стажировку»: access to the app as a trainee (`internship`); their shifts are training ones —
        in the schedule and the raspred as «стажёр»; only the first `internship_units` pieces of theirs are
        the internship, everything above pays as usual
      → the goal counts what was PAID to the trainee by the payouts (18.11): a payout's units advance the
        goal and reaching it closes the internship by itself (the trainee is a regular employee from now on);
        staff may still check it by hand (may count fewer, e.g. 15 of 20) and give the referrer a bonus
      → `second_stage_units` work units after the internship → the second check and bonus.
    Any step: «Отказать» (optional reason; the account is closed — the bot stays silent), «Связаться
    напрямую» (a manager's @username; the candidate answers «Я написал» / «Не могу написать первым»),
    and from «Отклонено» — «Вернуть в резерв»: the candidate fills the questionnaire again.
Nothing is deleted: a returned application stays in the history (`returned`), the new one is a new row.
"""

import json
import sqlite3
from datetime import date, datetime, time, timedelta

from . import app_settings, finance, invites, networks, rating
from . import permissions as perms
from . import services as svc
from .db import transaction
from .services import ACTIVE, ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import msk_datetime, now_iso, now_local

OPEN = ("new", "scheduled")              # waiting for staff
# «Ожидают рассмотрения», «На обучении», «Стажировка», «Завершённые» (the second stage is tracked there), «Отклонённые»
TABS = {"new": ("new",), "scheduled": ("scheduled",), "internship": ("internship",), "done": ("done",),
        "rejected": ("rejected",)}
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MAX_TEXT = 100
# 18.12 (ТЗ онбординга §7): «Предыдущий опыт работы» — one of four answers; the sphere is asked without people,
# the directions (the settings' list `experience_directions`) — with people; the duration is optional
EXP_KINDS = ("none", "no_people", "people", "both")
EXP_TITLES = {"none": "Не работал", "no_people": "Работал без общения с людьми", "people": "Работал с людьми",
              "both": "Работал и с людьми, и без"}
EXP_MAX = 60
# the questionnaire's fields as the Mini App sends them (the candidate's «Обновить анкету» is prefilled from them)
FORM_FIELDS = ("full_name", "age", "metro", "min_days", "communication", "exp_kind", "exp_sphere", "exp_duration")


def directions(conn: sqlite3.Connection) -> list[str]:
    return app_settings.get_all(conn)["experience_directions"]


# ---------------------------------------------------------------- referral links
# Links are managed by invites.py (ТЗ 27.10 §8–9): a token that changes every hour; users.ref_code is history.


# ---------------------------------------------------------------- the questionnaire


def get(conn: sqlite3.Connection, app_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    return dict(row) if row else None


def current(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """The person's application in work (not one returned to the reserve)."""
    row = conn.execute("SELECT * FROM applications WHERE user_id = ? AND status != 'returned' ORDER BY id DESC LIMIT 1",
                       (user_id,)).fetchone()
    return dict(row) if row else None


def open_internship(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """The person's application while it is an internship (18.11: payouts advance its goal)."""
    row = conn.execute("SELECT * FROM applications WHERE user_id = ? AND status = 'internship' ORDER BY id DESC LIMIT 1",
                       (user_id,)).fetchone()
    return dict(row) if row else None


def _text(value, what: str, limit: int = MAX_TEXT) -> str:
    value = " ".join(str(value or "").split())[:limit]
    if not value:
        raise ServiceError(f"Заполните поле «{what}»", 422, "required")
    return value


def _int(value, lo: int, hi: int, message: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise ServiceError(message, 422, "bad_value")
    return value


def _experience(form: dict, conn: sqlite3.Connection, required: bool) -> dict:
    """18.12: «Предыдущий опыт работы», checked by the answer: the sphere — for «без общения» and «оба», the
    directions from the settings' list — for «с людьми» and «оба». A new questionnaire may come without the block
    (a client opened before the update) — then it is stored empty and shown as «не заполнено»; the update
    (the candidate rewrites the questionnaire) must have it — that is what the update is for."""
    kind = form.get("exp_kind") or None
    if kind is None and not required:
        return {"exp_kind": None, "exp_sphere": None, "exp_people": None, "exp_duration": None}
    if kind is None:
        raise ServiceError("Выберите вариант опыта работы", 422, "exp_required")
    if kind not in EXP_KINDS:
        raise ServiceError("Неизвестный вариант опыта работы", 422, "bad_exp")
    sphere = " ".join(str(form.get("exp_sphere") or "").split())[:EXP_MAX]
    if kind in ("no_people", "both") and not sphere:
        raise ServiceError("Напишите сферу или место работы", 422, "exp_sphere_required")
    picked = form.get("exp_people") or []
    if not isinstance(picked, list) or any(not isinstance(p, str) for p in picked):
        raise ServiceError("Выберите направления из списка", 422, "exp_people_required")
    picked = sorted(set(picked))
    if kind in ("people", "both"):
        if not picked:
            raise ServiceError("Выберите хотя бы одно направление", 422, "exp_people_required")
        if any(p not in directions(conn) for p in picked):  # the list was edited while the form was open
            raise ServiceError("Список направлений изменился — обновите экран и выберите заново", 422, "exp_people_unknown")
    else:
        picked = []  # what was typed for another answer is not kept
    duration = " ".join(str(form.get("exp_duration") or "").split())[:EXP_MAX]
    return {"exp_kind": kind, "exp_sphere": sphere if kind in ("no_people", "both") else None,
            "exp_people": json.dumps(picked, ensure_ascii=False) if picked else None,
            "exp_duration": (duration or None) if kind != "none" else None}


def _questionnaire(form: dict, conn: sqlite3.Connection, required_experience: bool = False) -> dict:
    """The questionnaire's fields, checked and normalised — the same for a new one and for the update."""
    full_name = _text(form.get("full_name"), "ФИО")
    if len(full_name.split()) < 2:
        raise ServiceError("Укажите фамилию и имя", 422, "bad_name")
    fields = {
        "full_name": full_name,
        "age": _int(form.get("age"), 14, 80, "Возраст — от 14 до 80 лет"),
        "metro": _text(form.get("metro"), "Ближайшая станция метро", 60),
        "min_days": _int(form.get("min_days"), 1, 7, "Дней в неделю — от 1 до 7"),
    }
    days = form.get("training_days") or []
    if not isinstance(days, list) or not days or any(isinstance(d, bool) or not isinstance(d, int) or not 0 <= d <= 6 for d in days):
        raise ServiceError("Выберите удобные дни для обучения", 422, "days_required")
    return {
        **fields,
        "training_days": json.dumps(sorted(set(days))),
        "communication": _int(form.get("communication"), 1, 10, "Оценка навыков — от 1 до 10"),
        **_experience(form, conn, required_experience),
    }


def submit(conn: sqlite3.Connection, tg: dict, form: dict, start_param: str | None = None) -> tuple[dict, dict]:
    """The questionnaire. tg — the Telegram user from the signed initData. Returns (user, application)."""
    fields = _questionnaire(form, conn)
    full_name, parts = fields["full_name"], fields["full_name"].split()
    priority = form.get("priority") is True  # the questionnaire's last toggle: «назначат в первую очередь»
    if form.get("consent") is not True or form.get("truthful") is not True:
        raise ServiceError("Нужны согласие на обработку данных и подтверждение достоверности", 422, "consent_required")
    if start_param:  # startapp=ref_<token> straight into the Mini App: the same server check as /start
        link, st = invites.resolve(conn, start_param)
        if link is not None and link["kind"] == "ref" and st == "active":
            invites.use(conn, tg["id"], link)
    with transaction(conn):
        user = svc.get_user_by_tg(conn, tg["id"])
        if user is not None:
            if user["status"] == "approved":
                raise ServiceError("Вы уже в команде — откройте график", 409, "already_member")
            if user["status"] == "rejected":
                raise ServiceError("Заявка отклонена", 403, "rejected")
            active = current(conn, user["id"])
            if active and active["status"] in OPEN:
                raise ServiceError("Анкета уже отправлена — ждите сообщения от бота", 409, "already_sent")
        ref = invites.referred(conn, tg["id"])
        if ref is not None and ref["telegram_id"] == tg["id"]:
            ref = None
        if user is None and ref is None:  # ТЗ 27.10 §5: the questionnaire only by an employee's live link
            raise ServiceError(invites.STALE, 403, "no_invite")
        last, first = parts[0], " ".join(parts[1:])
        if user is None:
            cur = conn.execute("""INSERT INTO users (telegram_id, username, first_name, last_name, created_at, referrer_id)
                                  VALUES (?, ?, ?, ?, ?, ?)""",
                               (tg["id"], tg.get("username"), first[:100], last[:100], now_iso(), ref["id"] if ref else None))
            user_id = cur.lastrowid
        else:
            user_id = user["id"]
            conn.execute("UPDATE users SET first_name = ?, last_name = ?, referrer_id = COALESCE(referrer_id, ?) WHERE id = ?",
                         (first[:100], last[:100], ref["id"] if ref else None, user_id))
        invites.mark_registered(conn, tg["id"], user_id)
        referrer_id = conn.execute("SELECT referrer_id FROM users WHERE id = ?", (user_id,)).fetchone()[0]
        stamp = svc.now_iso()  # svc's clock: the waiting indicator compares against it (tests patch both together)
        cur = conn.execute(
            """INSERT INTO applications (user_id, full_name, age, metro, min_days, training_days, communication,
                                         exp_kind, exp_sphere, exp_people, exp_duration,
                                         referrer_id, consent_at, created_at, updated_at, priority, priority_at, priority_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, full_name, fields["age"], fields["metro"], fields["min_days"], fields["training_days"],
             fields["communication"], fields["exp_kind"], fields["exp_sphere"], fields["exp_people"], fields["exp_duration"],
             referrer_id, stamp, stamp, stamp, int(priority), stamp if priority else None, "candidate" if priority else None))
        log_event(conn, user_id=user_id, actor_id=tg["id"], event_type="APPLICATION_SUBMITTED", key=svc.new_key(),
                  new={"application": cur.lastrowid, "referrer": referrer_id})
    return svc.get_user(conn, user_id), get(conn, cur.lastrowid)


# ---------------------------------------------------------------- progress (internship and the second stage)


def units(conn: sqlite3.Connection, user_id: int, training: bool, since: str | None = None) -> tuple[int, int]:
    """(approved, under review) pieces: training shifts, or work shifts after `since`."""
    row = conn.execute(
        f"""SELECT COALESCE(SUM(CASE WHEN report_state = 'approved' THEN fact_volume END), 0),
                   COALESCE(SUM(CASE WHEN report_state = 'pending_review' THEN fact_volume END), 0)
            FROM shifts WHERE user_id = ? AND status IN {ACTIVE} AND fact_volume IS NOT NULL AND training = ?
            AND (? IS NULL OR shift_date >= ?)""",
        (user_id, int(training), since[:10] if since else None, since[:10] if since else None)).fetchone()
    return row[0], row[1]


def progress(conn: sqlite3.Connection, app: dict, user: dict | None = None) -> dict | None:
    """What the trainee, the referrer and staff see: the internship, then the work units for the second bonus.
    18.11: the internship's goal counts what was PAID (payout_items.internship_units + the owner's manual
    correction); before the first payout it shows the approved fact, like it always did."""
    if app["status"] not in ("internship", "done"):
        return None
    user = user or svc.get_user(conn, app["user_id"])
    cfg = app_settings.get_all(conn)
    if app["status"] == "internship":
        fact, pending = units(conn, user["id"], True)
        target = cfg["internship_units"]
        paid = paid_total(conn, app)
        # 12.12 (правило владельца): стажировка считается ОПЛАЧЕННЫМИ штуками, не отчётом — «20 из 20
        # по отчётам» не в счёт; выплата на 15 штук показывает 15 из 20. Сделанное — справка (fact).
        return {"stage": 1, "units": paid, "paid": paid, "fact": fact, "pending": pending, "target": target,
                "review": paid >= target}
    done, pending = units(conn, user["id"], False, user.get("trainee_done_at"))
    target = cfg["second_stage_units"]
    return {"stage": 2, "units": done, "pending": pending, "target": target,
            "review": done >= target and not app["stage2_at"], "finished": bool(app["stage2_at"])}


def paid_total(conn: sqlite3.Connection, app: dict) -> float:
    """How much of the internship's goal is already paid: the live payout items' contributions plus the
    owner's manual correction (applications.internship_manual_units)."""
    items = conn.execute(
        """SELECT COALESCE(SUM(i.internship_units), 0) FROM payout_items i WHERE i.user_id = ? AND i.voided = 0
           AND i.internship_units IS NOT NULL""", (app["user_id"],)).fetchone()[0]
    return round(items + (app.get("internship_manual_units") or 0), 2)


def internship_target(conn: sqlite3.Connection) -> int:
    return app_settings.get_all(conn)["internship_units"]


def internship_take(conn: sqlite3.Connection, app: dict, units: float) -> float:
    """How much of this payout's units goes to the goal: as much as is still missing (never above the target)."""
    if units <= 0:
        return 0.0
    left = max(0.0, internship_target(conn) - paid_total(conn, app))
    return round(min(units, left), 2)


def shift_is_training(conn: sqlite3.Connection, user: dict) -> bool:
    """18.11: a trainee's shift is a training one while their approved training pieces are still below the
    goal — everything above the first `internship_units` pieces pays as usual."""
    if not is_trainee(user):
        return False
    done = conn.execute(
        f"""SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE user_id = ? AND training = 1
            AND fact_volume IS NOT NULL AND status IN {ACTIVE}""", (user["id"],)).fetchone()[0]
    return done < internship_target(conn)


def close_internship(conn: sqlite3.Connection, actor: dict, app_id: int, batch_id: int | None = None) -> dict:
    """Plain writes, the caller owns the transaction: «Принять в команду» by itself — the goal is paid up
    (a payout reached it) or the owner counted it by hand. The referrer's bonus stays staff's decision."""
    app = get(conn, app_id)
    user = svc.get_user(conn, app["user_id"])
    counted = paid_total(conn, {**app, "internship_manual_units": app.get("internship_manual_units") or 0})
    conn.execute("UPDATE applications SET status = 'done', stage1_counted = ?, stage1_at = ?, version = version + 1 "
                 "WHERE id = ?", (round(counted), now_iso(), app_id))
    conn.execute("UPDATE users SET trainee_done_at = ? WHERE id = ?", (now_iso(), user["id"]))
    log_event(conn, user_id=user["id"], actor_id=actor["telegram_id"], event_type="INTERNSHIP_AUTO_CLOSED",
              key=svc.new_key(), new={"application": app_id, "counted": round(counted)},
              description=f"закрыта выплатой №{batch_id}" if batch_id else "закрыта вручную по выплатам")
    return get(conn, app_id)


def set_internship_units(conn: sqlite3.Connection, actor: dict, app_id: int, value: int, key: str) -> tuple[dict, bool]:
    """18.11: the owner corrects the goal's paid counter by hand (the card of the internship). Reaching the
    target closes the internship; an auto-closed one returns to «Стажировка» if the value drops below."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id), False
        actor, app = _load(conn, actor, app_id, "training_confirm")
        user = svc.get_user(conn, app["user_id"])
        if app["status"] not in ("internship", "done") or app["stage2_at"] or user is None:
            raise ServiceError("Корректировать можно идущую стажировку", 409, "bad_status")
        target = internship_target(conn)
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= target:
            raise ServiceError(f"Значение — от 0 до {target}", 422, "bad_units")
        items = conn.execute(
            "SELECT COALESCE(SUM(internship_units), 0) FROM payout_items WHERE user_id = ? AND voided = 0",
            (user["id"],)).fetchone()[0]
        old_paid = paid_total(conn, app)
        conn.execute("UPDATE applications SET internship_manual_units = ? WHERE id = ?",
                     (round(value - items, 2), app_id))
        closed = False
        if value >= target and app["status"] == "internship":
            close_internship(conn, actor, app_id)
            closed = True
        elif value < target and app["status"] == "done" and app["stage1_at"]:
            last = conn.execute(
                """SELECT event_type FROM event_logs WHERE user_id = ? AND user_id != 0
                   AND event_type IN ('INTERNSHIP_AUTO_CLOSED', 'REFERRAL_STAGE1_CONFIRMED') ORDER BY id DESC LIMIT 1""",
                (user["id"],)).fetchone()
            if last and last["event_type"] == "INTERNSHIP_AUTO_CLOSED":  # a staff-checked one stays done
                conn.execute("UPDATE applications SET status = 'internship', stage1_counted = NULL, stage1_at = NULL, "
                             "version = version + 1 WHERE id = ?", (app_id,))
                conn.execute("UPDATE users SET trainee_done_at = NULL WHERE id = ?", (user["id"],))
        log_event(conn, user_id=user["id"], actor_id=actor["telegram_id"], event_type="INTERNSHIP_UNITS_SET", key=key,
                  old={"paid": old_paid}, new={"paid": value})
    return get(conn, app_id), closed


# ---------------------------------------------------------------- views


def set_hidden(conn: sqlite3.Connection, actor: dict, app_id: int, on: bool, key: str) -> dict | None:
    """19.11: «Скрыть» on a finished card — it leaves «Завершённые» (and the tab count) and sits under «Скрытые»,
    «Вернуть» brings it back. Nothing else changes: the person stays in the team as they are."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id)
        actor, app = _load(conn, actor, app_id)
        if app["status"] != "done":
            raise ServiceError("Скрывать можно только завершённые анкеты", 409, "bad_status")
        conn.execute("UPDATE applications SET hidden_at = ?, hidden_by = ? WHERE id = ?",
                     (now_iso() if on else None, actor["id"] if on else None, app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_HIDDEN",
                  key=key, old={"hidden": bool(app["hidden_at"])}, new={"hidden": bool(on)})
    return get(conn, app_id)


# ---------------------------------------------------------------- archive (25.12, ТЗ «Пешеходы» №3)
# The owner's decision (ТЗ §23 п. 6): a stale questionnaire is archived, never deleted — the bonuses of the
# referrer, the training tree and the payouts stay whole. The account and its money are not touched.

ARCHIVE_NEW_AFTER_DAYS = 30  # a «new» questionnaire may be archived only after this many days without a decision


def archive(conn: sqlite3.Connection, actor: dict, app_id: int, reason: str | None, key: str) -> dict:
    """«В архив»: rejected, returned, done, a «new» one stuck for 30 days; a «scheduled» one — with its pending
    requests closed (training_requests → stale) and its still-unanswered wave invitations falling out of the
    onboarding (as with a refusal). An internship is never archived, an invitation already answered «Я могу» on an
    open wave blocks it (409 has_active) — the choice for the date is still going. The reason is required."""
    from . import templates

    reason = templates.require_reason(reason, "Укажите причину архивирования")
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id)
        actor, app = _load(conn, actor, app_id)
        if app["archived_at"]:
            raise ServiceError("Анкета уже в архиве", 409, "bad_status")
        if app["status"] == "internship":
            raise ServiceError("Идущую стажировку архивировать нельзя", 409, "bad_status")
        if app["status"] == "new":
            stuck = (now_local() - datetime.fromisoformat(app["created_at"])).total_seconds() / 86400
            if stuck < ARCHIVE_NEW_AFTER_DAYS:
                raise ServiceError("Новую анкету можно архивировать, только если она ждёт решения дольше 30 дней",
                                   409, "bad_status")
        if app["status"] == "scheduled":
            blocked = conn.execute("""SELECT 1 FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id
                                      WHERE i.application_id = ? AND i.status IN ('can', 'selected')
                                        AND w.status = 'sent'""", (app_id,)).fetchone()
            if blocked:
                raise ServiceError("У кандидата живое приглашение с ответом «Я могу» — сначала сформируйте список "
                                   "или отмените обучение", 409, "has_active")
            stamp = now_iso()
            conn.execute("UPDATE training_requests SET status = 'stale', decided_at = ? "
                         "WHERE application_id = ? AND status = 'pending'", (stamp, app_id))
        conn.execute("UPDATE applications SET archived_at = ?, archived_by = ?, archive_reason = ? WHERE id = ?",
                     (now_iso(), actor["id"], reason, app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_ARCHIVED",
                  key=key, new={"application": app_id, "status": app["status"]}, description=reason)
    return get(conn, app_id)


def restore(conn: sqlite3.Connection, actor: dict, app_id: int, key: str) -> dict:
    """«Вернуть из архива»: the questionnaire comes back to its own list, the history stays as it was."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id)
        actor, app = _load(conn, actor, app_id)
        if not app["archived_at"]:
            raise ServiceError("Анкеты нет в архиве", 409, "bad_status")
        conn.execute("UPDATE applications SET archived_at = NULL, archived_by = NULL, archive_reason = NULL WHERE id = ?",
                     (app_id,))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_RESTORED",
                  key=key, new={"application": app_id, "status": app["status"]})
    return get(conn, app_id)


def _days(app: dict) -> list[int]:
    return json.loads(app["training_days"] or "[]")


def _exp_people(app: dict) -> list[str]:
    try:
        picked = json.loads(app.get("exp_people") or "[]")
    except ValueError:
        picked = []
    return [p for p in picked if isinstance(p, str)] if isinstance(picked, list) else []


def experience_text(app: dict) -> str | None:
    """«Не работал» / «Работал с людьми: Продажи, Промоутер» / «Работал и с людьми, и без: Продажи; кофейня» — with
    the duration when it was given; None when the block was never filled (questionnaires older than 18.12)."""
    kind = app.get("exp_kind")
    if kind not in EXP_KINDS:
        return None
    parts = []
    people = _exp_people(app)
    if kind in ("people", "both") and people:
        parts.append(", ".join(people))
    if kind in ("no_people", "both") and app.get("exp_sphere"):
        parts.append(("без людей: " if kind == "both" else "") + app["exp_sphere"])
    text = EXP_TITLES[kind] + (f" — {', '.join(parts)}" if parts else "")
    return text + (f" · {app['exp_duration']}" if app.get("exp_duration") else "")


def form_of(app: dict) -> dict:
    """18.12: the questionnaire as the Mini App's form — «Обновить анкету» opens with these values."""
    return {**{k: app.get(k) for k in FORM_FIELDS}, "training_days": _days(app), "exp_people": _exp_people(app)}


def update(conn: sqlite3.Connection, tg: dict, form: dict, application_id: int | None = None) -> dict:
    """18.12 (ТЗ онбординга §8): the candidate rewrites their questionnaire — the same application row, never a
    new one. The block «Предыдущий опыт работы» must be filled here. The status, the training assignment and the
    priority mark stay as they are; what changed goes to the journal (APPLICATION_UPDATED)."""
    fields = _questionnaire(form, conn, required_experience=True)
    if form.get("consent") is not True or form.get("truthful") is not True:  # the consent is given again
        raise ServiceError("Нужны согласие на обработку данных и подтверждение достоверности", 422, "consent_required")
    with transaction(conn):
        user = svc.get_user_by_tg(conn, tg["id"])
        app = current(conn, user["id"]) if user else None
        if app is None or (application_id is not None and app["id"] != application_id):
            raise ServiceError("Анкета не найдена — обновите экран", 404, "not_found")
        if user["status"] == "approved" or app["status"] not in OPEN:
            raise ServiceError("Изменить анкету можно, пока вы кандидат", 409, "bad_status")
        old = {k: app.get(k) for k in fields}
        changed = {k: v for k, v in fields.items() if old[k] != v}
        conn.execute(
            """UPDATE applications SET full_name = ?, age = ?, metro = ?, min_days = ?, training_days = ?, communication = ?,
                                    exp_kind = ?, exp_sphere = ?, exp_people = ?, exp_duration = ?, updated_at = ?
               WHERE id = ?""",
            (*fields.values(), svc.now_iso(), app["id"]))
        refreshed = app.get("refresh_state") == "pending"
        if refreshed:  # ТЗ онбординга §8: the answer to the request — the questionnaire is actualized
            conn.execute("UPDATE applications SET refresh_state = 'done', refreshed_at = ? WHERE id = ?",
                         (svc.now_iso(), app["id"]))
            # 25.12 (ТЗ «Пешеходы» №8): the cycle is closed — «обновил анкету»; a new request opens a new row
            conn.execute("UPDATE refresh_history SET outcome = 'refreshed', closed_at = ? "
                         "WHERE application_id = ? AND outcome IS NULL", (svc.now_iso(), app["id"]))
        if "full_name" in changed:  # the account's name follows the questionnaire, as on the first send
            name = fields["full_name"].split()
            conn.execute("UPDATE users SET first_name = ?, last_name = ? WHERE id = ?",
                         (" ".join(name[1:])[:100], name[0][:100], user["id"]))
        log_event(conn, user_id=user["id"], actor_id=tg["id"], event_type="APPLICATION_UPDATED", key=svc.new_key(),
                  old=old, new=changed,
                  description="анкета актуализирована по просьбе" if refreshed
                  else "анкета обновлена кандидатом" if changed else "анкета сохранена без изменений")
    return get(conn, app["id"])


# ---------------------------------------------------------------- актуализация анкет (ТЗ онбординга §8–9)
# Active candidates whose questionnaire has no «Предыдущий опыт работы» get a message with two buttons: «Обновить
# анкету» (the same application, the saved values put in) and «Отказаться». The answer has its time control: a
# reminder after reply_reminder_hours, «Просрочено» after reply_overdue_hours; nothing is deleted or decided by itself.


def refresh_pool(conn: sqlite3.Connection) -> list[dict]:
    """Whom the request can still go to: active candidates without the experience block who were not asked yet."""
    rows = conn.execute("""SELECT a.* FROM applications a JOIN users u ON u.id = a.user_id
                           WHERE a.status IN ('new', 'scheduled') AND a.hidden_at IS NULL AND a.exp_kind IS NULL
                             AND a.refresh_state IS NULL AND a.archived_at IS NULL AND u.account_state = 'active'
                           ORDER BY a.id DESC LIMIT 300""")
    return [dict(r) for r in rows]


def refresh_listing(conn: sqlite3.Connection) -> list[dict]:
    """Those asked — the latest request first."""
    rows = conn.execute("""SELECT * FROM applications WHERE refresh_state IS NOT NULL AND archived_at IS NULL
                           ORDER BY refresh_sent_at DESC, id DESC LIMIT 300""")
    return [dict(r) for r in rows]


def refresh_counts(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, int]:
    """pool — can still be asked; pending — wait for the answer; overdue — of them those past the time limit;
    done — updated the questionnaire; declined — refused the onboarding; undelivered — of the pending those
    Telegram could not be written to (25.12, ТЗ «Пешеходы» №3).
    25.12 (хотфикс по слову владельца): «Просрочено» — только чей срок наступил. Срок есть и у тех, кому только что
    напомнили вручную (он переносится вперёд), — они ждут ответа, а не просрочены."""
    stamp = (now or now_local()).isoformat(timespec="seconds")
    out = {"pool": len(refresh_pool(conn)), "pending": 0, "overdue": 0, "done": 0, "declined": 0, "undelivered": 0}
    for state, overdue_at, n in conn.execute("""SELECT refresh_state, refresh_overdue_at, COUNT(*)
                                                FROM applications WHERE refresh_state IS NOT NULL
                                                  AND archived_at IS NULL GROUP BY 1, 2"""):
        late = state == "pending" and bool(overdue_at) and overdue_at <= stamp
        out["overdue" if late else state] += n
    out["undelivered"] = conn.execute(
        "SELECT COUNT(*) FROM applications WHERE refresh_state = 'pending' AND archived_at IS NULL AND refresh_delivered = 0"
    ).fetchone()[0]
    return out


def refresh_history_of(conn: sqlite3.Connection, app_id: int) -> list[dict]:
    """The past cycles of actualization (25.12, ТЗ «Пешеходы» №8): one row per request, the finished ones."""
    return [dict(r) for r in conn.execute(
        """SELECT sent_at, delivered, reminded_at, remind_count, overdue_at, outcome, closed_at
           FROM refresh_history WHERE application_id = ? AND outcome IS NOT NULL ORDER BY id DESC""", (app_id,))]


def refresh_view(conn: sqlite3.Connection, app: dict, now: datetime | None = None) -> dict | None:
    """The request as the staff and the candidate see it: when it went, how long ago, the reminders (how many,
    when the last one went — the repeats keep coming every reply_reminder_hours), the overdue mark, the date of
    the last actual actualization (the reminders never move it) and the past cycles. None — not asked."""
    if not app["refresh_state"]:
        return None
    sent = datetime.fromisoformat(app["refresh_sent_at"])
    now = now or now_local()
    hours = max(0.0, (now - sent).total_seconds() / 3600)
    # «Просрочено» is the stored deadline that has come (each reminder pushes it forward); an updated questionnaire
    # is «done» whatever came before
    overdue_at = app["refresh_overdue_at"] if app["refresh_state"] == "pending" else None
    if overdue_at and overdue_at > now.isoformat(timespec="seconds"):  # the timer was pushed, the deadline is ahead
        overdue_at = None
    overdue_hours = max(0.0, (now - datetime.fromisoformat(overdue_at)).total_seconds() / 3600) if overdue_at else None
    return {
        "state": "overdue" if overdue_at else app["refresh_state"], "sent_at": app["refresh_sent_at"],
        "sent_text": msk_datetime(app["refresh_sent_at"]), "hours": round(hours, 2), "wait": wait_text(hours),
        "delivered": app["refresh_delivered"],  # 1 / 0 / NULL — not attempted yet (25.12, ТЗ «Пешеходы» №3)
        "reminded": bool(app["refresh_reminded_at"]), "reminded_at": app["refresh_reminded_at"],
        "remind_count": app["refresh_remind_count"],
        "overdue_at": overdue_at, "overdue_text": msk_datetime(overdue_at) if overdue_at else None,
        "overdue_hours": round(overdue_hours, 2) if overdue_hours is not None else None,
        "overdue_wait": wait_text(overdue_hours) if overdue_hours is not None else None,
        "refreshed_at": app["refreshed_at"],
        "refreshed_text": msk_datetime(app["refreshed_at"]) if app["refreshed_at"] else None,
        "history": [{**h, "sent_text": msk_datetime(h["sent_at"]),
                     "refreshed_text": msk_datetime(h["closed_at"]) if h["closed_at"] else None}
                    for h in refresh_history_of(conn, app["id"])],
    }


def _open_cycle(conn: sqlite3.Connection, app_id: int) -> dict | None:
    """The current actualization cycle's row (a new request opens a new one; the answer closes it)."""
    row = conn.execute("SELECT * FROM refresh_history WHERE application_id = ? AND outcome IS NULL "
                       "ORDER BY id DESC LIMIT 1", (app_id,)).fetchone()
    return dict(row) if row else None


def refresh_delivered_mark(conn: sqlite3.Connection, app_id: int, delivered: bool) -> None:
    """What Telegram said about the send (25.12, ТЗ «Пешеходы» №3): on the application and on the open cycle's row.
    A reminder's result overwrites the previous mark — the last attempt wins. Plain writes, the caller owns the
    transaction (a pending one) or calls it outside one."""
    with transaction(conn):
        conn.execute("UPDATE applications SET refresh_delivered = ? WHERE id = ?", (int(bool(delivered)), app_id))
        conn.execute("UPDATE refresh_history SET delivered = ? WHERE application_id = ? AND outcome IS NULL",
                     (int(bool(delivered)), app_id))


def send_refresh(conn: sqlite3.Connection, actor: dict, ids: list[int] | None, key: str) -> tuple[list[dict], dict]:
    """«Разослать просьбу обновить» — to everyone who can still be asked, or to the chosen ones of them. The
    applications are marked at once (the time count starts), the API sends the messages. Returns whom to message
    and the counters. Nobody is asked twice: the message and the reminder have already left."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return [], refresh_counts(conn)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "registrations"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        pool = refresh_pool(conn)
        chosen = pool if ids is None else [a for a in pool if a["id"] in set(ids)]
        if ids is not None and len(chosen) != len(set(ids)):
            raise ServiceError("Часть анкет уже не ждёт актуализации — обновите экран", 409, "not_asked")
        if not chosen:
            raise ServiceError("Некому отправлять: у всех активных кандидатов опыт работы заполнен или просьба уже отправлена",
                               409, "nobody")
        stamp = now_iso()
        conn.execute(f"""UPDATE applications SET refresh_state = 'pending', refresh_sent_at = ?, refresh_reminded_at = NULL,
                           refresh_overdue_at = NULL, refresh_remind_count = 0, refresh_delivered = NULL
                           WHERE id IN ({','.join('?' * len(chosen))})""", (stamp, *[a["id"] for a in chosen]))
        # 25.12 (ТЗ «Пешеходы» №8): one history row per request — the reminders and the answer go into it
        conn.executemany("INSERT INTO refresh_history (application_id, sent_at, created_at) VALUES (?, ?, ?)",
                         [(a["id"], stamp, stamp) for a in chosen])
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="REFRESH_SENT", key=key,
                  new={"applications": [a["id"] for a in chosen]},
                  description=f"просьба актуализировать анкету: {len(chosen)}")
    return [get(conn, a["id"]) for a in chosen], refresh_counts(conn)


def refresh_resend(conn: sqlite3.Connection, actor: dict, key: str) -> list[dict]:
    """«Повторить недоставленным» (25.12, ТЗ «Пешеходы» №3, по образцу waves.resend): the pending requests Telegram
    could not deliver go out again — the same message with the buttons. The timers stay as they are («заблокировал
    бота» Telegram достоверно не сообщает, so the mark is just «не доставлено»). Returns whom to message."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return []
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "registrations"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        rows = [dict(r) for r in conn.execute(
            """SELECT * FROM applications WHERE refresh_state = 'pending' AND refresh_delivered = 0
               AND archived_at IS NULL ORDER BY id DESC LIMIT 300""")]
        if not rows:
            raise ServiceError("Недоставленных нет", 409, "nobody")
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="REFRESH_RESENT", key=key,
                  new={"applications": [a["id"] for a in rows]},
                  description=f"просьба актуализировать повторно: {len(rows)} недоставленным")
    return rows


def refresh_remind(conn: sqlite3.Connection, actor: dict, app_id: int, key: str,
                   now: datetime | None = None) -> dict:
    """«Напомнить ещё» (25.12, ТЗ «Пешеходы» №8): a manual reminder for a pending request — not through
    refresh_pool (that one wants a fresh request). The counter goes up, the overdue timer is pushed by
    reply_overdue_hours from now; refreshed_at (the real passing) never moves. Returns the application for the API
    to message; the delivery result is recorded by refresh_delivered_mark."""
    _check_key(key)
    now = now or now_local()
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id)
        actor, app = _load(conn, actor, app_id)
        if app["archived_at"]:
            raise ServiceError("Анкета в архиве", 409, "bad_status")
        if app["refresh_state"] != "pending":
            raise ServiceError("Напоминание можно отправить только по ждущей ответа просьбе", 409, "bad_status")
        stamp = now.isoformat(timespec="seconds")
        cfg = app_settings.get_all(conn)
        overdue_at = (now + timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
        conn.execute("""UPDATE applications SET refresh_reminded_at = ?, refresh_remind_count = refresh_remind_count + 1,
                          refresh_overdue_at = ? WHERE id = ?""", (stamp, overdue_at, app_id))
        cycle = _open_cycle(conn, app_id)
        if cycle is not None:
            conn.execute("""UPDATE refresh_history SET reminded_at = ?, remind_count = remind_count + 1, overdue_at = ?
                            WHERE id = ?""", (stamp, overdue_at, cycle["id"]))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="REFRESH_REMINDER_SENT",
                  key=key, new={"application": app_id, "remind_count": app["refresh_remind_count"] + 1},
                  description="напоминание об актуализации отправлено вручную")
    return get(conn, app_id)


def refresh_remind_overdue(conn: sqlite3.Connection, actor: dict, key: str, now: datetime | None = None) -> list[dict]:
    """«Напомнить всем просрочившим» (25.12, хотфикс по слову владельца): one manual reminder for every pending
    request whose deadline has come — the same writes as `refresh_remind` for each (the counter goes up, the overdue
    timer is pushed by reply_overdue_hours from now, refreshed_at never moves). Returns whom to message; the API
    sends and records the delivery."""
    _check_key(key)
    now = now or now_local()
    stamp = now.isoformat(timespec="seconds")
    with transaction(conn):
        if _seen(conn, key):
            return []
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "registrations"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        cfg = app_settings.get_all(conn)
        # the same rule as refresh_counts / refresh_view — exactly those the «Просрочено» chip counts
        rows = [dict(r) for r in conn.execute(
            """SELECT * FROM applications WHERE refresh_state = 'pending' AND archived_at IS NULL
                 AND refresh_overdue_at <= ? ORDER BY id DESC LIMIT 500""", (stamp,))]
        if not rows:
            raise ServiceError("Просроченных нет", 409, "nobody")
        overdue_at = (now + timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
        for a in rows:
            conn.execute("""UPDATE applications SET refresh_reminded_at = ?, refresh_remind_count = refresh_remind_count + 1,
                              refresh_overdue_at = ? WHERE id = ?""", (stamp, overdue_at, a["id"]))
            cycle = _open_cycle(conn, a["id"])
            if cycle is not None:
                conn.execute("""UPDATE refresh_history SET reminded_at = ?, remind_count = remind_count + 1, overdue_at = ?
                                WHERE id = ?""", (stamp, overdue_at, cycle["id"]))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="REFRESH_REMINDER_SENT", key=key,
                  new={"applications": [a["id"] for a in rows], "to_overdue": True},
                  description=f"напоминание об актуализации отправлено вручную всем просрочившим: {len(rows)}")
    return [get(conn, a["id"]) for a in rows]


def refresh_due(conn: sqlite3.Connection, now: datetime | None = None) -> tuple[list[dict], int]:
    """The scheduler's step (each tick): who needs the reminder by now (each one is marked right away) and how many
    requests are «Просрочено». 25.12 (ТЗ «Пешеходы» №8): reminders repeat every reply_reminder_hours after the
    previous one, at most refresh_remind_max per request. The automatic reminders never move refresh_overdue_at —
    «Просрочено» comes reply_overdue_hours after the request, as before; only the manual «Напомнить ещё» restarts
    the timer (the reading of «при повторной отправке сбрасывать таймер», §23). refreshed_at never moves.
    Only candidates still in work."""
    now = now or now_local()
    cfg = app_settings.get_all(conn)
    remind = (now - timedelta(hours=cfg["reply_reminder_hours"])).isoformat(timespec="seconds")
    expire = (now - timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
    with transaction(conn):
        due = [dict(r) for r in conn.execute(
            """SELECT * FROM applications WHERE refresh_state = 'pending' AND archived_at IS NULL
               AND refresh_remind_count < ? AND status IN ('new', 'scheduled')
               AND COALESCE(refresh_reminded_at, refresh_sent_at) <= ?""",
            (cfg["refresh_remind_max"], remind))]
        stamp = now.isoformat(timespec="seconds")
        for app in due:
            conn.execute("""UPDATE applications SET refresh_reminded_at = ?, refresh_remind_count = refresh_remind_count + 1
                            WHERE id = ?""", (stamp, app["id"]))
            cycle = _open_cycle(conn, app["id"])
            if cycle is not None:
                conn.execute("""UPDATE refresh_history SET reminded_at = ?, remind_count = remind_count + 1
                                  WHERE id = ?""", (stamp, cycle["id"]))
        # «Просрочено»: the stored deadline has come — reply_overdue_hours after the request or after the last manual
        # «Напомнить ещё»; a request sent before the column existed gets its deadline from the request itself. The
        # mark keeps the moment the limit came, not when the scheduler noticed it
        now_iso = now.isoformat(timespec="seconds")
        late = [dict(r) for r in conn.execute(
            """SELECT id, refresh_overdue_at, refresh_sent_at FROM applications
               WHERE refresh_state = 'pending' AND archived_at IS NULL AND status IN ('new', 'scheduled')
                 AND ((refresh_overdue_at IS NULL AND refresh_sent_at <= ?) OR
                      (refresh_overdue_at IS NOT NULL AND refresh_overdue_at <= ?))""", (expire, now_iso))]
        for r in late:
            if r["refresh_overdue_at"] is None:  # sent before 25.12 — the timer runs from the request itself
                at = (datetime.fromisoformat(r["refresh_sent_at"])
                      + timedelta(hours=cfg["reply_overdue_hours"])).isoformat(timespec="seconds")
                conn.execute("UPDATE applications SET refresh_overdue_at = ? WHERE id = ?", (at, r["id"]))
                cycle = _open_cycle(conn, r["id"])
                if cycle is not None:
                    conn.execute("UPDATE refresh_history SET overdue_at = ? WHERE id = ?", (at, cycle["id"]))
    return due, len(late)


def decline(conn: sqlite3.Connection, telegram_id: int, app_id: int) -> tuple[dict, bool]:
    """«Отказаться» under the request: the application is rejected with the mark «отказался сам» — out of the
    active lists, the account is NOT blocked; «Вернуть в резерв» brings the person back. An assigned training is
    released, its pending requests are closed."""
    with transaction(conn):
        user = svc.get_user_by_tg(conn, telegram_id)
        app = get(conn, app_id)
        latest = current(conn, user["id"]) if user else None
        if user is None or latest is None or latest["id"] != app_id:
            raise ServiceError("Анкета не найдена — обновите экран", 404, "not_found")
        if app["status"] == "rejected":
            return app, False
        if app["status"] not in OPEN:
            raise ServiceError("Отказаться можно, пока вы кандидат", 409, "bad_status")
        stamp = now_iso()
        conn.execute("""UPDATE applications SET status = 'rejected', reject_side = 'candidate', reject_reason = NULL,
                           decided_by = ?, decided_at = ?,
                           refresh_state = CASE WHEN refresh_state = 'pending' THEN 'declined' ELSE refresh_state END,
                           trainer_id = NULL, trainer_assigned_at = NULL, trainer_confirmed_at = NULL,
                           training_set_by = NULL, training_set_at = NULL, training_date = NULL, training_time = NULL,
                           training_location = NULL, training_confirmed_at = NULL, training_started_at = NULL,
                           contact_timer_at = NULL, contact_answer = NULL, contact_answer_at = NULL,
                           reminded_eve = NULL, reminded_morning = NULL WHERE id = ?""", (telegram_id, stamp, app_id))
        # 25.12 (ТЗ «Пешеходы» №8): the pending cycle ends with the refusal
        conn.execute("UPDATE refresh_history SET outcome = 'declined', closed_at = ? "
                     "WHERE application_id = ? AND outcome IS NULL", (stamp, app_id))
        conn.execute("UPDATE training_requests SET status = 'stale', decided_at = ? WHERE application_id = ? AND status = 'pending'",
                     (stamp, app_id))
        conn.execute("UPDATE users SET status = 'rejected', decided_at = ?, decided_by = ? WHERE id = ?",
                     (stamp, telegram_id, user["id"]))
        log_event(conn, user_id=user["id"], actor_id=telegram_id, event_type="CANDIDATE_DECLINED", key=svc.new_key(),
                  old={"application": app_id, "status": app["status"]}, description="кандидат отказался от онбординга")
    return get(conn, app_id), True


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def wait_text(hours: float) -> str:
    """How long the candidate has been waiting: «40 мин», «12 часов», «1 день 12 часов», «7 дней» (exactly
    days — without the zero hours); the staff card colours it red after 3 days, yellow after a day."""
    minutes = max(0, int(hours * 60))
    if minutes < 60:
        return f"{minutes} мин"
    days, hr = divmod(minutes // 60, 24)
    parts = [f"{days} {_plural(days, 'день', 'дня', 'дней')}" if days else "",
             f"{hr} {_plural(hr, 'час', 'часа', 'часов')}" if hr else ""]
    return " ".join(p for p in parts if p)


def view(conn: sqlite3.Connection, app: dict, now: datetime | None = None) -> dict:
    user = svc.get_user(conn, app["user_id"])
    ref = svc.get_user(conn, app["referrer_id"]) if app["referrer_id"] else None
    trainer = svc.get_user(conn, app["trainer_id"]) if app["trainer_id"] else None
    history = conn.execute("SELECT COUNT(*) FROM applications WHERE user_id = ? AND id != ?", (app["user_id"], app["id"])).fetchone()[0]
    # «Ожидает рассмотрения»: how long the questionnaire has been waiting for the staff (MSK, the server's clock)
    waiting = None
    if app["status"] == "new":
        waited = (svc.now_local() - datetime.fromisoformat(app["created_at"])).total_seconds() / 3600
        waiting = {"hours": round(max(0.0, waited), 2), "text": wait_text(waited)}
    return {
        # 19.11: the card shows «Фамилия Имя О.» — the raw questionnaire text stays stored as the candidate sent it
        **{k: (svc.fio_text(app[k]) if k == "full_name" else app[k])
           for k in ("id", "status", "full_name", "age", "metro", "min_days", "communication", "created_at",
                     "exp_kind", "exp_sphere", "exp_duration", "updated_at",
                     "reject_reason", "decided_at", "training_date", "training_time", "training_location",
                     "training_confirmed_at", "contact_manager", "contacted_at", "contact_answer",
                     "contact_answer_at", "stage1_counted", "stage1_at", "stage2_counted", "stage2_at")},
        "training_days": _days(app),
        "exp_people": _exp_people(app),
        # 18.12: «Предыдущий опыт работы» in plain words for the cards and the bot's messages
        "experience": experience_text(app),
        # 18.12 (ТЗ онбординга §6): the rating — counted here, stored nowhere; the waiting — by the same clock as above
        "rating": rating.rate(app),
        # 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire and who refused — staff or the candidate
        "refresh": refresh_view(conn, app, now),
        "reject_side": app["reject_side"],
        "priority": bool(app["priority"]),
        "hidden": bool(app["hidden_at"]),
        # 25.12 (ТЗ «Пешеходы» №3): the archive — who and why (null — not archived)
        "archived_at": app["archived_at"], "archive_reason": app["archive_reason"],
        "waiting": waiting,
        # ТЗ 30.10 §7: the moment the candidate sent the questionnaire, in Moscow time
        "submitted_text": msk_datetime(app["created_at"]),
        "user_id": user["id"], "telegram_id": user["telegram_id"], "username": user["username"],
        "referrer": svc.full_name(ref) if ref else None,
        "referrer_tg": {"telegram_id": ref["telegram_id"], "username": ref["username"]} if ref else None,
        "trainer": {"id": trainer["id"], "name": svc.full_name(trainer), "username": trainer["username"]} if trainer else None,
        "earlier": history,  # earlier applications of the same person (kept in history)
        "progress": progress(conn, app, user),
        "trainer_tg": {"telegram_id": trainer["telegram_id"], "username": trainer["username"]} if trainer else None,
        **_training_extra(conn, app),
    }


def _training_extra(conn: sqlite3.Connection, app: dict) -> dict:
    from . import training  # training builds on this module

    return training.extra(conn, app)


def listing(conn: sqlite3.Connection, tab: str) -> list[dict]:
    # 25.12 (ТЗ «Пешеходы» №3): «Архив» — every archived questionnaire with its story, newest archived first
    if tab == "archived":
        return [dict(r) for r in conn.execute(
            "SELECT * FROM applications WHERE archived_at IS NOT NULL ORDER BY archived_at DESC, id DESC LIMIT 300")]
    if tab not in TABS:
        raise ServiceError("Неизвестная вкладка", 422, "bad_tab")
    statuses = TABS[tab]
    # 19.11: hidden finished cards come back with the `hidden` flag — the UI tucks them under «Скрытые»; a blocked
    # person isn't shown in «Завершённые» at all — «принят в команду» for someone the team blocked is noise
    blocked = "" if tab != "done" else " AND COALESCE(u.account_state, '') != 'blocked'"
    rows = [dict(r) for r in conn.execute(
        f"""SELECT a.* FROM applications a LEFT JOIN users u ON u.id = a.user_id
            WHERE a.status IN ({','.join('?' * len(statuses))}) AND a.archived_at IS NULL{blocked}
            ORDER BY a.id DESC LIMIT 300""", statuses)]
    if tab == "scheduled":  # ТЗ 30.10 §4: both confirmed first
        from . import training

        rows = training.sort_by_agreement(rows)
    return rows


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    """The tab pills — the same rule as the listing: without the hidden ones, without blocked people in «Завершённые»,
    without the archived (25.12, ТЗ «Пешеходы» №3) — they have a pill of their own."""
    out = {tab: 0 for tab in TABS}
    rows = conn.execute(
        """SELECT a.status, COUNT(*) FROM applications a LEFT JOIN users u ON u.id = a.user_id
           WHERE a.hidden_at IS NULL AND a.archived_at IS NULL
             AND NOT (a.status = 'done' AND u.account_state = 'blocked')
           GROUP BY a.status""")
    for status, n in rows:
        for tab, statuses in TABS.items():
            if status in statuses:
                out[tab] += n
    out["archived"] = conn.execute("SELECT COUNT(*) FROM applications WHERE archived_at IS NOT NULL").fetchone()[0]
    return out


def _referral_bonus(conn: sqlite3.Connection, app: dict, stage: int) -> dict | None:
    """The referrer's bonus for a confirmed stage, straight from the money: `active` — waiting for the payout,
    `offset` — the payout took it («выплачено»). No tx — the stage was confirmed without a bonus."""
    tx_id = app[f"stage{stage}_bonus_tx"]
    if not tx_id:
        return None
    row = conn.execute("SELECT amount, status FROM financial_transactions WHERE id = ?", (tx_id,)).fetchone()
    if row is None:
        return None
    return {"stage": stage, "amount": row["amount"], "paid": row["status"] in ("offset", "paid"), "status": row["status"]}


def referrals(conn: sqlite3.Connection, user: dict) -> list[dict]:
    """«Мои рефералы»: everyone this person invited, with where they are now (19.11: the bonus state —
    «ждёт выплаты» / «выплачено» — and the `hidden` flag; the UI groups by status and tucks hidden away)."""
    rows = conn.execute("""SELECT a.* FROM applications a WHERE a.referrer_id = ? AND a.id = (
                               SELECT MAX(b.id) FROM applications b WHERE b.user_id = a.user_id) ORDER BY a.id DESC""",
                        (user["id"],))
    out = []
    for r in rows:
        app = dict(r)
        p = progress(conn, app)
        person = svc.get_user(conn, app["user_id"]) or {}
        out.append({"id": app["id"], "name": svc.short_fio(app["full_name"]), "status": app["status"], "created_at": app["created_at"],
                    # ТЗ 27.10 §11: the profile by the Telegram ID
                    "telegram_id": person.get("telegram_id"), "username": person.get("username"),
                    "progress": p, "stage1_counted": app["stage1_counted"], "stage2_counted": app["stage2_counted"],
                    "hidden": bool(app["ref_hidden_at"]),
                    # 18.12 (ТЗ онбординга §8): the invited person refused the onboarding themselves — the account is whole
                    "declined": app["reject_side"] == "candidate",
                    "bonuses": [b for b in (_referral_bonus(conn, app, 1), _referral_bonus(conn, app, 2)) if b]})
    return out


def set_ref_hidden(conn: sqlite3.Connection, actor: dict, app_id: int, on: bool, key: str) -> dict | None:
    """19.11: the referrer hides their own referral («Скрыть» on the card, «Вернуть» from «Скрытые») — a personal
    view thing, the pipeline and the staff's onboarding don't change."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id)
        app = get(conn, app_id)
        if app is None:
            raise ServiceError("Анкета не найдена", 404, "not_found")
        if app["referrer_id"] != actor["id"]:
            raise ServiceError("Это не ваш реферал", 403, "forbidden")
        conn.execute("UPDATE applications SET ref_hidden_at = ? WHERE id = ?", (now_iso() if on else None, app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="REFERRAL_HIDDEN",
                  key=key, old={"hidden": bool(app["ref_hidden_at"])}, new={"hidden": bool(on)})
    return get(conn, app_id)


# ---------------------------------------------------------------- staff actions


def _load(conn: sqlite3.Connection, actor: dict, app_id: int, capability: str = "registrations") -> tuple[dict, dict]:
    app = get(conn, app_id)
    if app is None:
        raise ServiceError("Анкета не найдена", 404, "not_found")
    actor = _fresh_actor(conn, actor)
    if not perms.can(actor, capability):
        raise ServiceError("Недостаточно прав", 403, "forbidden")
    return actor, app


def assign_training(conn: sqlite3.Connection, actor: dict, app_id: int, day: date, at: str, location: str,
                    trainer_id: int, key: str) -> tuple[dict, bool]:
    """Set or change the training; a change resets the confirmation and the reminders. Returns (app, changed)."""
    try:
        at = time.fromisoformat(at).strftime("%H:%M")
    except (TypeError, ValueError) as exc:
        raise ServiceError("Время — в формате ЧЧ:ММ", 422, "bad_time") from exc
    location = _text(location, "Место")
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id, "training_assign")
        if _seen(conn, key):
            return app, False
        if app["status"] not in OPEN:
            raise ServiceError("Обучение назначают новым кандидатам", 409, "bad_status")
        if day < now_local().date():
            raise ServiceError("Дата обучения уже прошла", 422, "past_date")
        trainer = svc.get_user(conn, trainer_id)
        if trainer is None or trainer["status"] != "approved":
            raise ServiceError("Выберите тренера из команды", 422, "trainer_required")
        conn.execute(
            """UPDATE applications SET status = 'scheduled', training_date = ?, training_time = ?, training_location = ?,
                   trainer_id = ?, training_set_by = ?, training_set_at = ?, training_confirmed_at = NULL,
                   reminded_eve = NULL, reminded_morning = NULL WHERE id = ?""",
            (day.isoformat(), at, location, trainer_id, actor["telegram_id"], now_iso(), app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="TRAINING_ASSIGNED", key=key,
                  old={k: app[k] for k in ("training_date", "training_time", "training_location", "trainer_id")},
                  new={"date": day.isoformat(), "time": at, "location": location, "trainer": trainer_id})
    return get(conn, app_id), True


def confirm_training(conn: sqlite3.Connection, telegram_id: int, app_id: int, version: int | None = None) -> tuple[dict, bool]:
    """The candidate's «Подтвердить запись». ТЗ 30.10 §4: the button carries the version of the date — one from an
    earlier date or a cancelled attempt doesn't confirm the current one (buttons sent before had no version)."""
    with transaction(conn):
        app = get(conn, app_id)
        user = svc.get_user_by_tg(conn, telegram_id)
        if (app is None or user is None or app["user_id"] != user["id"] or app["status"] != "scheduled"
                or not app["training_date"]):
            raise ServiceError("Запись не найдена или изменилась", 404, "not_found")
        if version is not None and version != app["version"]:
            raise ServiceError("Дата обучения уже изменилась — подтвердите новую по последнему сообщению", 409, "stale")
        if app["training_confirmed_at"]:
            return app, False
        conn.execute("UPDATE applications SET training_confirmed_at = ? WHERE id = ?", (now_iso(), app_id))
        log_event(conn, user_id=user["id"], actor_id=telegram_id, event_type="TRAINING_CONFIRMED", key=svc.new_key(),
                  new={"application": app_id, "date": app["training_date"], "time": app["training_time"]})
    return get(conn, app_id), True


def reject(conn: sqlite3.Connection, actor: dict, app_id: int, reason: str | None, key: str) -> tuple[dict, bool]:
    """«Отказать»: the account is closed (the bot ignores the person) until «Вернуть в резерв»."""
    reason = " ".join((reason or "").split())[:300] or None
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id)
        if _seen(conn, key) or app["status"] == "rejected":
            return app, False
        if app["status"] not in OPEN:
            raise ServiceError("Кандидат уже на стажировке — закрыть доступ можно в «Команде»", 409, "bad_status")
        conn.execute("""UPDATE applications SET status = 'rejected', reject_side = 'staff', reject_reason = ?, decided_by = ?,
                          decided_at = ? WHERE id = ?""", (reason, actor["telegram_id"], now_iso(), app_id))
        conn.execute("UPDATE users SET status = 'rejected', decided_at = ?, decided_by = ? WHERE id = ?",
                     (now_iso(), actor["telegram_id"], app["user_id"]))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_REJECTED", key=key,
                  new={"application": app_id}, description=reason)
    return get(conn, app_id), True


def set_priority(conn: sqlite3.Connection, actor: dict, app_id: int, on: bool, key: str) -> tuple[dict, bool]:
    """The staff's switch of the training priority on any questionnaire (the candidate's own toggle marks
    `priority_by = "candidate"`). Returns (application, changed)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, app_id), False
        actor, app = _load(conn, actor, app_id, "training_assign")
        if bool(app["priority"]) == bool(on):
            return app, False
        conn.execute("UPDATE applications SET priority = ?, priority_at = ?, priority_by = ? WHERE id = ?",
                     (int(on), now_iso() if on else None, str(actor["telegram_id"]) if on else None, app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"],
                  event_type="APPLICATION_PRIORITY_SET" if on else "APPLICATION_PRIORITY_CLEARED", key=key,
                  new={"application": app_id},
                  description="приоритет обучения" if on else "приоритет обучения снят")
    return get(conn, app_id), True


def cancel_training(conn: sqlite3.Connection, actor: dict, app_id: int, key: str) -> tuple[dict, bool]:
    """«Отменить обучение»: back to «Ожидают рассмотрения», the training details are cleared. Not a refusal."""
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id, "training_assign")
        if _seen(conn, key) or app["status"] == "new":
            return app, False
        if app["status"] != "scheduled":
            raise ServiceError("Отменить можно только назначенное обучение", 409, "bad_status")
        conn.execute("""UPDATE applications SET status = 'new', training_date = NULL, training_time = NULL,
                               training_location = NULL, trainer_id = NULL, training_set_by = NULL, training_set_at = NULL,
                               training_confirmed_at = NULL, reminded_eve = NULL, reminded_morning = NULL WHERE id = ?""",
                     (app_id,))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="TRAINING_CANCELLED", key=key,
                  old={k: app[k] for k in ("training_date", "training_time", "training_location", "trainer_id")},
                  new={"application": app_id})
    return {**get(conn, app_id), "cancelled_trainer_id": app["trainer_id"], "cancelled_date": app["training_date"]}, True


def return_to_reserve(conn: sqlite3.Connection, actor: dict, app_id: int, key: str) -> tuple[dict, bool]:
    """«Вернуть в резерв»: the person may fill the questionnaire again; this one stays in the history."""
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id)
        if _seen(conn, key) or app["status"] == "returned":
            return app, False
        if app["status"] != "rejected":
            raise ServiceError("Вернуть можно только отклонённую анкету", 409, "bad_status")
        # 18.12: the return undoes the refusal — the mark «отказался сам» is dropped with it
        conn.execute("UPDATE applications SET status = 'returned', reject_side = NULL WHERE id = ?", (app_id,))
        conn.execute("UPDATE users SET status = 'pending', decided_at = NULL, decided_by = NULL WHERE id = ?", (app["user_id"],))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_RETURNED", key=key,
                  new={"application": app_id})
    return get(conn, app_id), True


def contact(conn: sqlite3.Connection, actor: dict, app_id: int, manager: str | None) -> dict:
    """«Связаться напрямую»: the candidate gets the manager's @username and two answer buttons."""
    manager = (manager or actor.get("username") or "").strip().lstrip("@")[:64]
    if not manager or not all(c.isalnum() or c == "_" for c in manager):
        raise ServiceError("Укажите @username менеджера", 422, "manager_required")
    with transaction(conn):
        actor, app = _load(conn, actor, app_id, "training_assign")
        if app["status"] not in OPEN:
            raise ServiceError("Связаться можно с кандидатом, ещё не начавшим стажировку", 409, "bad_status")
        conn.execute("""UPDATE applications SET contact_manager = ?, contacted_at = ?, contact_answer = NULL,
                        contact_answer_at = NULL WHERE id = ?""", (manager, now_iso(), app_id))
        log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="APPLICATION_CONTACTED",
                  key=svc.new_key(), new={"application": app_id, "manager": manager})
    return get(conn, app_id)


def contact_answer(conn: sqlite3.Connection, telegram_id: int, app_id: int, answer: str) -> tuple[dict, bool]:
    if answer not in ("wrote", "cant_write"):
        raise ServiceError("Неизвестный ответ", 422, "bad_answer")
    with transaction(conn):
        app = get(conn, app_id)
        user = svc.get_user_by_tg(conn, telegram_id)
        if app is None or user is None or app["user_id"] != user["id"] or not app["contacted_at"]:
            raise ServiceError("Сообщение устарело", 404, "not_found")
        if app["contact_answer"] == answer:
            return app, False
        conn.execute("UPDATE applications SET contact_answer = ?, contact_answer_at = ? WHERE id = ?", (answer, now_iso(), app_id))
    return get(conn, app_id), True


def _internship_begin(conn: sqlite3.Connection, actor: dict, app: dict, key: str) -> None:
    """The internship itself, inside the caller's transaction (10.12: app access starts it at once)."""
    conn.execute("UPDATE applications SET status = 'internship' WHERE id = ?", (app["id"],))
    conn.execute("""UPDATE users SET status = 'approved', decided_at = ?, decided_by = ?, trainee_since = ?,
                    trainee_done_at = NULL, work_status = 'working', work_status_at = ?, notify_reminders = 1
                    WHERE id = ?""", (now_iso(), actor["telegram_id"], now_iso(), now_iso(), app["user_id"]))
    log_event(conn, user_id=app["user_id"], actor_id=actor["telegram_id"], event_type="INTERNSHIP_STARTED", key=key,
              new={"application": app["id"]})


def start_internship(conn: sqlite3.Connection, actor: dict, app_id: int, key: str) -> tuple[dict, bool]:
    """After the training: the candidate gets the app as a trainee (status «Работаю»); their shifts are training.
    Since 10.12 training.start does this by itself; the manual path stays for those who already have app access."""
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id, "training_confirm")
        if _seen(conn, key) or app["status"] == "internship":
            return app, False
        if app["status"] != "scheduled" or not app["trainer_id"]:
            raise ServiceError("Сначала назначьте тренера и обучение", 409, "bad_status")
        _internship_begin(conn, actor, app, key)
    return get(conn, app_id), True


def confirm_stage(conn: sqlite3.Connection, actor: dict, app_id: int, stage: int, counted: int, bonus: int,
                  key: str, network_id: int | None = None, instructor_id: int | None = None
                  ) -> tuple[dict, dict | None, bool]:
    """Staff check a stage: `counted` — what really counts (may be less than done), `bonus` — to the referrer
    (0 — none). Stage 1 ends the internship. Returns (app, bonus tx, changed).
    18.12 (ТЗ онбординга §12; the owner's decision of 18.12, question 3): «Принять в команду» may put the person
    into a network and under an instructor of it too (`networks.place`) — only for who holds the right «Сети»."""
    counted = _int(counted, 0, 100_000, "Засчитано — целое число штук")
    bonus = _int(bonus, 0, 1_000_000, "Бонус — целое число рублей")
    if stage not in (1, 2):
        raise ServiceError("Этап 1 или 2", 422, "bad_stage")
    _check_key(key)
    with transaction(conn):
        actor, app = _load(conn, actor, app_id, "training_confirm")
        if _seen(conn, key):
            return app, None, False
        if stage == 1 and app["status"] != "internship":
            raise ServiceError("Стажировка уже проверена", 409, "bad_status")
        if stage == 2 and (app["status"] != "done" or app["stage2_at"]):
            raise ServiceError("Второй этап уже проверен или ещё не начался", 409, "bad_status")
        if stage == 1:  # the right «Сети» for the placement — before anything is written
            networks.check_place(conn, actor, network_id, instructor_id)
        user = svc.get_user(conn, app["user_id"])
        if stage == 1:
            conn.execute("UPDATE applications SET status = 'done', stage1_counted = ?, stage1_at = ? WHERE id = ?",
                         (counted, now_iso(), app_id))
            conn.execute("UPDATE users SET trainee_done_at = ? WHERE id = ?", (now_iso(), user["id"]))
            networks.place(conn, actor, user["id"], network_id, instructor_id)
        else:
            conn.execute("UPDATE applications SET stage2_counted = ?, stage2_at = ? WHERE id = ?", (counted, now_iso(), app_id))
        log_event(conn, user_id=user["id"], actor_id=actor["telegram_id"], event_type=f"REFERRAL_STAGE{stage}_CONFIRMED",
                  key=key, new={"application": app_id, "counted": counted, "bonus": bonus})
    tx = None
    if bonus and app["referrer_id"]:
        what = "прошёл стажировку" if stage == 1 else "отработал второй этап"
        result = finance.create(conn, actor, app["referrer_id"], "bonus", bonus,
                                f"Бонус за приглашённого: {app['full_name']} {what} ({counted} шт.)", svc.new_key())
        tx = result.tx
        with transaction(conn):
            conn.execute(f"UPDATE applications SET stage{stage}_bonus_tx = ? WHERE id = ?", (tx["id"], app_id))
    return get(conn, app_id), tx, True


# ---------------------------------------------------------------- scheduler


def training_reminders(conn: sqlite3.Connection, now: datetime | None = None) -> list[tuple[dict, str]]:
    """(application, «eve» | «morning») due now; marked as sent. Times from the settings."""
    now = now or now_local()
    cfg = app_settings.get_all(conn)
    out = []
    for kind, column, at, shift in (("eve", "reminded_eve", cfg["training_reminder_eve_time"], 1),
                                    ("morning", "reminded_morning", cfg["training_reminder_morning_time"], 0)):
        if now.time() < time.fromisoformat(at):
            continue
        day = (now.date() + timedelta(days=shift)).isoformat()
        with transaction(conn):
            # not right after the training was set — the candidate has just got the message
            rows = [dict(r) for r in conn.execute(
                f"""SELECT * FROM applications WHERE status = 'scheduled' AND archived_at IS NULL AND training_date = ?
                    AND {column} IS NULL AND training_set_at < ?""",
                (day, (now - timedelta(hours=2)).isoformat(timespec="seconds")))]
            for app in rows:
                conn.execute(f"UPDATE applications SET {column} = ? WHERE id = ?", (now_iso(), app["id"]))
        out += [(app, kind) for app in rows]
    return out


def reached(conn: sqlite3.Connection) -> list[dict]:
    """Trainees who reached a stage and staff weren't told yet (told once per stage)."""
    out = []
    for r in conn.execute("SELECT * FROM applications WHERE status IN ('internship','done') AND archived_at IS NULL "
                          "AND stage2_at IS NULL"):
        app = dict(r)
        p = progress(conn, app)
        if not p or not p["review"]:
            continue
        mark = f"stage{p['stage']}:{app['id']}"
        with transaction(conn):
            seen = conn.execute("SELECT 1 FROM event_logs WHERE event_type = 'REFERRAL_STAGE_REACHED' AND description = ?",
                                (mark,)).fetchone()
            if seen:
                continue
            log_event(conn, user_id=app["user_id"], actor_id=0, event_type="REFERRAL_STAGE_REACHED", key=svc.new_key(),
                      description=mark)
        out.append({**app, "stage": p["stage"], "units": p["units"], "target": p["target"]})
    return out


def is_trainee(user: dict | None) -> bool:
    return bool(user and user.get("trainee_since") and not user.get("trainee_done_at"))


def days_text(app: dict) -> str:
    return ", ".join(WEEKDAYS[d] for d in _days(app))
