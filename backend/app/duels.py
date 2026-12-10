"""«Дуэль» (10.12, просьба заказчика): one against one — only with both people's consent.

A manager picks two employees, writes the terms and the stake; both get a challenge. The duel is on when both
have pressed «Принять»; a refusal — or no answer before the start — and it doesn't take place.

Where the result comes from (`source`):
    entries — each rival sends a number and a screenshot inside the duel, the manager confirms them;
    report  — the accepted shift report for the chosen day (nothing is sent here);
    event   — the duel is tied to an event: whoever has more confirmed in it when the event finishes wins.

The format (`format`):
    first — «Кто первым сделает N»: over the moment the result is confirmed;
    most  — «Кто больше сделает за период»: the totals when the time is up. Equal — a draw, no stake.

The stake (`stake_type`): a fine to the loser in units (a trainer's goes for approval, like any fine), a
transfer from the loser to the winner (a bonus and a deduction of one sum; set by owners and admins), the
manager's own prize as a text, or none. It is applied by itself when the result is known — once
(`duel-stake:<id>`); when it can't be (the arranger has left), the reason is kept and a manager applies it by hand.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import events, finance, lifecycle, limits, reports, richtext
from . import permissions as perms
from . import services as svc
from .config import settings
from .db import transaction
from .media import photo_url
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import ddmm, now_local

MAX_TITLE = 80
MAX_STAKE_TEXT = 200
MAX_REASON = 300
MAX_TARGET = 1_000_000
BUFFER_MIN = 10                   # after the timer the last results wait to be checked
WAIT_MAX = timedelta(days=3)      # ...but a result nobody checked holds the finish no longer than this
ANSWER_MAX = timedelta(hours=24)  # an offer never hangs open longer than a day
CLOSED_KEEP = timedelta(days=1)   # a duel that didn't take place stays in the lists for a day
REPORT_AGE = timedelta(days=30)   # a duel by a report — for a shift no older than a month

ENTRIES, REPORT, EVENT = "entries", "report", "event"
SOURCES = (ENTRIES, REPORT, EVENT)
FIRST, MOST = "first", "most"
FORMATS = (FIRST, MOST)
NONE, FINE, TRANSFER, PRIZE = "none", "fine", "transfer", "prize"
STAKES = (NONE, FINE, TRANSFER, PRIZE)
MONEY = (FINE, TRANSFER)
ARRANGERS = (perms.OWNER, perms.ADMIN, perms.TRAINER, perms.INSTRUCTOR)
ACCEPTED = limits.ACCEPTED  # the report states that count: approved, auto_approved, approved_team
OPEN = ("offered", "active")
_dt = events._dt


@dataclass
class Side:
    """What one rival has confirmed so far."""
    value: int = 0
    pending: int = 0               # results still waiting for the manager's check
    reached_at: str | None = None  # when the result that reached the goal was accepted — who was first
    done: bool = False             # report: the accepted report is in, nothing more changes


@dataclass
class Review:
    entry: dict
    duel: dict
    changed: bool
    finished: dict | None = None   # the race is over: the duel was closed by this very confirmation


# ---------------------------------------------------------------- reads


def get(conn: sqlite3.Connection, duel_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM duels WHERE id = ?", (duel_id,)).fetchone()
    return dict(row) if row else None


def get_entry(conn: sqlite3.Connection, entry_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM duel_entries WHERE id = ?", (entry_id,)).fetchone()
    return dict(row) if row else None


def entries(conn: sqlite3.Connection, duel_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM duel_entries WHERE duel_id = ? ORDER BY id", (duel_id,))]


def accepted(duel: dict, user_id: int | None) -> bool:
    return bool(user_id == duel["user_a"] and duel["accepted_a_at"] or user_id == duel["user_b"] and duel["accepted_b_at"])


def rival_of(duel: dict, user_id: int) -> int:
    return duel["user_b"] if user_id == duel["user_a"] else duel["user_a"]


def stake_txs(conn: sqlite3.Connection, duel: dict) -> list[dict]:
    try:
        ids = json.loads(duel.get("stake_tx") or "[]")
    except (TypeError, ValueError):
        return []
    found = [finance.get(conn, i) for i in ids if isinstance(i, int)]
    return [t for t in found if t is not None]


# ---------------------------------------------------------------- who may


def may_arrange(actor: dict | None) -> bool:
    """Кто устраивает дуэли: владелец, администратор, тренер, инструктор — или тумблер «Дуэли — может устраивать»."""
    return perms.is_staff(actor) and (perms.role_of(actor) in ARRANGERS or perms.has_grant(actor, "duels"))


def whole_team(actor: dict | None) -> bool:
    """Владелец, администратор — или тумблер «Дуэли — вся команда»."""
    return perms.sees_everyone(actor) or perms.has_grant(actor, "duels_all")


def can_manage(conn: sqlite3.Connection, actor: dict | None, duel: dict) -> bool:
    """Заявки проверяет и отменяет тот, кому подчиняются оба соперника; владелец, администратор и тумблер «вся
    команда» — любую дуэль. Сам по себе тумблер «может устраивать» круг не расширяет."""
    if not perms.is_staff(actor):
        return False
    if whole_team(actor):
        return True
    return all(perms.manages(actor, svc.get_user(conn, duel[k])) for k in ("user_a", "user_b"))


# ---------------------------------------------------------------- what is written on the screen


def _num(n: int | None) -> str:
    """1 000 with a non-breaking space — the number never tears on a narrow card."""
    return f"{n:,}".replace(",", "\u00a0")


def rule(conn: sqlite3.Connection, duel: dict) -> str:
    """«Кто первым сделает 30 шт. — по заявкам» / «Кто больше сделает за период — по отчёту за 10.12»."""
    what = (f"Кто первым сделает {_num(duel['target'])}\u00a0шт." if duel["format"] == FIRST
            else "Кто больше сделает за период")
    if duel["source"] == REPORT:
        return f"{what} — по отчёту за {ddmm(date.fromisoformat(duel['report_date']))}"
    if duel["source"] == EVENT:
        return f"{what} — по событию «{(events.get(conn, duel['event_id']) or {}).get('title', '')}»"
    return f"{what} — по заявкам"


def how_to_win(conn: sqlite3.Connection, duel: dict) -> str:
    tie = " Поровну — ничья, ставка не применяется."
    if duel["source"] == ENTRIES:
        if duel["format"] == FIRST:
            return "Дошли до цели — сдайте число и скриншот. Победит тот, чей результат подтвердят первым."
        return "Сдавайте результаты со скриншотом — подтверждённые складываются. Победит тот, у кого к финишу больше." + tie
    if duel["source"] == REPORT:
        start = f"Сдавать ничего не нужно: считается принятый отчёт за смену {ddmm(date.fromisoformat(duel['report_date']))}. "
        return (start + "Победит тот, чей отчёт с нужным фактом примут первым." if duel["format"] == FIRST
                else start + "Победит тот, у кого факт больше." + tie)
    return "Сдавать ничего не нужно: считается подтверждённое в событии. Победит тот, у кого к финишу события больше." + tie


def stake_line(duel: dict) -> str:
    """«Проигравший — штраф 3 шт.» / «Проигравший платит победителю 1 000 ₽» / «Проигравший — энергетик»."""
    if duel["stake_type"] == FINE:
        return f"Проигравший — штраф {_num(duel['stake_amount'])}\u00a0шт."
    if duel["stake_type"] == TRANSFER:
        return f"Проигравший платит победителю {_num(duel['stake_amount'])}\u00a0₽"
    if duel["stake_type"] == PRIZE:
        return f"Проигравший — {duel['stake_text']}"
    return "Без ставки"


def stake_outcome(conn: sqlite3.Connection, duel: dict) -> str | None:
    """After the finish: what became of the stake — «Штраф 3 шт. — на согласовании», «Ставка не применяется»…"""
    if duel["status"] != "finished":
        return None
    if duel["stake_error"]:
        return f"Ставка не начислена: {duel['stake_error']}"
    if duel["result"] != "win":
        return "Без ставки" if duel["stake_type"] == NONE else "Ставка не применяется"
    if duel["stake_type"] == NONE:
        return "Без ставки"
    if duel["stake_type"] == PRIZE:
        return f"Приз: {duel['stake_text']}"
    txs = stake_txs(conn, duel)
    if not txs:
        return None  # the money is moving right now
    if duel["stake_type"] == FINE:
        state = {"active": "начислен", "pending_admin_approval": "на согласовании", "rejected": "отклонён",
                 "cancelled": "аннулирован"}.get(txs[0]["status"])
        return f"Штраф {_num(duel['stake_amount'])} шт. — {state}" if state else None
    return f"Перевод {_num(duel['stake_amount'])} ₽ победителю — начислен"


def decided_text(conn: sqlite3.Connection, entry: dict) -> str:
    """«Уже решено: ✅ Подтверждено — Максим Селезнев в 18:05»."""
    user = svc.get_user_by_tg(conn, entry["reviewed_by"]) if entry["reviewed_by"] else None
    text = "Уже решено: ✅ Подтверждено" if entry["status"] == "confirmed" else "Уже решено: ❌ Отклонено"
    if user:
        text += f" — {svc.full_name(user)}"
    if entry["reviewed_at"]:
        text += f" в {entry['reviewed_at'][11:16]}"
    return text


# ---------------------------------------------------------------- the results


def _side_entries(conn: sqlite3.Connection, duel: dict, user_id: int) -> Side:
    side = Side()
    for e in entries(conn, duel["id"]):
        if e["user_id"] != user_id:
            continue
        if e["status"] == "confirmed":
            if duel["format"] == FIRST:
                side.value = max(side.value, e["value"])
                side.reached_at = min(side.reached_at or e["reviewed_at"], e["reviewed_at"])
            else:
                side.value += e["value"]
        elif e["status"] == "pending_review":
            side.pending += 1
    return side


def _side_report(conn: sqlite3.Connection, duel: dict, user_id: int) -> Side:
    shift = svc.get_user_shift_on(conn, user_id, date.fromisoformat(duel["report_date"]))
    if shift is None:
        return Side()
    if shift["report_state"] in ACCEPTED:
        report = reports.latest(conn, shift["id"])
        return Side(value=shift["fact_volume"] or 0, done=True,
                    reached_at=(report["reviewed_at"] if report else None) or shift["updated_at"])
    return Side(pending=1) if shift["report_state"] == "pending_review" else Side()


def tied_event(conn: sqlite3.Connection, duel: dict) -> dict | None:
    """The event a duel is tied to (even a deleted one — such a duel is cancelled)."""
    return events.get(conn, duel["event_id"]) if duel["source"] == EVENT else None


def sides(conn: sqlite3.Connection, duel: dict) -> tuple[Side, Side]:
    """(A's, B's) — what each rival has confirmed by the duel's source."""
    ids = (duel["user_a"], duel["user_b"])
    if duel["source"] == ENTRIES:
        return _side_entries(conn, duel, ids[0]), _side_entries(conn, duel, ids[1])
    if duel["source"] == REPORT:
        return _side_report(conn, duel, ids[0]), _side_report(conn, duel, ids[1])
    event = tied_event(conn, duel)
    if event is None or event["deleted_at"]:
        return Side(), Side()
    board = {r["user_id"]: r for r in events.leaderboard(conn, event)}
    return tuple(Side(value=board[i]["confirmed"], pending=int(board[i]["pending"] > 0)) if i in board else Side()
                 for i in ids)


