"""«Опрос» (11.12, просьба заказчика): a poll inside a broadcast.

A poll IS a broadcast row (registry, recipients, signature, attachment, deliveries, history, receipts all reuse
it) plus a `polls` row with the voting settings, `poll_options` and `poll_votes`. The bot sends the question,
the optional description and the attachment with one button «📊 Пройти опрос» that opens the Mini App poll screen
(?open=poll&id=N); people vote there. Native Telegram polls can't carry an attachment/description, let people
suggest options, change an answer or shuffle the order per viewer — so the poll lives in the app.

Settings (all toggles): multiple answers, show participant names (else anonymous), participants may suggest new
options, participants may change their answer, random order per viewer, quiz (mark correct options), and a
relative deadline preset (30/60/180/360/1440 minutes or none). When the deadline passes the scheduler closes the
poll once (results_sent, like ack_fines_done) and the results go to the author and the participants.

Results are gated server-side: a participant sees the tallies only after their own vote (or once closed); names
only when show_names is on (a manager always sees them); the correct options of a quiz only once closed (or to a
manager) — otherwise allow_change would let someone switch to the correct answer after peeking. Random order is a
per-option hash of (poll, viewer, option): stable for a viewer across reloads and when suggestions append options.
"""

import hashlib
import sqlite3
from datetime import datetime, timedelta

from . import events, finance, lifecycle, lp, richtext
from . import permissions as perms
from . import services as svc
from .db import transaction
from .media import photo_url
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_local

MAX_QUESTION = 200
MAX_OPTION = 120
MAX_OPTIONS = 10            # the author's options
MAX_OPTIONS_TOTAL = 20      # including suggestions
MAX_SUGGESTIONS_PER_USER = 3
DEADLINES = (30, 60, 180, 360, 1440)
UNIT_SECONDS = {"sec": 1, "min": 60, "hour": 3600, "day": 86400}
MAX_DEADLINE_VALUE = 100000
REWARD_TYPES = ("money", "lp", "prize", "none")
PENALTY_TYPES = ("money", "lp", "none")
MAX_REWARD = 1000000
DELETE_WINDOW_HOURS = 48    # лимит Telegram на удаление отправленного сообщения
_dt = events._dt


