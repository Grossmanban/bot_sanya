"""18.12 (ТЗ онбординга §15): the unified history of a candidate — everything that happened to the person from the
questionnaire to the team in one list, newest first: the application and its changes, the invitations to dates and
the answers, the assignments and the trainers, the moves, the cancellations and the no-shows, the access, the
internship, the acceptance, the network and the manager. Read from the event log, the invitations of the waves, the
cancelled attempts and the application itself; nothing is stored here and past events are never rewritten — the log
keeps who did what and with whom, a later change of the network or the manager does not touch it."""

import json
import sqlite3

from . import services as svc, training, waves

# The events of the candidate's path outside the attempts of the training (their titles are in training.EVENT_TITLES);
# None — the title is made from the event itself
EXTRA = {
    "APPLICATION_SUBMITTED": "Анкета отправлена", "APPLICATION_UPDATED": None,
    "APPLICATION_PRIORITY_SET": "Анкета стала приоритетной", "APPLICATION_PRIORITY_CLEARED": "Приоритет анкеты снят",
    "APPLICATION_CONTACTED": None, "APPLICATION_RETURNED": "Возвращён в резерв",
    "CANDIDATE_DECLINED": "Отказался от онбординга сам", "TRAINING_TIMER_RESET": "Таймер связи запущен заново",
    "TRAINING_CONTINUED": "Продолжить обучение после отмены", "INTERNSHIP_FINISH_REQUESTED": "Запрошена проверка стажировки",
    "INTERNSHIP_AUTO_CLOSED": "Стажировка закрыта — норма выполнена", "INTERNSHIP_UNITS_SET": None,
    "REFERRAL_STAGE1_CONFIRMED": None, "REFERRAL_STAGE2_CONFIRMED": None, "REFERRAL_STAGE_REACHED": None,
    "NETWORK_MEMBER_SET": None, "INSTRUCTOR_SET": None, "INVITATION_ANSWERED": None,
}
TYPES = tuple(sorted((set(training.EVENT_TITLES) - {"TRAINING_CANCELLED"}) | set(EXTRA)))  # a cancellation is a row below
PEOPLE = "SELECT id, telegram_id, first_name, last_name, middle_name FROM users"


def items(conn: sqlite3.Connection, app: dict) -> list[dict]:
    """The history of one application, newest first: [{at, kind, title, text, by}] — `at` ISO, `text` the details in
    plain words, `by` — who did it (null — the system or the candidate themself from the bot)."""
    names = {r["id"]: svc.full_name(dict(r)) for r in conn.execute(PEOPLE)}
    by_tg = {r["telegram_id"]: svc.full_name(dict(r)) for r in conn.execute(PEOPLE)}
    nets = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM networks")}
    own = conn.execute("SELECT telegram_id FROM users WHERE id = ?", (app["user_id"],)).fetchone()[0]

    def who(actor_id: int | None) -> str | None:
        # what the candidate did themself from the bot is not signed with their own name — it is their history
        return by_tg.get(actor_id, "—") if actor_id and actor_id != own else None

    # The cancelled attempts and the invitations of the waves come from the tables, not from the journal; they are
    # collected first, so that within one second of the log the lines of the journal are told as the latest.
    out = []
    for c in training.cancellations(conn, app["id"]):
        text = " · ".join(x for x in (c["training_date"], c["training_time"], c["training_location"],
                                      f"обучающий: {c['trainer']}" if c["trainer"] else None,
                                      f"причина: {c['reason']}" if c["reason"] else None) if x)
        out.append({"at": c["at"], "kind": c["kind"], "title": "Неявка" if c["kind"] == "no_show" else "Обучение отменено",
                    "text": text or None, "by": c["initiator"]})
    for r in conn.execute("""SELECT i.delivered, i.invited_at, i.selected_at, i.trainer_id, w.training_date, w.training_time,
                                    w.training_location
                             FROM training_invitations i JOIN training_waves w ON w.id = i.wave_id
                             WHERE i.application_id = ? ORDER BY i.id""", (app["id"],)):
        when = waves._when(r["training_date"], r["training_time"], r["training_location"])
        if r["delivered"] and r["invited_at"]:
            out.append({"at": r["invited_at"], "kind": "invitation", "title": "Приглашение на обучение доставлено",
                        "text": when, "by": None})
        if r["selected_at"]:
            trainer = names.get(r["trainer_id"]) if r["trainer_id"] else None
            out.append({"at": r["selected_at"], "kind": "selected", "title": "Выбран на обучение по приглашению",
                        "text": when + (f" · обучающий: {trainer}" if trainer else ""), "by": None})
    submitted = False
    marks = ",".join("?" * len(TYPES))
    for e in conn.execute(
            f"""SELECT event_type, new_value, old_value, description, actor_id, created_at FROM event_logs
                WHERE user_id = ? AND created_at >= ? AND event_type IN ({marks}) ORDER BY id""",
            (app["user_id"], app["created_at"], *TYPES)):
        submitted = submitted or e["event_type"] == "APPLICATION_SUBMITTED"
        item = _event(dict(e), names, nets, who)
        if item:
            out.append(item)
    if not submitted:  # the questionnaire came before the journal knew how to note it
        out.insert(0, {"at": app["created_at"], "kind": "application", "title": "Анкета отправлена", "text": None, "by": None})
    # the journal writes whole seconds: what came in one transaction is told newest first by its place in the log
    for n, x in enumerate(out):
        x["_n"] = n
    out.sort(key=lambda x: (x["at"], x["_n"]), reverse=True)
    return [{k: v for k, v in x.items() if k != "_n"} for x in out]