def _decide(duel: dict, a: Side, b: Side) -> tuple[int | None, str]:
    """(The winner's id or None, 'win' | 'draw' | 'none' — nobody reached the goal)."""
    me, other = duel["user_a"], duel["user_b"]
    if duel["format"] == FIRST:
        target = duel["target"] or 1
        reached = (a.value >= target, b.value >= target)
        if not any(reached):
            return None, "none"
        if reached[0] != reached[1]:
            return (me if reached[0] else other), "win"
        # both: the earlier confirmation wins; at the same moment — the bigger result; then a draw
        if a.reached_at != b.reached_at:
            return (me if (a.reached_at or "") < (b.reached_at or "") else other), "win"
        if a.value != b.value:
            return (me if a.value > b.value else other), "win"
        return None, "draw"
    if a.value != b.value:
        return (me if a.value > b.value else other), "win"
    return None, "draw"


def _phase(duel: dict, now: datetime) -> str:
    if duel["status"] != "active":
        return duel["status"]
    if now < _dt(duel["starts_at"]):
        return "upcoming"
    if now < _dt(duel["ends_at"]):
        return "live"
    return "review"  # the time is up, the last results wait for the check


def _time_is_up(duel: dict, now: datetime, a: Side, b: Side) -> bool:
    """The timer and the buffer are over, and nothing waits for a check any more (or has waited too long)."""
    end = _dt(duel["ends_at"])
    return now >= end + timedelta(minutes=BUFFER_MIN) and (not (a.pending or b.pending) or now >= end + WAIT_MAX)