def get(conn: sqlite3.Connection, poll_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM polls WHERE id = ?", (poll_id,)).fetchone()
    return dict(row) if row else None


def get_by_broadcast(conn: sqlite3.Connection, broadcast_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM polls WHERE broadcast_id = ?", (broadcast_id,)).fetchone()
    return dict(row) if row else None


def can_manage(conn: sqlite3.Connection, actor: dict, poll: dict) -> bool:
    """The author or whoever may write to everyone — the same fence as the broadcast receipts."""
    return perms.can(actor, "broadcast_all") or poll["created_by"] == actor["telegram_id"]


def readable(conn: sqlite3.Connection, user: dict, poll_id: int) -> dict:
    """A poll the person may open: one delivered to them, or one they manage."""
    poll = get(conn, poll_id)
    if poll is None:
        raise ServiceError("Опрос не найден", 404, "not_found")
    manager = can_manage(conn, user, poll)
    if poll["deleted_at"] and not manager:
        raise ServiceError("Опрос не найден", 404, "not_found")
    delivered = conn.execute("SELECT 1 FROM broadcast_deliveries WHERE broadcast_id = ? AND user_id = ?",
                             (poll["broadcast_id"], user["id"])).fetchone()
    if delivered is None and not manager:
        raise ServiceError("Опрос не найден", 404, "not_found")
    return poll


def _options(conn: sqlite3.Connection, poll_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM poll_options WHERE poll_id = ? ORDER BY position", (poll_id,))]


def _has_votes(conn: sqlite3.Connection, poll_id: int) -> bool:
    return conn.execute("SELECT 1 FROM poll_votes WHERE poll_id = ? LIMIT 1", (poll_id,)).fetchone() is not None


def _clean_options(options: list, quiz: bool) -> list[dict]:
    if not isinstance(options, list) or not 1 <= len(options) <= MAX_OPTIONS:
        raise ServiceError(f"Вариантов — от 1 до {MAX_OPTIONS}", 422, "bad_options")
    cleaned, seen = [], set()
    for o in options:
        t = " ".join(((o or {}).get("text") or "").split())[:MAX_OPTION]
        if not t:
            raise ServiceError("Напишите текст каждого варианта", 422, "bad_options")
        if t.casefold() in seen:
            raise ServiceError("Варианты не должны повторяться", 422, "duplicate_option")
        seen.add(t.casefold())
        cleaned.append({"text": t, "correct": bool((o or {}).get("correct"))})
    if quiz and not any(o["correct"] for o in cleaned):
        raise ServiceError("Отметьте хотя бы один правильный ответ", 422, "bad_correct")
    if not quiz:
        for o in cleaned:
            o["correct"] = False
    return cleaned


def _deadline_fields(now: datetime, deadline_min, deadline_value, deadline_unit) -> tuple:
    """(deadline_at, deadline_min, deadline_value, deadline_unit): пресет в минутах ИЛИ кастомный срок
    (число + единица sec/min/hour/day). Оба одновременно нельзя."""
    if deadline_min is not None and deadline_value is not None:
        raise ServiceError("Выберите один срок: пресет или своё время", 422, "bad_deadline")
    if deadline_min is not None:
        if isinstance(deadline_min, bool) or not isinstance(deadline_min, int) or deadline_min not in DEADLINES:
            raise ServiceError("Срок — 30 минут, 1 час, 3 часа, 6 часов или сутки", 422, "bad_deadline")
        return (now + timedelta(minutes=deadline_min)).isoformat(timespec="seconds"), deadline_min, None, None
    if deadline_value is not None:
        if isinstance(deadline_value, bool) or not isinstance(deadline_value, int) or not 1 <= deadline_value <= MAX_DEADLINE_VALUE:
            raise ServiceError("Своё время — целое число больше нуля", 422, "bad_deadline")
        if deadline_unit not in UNIT_SECONDS:
            raise ServiceError("Единица времени — секунды, минуты, часы или дни", 422, "bad_deadline")
        at = now + timedelta(seconds=deadline_value * UNIT_SECONDS[deadline_unit])
        return at.isoformat(timespec="seconds"), None, deadline_value, deadline_unit
    return None, None, None, None


def _clean_rewards(quiz: bool, reward_type, reward_amount, reward_text, penalty_type, penalty_amount) -> dict:
    """Награды викторины: за правильный — money/lp/prize/none, за неправильный — money/lp/none.
    Без quiz награды сбрасываются в none."""
    reward_type = reward_type or "none"
    penalty_type = penalty_type or "none"
    if reward_type not in REWARD_TYPES or penalty_type not in PENALTY_TYPES:
        raise ServiceError("Неизвестный тип награды", 422, "bad_reward")
    if not quiz:
        reward_type, penalty_type = "none", "none"
    reward_amount = int(reward_amount) if reward_amount not in (None, "") else None
    penalty_amount = int(penalty_amount) if penalty_amount not in (None, "") else None
    reward_text = " ".join((reward_text or "").split())[:300] or None
    if reward_type in ("money", "lp"):
        if reward_amount is None or reward_amount <= 0 or reward_amount > MAX_REWARD:
            raise ServiceError("Сумма награды — целое число больше нуля", 422, "bad_reward")
    else:
        reward_amount = None
    if reward_type == "prize" and not reward_text:
        raise ServiceError("Опишите приз за правильный ответ", 422, "bad_reward")
    if reward_type != "prize":
        reward_text = None
    if penalty_type in ("money", "lp"):
        if penalty_amount is None or penalty_amount <= 0 or penalty_amount > MAX_REWARD:
            raise ServiceError("Сумма штрафа — целое число больше нуля", 422, "bad_reward")
    else:
        penalty_amount = None
    return {"reward_type": reward_type, "reward_amount": reward_amount, "reward_text": reward_text,
            "penalty_type": penalty_type, "penalty_amount": penalty_amount}


def results(conn: sqlite3.Connection, poll: dict, with_names: bool) -> dict:
    """Tallies per option; voter names only when with_names (show_names or a manager)."""
    opts = _options(conn, poll["id"])
    by: dict[int, list[int]] = {}
    voters: set[int] = set()
    for r in conn.execute("SELECT option_id, user_id FROM poll_votes WHERE poll_id = ? ORDER BY id", (poll["id"],)):
        by.setdefault(r["option_id"], []).append(r["user_id"])
        voters.add(r["user_id"])
    out = []
    for o in opts:
        uids = by.get(o["id"], [])
        names = []
        if with_names:
            for uid in uids:
                u = svc.get_user(conn, uid)
                names.append(svc.short_name(u) if u else "—")
        out.append({"id": o["id"], "text": o["text"], "correct": bool(o["correct"]),
                    "suggested_by": o["suggested_by"], "votes": len(uids), "voters": names})
    return {"total_voters": len(voters), "options": out}


def non_voters(conn: sqlite3.Connection, poll: dict) -> list[dict]:
    """11.12: получатели, которые ещё не проголосовали (только для менеджера — автора/broadcast_all)."""
    rows = conn.execute(
        """SELECT d.user_id, u.first_name, u.last_name FROM broadcast_deliveries d
           JOIN users u ON u.id = d.user_id
           WHERE d.broadcast_id = ? AND d.delivered = 1
             AND NOT EXISTS (SELECT 1 FROM poll_votes v WHERE v.poll_id = ? AND v.user_id = d.user_id)
           ORDER BY d.user_id""", (poll["broadcast_id"], poll["id"])).fetchall()
    return [{"user_id": r["user_id"], "name": svc.full_name(dict(r))} for r in rows]


def view(conn: sqlite3.Connection, poll: dict, viewer: dict, now: datetime | None = None) -> dict:
    """The single read model for both sides. Tallies only after the viewer's vote / once closed / to a manager;
    names only when show_names (manager always); correct only once closed (manager always)."""
    manager = can_manage(conn, viewer, poll)
    closed = poll["status"] == "closed"
    b = conn.execute("SELECT media_file_id, media_kind, recipients FROM broadcasts WHERE id = ?",
                     (poll["broadcast_id"],)).fetchone()
    opts = _options(conn, poll["id"])
    my_ids = [r["option_id"] for r in conn.execute(
        "SELECT option_id FROM poll_votes WHERE poll_id = ? AND user_id = ? ORDER BY id", (poll["id"], viewer["id"]))]
    voted = bool(my_ids)
    if poll["random_order"] and not manager:
        opts = sorted(opts, key=lambda o: hashlib.sha256(f"{poll['id']}:{viewer['id']}:{o['id']}".encode()).hexdigest())
    used = conn.execute("SELECT COUNT(*) FROM poll_options WHERE poll_id = ? AND suggested_by = ?",
                        (poll["id"], viewer["id"])).fetchone()[0]
    total_opts = conn.execute("SELECT COUNT(*) FROM poll_options WHERE poll_id = ?", (poll["id"],)).fetchone()[0]
    reveal = closed or manager
    options = [{"id": o["id"], "text": o["text"], "suggested_by": o["suggested_by"],
                **({"correct": bool(o["correct"])} if reveal else {})} for o in opts]
    res = None
    if voted or closed or manager:
        r = results(conn, poll, with_names=bool(poll["show_names"]) or manager)
        if not reveal:
            for o in r["options"]:
                o.pop("correct", None)
        res = {**r, "recipients": b["recipients"]}
        if manager:
            res["non_voters"] = non_voters(conn, poll)
    return {
        "id": poll["id"], "broadcast_id": poll["broadcast_id"], "question": poll["question"],
        "description_html": poll["description_html"], "description": poll["description"],
        "media_url": photo_url(poll["broadcast_id"], kind="broadcast") if b["media_file_id"] else None,
        "media_kind": b["media_kind"] if b["media_file_id"] else None,
        "multiple": bool(poll["multiple"]), "show_names": bool(poll["show_names"]),
        "allow_suggest": bool(poll["allow_suggest"]), "allow_change": bool(poll["allow_change"]),
        "random_order": bool(poll["random_order"]), "quiz": bool(poll["quiz"]),
        "deadline_at": poll["deadline_at"], "deadline_min": poll["deadline_min"],
        "deadline_value": poll["deadline_value"],
        "deadline_unit": poll["deadline_unit"], "phase": poll["status"], "closed_reason": poll["closed_reason"],
        "visibility": poll["visibility"], "version": poll["version"], "deleted_at": poll["deleted_at"],
        "can_manage": manager,
        "reward_type": poll["reward_type"], "reward_amount": poll["reward_amount"],
        "reward_text": poll["reward_text"], "penalty_type": poll["penalty_type"],
        "penalty_amount": poll["penalty_amount"],
        "options": options,
        "my": {"voted": voted, "option_ids": my_ids,
               "can_vote": not closed and (not voted or bool(poll["allow_change"])) and not poll["deleted_at"],
               "can_change": not closed and voted and bool(poll["allow_change"]),
               "can_suggest": not closed and bool(poll["allow_suggest"])
               and used < MAX_SUGGESTIONS_PER_USER and total_opts < MAX_OPTIONS_TOTAL,
               "suggestions_left": max(0, MAX_SUGGESTIONS_PER_USER - used)},
        "results": res,
    }


def mine(conn: sqlite3.Connection, user: dict, now: datetime | None = None, limit: int = 30) -> list[dict]:
    """The polls delivered to this person: the open ones first, then the recently closed."""
    now = now or now_local()
    days = lifecycle.hide_after_days(conn)
    rows = conn.execute(
        """SELECT p.* FROM polls p JOIN broadcast_deliveries d ON d.broadcast_id = p.broadcast_id
           WHERE d.user_id = ? ORDER BY (p.status = 'active') DESC, p.id DESC""", (user["id"],)).fetchall()
    out = []
    for r in rows:
        p = dict(r)
        if p["deleted_at"] or p["visibility"] == "hidden":
            continue  # 11.12: скрытые и удалённые не показываются участнику
        if p["status"] == "active" or (p["closed_at"] and _dt(p["closed_at"]) + timedelta(days=days) >= now):
            out.append(p)
    return out[:limit]


def create(conn: sqlite3.Connection, actor: dict, *, question: str, options: list, key: str,
           audiences: list[str] | str, user_ids: list[int] | None = None, network_id: int | None = None,
           only_unmarked=None, media_file_id: str | None = None, media_kind: str = "photo", signed: bool = True,
           signature: str | None = None, description: str | None = None, multiple: bool = False,
           show_names: bool = False, allow_suggest: bool = False, allow_change: bool = False,
           random_order: bool = False, quiz: bool = False, deadline_min: int | None = None,
           deadline_value: int | None = None, deadline_unit: str | None = None,
           reward_type: str = "none", reward_amount=None, reward_text: str | None = None,
           penalty_type: str = "none", penalty_amount=None,
           now: datetime | None = None) -> tuple[dict, dict, list[dict], bool]:
    """A poll and its broadcast row commit atomically (transaction is BEGIN IMMEDIATE, not nestable). Returns
    (poll, broadcast, recipients, changed); the caller delivers only when changed."""
    now = now or now_local()
    question = " ".join((question or "").split())[:MAX_QUESTION]
    if not question:
        raise ServiceError("Напишите вопрос опроса", 422, "question_required")
    description_html, description = events.clean_description(description)
    cleaned = _clean_options(options, quiz)
    deadline_at, deadline_min, deadline_value, deadline_unit = _deadline_fields(now, deadline_min, deadline_value, deadline_unit)
    rewards = _clean_rewards(quiz, reward_type, reward_amount, reward_text, penalty_type, penalty_amount)
    if media_kind not in ("photo", "video"):
        raise ServiceError("Вложение — фото или видео", 422, "bad_media")
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM polls WHERE key = ?", (key,)).fetchone()
            p = dict(row)
            b = dict(conn.execute("SELECT * FROM broadcasts WHERE id = ?", (p["broadcast_id"],)).fetchone())
            return p, b, [], False
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "broadcast_network"):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        recipients = svc.broadcast_recipients(conn, audiences, network_id, user_ids, actor, only_unmarked)
        if not recipients:
            raise ServiceError("Среди выбранных никого нет" if only_unmarked is None
                               else "Все выбранные уже отметили график на завтра", 422, "no_recipients")
        html = richtext.plain_to_html(question)
        if description_html:
            html = html + "\n\n" + description_html
        clean, text = svc.prepare_message(html)
        if media_file_id and len(clean) > 4000:
            raise ServiceError("Слишком длинный текст", 422, "too_long")
        audience = ",".join(audiences) if isinstance(audiences, list) else (audiences or "")
        if only_unmarked is not None:
            audience = ",".join(x for x in (audience, svc.UNMARKED) if x)
        b = svc._insert_broadcast(
            conn, admin_tg=actor["telegram_id"], audience=audience, text=text, clean=clean, signed=signed,
            recipients=len(recipients), media=media_file_id, require_ack=False, network_id=network_id,
            user_ids=user_ids, media_kind=media_kind, allow_reply=False, signature=signature,
            ack_deadline_min=None, ack_fine_units=None)
        stamp = now.isoformat(timespec="seconds")
        cur = conn.execute(
            """INSERT INTO polls (broadcast_id, question, description, description_html, multiple, show_names,
                                  allow_suggest, allow_change, random_order, quiz, deadline_min, deadline_at,
                                  deadline_value, deadline_unit, reward_type, reward_amount, reward_text,
                                  penalty_type, penalty_amount, status, results_sent, created_by, created_at, key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?)""",
            (b["id"], question, description, description_html, int(multiple), int(show_names), int(allow_suggest),
             int(allow_change), int(random_order), int(quiz), deadline_min, deadline_at, deadline_value, deadline_unit,
             rewards["reward_type"], rewards["reward_amount"], rewards["reward_text"],
             rewards["penalty_type"], rewards["penalty_amount"], actor["telegram_id"], stamp, key))
        poll_id = cur.lastrowid
        for i, o in enumerate(cleaned):
            conn.execute("INSERT INTO poll_options (poll_id, position, text, correct, suggested_by, created_at) "
                         "VALUES (?, ?, ?, ?, NULL, ?)", (poll_id, i, o["text"], int(o["correct"]), stamp))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="POLL_CREATED", key=key,
                  new={"poll": poll_id, "broadcast": b["id"]}, description=question)
    return get(conn, poll_id), b, recipients, True


def vote(conn: sqlite3.Connection, user: dict, poll_id: int, option_ids: list, key: str,
         now: datetime | None = None) -> tuple[dict, bool]:
    """Cast (or replace, when allow_change) the person's answer: the whole set is rewritten in one transaction."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return view(conn, get(conn, poll_id), user, now), False
        user = _fresh_actor(conn, user)
        poll = readable(conn, user, poll_id)
        if poll["status"] != "active":
            raise ServiceError("Опрос уже закрыт", 409, "closed")
        ids = list(dict.fromkeys(option_ids or []))
        if not ids or any(isinstance(i, bool) or not isinstance(i, int) for i in ids):
            raise ServiceError("Выберите вариант", 422, "bad_options")
        valid = {o["id"] for o in _options(conn, poll["id"])}
        if any(i not in valid for i in ids):
            raise ServiceError("Вариант не найден", 422, "bad_options")
        if not poll["multiple"] and len(ids) != 1:
            raise ServiceError("Можно выбрать только один вариант", 422, "single_choice")
        already = conn.execute("SELECT 1 FROM poll_votes WHERE poll_id = ? AND user_id = ? LIMIT 1",
                               (poll["id"], user["id"])).fetchone()
        if already and not poll["allow_change"]:
            raise ServiceError("Ответ уже дан — изменение выключено", 409, "already_voted")
        conn.execute("DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ?", (poll["id"], user["id"]))
        stamp = (now or now_local()).isoformat(timespec="seconds")
        for oid in ids:
            conn.execute("INSERT INTO poll_votes (poll_id, option_id, user_id, created_at) VALUES (?, ?, ?, ?)",
                         (poll["id"], oid, user["id"], stamp))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="POLL_VOTED", key=key,
                  new={"poll": poll["id"], "options": ids})
    return view(conn, get(conn, poll_id), user, now), True


def suggest(conn: sqlite3.Connection, user: dict, poll_id: int, text: str, key: str,
            now: datetime | None = None) -> tuple[dict, bool]:
    """A participant proposes a new option (when allow_suggest). Suggested options are never «correct» in a quiz."""
    _check_key(key)
    text = " ".join((text or "").split())[:MAX_OPTION]
    with transaction(conn):
        if _seen(conn, key):
            return view(conn, get(conn, poll_id), user, now), False
        user = _fresh_actor(conn, user)
        poll = readable(conn, user, poll_id)
        if poll["status"] != "active":
            raise ServiceError("Опрос уже закрыт", 409, "closed")
        if not poll["allow_suggest"]:
            raise ServiceError("Предложение вариантов выключено", 403, "no_suggest")
        if not text:
            raise ServiceError("Напишите вариант", 422, "bad_options")
        opts = _options(conn, poll["id"])
        if any(o["text"].casefold() == text.casefold() for o in opts):
            raise ServiceError("Такой вариант уже есть", 409, "duplicate_option")
        used = conn.execute("SELECT COUNT(*) FROM poll_options WHERE poll_id = ? AND suggested_by = ?",
                            (poll["id"], user["id"])).fetchone()[0]
        if used >= MAX_SUGGESTIONS_PER_USER:
            raise ServiceError(f"Не больше {MAX_SUGGESTIONS_PER_USER} своих вариантов", 409, "suggest_limit")
        if len(opts) >= MAX_OPTIONS_TOTAL:
            raise ServiceError(f"Вариантов уже {MAX_OPTIONS_TOTAL}", 409, "options_limit")
        pos = max((o["position"] for o in opts), default=-1) + 1
        stamp = (now or now_local()).isoformat(timespec="seconds")
        conn.execute("INSERT INTO poll_options (poll_id, position, text, correct, suggested_by, created_at) "
                     "VALUES (?, ?, ?, 0, ?, ?)", (poll["id"], pos, text, user["id"], stamp))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="POLL_OPTION_SUGGESTED",
                  key=key, new={"poll": poll["id"], "text": text})
    return view(conn, get(conn, poll_id), user, now), True


def close(conn: sqlite3.Connection, actor: dict, poll_id: int, key: str,
          now: datetime | None = None) -> tuple[dict, bool]:
    """The author (or whoever may write to everyone) closes the poll by hand; the caller sends the results."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, poll_id), False
        actor = _fresh_actor(conn, actor)
        poll = get(conn, poll_id)
        if poll is None or poll["deleted_at"]:
            raise ServiceError("Опрос не найден", 404, "not_found")
        if not can_manage(conn, actor, poll):
            raise ServiceError("Закрывает только автор или владелец", 403, "forbidden")
        if poll["status"] == "closed":
            return poll, False
        stamp = (now or now_local()).isoformat(timespec="seconds")
        conn.execute("UPDATE polls SET status = 'closed', closed_at = ?, closed_reason = 'manual', results_sent = 1 "
                     "WHERE id = ? AND status = 'active'", (stamp, poll_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="POLL_CLOSED", key=key,
                  new={"poll": poll_id, "reason": "manual"})
    return get(conn, poll_id), True


def due(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """The scheduler's step: close the polls whose deadline has come, once (results_sent). The caller notifies."""
    now = now or now_local()
    stamp = now.isoformat(timespec="seconds")
    out = []
    rows = conn.execute("SELECT * FROM polls WHERE status = 'active' AND deleted_at IS NULL "
                        "AND deadline_at IS NOT NULL AND deadline_at <= ? ORDER BY id", (stamp,)).fetchall()
    for row in rows:
        poll = dict(row)
        author = svc.get_user_by_tg(conn, poll["created_by"])
        with transaction(conn):
            cur = conn.execute("UPDATE polls SET status = 'closed', closed_at = ?, closed_reason = 'deadline', "
                               "results_sent = 1 WHERE id = ? AND status = 'active'", (stamp, poll["id"]))
            done = cur.rowcount
            if done:
                log_event(conn, user_id=author["id"], actor_id=0, event_type="POLL_CLOSED", key=svc.new_key(),
                          new={"poll": poll["id"], "reason": "deadline"})
        if done:
            out.append(get(conn, poll["id"]))
    return out


# ---------------------------------------------------------------- lifecycle (11.12, как у событий)

def _load_manage(conn: sqlite3.Connection, actor: dict, poll_id: int) -> tuple[dict, dict]:
    poll = get(conn, poll_id)
    if poll is None or poll["deleted_at"]:
        raise ServiceError("Опрос не найден", 404, "not_found")
    actor = _fresh_actor(conn, actor)
    if not can_manage(conn, actor, poll):
        raise ServiceError("Меняет только автор или владелец", 403, "forbidden")
    return actor, poll


def set_visibility(conn: sqlite3.Connection, actor: dict, poll_id: int, hidden: bool, key: str) -> tuple[dict, bool]:
    """Скрыть опрос из ленты участников / показать снова (результаты и голоса сохраняются)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, poll_id), False
        actor, poll = _load_manage(conn, actor, poll_id)
        visibility = "hidden" if hidden else "shown"
        conn.execute("UPDATE polls SET visibility = ?, hidden_at = ?, version = version + 1, updated_at = ? WHERE id = ?",
                     (visibility, now_local().isoformat(timespec="seconds") if hidden else None,
                      now_local().isoformat(timespec="seconds"), poll_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"],
                  event_type="POLL_HIDDEN" if hidden else "POLL_SHOWN", key=key,
                  old={"visibility": poll["visibility"]}, new={"poll": poll_id, "visibility": visibility})
    return get(conn, poll_id), True


def delete(conn: sqlite3.Connection, actor: dict, poll_id: int, key: str) -> tuple[dict, bool]:
    """Мягкое удаление: опрос исчезает для всех, история и голоса остаются в базе. Сообщения в Telegram
    удаляет вызывающий (notify.delete_broadcast) — окно 48 ч."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, poll_id), False
        actor, poll = _load_manage(conn, actor, poll_id)
        conn.execute("UPDATE polls SET deleted_at = ?, version = version + 1, updated_at = ? WHERE id = ?",
                     (now_local().isoformat(timespec="seconds"), now_local().isoformat(timespec="seconds"), poll_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="POLL_DELETED", key=key,
                  new={"poll": poll_id}, description=poll["question"])
    return get(conn, poll_id), True


# поля, которые нельзя менять после первого голоса (варианты и тип голосования обесценили бы голоса)
_LOCKED_AFTER_VOTES = {"options", "multiple", "quiz", "allow_change", "allow_suggest",
                       "reward_type", "reward_amount", "reward_text", "penalty_type", "penalty_amount"}


def update(conn: sqlite3.Connection, actor: dict, poll_id: int, version: int, changes: dict, key: str,
           now: datetime | None = None) -> tuple[dict, bool, bool]:
    """Правка опроса (образец events.update): оптимистичная блокировка по version (409 stale). До первого
    голоса — всё; после — только вопрос/описание/срок/тумблеры показа (варианты и тип заблокированы, 409
    has_votes). Возвращает (poll, changed, message_changed): message_changed — править отправленное сообщение."""
    _check_key(key)
    now = now or now_local()
    changes = changes or {}
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, poll_id), False, False
        actor, poll = _load_manage(conn, actor, poll_id)
        if version is not None and version != poll["version"]:
            raise ServiceError("Данные устарели: кто-то уже изменил опрос. Откройте заново", 409, "stale")
        voted = _has_votes(conn, poll_id)
        if voted and any(k in _LOCKED_AFTER_VOTES for k in changes):
            raise ServiceError("Варианты и тип голосования нельзя менять после первого голоса", 409, "has_votes")
        fields: dict = {}
        message_changed = False
        if "question" in changes:
            q = " ".join((changes["question"] or "").split())[:MAX_QUESTION]
            if not q:
                raise ServiceError("Напишите вопрос опроса", 422, "question_required")
            fields["question"] = q
            message_changed = message_changed or q != poll["question"]
        if "description" in changes:
            dh, d = events.clean_description(changes["description"])
            fields["description_html"], fields["description"] = dh, d
            message_changed = message_changed or dh != poll["description_html"]
        for t in ("show_names", "random_order", "allow_suggest", "allow_change", "multiple", "quiz"):
            if t in changes:
                fields[t] = int(bool(changes[t]))
        if any(k in changes for k in ("deadline_min", "deadline_value", "deadline_unit")):
            at, dmin, dval, dunit = _deadline_fields(now, changes.get("deadline_min"),
                                                   changes.get("deadline_value"), changes.get("deadline_unit"))
            fields.update(deadline_at=at, deadline_min=dmin, deadline_value=dval, deadline_unit=dunit)
        new_quiz = bool(fields.get("quiz", poll["quiz"]))
        if "options" in changes:
            cleaned = _clean_options(changes["options"], new_quiz)
            conn.execute("DELETE FROM poll_options WHERE poll_id = ? AND suggested_by IS NULL", (poll_id,))
            stamp = now.isoformat(timespec="seconds")
            base = conn.execute("SELECT COALESCE(MAX(position), -1) FROM poll_options WHERE poll_id = ?", (poll_id,)).fetchone()[0]
            for i, o in enumerate(cleaned):
                conn.execute("INSERT INTO poll_options (poll_id, position, text, correct, suggested_by, created_at) "
                             "VALUES (?, ?, ?, ?, NULL, ?)", (poll_id, base + 1 + i, o["text"], int(o["correct"]), stamp))
        if any(k in changes for k in ("reward_type", "reward_amount", "reward_text", "penalty_type", "penalty_amount")):
            rw = _clean_rewards(new_quiz, changes.get("reward_type", poll["reward_type"]),
                                changes.get("reward_amount", poll["reward_amount"]),
                                changes.get("reward_text", poll["reward_text"]),
                                changes.get("penalty_type", poll["penalty_type"]),
                                changes.get("penalty_amount", poll["penalty_amount"]))
            fields.update(rw)
        if not fields and "options" not in changes:
            return poll, False, False
        fields["version"] = poll["version"] + 1
        fields["updated_at"] = now.isoformat(timespec="seconds")
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE polls SET {sets} WHERE id = ?", (*fields.values(), poll_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="POLL_UPDATED", key=key,
                  new={"poll": poll_id, "version": fields["version"]})
    return get(conn, poll_id), True, message_changed


# ---------------------------------------------------------------- награды викторины (11.12)

def settle_rewards(conn: sqlite3.Connection, poll: dict) -> list[dict]:
    """Применяется ПОСЛЕ закрытия (вне транзакции закрытия — finance.create/lp.op открывают свои транзакции).
    Идемпотентно по стабильным ключам. За правильный ответ — награда (money/lp/prize), за неправильный —
    штраф (money=вычет ₽ владельцем/lp). Правильный = выбранный набор в точности равен набору correct.
    Без права автора на начисление — пропуск (закрытие не падает). Возвращает список уведомлений."""
    if not poll["quiz"] or poll["deleted_at"]:
        return []
    rt, pt = poll["reward_type"], poll["penalty_type"]
    if rt == "none" and pt == "none":
        return []
    actor = svc.get_user_by_tg(conn, poll["created_by"])
    if actor is None:
        return []
    correct_ids = {o["id"] for o in _options(conn, poll["id"]) if o["correct"]}
    voters: dict[int, set] = {}
    for r in conn.execute("SELECT user_id, option_id FROM poll_votes WHERE poll_id = ?", (poll["id"],)):
        voters.setdefault(r["user_id"], set()).add(r["option_id"])
    notices = []
    for uid, ids in voters.items():
        target = svc.get_user(conn, uid)
        if target is None or target["id"] == actor["id"]:
            continue
        ok = bool(ids) and ids == correct_ids
        if ok and rt != "none":
            n = _grant(conn, actor, target, poll, rt, poll["reward_amount"], poll["reward_text"], True)
        elif not ok and pt != "none":
            n = _grant(conn, actor, target, poll, pt, poll["penalty_amount"], None, False)
        else:
            n = None
        if n:
            notices.append(n)
    return notices


def _grant(conn: sqlite3.Connection, actor: dict, target: dict, poll: dict, typ: str, amount, text, correct: bool):
    title = poll["question"]
    reason = f"{'Правильный' if correct else 'Неправильный'} ответ — опрос «{title}»"
    key = f"poll-{'reward' if correct else 'penalty'}:{poll['id']}:{target['id']}"
    if typ == "prize":
        return {"user_id": target["id"], "kind": "prize", "text": text, "correct": correct}
    if typ == "money":
        ftype = "bonus" if correct else "deduction"
        try:
            res = finance.create(conn, actor, target["id"], ftype, amount, reason, key)
        except ServiceError:
            return None
        if not res.changed:
            return None
        return {"user_id": target["id"], "kind": ftype, "amount": res.tx["amount"], "tx": res.tx, "correct": correct}
    if typ == "lp":
        if not perms.can(actor, "lp", target):
            return None
        kind = "award" if correct else "deduct"
        try:
            tx, changed = lp.op(conn, actor, target["id"], kind, None, "Викторина", amount, reason, None, key)
        except ServiceError:
            return None
        if not changed:
            return None
        return {"user_id": target["id"], "kind": "lp_" + kind, "amount": abs(tx["delta"]), "tx": tx, "correct": correct}
    return None