def _json(value: str | None) -> dict:
    try:
        return json.loads(value or "{}")
    except ValueError:
        return {}


def _event(e: dict, names: dict[int, str], nets: dict[int, str], who) -> dict | None:
    """One line of the log as the staff read it; the names are today's — the log keeps the ids."""
    kind, new, old = e["event_type"], _json(e["new_value"]), _json(e["old_value"])
    title, text = EXTRA.get(kind), e["description"] or None
    if kind in training.EVENT_TITLES:
        title = training._event_title(None, e, names)
        if kind == "TRAINING_STARTED" and new.get("app_access"):
            title = "Выдан доступ к приложению — стажировка начата"
        elif kind == "TRAINING_ASSIGNED":
            trainer = names.get(new["trainer"]) if new.get("trainer") else None
            text = " · ".join(x for x in (new.get("location"), f"обучающий: {trainer}" if trainer else None) if x)
        elif kind == "TRAINER_ASSIGNED" and new.get("trainer"):
            title = f"Обучающий: {names.get(new['trainer'], '—')}"
    elif kind == "APPLICATION_UPDATED":
        note = e["description"] or ""
        title = "Анкета актуализирована по просьбе" if note.startswith("актуализирована") else \
            "Анкета обновлена кандидатом" if note.startswith("анкета обновлена") else "Анкета сохранена без изменений"
    elif kind == "APPLICATION_CONTACTED":
        title, text = "С кандидатом связались", new.get("manager")
    elif kind == "INTERNSHIP_UNITS_SET":
        title, text = "Зачёт стажировки поправлен вручную", f"засчитано {new['paid']} шт." if new.get("paid") is not None else None
    elif kind in ("REFERRAL_STAGE1_CONFIRMED", "REFERRAL_STAGE2_CONFIRMED"):
        title = "Принят в команду" if kind == "REFERRAL_STAGE1_CONFIRMED" else "Проверен второй этап"
        text = f"засчитано {new.get('counted')} шт." if new.get("counted") is not None else None
        if new.get("bonus"):
            text = f"{text} · бонус пригласившему {new['bonus']} ₽" if text else f"бонус пригласившему {new['bonus']} ₽"
    elif kind == "REFERRAL_STAGE_REACHED":
        title, text = "Норма стажировки набрана", text
    elif kind == "NETWORK_MEMBER_SET":
        was, now = nets.get(old.get("network")), nets.get(new.get("network"))
        if was and now and was != now:
            title = f"Переведён из сети «{was}» в сеть «{now}»"
        else:
            title = f"Сеть: «{now}»" if now else f"Убран из сети «{was}»" if was else "Без сети"
    elif kind == "INSTRUCTOR_SET":
        title = "Непосредственный руководитель: " + (names.get(new["instructor"], "—") if new.get("instructor")
                                                    else "тренер сети")
    elif kind == "INVITATION_ANSWERED":
        title = f"Ответ на приглашение ({waves.day_text(new['date'])}): {waves.ANSWERS.get(new.get('answer'), '—')}" \
                + (" — после окончательного выбора" if new.get("late") else "")
        text = None
    return {"at": e["created_at"], "kind": kind, "title": title, "text": text, "by": who(e["actor_id"])} if title else None