def _ready(conn: sqlite3.Connection, duel: dict, now: datetime) -> bool:
    """Is it time to count the results?"""
    event = tied_event(conn, duel)
    if event is not None:  # the event's own finish already waited for its buffer and its last checks
        return event["status"] == "finished"
    a, b = sides(conn, duel)
    if duel["format"] == FIRST:
        target = duel["target"] or 1
        return a.value >= target or b.value >= target or _time_is_up(duel, now, a, b)
    # two accepted reports are in — nothing more changes; otherwise the timer decides
    return (duel["source"] == REPORT and a.done and b.done) or _time_is_up(duel, now, a, b)


def _settle(conn: sqlite3.Connection, duel: dict, now: datetime) -> dict | None:
    """Inside a transaction: count what is confirmed and close the duel. None — another run (or a tap) was first."""
    a, b = sides(conn, duel)
    winner, result = _decide(duel, a, b)
    flipped = conn.execute(
        """UPDATE duels SET status = 'finished', result = ?, winner_id = ?, finished_at = ?, version = version + 1
           WHERE id = ? AND status = 'active'""",
        (result, winner, now.isoformat(timespec="seconds"), duel["id"])).rowcount
    if not flipped:
        return None
    log_event(conn, user_id=winner or duel["user_a"], actor_id=0, event_type="DUEL_FINISHED", key=svc.new_key(),
              new={"duel": duel["id"], "winner": winner, "result": result, "score": [a.value, b.value]},
              description=duel["title"])
    return get(conn, duel["id"])


def _close(conn: sqlite3.Connection, duel: dict, status: str, reason: str | None, now: datetime) -> bool:
    """Inside a transaction: over without a result (a refusal, no answer, cancelled). False — closed by someone first."""
    return bool(conn.execute(
        """UPDATE duels SET status = ?, reason = ?, finished_at = ?, version = version + 1
           WHERE id = ? AND status IN ('offered', 'active')""",
        (status, (reason or "")[:MAX_REASON] or None, now.isoformat(timespec="seconds"), duel["id"])).rowcount)


# ---------------------------------------------------------------- the stake


def stake_key(duel: dict) -> str:
    return f"duel-stake:{duel['id']}"


def _move_stake(conn: sqlite3.Connection, duel: dict, actor: dict | None) -> list[dict]:
    """Outside a transaction: the money of a won stake — by the arranger, or by whoever applies it by hand."""
    actor = actor or svc.get_user_by_tg(conn, duel["created_by"])
    if actor is None or not perms.is_staff(actor):
        raise ServiceError("Устроивший дуэль больше не руководит — ставку начисляет владелец или администратор",
                           403, "no_actor")
    loser = rival_of(duel, duel["winner_id"])
    if duel["stake_type"] == FINE:  # the usual fine: an owner's or an admin's at once, a trainer's for approval
        return [finance.create(conn, actor, loser, "fine", None, f"Проигрыш в дуэли «{duel['title']}»",
                               stake_key(duel), units=duel["stake_amount"]).tx]
    return finance.duel_transfer(conn, actor, duel["winner_id"], loser, duel["stake_amount"], duel["title"],
                                 stake_key(duel))


def apply_stake(conn: sqlite3.Connection, duel: dict, actor: dict | None = None, retry: bool = False,
                log_key: str | None = None) -> dict:
    """The stake of a finished duel — by itself and once (call outside a transaction). A draw or no result — the
    stake isn't applied. When the money can't move (the arranger left, lost the right), the reason is kept; a
    manager then applies it by hand (`retry`). Returns {duel, txs, error, refused, changed — the money moved now}."""
    fresh = get(conn, duel["id"])
    if fresh["stake_tx"] is not None or (fresh["stake_error"] is not None and not retry):
        return {"duel": fresh, "txs": stake_txs(conn, fresh), "error": fresh["stake_error"], "refused": None,
                "changed": False}
    duel, key = fresh, stake_key(fresh)
    txs: list[dict] = []
    refused: ServiceError | None = None
    recovered = False
    if duel["stake_type"] in MONEY and duel["result"] == "win":
        if _seen(conn, key):  # the money moved, the record didn't (a restart in between) — pick it up
            txs, recovered = finance.made_by_key(conn, key), True
        else:
            try:
                txs = _move_stake(conn, duel, actor)
            except ServiceError as exc:
                refused = exc
    with transaction(conn):
        # a refusal is kept as the reason to show — it never logs the request's key: the same tap must be able
        # to come again once the manager with the right presses it
        written = conn.execute("UPDATE duels SET stake_tx = ?, stake_error = ? WHERE id = ? AND stake_tx IS NULL",
                               (json.dumps([t["id"] for t in txs]) if refused is None else None,
                                refused.message if refused else None, duel["id"])).rowcount
        if written and (txs or refused is None):
            log_event(conn, user_id=rival_of(duel, duel["winner_id"]) if duel["winner_id"] else duel["user_a"],
                      actor_id=actor["telegram_id"] if actor else 0, event_type="DUEL_STAKE",
                      key=log_key or svc.new_key(), new={"duel": duel["id"], "tx": [t["id"] for t in txs]},
                      description=duel["title"])
    fresh = get(conn, duel["id"])
    return {"duel": fresh, "txs": stake_txs(conn, fresh), "error": fresh["stake_error"], "refused": refused,
            "changed": bool(txs) and not recovered}


def stake(conn: sqlite3.Connection, actor: dict, duel_id: int, key: str) -> dict:
    """«Начислить ставку» — by hand, when it couldn't be applied by itself."""
    _check_key(key)
    with transaction(conn):
        duel = get(conn, duel_id)
        if duel is None:
            raise ServiceError("Дуэль не найдена", 404, "not_found")
        if _seen(conn, key):
            return {"duel": duel, "txs": stake_txs(conn, duel), "changed": False}
        actor = _fresh_actor(conn, actor)
        if not can_manage(conn, actor, duel):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if duel["status"] != "finished" or duel["result"] != "win" or duel["stake_type"] not in MONEY:
            raise ServiceError("По этой дуэли ставить нечего", 409, "no_stake")
        if duel["stake_tx"] is not None:
            raise ServiceError("Ставка уже начислена", 409, "already_paid")
    result = apply_stake(conn, duel, actor, retry=True, log_key=key)
    if result["error"]:
        raise result["refused"] or ServiceError(result["error"], 409, "stake_failed")
    return result


# ---------------------------------------------------------------- lists and the picture for the screen


def _kept(duel: dict, now: datetime, days: int) -> bool:
    """The open ones, the recently finished, and those that didn't take place — for a day."""
    if duel["status"] in OPEN:
        return True
    if not duel["finished_at"]:
        return False
    keep = timedelta(days=days) if duel["status"] == "finished" else CLOSED_KEEP
    return _dt(duel["finished_at"]) + keep >= now


def mine(conn: sqlite3.Connection, user: dict, now: datetime | None = None, limit: int = 30) -> list[dict]:
    """The person's duels: first the offer that waits for this very answer, then the other open ones, then the
    newest."""
    now = now or now_local()
    days = lifecycle.hide_after_days(conn)
    me = user["id"]
    rows = conn.execute(
        """SELECT * FROM duels WHERE ? IN (user_a, user_b)
           ORDER BY (status = 'offered' AND ((user_a = ? AND accepted_a_at IS NULL)
                                             OR (user_b = ? AND accepted_b_at IS NULL))) DESC,
                    (status IN ('offered','active')) DESC, id DESC""", (me, me, me)).fetchall()
    return [d for r in rows if _kept(d := dict(r), now, days)][:limit]


def managed(conn: sqlite3.Connection, viewer: dict, limit: int = 100) -> list[dict]:
    """The admin list: everything the viewer has a hand in, the open ones first, the newest first."""
    rows = conn.execute("SELECT * FROM duels ORDER BY (status IN ('offered','active')) DESC, id DESC LIMIT ?",
                        (limit,)).fetchall()
    return [d for r in rows if can_manage(conn, viewer, d := dict(r))]


def readable(conn: sqlite3.Connection, user: dict, duel_id: int) -> dict:
    """A duel the person may open: theirs, or one they manage."""
    duel = get(conn, duel_id)
    if duel is None or not (user["id"] in (duel["user_a"], duel["user_b"]) or can_manage(conn, user, duel)):
        raise ServiceError("Дуэль не найдена", 404, "not_found")
    return duel


def pending_entries(conn: sqlite3.Connection, viewer: dict) -> list[dict]:
    """The results of duels waiting for this manager's check."""
    out = []
    for r in conn.execute(
            """SELECT x.*, d.title, d.starts_at, d.user_a, d.user_b FROM duel_entries x JOIN duels d ON d.id = x.duel_id
               WHERE x.status = 'pending_review' AND d.status = 'active' ORDER BY x.id"""):
        duel = dict(r)
        if not can_manage(conn, viewer, duel):
            continue
        out.append({**_entry_view(conn, duel, dict(r)), "duel_id": duel["id"], "duel": duel["title"]})
    return out


def event_options(conn: sqlite3.Connection, viewer: dict, now: datetime | None = None) -> list[dict]:
    """Events a duel can be tied to right now: running or upcoming, not hidden, without a product."""
    now = now or now_local()
    out = []
    for e in events.managed(conn, viewer):
        if e["status"] == "active" and e["visibility"] != "hidden" and not e.get("product") and _dt(e["ends_at"]) > now:
            out.append({"id": e["id"], "title": e["title"], "rule": events.rule(e), "starts_at": e["starts_at"],
                        "ends_at": e["ends_at"]})
    return out


def _entry_view(conn: sqlite3.Connection, duel: dict, entry: dict) -> dict:
    user = svc.get_user(conn, entry["user_id"])
    reviewer = svc.get_user_by_tg(conn, entry["reviewed_by"]) if entry["reviewed_by"] else None
    minutes = (round((_dt(entry["submitted_at"]) - _dt(duel["starts_at"])).total_seconds() / 60)
               if _dt(entry["submitted_at"]) >= _dt(duel["starts_at"]) else None)
    return {"id": entry["id"], "user_id": entry["user_id"], "name": svc.full_name(user) if user else None,
            "attempt": entry["attempt"], "value": entry["value"], "status": entry["status"], "reason": entry["reason"],
            "submitted_at": entry["submitted_at"], "elapsed_min": minutes, "reviewed_at": entry["reviewed_at"],
            "reviewer": svc.full_name(reviewer) if reviewer else None,
            "photo_url": photo_url(entry["id"], kind="duel_entry")}


def _side_view(conn: sqlite3.Connection, duel: dict, user_id: int, side: Side, short: bool) -> dict:
    user = svc.get_user(conn, user_id)
    won = bool(duel["winner_id"]) and duel["winner_id"] == user_id
    return {"user_id": user_id, "name": (svc.short_name(user) if short else svc.full_name(user)) if user else "—",
            "accepted": accepted(duel, user_id), "score": side.value, "pending": side.pending, "won": won,
            "lost": bool(duel["winner_id"]) and not won}


def view(conn: sqlite3.Connection, duel: dict, viewer: dict | None = None, now: datetime | None = None) -> dict:
    """The duel for a screen: a rival sees the other as «Имя Ф.», a manager sees the whole of it."""
    now = now or now_local()
    manager = viewer is not None and can_manage(conn, viewer, duel)
    duellist = viewer is not None and viewer["id"] in (duel["user_a"], duel["user_b"])
    if not (manager or duellist):
        raise ServiceError("Дуэль не найдена", 404, "not_found")
    phase = _phase(duel, now)
    a, b = sides(conn, duel)
    history = entries(conn, duel["id"])
    own = [e for e in history if viewer and e["user_id"] == viewer["id"]]
    pending = any(e["status"] == "pending_review" for e in own)
    event = tied_event(conn, duel)
    mine_side, their_side = (a, b) if viewer and viewer["id"] == duel["user_a"] else (b, a)
    # a result on check: an entry of mine waiting for the decision, or — by reports — the report on review
    pending = pending or mine_side.pending > 0
    return {
        "id": duel["id"], "title": duel["title"], "description": duel["description"],
        "description_html": duel["description_html"] or (richtext.plain_to_html(duel["description"])
                                                         if duel["description"] else None),
        "photo_url": photo_url(duel["id"], kind="duel") if duel["photo_file_id"] else None,
        "created_at": duel["created_at"], "starts_at": duel["starts_at"], "ends_at": duel["ends_at"],
        "accept_until": duel["accept_until"], "status": duel["status"], "phase": phase, "version": duel["version"],
        "source": duel["source"], "format": duel["format"], "target": duel["target"], "rule": rule(conn, duel),
        "how_to_win": how_to_win(conn, duel), "report_date": duel["report_date"],
        "event": {"id": event["id"], "title": event["title"], "status": event["status"]} if event else None,
        "a": _side_view(conn, duel, duel["user_a"], a, not manager),
        "b": _side_view(conn, duel, duel["user_b"], b, not manager),
        "stake": {"type": duel["stake_type"], "amount": duel["stake_amount"], "text": duel["stake_text"],
                  "line": stake_line(duel)},
        "stake_outcome": stake_outcome(conn, duel),
        "stake_txs": [finance.public(t) for t in stake_txs(conn, duel)],
        "result": duel["result"], "winner_id": duel["winner_id"], "finished_at": duel["finished_at"],
        "reason": duel["reason"], "server_now": now.isoformat(timespec="seconds"), "can_manage": manager,
        # a manager sees every result of the duel, a rival — only their own (the other's are the rival's business)
        "entries": [_entry_view(conn, duel, e) for e in (history if manager else own)],
        "my": None if not duellist else {
            "accepted": accepted(duel, viewer["id"]),
            "rival_accepted": accepted(duel, rival_of(duel, viewer["id"])),
            # who gave up: the one who refused knows it themselves, the other only needs to know it wasn't them
            "rival_refused": duel["status"] == "declined" and accepted(duel, viewer["id"]),
            "rival_name": _side_view(conn, duel, rival_of(duel, viewer["id"]), their_side, True)["name"],
            "can_answer": phase == "offered" and not accepted(duel, viewer["id"]),
            "score": mine_side.value, "pending": pending, "rival_score": their_side.value,
            "can_submit": duel["source"] == ENTRIES and phase == "live" and not pending
                         and viewer.get("work_status") == "working",
            "not_working": viewer.get("work_status") != "working",
            "won": bool(duel["winner_id"]) and duel["winner_id"] == viewer["id"],
            "lost": bool(duel["winner_id"]) and duel["winner_id"] != viewer["id"],
        },
    }


# ---------------------------------------------------------------- making a duel


def _rival(conn: sqlite3.Connection, user_id) -> dict:
    """A duellist: a plain employee — active, visible, without the manager's rights (a manager isn't fined by a duel)."""
    user = svc.get_user(conn, user_id) if isinstance(user_id, int) and not isinstance(user_id, bool) else None
    if user is None or user["status"] != "approved" or user["account_state"] != "active" or user.get("hidden_at"):
        raise ServiceError("Соперник не найден среди сотрудников", 422, "bad_rival")
    if perms.is_staff(user):
        raise ServiceError(f"{svc.full_name(user)} — руководитель. В дуэли ставят сотрудников", 422, "bad_rival")
    return user


def create(conn: sqlite3.Connection, actor: dict, *, title: str, source: str, format: str, stake_type: str, key: str,
           user_a: int, user_b: int, description: str | None = None, photo_file_id: str | None = None,
           starts_at: datetime | None = None, ends_at: datetime | None = None, target: int | None = None,
           event_id: int | None = None, report_date: date | None = None, stake_amount: int | None = None,
           stake_text: str | None = None, now: datetime | None = None) -> dict:
    """A challenge to two people. The answer is awaited until the start (a duel on an event that already runs —
    until its finish), but never longer than a day."""
    now = now or now_local()
    title = " ".join((title or "").split())[:MAX_TITLE]
    if not title:
        raise ServiceError("Назовите дуэль", 422, "title_required")
    if source not in SOURCES:
        raise ServiceError("Выберите, откуда считается результат", 422, "bad_source")
    format = MOST if source == EVENT else format  # a duel by an event — whoever has more in it
    if format not in FORMATS:
        raise ServiceError("Выберите формат дуэли", 422, "bad_format")
    if format == FIRST and (isinstance(target, bool) or not isinstance(target, int) or not 0 < target <= MAX_TARGET):
        raise ServiceError("Для гонки нужна цель в штуках", 422, "target_required")
    description_html, description = events.clean_description(description)
    photo_file_id = lifecycle.clean_file_id(photo_file_id)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, conn.execute("SELECT id FROM duels WHERE key = ?", (key,)).fetchone()[0])
        actor = _fresh_actor(conn, actor)
        if not may_arrange(actor):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        a, b = _rival(conn, user_a), _rival(conn, user_b)
        if a["id"] == b["id"]:
            raise ServiceError("Нужны два разных человека", 422, "bad_rival")
        if not whole_team(actor) and not all(perms.manages(actor, u) for u in (a, b)):
            raise ServiceError("Для дуэли выбираются только люди, которыми вы руководите", 403, "forbidden")
        amount, text = _check_stake(actor, stake_type, stake_amount, stake_text)
        if source == EVENT:
            event = events.get(conn, event_id)
            if (event is None or event["deleted_at"] or event["status"] != "active" or event["visibility"] == "hidden"
                    or event.get("product")):
                raise ServiceError("Дуэль привязывается к живому или будущему событию без продукта", 409, "no_event")
            outsider = next((u for u in (a, b) if not events.eligible(event, u, conn)), None)
            if outsider is not None:
                raise ServiceError(f"{svc.full_name(outsider)} не участвует в этом событии", 422, "not_eligible")
            starts_at, ends_at = _dt(event["starts_at"]), _dt(event["ends_at"])
        elif source == REPORT:
            if not isinstance(report_date, date):
                raise ServiceError("Выберите день смены", 422, "bad_date")
            if report_date > now.date() or report_date < now.date() - REPORT_AGE:
                raise ServiceError("День смены — не позже сегодня и не старше месяца", 422, "bad_date")
            starts_at = datetime.combine(report_date, time(0, 0), tzinfo=settings.tz)
        event_id = event["id"] if source == EVENT else None
        report_date = report_date if source == REPORT else None
        if source != EVENT:
            if starts_at is None or ends_at is None or ends_at <= starts_at or ends_at - starts_at > timedelta(days=31):
                raise ServiceError("Таймер дуэли — от минуты до месяца", 422, "bad_range")
            # a report duel is made for a day that may have begun; everything else starts no earlier than now
            if ends_at <= now or (source == ENTRIES and starts_at < now - timedelta(minutes=1)):
                raise ServiceError("Начало и финиш — позже текущего времени", 422, "bad_range")
        stamp = now.isoformat(timespec="seconds")
        cur = conn.execute(
            """INSERT INTO duels (title, description, description_html, photo_file_id, created_by, created_at, starts_at,
                                  ends_at, accept_until, user_a, user_b, source, format, target, event_id, report_date,
                                  stake_type, stake_amount, stake_text, key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (title, description, description_html, photo_file_id, actor["telegram_id"], stamp,
             starts_at.isoformat(timespec="minutes"), ends_at.isoformat(timespec="minutes"),
             min(starts_at if starts_at > now else ends_at, now + ANSWER_MAX).isoformat(timespec="seconds"),
             a["id"], b["id"], source, format, target if format == FIRST else None, event_id, report_date.isoformat()
             if report_date else None, stake_type, amount, text, key))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="DUEL_CREATED", key=key,
                  new={"duel": cur.lastrowid, "source": source, "format": format, "stake": stake_type},
                  description=title)
    return get(conn, cur.lastrowid)


def _check_stake(actor: dict, stake_type, amount, text) -> tuple[int | None, str | None]:
    """(The sum, the text) of the stake; the money ones — only for those who has the right."""
    if stake_type not in STAKES:
        raise ServiceError("Выберите ставку", 422, "bad_stake")
    if stake_type == FINE:
        amount = finance.units_of(amount)
    elif stake_type == TRANSFER:
        if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= svc.MAX_PENALTY:
            raise ServiceError("Сумма — целое число рублей больше нуля", 422, "bad_amount")
    else:
        amount = None
    text = " ".join((text or "").split())[:MAX_STAKE_TEXT] or None
    if stake_type == PRIZE and not text:
        raise ServiceError("Напишите, что получает победитель", 422, "stake_text")
    if stake_type == FINE and not (perms.can(actor, "fine_request") or perms.can(actor, "fine_direct")):
        raise ServiceError("Штраф ставит тот, кто назначает штрафы", 403, "forbidden")
    if stake_type == TRANSFER and not perms.sees_everyone(actor):
        raise ServiceError("Перевод между сотрудниками ставят владелец и администратор", 403, "forbidden")
    return amount, text


# ---------------------------------------------------------------- the answer


def _mine_to_answer(conn: sqlite3.Connection, user: dict, duel_id: int, key: str,
                    now: datetime) -> tuple[dict, bool]:
    """Inside a transaction: (the duel, already done) — a repeated request changes nothing, even when the duel
    has closed since; then the offer that waits for this very person's answer."""
    duel = get(conn, duel_id)
    if duel is None or user["id"] not in (duel["user_a"], duel["user_b"]):
        raise ServiceError("Дуэль не найдена", 404, "not_found")
    if _seen(conn, key):
        return duel, True
    if duel["status"] != "offered":
        raise ServiceError("Дуэль больше не ждёт ответа", 409, "closed")
    if now >= _dt(duel["accept_until"]) and not accepted(duel, user["id"]):
        raise ServiceError("Время на ответ вышло — дуэль не состоится", 409, "expired")
    return duel, False


def accept(conn: sqlite3.Connection, user: dict, duel_id: int, key: str, now: datetime | None = None) -> tuple[dict, bool]:
    """«Принять»: with the second «yes» the duel is on."""
    now = now or now_local()
    _check_key(key)
    with transaction(conn):
        duel, done = _mine_to_answer(conn, user, duel_id, key, now)
        if done:
            return get(conn, duel_id), False
        user = _fresh_actor(conn, user)
        column = "accepted_a_at" if user["id"] == duel["user_a"] else "accepted_b_at"
        if duel[column]:
            raise ServiceError("Вы уже приняли этот вызов", 409, "already_accepted")
        both = accepted(duel, rival_of(duel, user["id"]))
        conn.execute(f"UPDATE duels SET {column} = ?, status = ?, version = version + 1 WHERE id = ?",
                     (now.isoformat(timespec="seconds"), "active" if both else "offered", duel_id))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="DUEL_ACCEPTED", key=key,
                  new={"duel": duel_id, "started": both}, description=duel["title"])
    return get(conn, duel_id), True


def decline(conn: sqlite3.Connection, user: dict, duel_id: int, key: str,
            now: datetime | None = None) -> tuple[dict, bool]:
    """«Отказаться»: the duel doesn't take place, whatever the other one says."""
    now = now or now_local()
    _check_key(key)
    with transaction(conn):
        duel, done = _mine_to_answer(conn, user, duel_id, key, now)
        if done:
            return get(conn, duel_id), False
        user = _fresh_actor(conn, user)
        _close(conn, duel, "declined", f"Отказ: {svc.full_name(user)}", now)
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="DUEL_DECLINED", key=key,
                  new={"duel": duel_id}, description=duel["title"])
    return get(conn, duel_id), True


def cancel(conn: sqlite3.Connection, actor: dict, duel_id: int, reason: str | None, key: str,
           now: datetime | None = None) -> tuple[dict, bool]:
    """The manager calls the duel off while it waits for an answer or runs — no stake, no result."""
    now = now or now_local()
    reason = " ".join((reason or "").split())[:MAX_REASON] or None
    _check_key(key)
    with transaction(conn):
        duel = get(conn, duel_id)
        if duel is None:
            raise ServiceError("Дуэль не найдена", 404, "not_found")
        if _seen(conn, key):
            return duel, False
        actor = _fresh_actor(conn, actor)
        if not can_manage(conn, actor, duel):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if not _close(conn, duel, "cancelled", reason or f"Отменил: {svc.full_name(actor)}", now):
            raise ServiceError("Дуэль уже завершена", 409, "closed")
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="DUEL_CANCELLED", key=key,
                  new={"duel": duel_id}, description=reason)
    return get(conn, duel_id), True


# ---------------------------------------------------------------- results by entries


def check_submit(conn: sqlite3.Connection, duel: dict, user: dict, now: datetime) -> None:
    """May the person send a result now — or why not (the message the screen shows)."""
    if duel["status"] != "active" or user["id"] not in (duel["user_a"], duel["user_b"]):
        raise ServiceError("Дуэль не найдена или уже завершена", 409, "closed")
    if duel["source"] != ENTRIES:
        raise ServiceError("Здесь сдавать ничего не нужно — результат берётся сам", 409, "nothing_to_submit")
    if now < _dt(duel["starts_at"]):
        raise ServiceError("Дуэль ещё не началась", 409, "not_started")
    if now >= _dt(duel["ends_at"]):
        raise ServiceError("Время дуэли вышло", 409, "over")
    if _side_entries(conn, duel, user["id"]).pending:
        raise ServiceError("Предыдущая заявка ещё на проверке", 409, "pending")


def submit(conn: sqlite3.Connection, user: dict, duel_id: int, value: int, photo_file_id: str, key: str,
           now: datetime | None = None) -> tuple[dict, bool]:
    now = now or now_local()
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= MAX_TARGET:
        raise ServiceError("Число — целое и больше нуля", 422, "bad_value")
    if not photo_file_id:
        raise ServiceError("Прикрепите скриншот", 422, "photo_required")
    _check_key(key)
    with transaction(conn):
        duel = get(conn, duel_id)
        if duel is None or user["id"] not in (duel["user_a"], duel["user_b"]):
            raise ServiceError("Дуэль не найдена", 404, "not_found")
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM duel_entries WHERE duel_id = ? AND user_id = ? ORDER BY id DESC LIMIT 1",
                               (duel_id, user["id"])).fetchone()
            return dict(row), False
        fresh = _fresh_actor(conn, user)
        check_submit(conn, duel, fresh, now)
        svc.require_working(fresh, "Результаты дуэли сдаются со статусом «Работаю»")
        if duel["format"] == FIRST and value < duel["target"]:
            raise ServiceError(f"Цель дуэли — {duel['target']} шт. Сдайте результат, когда дойдёте", 409, "below_target")
        attempt = conn.execute("SELECT COUNT(*) FROM duel_entries WHERE duel_id = ? AND user_id = ?",
                               (duel_id, user["id"])).fetchone()[0] + 1
        cur = conn.execute(
            """INSERT INTO duel_entries (duel_id, user_id, attempt, value, photo_file_id, submitted_at)
               VALUES (?, ?, ?, ?, ?, ?)""", (duel_id, user["id"], attempt, value, photo_file_id,
                                              now.isoformat(timespec="seconds")))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="DUEL_ENTRY", key=key,
                  new={"duel": duel_id, "entry": cur.lastrowid, "value": value, "attempt": attempt},
                  description=duel["title"])
    return get_entry(conn, cur.lastrowid), True


def review(conn: sqlite3.Connection, actor: dict, entry_id: int, approve: bool, reason: str | None, key: str,
           now: datetime | None = None) -> Review:
    """The manager confirms or turns down a result. A confirmed result that reaches the goal of a race closes the
    duel at once; after the timer — the last one checked does."""
    now = now or now_local()
    reason = (reason or "").strip()[:MAX_REASON] or None
    if not approve and not reason:
        raise ServiceError("Укажите причину отклонения", 422, "reason_required")
    _check_key(key)
    with transaction(conn):
        entry = get_entry(conn, entry_id)
        if entry is None:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        duel = get(conn, entry["duel_id"])
        if _seen(conn, key):
            return Review(entry, duel, False)
        actor = _fresh_actor(conn, actor)
        if not can_manage(conn, actor, duel):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if entry["status"] != "pending_review":
            raise ServiceError(decided_text(conn, entry), 409, "already_decided")
        if duel["status"] != "active":
            raise ServiceError("Дуэль уже завершена — заявку больше нельзя проверить", 409, "closed")
        conn.execute("UPDATE duel_entries SET status = ?, reason = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ?",
                     ("confirmed" if approve else "rejected", reason, actor["telegram_id"], now.isoformat(), entry_id))
        log_event(conn, user_id=entry["user_id"], actor_id=actor["telegram_id"],
                  event_type="DUEL_ENTRY_CONFIRMED" if approve else "DUEL_ENTRY_REJECTED", key=key,
                  new={"duel": duel["id"], "entry": entry_id}, description=reason)
        finished = None
        if approve:
            a, b = sides(conn, duel)
            if (duel["format"] == FIRST and entry["value"] >= duel["target"]) or _time_is_up(duel, now, a, b):
                finished = _settle(conn, duel, now)
    return Review(get_entry(conn, entry_id), get(conn, duel["id"]), True, finished)


# ---------------------------------------------------------------- the scheduler's step


def due(conn: sqlite3.Connection, now: datetime | None = None) -> list[tuple[dict, str, list[dict]]]:
    """The scheduler's step: an offer nobody answered in time expires; a duel on an event that was cancelled or
    deleted is cancelled with it; a duel whose result or time has come is counted and its stake applied. Returns
    (duel, what, moved) — what is expired | cancelled | finished, moved — the stake's transactions made just now —
    and finishes quietly the duels whose stake a restart left unapplied."""
    now = now or now_local()
    out = []
    rows = conn.execute("SELECT * FROM duels WHERE status IN ('offered','active') ORDER BY id").fetchall()
    for row in rows:
        duel = dict(row)
        with transaction(conn):
            event = tied_event(conn, duel)
            if event is not None and (event["deleted_at"] or event["status"] == "cancelled"):
                what, done = "cancelled", _close(conn, duel, "cancelled", "Событие отменено или удалено", now)
            elif duel["status"] == "offered":
                what, done = "expired", now >= _dt(duel["accept_until"]) and _close(
                    conn, duel, "expired", "Ответа не было до срока", now)
            else:
                what, done = "finished", _ready(conn, duel, now) and _settle(conn, duel, now)
        if not done:
            continue
        settled = apply_stake(conn, get(conn, duel["id"])) if what == "finished" else None
        out.append((get(conn, duel["id"]), what, settled["txs"] if settled and settled["changed"] else []))
    # a restart between the finish and the stake: the money moves now, quietly — the results were announced already
    closed = {d["id"] for d, _, _ in out}
    for row in conn.execute("SELECT * FROM duels WHERE status = 'finished' AND stake_tx IS NULL AND stake_error IS NULL"):
        if row["id"] not in closed:
            apply_stake(conn, dict(row))
    return out
