"""Live events with a leaderboard (ТЗ модуль 7).

    first_to_reach — a race to `target`: a participant sends their number + screenshot; staff confirm
                     winners in order (👑) until `max_winners`, then the event is finished.
    accumulative   — whoever makes the most: every confirmed entry adds up; the board ranks by
                     confirmed + pending (soft score) for drama, prizes go by confirmed score;
                     ties are broken by who reached the score first. After the timer there are
                     `buffer_min` minutes to review the last entries, then the top `max_winners` win.
    raffle         — 10.12, «Колесо удачи»: whoever confirms `target` pieces before the finish is in the wheel.
                     When the entries are closed, the manager calls people up («Позвать на розыгрыш») and
                     spins the wheel — by hand or by a timer; the server draws one winner at random. A
                     re-spin draws a new winner (the old ones can be left out); every spin is kept.

An entry is pending_review → confirmed | rejected (reason required). A participant has one entry
under review at a time and is out of the event after `max_attempts` rejections.

ТЗ №20: a running event can be edited (lifecycle.py: rights, version). The start moves only before it
starts; a race with winners keeps its target; a finish set in the past ends the event, a later finish on a
finished one restarts it. A confirmed result can be cancelled with a reason («отменить результат»): it no
longer counts and doesn't use up an attempt. ТЗ №22: hidden events take no entries; see lifecycle.py.

10.12 (просьба заказчика): everyone who may take part and is working joins an event by themselves when
it starts (`sync_participants`, the scheduler) — the board lists them all, with a result or without one.
Every result carries the time since the start and the pace (pieces an hour). `audience` is an event for
chosen people only. Reminders: half an hour before the start, fifteen minutes before the finish to those
who have no result yet.
"""

import json
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import lifecycle, networks, products, richtext
from . import permissions as perms
from . import services as svc
from .config import settings
from .db import transaction
from .media import photo_url
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, now_local

MAX_TITLE = 80
CRITICAL = ("starts_at", "ends_at", "target", "max_winners", "max_attempts", "prize", "prize_type")


MAX_DESCRIPTION = 1000  # visible characters; the formatting is kept separately

RACE, TOTAL, RAFFLE = "first_to_reach", "accumulative", "raffle"
MODES = (RACE, TOTAL, RAFFLE)
RAFFLE_SPIN_S = 8          # one turn of the wheel on every screen, seconds
PACE_FLOOR_MIN = 5         # a result sent right after the start isn't «a thousand an hour»
BEST_PACE_MIN = 15         # «лучший темп» needs at least a quarter of an hour behind the result
START_REMIND_MIN = 30      # «Сегодня в 14:00 стартует…»
END_REMIND_MIN = 15        # «Осталось 15 минут» — to those without a result
REINVITE_AFTER_MIN = 10    # «Позвать» again — not sooner than this after the last call
MAX_AUTO_MIN = 180         # the wheel spins by itself at most three hours after the call
MAX_AUDIENCE = 200


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


def winners_text(n: int) -> str:
    return f"{n}\u00a0{_plural(n, 'победитель', 'победителя', 'победителей')}"  # the number never parts from its word


def rule(event: dict) -> str:
    """«Гонка до 30 шт., 1 победитель» / «Кто больше сделает, 3 победителя» / «Колесо удачи: порог 20 шт.»."""
    if event["mode"] == RACE:
        return f"Гонка до {event['target']}\u00a0шт., {winners_text(event['max_winners'])}"
    if event["mode"] == RAFFLE:
        return f"Колесо удачи: порог {event['target']}\u00a0шт."
    return f"Кто больше сделает, {winners_text(event['max_winners'])}"


def how_to_win(event: dict) -> str:
    n = event["max_winners"]
    if event["mode"] == RACE:
        who = "Побеждает первый, кто" if n == 1 else f"Побеждают первые {n}, кто"
        return f"{who} сделает {event['target']}\u00a0шт. и подтвердит скриншотом"
    if event["mode"] == RAFFLE:
        return (f"Сделайте {event['target']}\u00a0шт. и подтвердите скриншотом до финиша — все, кто дошёл до порога, "
                "попадают в колесо. Победителя выберет колесо удачи")
    if n == 1:
        return "Побеждает тот, кто к финишу сделает больше всех"
    return f"Побеждают {n} лучших по подтверждённым штукам к финишу"


def clean_description(value: str | None) -> tuple[str | None, str | None]:
    """The editor sends Telegram HTML (bold, italic, links…); returns (html, plain), both None when empty."""
    html, plain = richtext.sanitize(value or "")
    if len(plain) > MAX_DESCRIPTION:
        raise ServiceError(f"Описание длиннее {MAX_DESCRIPTION} символов", 422, "too_long")
    return (html or None, plain or None) if plain else (None, None)


def clean_media_kind(value: str | None) -> str:
    if value not in (None, "photo", "video"):
        raise ServiceError("Приз — фото или видео", 422, "bad_media")
    return value or "photo"


@dataclass
class Review:
    entry: dict
    event: dict
    changed: bool
    finished: bool = False
    reopened: bool = False


@dataclass
class Update:
    event: dict
    changed: list[str]
    critical: list[str]
    finished: bool = False
    restarted: bool = False
    old: dict | None = None


def _dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=settings.tz)


def get(conn: sqlite3.Connection, event_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    return dict(row) if row else None


def get_entry(conn: sqlite3.Connection, entry_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM event_entries WHERE id = ?", (entry_id,)).fetchone()
    return dict(row) if row else None


def entries(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM event_entries WHERE event_id = ? ORDER BY id", (event_id,))]


# ---------------------------------------------------------------- who takes part


def audience_ids(event: dict) -> list[int]:
    """The chosen people of an event (`audience`); empty — the event is for everyone it is open to."""
    try:
        ids = json.loads(event.get("audience") or "[]")
    except (TypeError, ValueError):
        return []
    return [i for i in ids if isinstance(i, int)]


def in_audience(event: dict, user: dict) -> bool:
    ids = audience_ids(event)
    return not ids or user.get("id") in ids


def of_their_people(conn: sqlite3.Connection, viewer: dict, event: dict) -> bool:
    """10.12: an event for chosen people stands to their manager as an event of their network: they see it in the
    feed and the admin list — read-only unless they made it (lifecycle.can_manage) — when every chosen person
    is theirs."""
    ids = audience_ids(event)
    return bool(ids) and perms.is_staff(viewer) and not perms.sees_everyone(viewer) and all(
        perms.manages(viewer, svc.get_user(conn, i)) for i in ids)


def eligible(event: dict, user: dict, conn: sqlite3.Connection | None = None) -> bool:
    """May take part: active, of the event's network (if any) and of its chosen people (if any), with access to
    its product (ТЗ 27.10 §29)."""
    return user["status"] == "approved" and user["account_state"] == "active" and not user.get("hidden_at") and (
        event["network_id"] is None or user.get("network_id") == event["network_id"]) and in_audience(event, user) and (
        not event.get("product") or (conn is not None and products.has(conn, user, event["product"])))


def joiners(conn: sqlite3.Connection, event: dict) -> list[dict]:
    """Who takes part by the rules: may take part and is working («Не работаю» doesn't take part)."""
    return [u for u in svc.list_users(conn) if u["work_status"] == "working" and eligible(event, u, conn)]


def participants(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM event_participants WHERE event_id = ? ORDER BY joined_at, id", (event_id,))]


def _running(conn: sqlite3.Connection, where: str = "", args: tuple = ()) -> list[dict]:
    """Active, not deleted, not hidden events — the ones the scheduler works with (with an extra condition)."""
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM events WHERE status = 'active' AND deleted_at IS NULL AND visibility != 'hidden' {where}", args)]
    if not products.PRODUCTS_ENABLED:  # 18.11: the products are switched off — their events sleep
        rows = [r for r in rows if not r.get("product")]
    return rows


def sync_participants(conn: sqlite3.Connection, now: datetime | None = None) -> list[int]:
    """The scheduler's step: an event that has started takes in everyone who may take part and is working —
    nobody has to open the event and press anything (10.12, просьба заказчика). Who switched to «Работаю»
    while it runs joins at the next step. Returns the events that took somebody in."""
    now = now or now_local()
    stamp, changed = now.isoformat(timespec="seconds"), []
    for event in _running(conn):
        if _dt(event["starts_at"]) > now:
            continue
        people = joiners(conn, event)
        before = len(participants(conn, event["id"]))
        with transaction(conn):
            conn.executemany("INSERT OR IGNORE INTO event_participants (event_id, user_id, joined_at) VALUES (?, ?, ?)",
                             [(event["id"], u["id"], stamp) for u in people])
            # 10.12 (хотфикс заказчика): заблокированный/скрытый после вступления уходит из участников —
            # в событии только действующие; «Не работаю» не выгоняем (вступил работающим — остаётся)
            for p in participants(conn, event["id"]):
                u = svc.get_user(conn, p["user_id"])
                if u is None or not eligible(event, u, conn):
                    conn.execute("DELETE FROM event_participants WHERE event_id = ? AND user_id = ?",
                                 (event["id"], p["user_id"]))
        if len(participants(conn, event["id"])) != before:
            changed.append(event["id"])
    return changed


def starting_soon(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """Events starting within half an hour: announced once (the stamp is written before anything is sent)."""
    now = now or now_local()
    due = []
    for event in _running(conn, "AND reminded_start_at IS NULL"):
        start = _dt(event["starts_at"])
        if now <= start <= now + timedelta(minutes=START_REMIND_MIN):
            with transaction(conn):
                flipped = conn.execute("UPDATE events SET reminded_start_at = ? WHERE id = ? AND reminded_start_at IS NULL",
                                       (now_iso(), event["id"])).rowcount
            if flipped:
                due.append(get(conn, event["id"]))
    return due


def ending_soon(conn: sqlite3.Connection, now: datetime | None = None) -> list[tuple[dict, list[dict]]]:
    """Fifteen minutes to the finish: the participants without a result are reminded, each once."""
    now = now or now_local()
    due = []
    for event in _running(conn):
        if not _dt(event["starts_at"]) <= now < _dt(event["ends_at"]):
            continue
        if _dt(event["ends_at"]) > now + timedelta(minutes=END_REMIND_MIN):
            continue
        quiet = {r[0] for r in conn.execute(
            """SELECT p.user_id FROM event_participants p WHERE p.event_id = ? AND p.reminded_end_at IS NULL
               AND NOT EXISTS (SELECT 1 FROM event_entries x WHERE x.event_id = p.event_id AND x.user_id = p.user_id
                               AND x.status IN ('confirmed', 'pending_review'))""", (event["id"],))}
        people = []
        with transaction(conn):
            for user_id in sorted(quiet):
                if conn.execute("UPDATE event_participants SET reminded_end_at = ? WHERE event_id = ? AND user_id = ? "
                                "AND reminded_end_at IS NULL", (now_iso(), event["id"], user_id)).rowcount:
                    user = svc.get_user(conn, user_id)
                    if user is not None:
                        people.append(user)
        if people:
            due.append((event, people))
    return due


# ---------------------------------------------------------------- the board


def _pace(value: int, started: str, at: str | None) -> tuple[int | None, float | None]:
    """(minutes from the start to the result, pieces an hour). A result sent right after the start isn't
    «a thousand an hour»: the pace counts from at least `PACE_FLOOR_MIN` minutes."""
    if not at or value <= 0:
        return None, None
    elapsed = max(0.0, (_dt(at) - _dt(started)).total_seconds() / 60)
    return round(elapsed), round(value / (max(PACE_FLOOR_MIN, elapsed) / 60), 1)


def _new_row(user_id: int, joined_at: str | None) -> dict:
    return {"user_id": user_id, "confirmed": 0, "pending": 0, "rejected": 0, "reached_at": None, "winner_at": None,
            "joined_at": joined_at, "has_result": False, "last_at": None}


def wheel_ids(conn: sqlite3.Connection, event: dict) -> list[int]:
    """Who is in the wheel: confirmed the threshold, still an active member (10.12: blocked/hidden are out —
    they neither spin nor win). Sorted, so every screen draws the same sectors."""
    return [r[0] for r in conn.execute(
        """SELECT e.user_id FROM event_entries e JOIN users u ON u.id = e.user_id
           WHERE e.event_id = ? AND e.status = 'confirmed' AND e.value >= ?
             AND u.status = 'approved' AND u.account_state = 'active' AND u.hidden_at IS NULL
           GROUP BY e.user_id ORDER BY e.user_id""", (event["id"], event["target"] or 1))]


def leaderboard(conn: sqlite3.Connection, event: dict, now: datetime | None = None) -> list[dict]:
    """Rows: confirmed, pending (soft), winner flag — for everyone taking part, result or not; sorted for display."""
    rows: dict[int, dict] = {}
    for p in participants(conn, event["id"]):
        rows.setdefault(p["user_id"], _new_row(p["user_id"], p["joined_at"]))
    for e in entries(conn, event["id"]):
        r = rows.setdefault(e["user_id"], _new_row(e["user_id"], None))
        r["has_result"] = True
        if e["status"] == "confirmed":
            if event["mode"] == TOTAL:
                r["confirmed"] += e["value"]
                r["reached_at"] = e["reviewed_at"]
                r["last_at"] = e["submitted_at"]
            elif event["mode"] == RAFFLE:
                # the first result that reached the threshold is the one that put the person in the wheel
                if e["value"] >= (event["target"] or 1) and (r["reached_at"] is None or e["reviewed_at"] < r["reached_at"]):
                    r["reached_at"] = e["reviewed_at"]
                    r["last_at"] = e["submitted_at"]
                r["confirmed"] = max(r["confirmed"], e["value"])
            else:
                if e["value"] > r["confirmed"] or r["last_at"] is None:
                    r["last_at"] = e["submitted_at"]
                r["confirmed"] = max(r["confirmed"], e["value"])
                r["winner_at"] = r["winner_at"] or e["reviewed_at"]
        elif e["status"] == "pending_review":
            r["pending"] += e["value"] if event["mode"] == TOTAL else 0
            if event["mode"] == RACE:
                r["pending"] = max(r["pending"], e["value"])
        elif not e["annulled_at"]:
            r["rejected"] += 1
    out = []
    for r in rows.values():
        user = svc.get_user(conn, r["user_id"])
        # a person deleted from the base — no row without a name; blocked/hidden are out of the event (10.12)
        if user is None or user["status"] != "approved" or user["account_state"] != "active" or user.get("hidden_at"):
            continue
        score = r["confirmed"] + r["pending"] if event["mode"] == TOTAL else max(r["confirmed"], r["pending"])
        elapsed, pace = _pace(r["confirmed"], event["starts_at"], r["last_at"])
        out.append({**r, "name": svc.full_name(user), "short_name": svc.short_name(user),
                    "score": score, "out": r["rejected"] >= event["max_attempts"],
                    "elapsed_min": elapsed, "pace": pace,
                    "in_raffle": event["mode"] == RAFFLE and r["confirmed"] >= (event["target"] or 1)})
    if event["mode"] == RACE:
        out.sort(key=lambda r: (r["winner_at"] is None, r["winner_at"] or "", -r["score"], r["name"]))
    elif event["mode"] == RAFFLE:
        out.sort(key=lambda r: (not r["in_raffle"], r["reached_at"] is None, r["reached_at"] or "", -r["score"], r["name"]))
    else:
        out.sort(key=lambda r: (-r["score"], r["reached_at"] or "9", r["name"]))
    winners = winner_ids(event, out)
    if turning(event, now):
        winners = set()  # the wheel is still turning — the crown waits for it to stop
    for i, r in enumerate(out, start=1):
        r["place"] = i
        r["winner"] = r["user_id"] in winners
    return out


def turning(event: dict, now: datetime | None = None) -> bool:
    """The wheel is turning. The winner is already drawn, but the screens learn of him when it stops."""
    spun = _dt(event["raffle_spun_at"]) if event.get("raffle_spun_at") else None
    return (event["mode"] == RAFFLE and spun is not None
            and (now or now_local()) < spun + timedelta(seconds=RAFFLE_SPIN_S))


def winner_ids(event: dict, board: list[dict]) -> set[int]:
    if event["mode"] == RACE:
        return {r["user_id"] for r in board if r["winner_at"]}
    if event["mode"] == RAFFLE:
        return {event["raffle_winner_id"]} & {r["user_id"] for r in board}
    if event["status"] != "finished":
        return set()
    ranked = sorted((r for r in board if r["confirmed"] > 0), key=lambda r: (-r["confirmed"], r["reached_at"] or "9"))
    return {r["user_id"] for r in ranked[: event["max_winners"]]}


def summary(conn: sqlite3.Connection, event: dict, board: list[dict]) -> dict | None:
    """After the finish: how many took part, the best pace, the fastest to the goal."""
    if event["status"] != "finished":
        return None
    out: dict = {"took_part": sum(r["has_result"] for r in board), "participants": len(board),
                 "best_pace": None, "fastest": None}
    best = [r for r in board if r["pace"] and (r["elapsed_min"] or 0) >= BEST_PACE_MIN]
    if best:
        r = max(best, key=lambda r: r["pace"])
        out["best_pace"] = {k: r[k] for k in ("user_id", "name", "short_name", "pace")}
    # «быстрее всех до цели»: among the confirmed winners of a race (in the order they were confirmed) and the
    # wheel's people — who sent the earliest result; the time is counted to the submission, not to the confirmation
    reached = [r for r in board if r["winner_at"] or (event["mode"] == RAFFLE and r["in_raffle"])]
    if reached and event["mode"] in (RACE, RAFFLE):
        first = min(reached, key=lambda r: r["last_at"] or r["winner_at"] or r["reached_at"])
        moment = first["last_at"] or first["winner_at"] or first["reached_at"]
        out["fastest"] = {**{k: first[k] for k in ("user_id", "name", "short_name")},
                          "minutes": max(0, round((_dt(moment) - _dt(event["starts_at"])).total_seconds() / 60))}
    return out


def _phase(event: dict, now: datetime) -> str:
    if event["status"] != "active":
        return event["status"]
    if now < _dt(event["starts_at"]):
        return "upcoming"
    if now < _dt(event["ends_at"]):
        return "live"
    return "review"  # the buffer after the timer


def raffle_state(conn: sqlite3.Connection, event: dict, now: datetime | None = None) -> dict:
    """Where the wheel stands — one picture for every screen. `state`: entries (still taken or reviewed), empty
    (nobody reached the threshold), ready (call people up), invited (waiting for the wheel), spinning, done,
    closed (cancelled). The spin lasts `RAFFLE_SPIN_S` seconds from `spun_at` on every screen alike."""
    now = now or now_local()
    wheel = wheel_ids(conn, event)
    spun = _dt(event["raffle_spun_at"]) if event["raffle_spun_at"] else None
    if event["status"] == "cancelled":
        state = "closed"
    elif event["status"] != "finished":
        state = "entries"
    elif not wheel:
        state = "empty"
    elif spun is None:
        state = "invited" if event["raffle_invited_at"] else "ready"
    elif now < spun + timedelta(seconds=RAFFLE_SPIN_S):
        state = "spinning"
    else:
        state = "done"
    why = {"entries": "Заявки ещё принимаются — розыгрыш после проверки последних заявок",
           "empty": "До порога никто не дошёл — розыгрыша не из кого"}.get(state)
    if state == "invited" and not event["raffle_at"]:
        why = "Людей позвали — крутите, когда соберутся"
    called_again = bool(event["raffle_invited_at"]
                        and now >= _dt(event["raffle_invited_at"]) + timedelta(minutes=REINVITE_AFTER_MIN))
    # while the wheel is turning its winner is a secret: no crown, no bonus block, no line in the history —
    # `winner` itself goes out (every screen aims its wheel at him), the rest comes when the wheel stops
    hide = state == "spinning"
    winner = svc.get_user(conn, event["raffle_winner_id"]) if event["raffle_winner_id"] else None
    prize = None
    if winner is not None and not hide:
        prize = conn.execute("SELECT * FROM event_prizes WHERE event_id = ? AND user_id = ?",
                             (event["id"], winner["id"])).fetchone()
    history = []
    for row in conn.execute("SELECT * FROM event_raffles WHERE event_id = ? ORDER BY spin", (event["id"],)):
        if hide and row["spin"] == event["raffle_spin"]:
            continue
        user = svc.get_user(conn, row["winner_id"])
        if user is None:
            continue
        history.append({"spin": row["spin"], "spun_at": row["spun_at"], "by_hand": row["spun_by"] is not None,
                        "user_id": row["winner_id"], "name": svc.full_name(user), "short_name": svc.short_name(user)})
    return {
        "state": state, "why": why, "auto_min": event["raffle_auto_min"], "invited_at": event["raffle_invited_at"],
        "spins": event["raffle_spin"], "spun_at": event["raffle_spun_at"], "spin_s": RAFFLE_SPIN_S,
        "spin_ends_at": (spun + timedelta(seconds=RAFFLE_SPIN_S)).isoformat(timespec="seconds") if spun else None,
        "raffle_at": event["raffle_at"], "wheel": len(wheel), "wheel_ids": wheel,  # the sectors' order on every screen
        "can_invite": state == "ready" or (state == "invited" and called_again),
        "can_spin": state in ("invited", "done"),
        "winner": {"user_id": winner["id"], "name": svc.full_name(winner), "short_name": svc.short_name(winner)} if winner else None,
        "history": history, "prize_paid": bool(prize and prize["tx_id"]), "prize_amount": prize["amount"] if prize else None,
    }


def view(conn: sqlite3.Connection, event: dict, viewer: dict | None = None, now: datetime | None = None) -> dict:
    now = now or now_local()
    board = leaderboard(conn, event, now)
    mine = [e for e in entries(conn, event["id"]) if viewer and e["user_id"] == viewer["id"]]
    rejected = sum(e["status"] == "rejected" and not e["annulled_at"] for e in mine)
    pending = any(e["status"] == "pending_review" for e in mine)
    me = next((r for r in board if viewer and r["user_id"] == viewer["id"]), None)
    won = bool(me and me["winner"])
    phase = _phase(event, now)
    can_submit = (viewer is not None and eligible(event, viewer, conn) and phase == "live" and not pending
                  and event["visibility"] != "hidden"
                  and rejected < event["max_attempts"] and not (event["mode"] == RACE and won)
                  and not (event["mode"] == RAFFLE and me and me["in_raffle"])
                  and viewer.get("work_status") == "working")  # ТЗ 28.10 §9: «Не работаю» — no entries
    chosen = audience_ids(event)
    # how long the person has been in the event: since the start, and no longer than to its finish
    clock = min(now, _dt(event["ends_at"])) if now >= _dt(event["starts_at"]) else None
    return {
        "id": event["id"], "title": event["title"], "description": event["description"],
        "description_html": event["description_html"] or (richtext.plain_to_html(event["description"])
                                                           if event["description"] else None),
        "rule": rule(event), "how_to_win": how_to_win(event), "prize": event["prize"],
        "prize_type": event["prize_type"], "prize_photo_url": lifecycle.prize_photo_url("event", event),
        "prize_media_kind": event["prize_media_kind"] if event["prize_photo"] else None,
        "version": event["version"], "visibility": event["visibility"], "hidden_at": event["hidden_at"],
        "finished_at": event["finished_at"], "created_at": event["created_at"],
        "mode": event["mode"], "target": event["target"], "max_winners": event["max_winners"],
        "max_attempts": event["max_attempts"], "starts_at": event["starts_at"], "ends_at": event["ends_at"],
        "buffer_min": event["buffer_min"], "status": event["status"], "phase": phase,
        "network": (networks.get(conn, event["network_id"]) or {}).get("name") if event["network_id"] else None,
        "product": event.get("product"),
        # 10.12: the server's clock (to time the wheel on every screen alike), for whom the event is, who takes part
        "server_now": now.isoformat(timespec="seconds"),
        "audience": {"kind": "people" if chosen else "network" if event["network_id"] else "all", "count": len(chosen)},
        "participants": len(board), "with_result": sum(r["has_result"] for r in board),
        "leaderboard": [{k: r.get(k) for k in ("user_id", "name", "short_name", "score", "confirmed", "pending", "place",
                                               "winner", "out", "joined_at", "has_result", "elapsed_min", "pace", "in_raffle")}
                        for r in board],
        "winners_count": sum(r["winner"] for r in board),
        "summary": summary(conn, event, board),
        "raffle": raffle_state(conn, event, now) if event["mode"] == RAFFLE else None,
        "my": {"score": me["score"] if me else 0, "confirmed": me["confirmed"] if me else 0, "winner": won,
               "attempts_left": max(0, event["max_attempts"] - rejected), "pending": pending, "can_submit": can_submit,
               "not_working": viewer is not None and viewer.get("work_status") != "working",
               # 10.12: the person is in the event since it started, with the time and the pace of their result
               "participating": me is not None, "joined_at": me["joined_at"] if me else None,
               "has_result": bool(me and me["has_result"]),
               "elapsed_min": max(0, round((clock - _dt(event["starts_at"])).total_seconds() / 60)) if clock else None,
               "pace": me["pace"] if me else None, "in_raffle": bool(me and me["in_raffle"]),
               "entries": [{"id": e["id"], "attempt": e["attempt"], "value": e["value"], "status": e["status"],
                            "reason": e["reason"], "annulled": bool(e["annulled_at"]),
                            "submitted_at": e["submitted_at"], "elapsed_min": _pace(e["value"], event["starts_at"], e["submitted_at"])[0],
                            "pace": _pace(e["value"], event["starts_at"], e["submitted_at"])[1]}
                           for e in reversed(mine)]},
    }


def _scoped(conn: sqlite3.Connection, user: dict, where: str, order: str) -> list[dict]:
    rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM events WHERE deleted_at IS NULL AND status != 'cancelled' AND {where} ORDER BY {order}")]
    if not products.PRODUCTS_ENABLED:  # 18.11: the products are switched off — their events are hidden entirely
        rows = [r for r in rows if not r.get("product")]
    # 10.12: an event for chosen people is seen by them alone, by whoever manages it and by the manager of
    # those people; a manager not concerned doesn't get it in the feed
    return [r for r in rows if (in_audience(r, user) or lifecycle.can_manage(conn, user, "event", r)
                                or of_their_people(conn, user, r)) and open_to(conn, r, user)]


def open_to(conn: sqlite3.Connection, event: dict, user: dict) -> bool:
    """The network's people (everyone for a company-wide event); a product's event (ТЗ 27.10 §29) — only those with
    access to the product. Owners and admins see all."""
    if perms.sees_everyone(user):
        return True
    if event["network_id"] is not None and event["network_id"] != user.get("network_id"):
        return False
    return products.has(conn, user, event.get("product"))


def _ended(event: dict) -> str | None:
    return event["finished_at"] if event["status"] != "active" else None


def visible(conn: sqlite3.Connection, user: dict, now: datetime | None = None) -> list[dict]:
    """The feed (ТЗ №22): running ones and the recently finished, unless hidden."""
    today, days = (now or now_local()).date(), lifecycle.hide_after_days(conn)
    return [e for e in _scoped(conn, user, "1", "ends_at") if lifecycle.in_feed(e, _ended(e), today, days)]


def archived(conn: sqlite3.Connection, user: dict, now: datetime | None = None, limit: int = 50) -> list[dict]:
    """«Архив»: hidden by hand or finished long enough ago — results and winners stay."""
    today, days = (now or now_local()).date(), lifecycle.hide_after_days(conn)
    rows = _scoped(conn, user, "1", "COALESCE(finished_at, ends_at) DESC")
    return [e for e in rows if not lifecycle.in_feed(e, _ended(e), today, days)][:limit]


def managed(conn: sqlite3.Connection, viewer: dict, limit: int = 100) -> list[dict]:
    """The admin list: everything not deleted (running, finished, hidden, cancelled), newest first. A trainer
    sees their network's, the ones they made and — 10.12 — the ones for chosen people of theirs (read-only)."""
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM events WHERE deleted_at IS NULL ORDER BY (status = 'active') DESC, id DESC LIMIT ?", (limit,))]
    if not products.PRODUCTS_ENABLED:  # 18.11: the products are switched off — their events are hidden entirely
        rows = [r for r in rows if not r.get("product")]
    if perms.sees_everyone(viewer) or perms.has_grant(viewer, "all_people"):
        return rows
    return [r for r in rows if (r["network_id"] is not None and r["network_id"] == viewer.get("network_id"))
            or r["created_by"] == viewer.get("telegram_id")
            or (r.get("audience") and (lifecycle.can_manage(conn, viewer, "event", r)
                                       or of_their_people(conn, viewer, r)))]


def in_feed(conn: sqlite3.Connection, event: dict, now: datetime | None = None) -> bool:
    return lifecycle.in_feed(event, _ended(event), (now or now_local()).date(), lifecycle.hide_after_days(conn))


def readable(conn: sqlite3.Connection, user: dict, event_id: int) -> dict:
    """An event the person may open: from the feed or from «Архив»; who manages it or those chosen — always."""
    event = get(conn, event_id)
    if (event is None or event["deleted_at"] or event["status"] == "cancelled"
            or not (in_audience(event, user) or lifecycle.can_manage(conn, user, "event", event)
                    or of_their_people(conn, user, event))
            or not open_to(conn, event, user)):
        raise ServiceError("Событие не найдено", 404, "not_found")
    return event


# ---------------------------------------------------------------- making and editing


def _clean_title(title: str | None) -> str:
    title = " ".join((title or "").split())[:MAX_TITLE]
    if not title:
        raise ServiceError("Назовите событие", 422, "title_required")
    return title


def _check_target(mode: str, target) -> None:
    if mode in (RACE, RAFFLE) and (isinstance(target, bool) or not isinstance(target, int) or not 0 < target <= 1_000_000):
        raise ServiceError("Для гонки нужна цель в штуках" if mode == RACE else "Для колеса нужен порог в штуках",
                           422, "target_required")


def _check_limits(*values) -> None:
    for v in values:
        if isinstance(v, bool) or not isinstance(v, int) or not 0 < v <= 100:
            raise ServiceError("Победители и попытки — от 1 до 100", 422, "bad_limits")


def _check_range(starts_at: datetime, ends_at: datetime) -> None:
    if ends_at <= starts_at or ends_at - starts_at > timedelta(days=31):
        raise ServiceError("Таймер — от минуты до месяца", 422, "bad_range")


def _check_auto(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= MAX_AUTO_MIN:
        raise ServiceError(f"Автозапуск колеса — от 1 до {MAX_AUTO_MIN} минут", 422, "bad_auto")
    return value


def _clean_audience(conn: sqlite3.Connection, actor: dict, ids) -> list[int] | None:
    """The chosen people of an event: only those the maker manages (owners and admins — anyone), each once.
    None — the event is for everyone it is open to."""
    if ids in (None, [], ()):
        return None
    if not isinstance(ids, (list, tuple)) or len(ids) > MAX_AUDIENCE:
        raise ServiceError(f"Для события выбирается до {MAX_AUDIENCE} человек", 422, "bad_audience")
    out: list[int] = []
    for user_id in ids:
        if isinstance(user_id, bool) or not isinstance(user_id, int):
            raise ServiceError("Некорректный список людей", 422, "bad_audience")
        user = svc.get_user(conn, user_id)
        if user is None:
            raise ServiceError("Человек не найден", 404, "not_found")
        if user_id not in out:
            out.append(user_id)
    everyone = perms.sees_everyone(actor) or perms.has_grant(actor, "all_people")
    if not everyone and not all(perms.manages(actor, svc.get_user(conn, i)) for i in out):
        raise ServiceError("Для события выбираются только люди, которыми вы руководите", 403, "forbidden")
    return out


def create(conn: sqlite3.Connection, actor: dict, *, title: str, mode: str, starts_at: datetime, ends_at: datetime,
           key: str, description: str | None = None, prize: str | None = None, target: int | None = None,
           max_winners: int = 1, max_attempts: int = 3, network_id: int | None = None, prize_type: str | None = None,
           prize_photo: str | None = None, prize_media_kind: str | None = None, product: str | None = None,
           audience: list[int] | None = None, raffle_auto_min: int | None = None) -> dict:
    title = _clean_title(title)
    products.check_product(product)
    if product is not None:  # ТЗ «Яндекс Плюс» §11, on the server
        products.require_manageable(conn, _fresh_actor(conn, actor), product)
    description_html, description = clean_description(description)
    prize_media_kind = clean_media_kind(prize_media_kind)
    if mode not in MODES:
        raise ServiceError("Выберите тип события", 422, "bad_mode")
    _check_target(mode, target)
    _check_limits(max_winners, max_attempts)
    _check_range(starts_at, ends_at)
    raffle_auto_min = _check_auto(raffle_auto_min) if mode == RAFFLE else None
    if audience and network_id is not None:
        raise ServiceError("Событие — либо для сети, либо для выбранных людей", 422, "bad_audience")
    prize_photo = lifecycle.clean_file_id(prize_photo)
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get(conn, conn.execute("SELECT MAX(id) FROM events").fetchone()[0])
        actor = _fresh_actor(conn, actor)
        if not perms.is_staff(actor):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        audience_ids_ = _clean_audience(conn, actor, audience)
        if not perms.sees_everyone(actor) and not perms.has_grant(actor, "all_people"):
            if perms.role_of(actor) == perms.INSTRUCTOR:  # ТЗ 27.10 §22: not the whole network
                raise ServiceError("События проводят тренеры, администраторы и владелец", 403, "forbidden")
            # a trainer: their network's event — or one for chosen people, who are all of their network (checked above)
            if audience_ids_ is None and (network_id is None or network_id != actor.get("network_id")):
                raise ServiceError("Тренер проводит события только для своей сети", 403, "forbidden")
        if network_id is not None and (networks.get(conn, network_id) or {}).get("status") != "active":
            raise ServiceError("Сеть не найдена", 404, "not_found")
        cur = conn.execute(
            """INSERT INTO events (title, description, description_html, prize, prize_type, prize_photo,
                                   prize_media_kind, mode, target, max_winners, max_attempts, starts_at, ends_at,
                                   network_id, created_by, created_at, product, audience, raffle_auto_min)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (title, description, description_html, (prize or "").strip()[:200] or None,
             lifecycle.clean_prize_type(prize_type), prize_photo, prize_media_kind, mode,
             target if mode in (RACE, RAFFLE) else None, max_winners, max_attempts,
             starts_at.isoformat(timespec="minutes"), ends_at.isoformat(timespec="minutes"), network_id,
             actor["telegram_id"], now_iso(), product,
             json.dumps(audience_ids_) if audience_ids_ else None, raffle_auto_min))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="EVENT_CREATED", key=key,
                  new={"event": cur.lastrowid, "mode": mode, "audience": audience_ids_}, description=title)
    return get(conn, cur.lastrowid)


def check_entry(conn, event: dict | None, user: dict, now: datetime) -> dict:
    if event is None or event["deleted_at"] or not eligible(event, user, conn):
        raise ServiceError("Событие не найдено", 404, "not_found")
    if event["visibility"] == "hidden":
        raise ServiceError("Это событие завершено или скрыто администрацией", 409, "hidden")
    v = view(conn, event, user, now)
    if v["phase"] != "live":
        raise ServiceError("Приём заявок закрыт" if v["phase"] != "upcoming" else "Событие ещё не началось", 409, "closed")
    if v["my"]["pending"]:
        raise ServiceError("Предыдущая заявка ещё на проверке", 409, "pending")
    if v["my"]["attempts_left"] == 0:
        raise ServiceError("Попытки закончились — участие в событии закрыто", 409, "no_attempts")
    if event["mode"] == RACE and v["my"]["winner"]:
        raise ServiceError("Вы уже среди победителей 👑", 409, "already_won")
    if event["mode"] == RAFFLE and v["my"]["in_raffle"]:
        raise ServiceError("Вы уже в колесе — ждите розыгрыша 🎡", 409, "already_in_raffle")
    return event


def submit(conn: sqlite3.Connection, user: dict, event_id: int, value: int, photo_file_id: str, key: str,
           now: datetime | None = None) -> tuple[dict, bool]:
    now = now or now_local()
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= 1_000_000:
        raise ServiceError("Число — целое и больше нуля", 422, "bad_value")
    if not photo_file_id:
        raise ServiceError("Прикрепите скриншот", 422, "photo_required")
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM event_entries WHERE event_id = ? AND user_id = ? ORDER BY id DESC LIMIT 1",
                               (event_id, user["id"])).fetchone()
            return dict(row), False
        fresh = svc.get_user(conn, user["id"])
        event = check_entry(conn, get(conn, event_id), fresh, now)
        svc.require_working(fresh, "Заявки в событиях недоступны")  # ТЗ 28.10 §9, В27
        attempt = conn.execute("SELECT COUNT(*) FROM event_entries WHERE event_id = ? AND user_id = ?",
                               (event_id, user["id"])).fetchone()[0] + 1
        if event["mode"] in (RACE, RAFFLE) and value < event["target"]:
            raise ServiceError(f"{'Цель гонки' if event['mode'] == RACE else 'Порог колеса'} — {event['target']} шт. "
                               f"Сдайте заявку, когда дойдёте", 409, "below_target")
        # 10.12: the moment of the result is `now` — the time since the start and the pace are counted from it
        cur = conn.execute(
            """INSERT INTO event_entries (event_id, user_id, attempt, value, photo_file_id, submitted_at)
               VALUES (?, ?, ?, ?, ?, ?)""", (event_id, user["id"], attempt, value, photo_file_id,
                                              now.isoformat(timespec="seconds")))
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="EVENT_ENTRY", key=key,
                  new={"event": event_id, "value": value, "attempt": attempt})
    return get_entry(conn, cur.lastrowid), True


def review(conn: sqlite3.Connection, actor: dict, entry_id: int, approve: bool, reason: str | None, key: str,
           now: datetime | None = None) -> Review:
    reason = (reason or "").strip()[:300] or None
    if not approve and not reason:
        raise ServiceError("Укажите причину отклонения", 422, "reason_required")
    _check_key(key)
    with transaction(conn):
        entry = get_entry(conn, entry_id)
        if entry is None:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        event = get(conn, entry["event_id"])
        if _seen(conn, key):
            return Review(entry, event, False)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "review", svc.get_user(conn, entry["user_id"])):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if entry["status"] != "pending_review":
            # someone else (another reviewer, in the bot or the app) was first — say who and how
            raise ServiceError(decided_text(conn, entry), 409, "already_decided")
        if event["status"] != "active" or event["deleted_at"]:
            raise ServiceError("Событие уже завершено — заявку больше нельзя проверить", 409, "event_closed")
        # microseconds: the order of confirmations decides the winners and breaks ties
        conn.execute("UPDATE event_entries SET status = ?, reason = ?, reviewed_by = ?, reviewed_at = ? WHERE id = ?",
                     ("confirmed" if approve else "rejected", reason, actor["telegram_id"],
                      (now or now_local()).isoformat(), entry_id))
        finished = False
        if approve and event["mode"] == RACE:
            winners = conn.execute("SELECT COUNT(DISTINCT user_id) FROM event_entries WHERE event_id = ? AND status = 'confirmed'",
                                   (event["id"],)).fetchone()[0]
            if winners >= event["max_winners"]:
                conn.execute("UPDATE events SET status = 'finished', finished_at = ? WHERE id = ?", (now_iso(), event["id"]))
                finished = True
        log_event(conn, user_id=entry["user_id"], actor_id=actor["telegram_id"],
                  event_type="EVENT_ENTRY_CONFIRMED" if approve else "EVENT_ENTRY_REJECTED", key=key,
                  new={"entry": entry_id}, description=reason)
    return Review(get_entry(conn, entry_id), get(conn, event["id"]), True, finished)


def decision(entry: dict) -> str:
    if entry["status"] == "confirmed":
        return "✅ Подтверждено"
    return "↩️ Результат отменён" if entry["annulled_at"] else "❌ Отклонено"


def reviewer_name(conn: sqlite3.Connection, entry: dict) -> str | None:
    user = svc.get_user_by_tg(conn, entry["reviewed_by"]) if entry["reviewed_by"] else None
    return svc.full_name(user) if user else None


def decided_text(conn: sqlite3.Connection, entry: dict) -> str:
    """«Уже решено: ✅ Подтверждено — Максим Селезнев в 18:05»."""
    text = f"Уже решено: {decision(entry)}"
    name = reviewer_name(conn, entry)
    if name:
        text += f" — {name}"
    if entry["reviewed_at"]:
        text += f" в {entry['reviewed_at'][11:16]}"
    return text


def cancel(conn: sqlite3.Connection, actor: dict, event_id: int, key: str) -> dict:
    _check_key(key)
    with transaction(conn):
        event = get(conn, event_id)
        if event is None:
            raise ServiceError("Событие не найдено", 404, "not_found")
        if _seen(conn, key):
            return event
        actor, event = lifecycle.load_for_change(conn, actor, "event", event_id, None)
        conn.execute("UPDATE events SET status = 'cancelled', finished_at = ?, version = version + 1 WHERE id = ? AND status = 'active'",
                     (now_iso(), event_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="EVENT_CANCELLED", key=key,
                  new={"event": event_id})
    return get(conn, event_id)


def _winners(conn: sqlite3.Connection, event_id: int) -> int:
    return conn.execute("SELECT COUNT(DISTINCT user_id) FROM event_entries WHERE event_id = ? AND status = 'confirmed'",
                        (event_id,)).fetchone()[0]


def update(conn: sqlite3.Connection, actor: dict, event_id: int, version: int, changes: dict, key: str,
           now: datetime | None = None) -> Update:
    """ТЗ №20: live editing. `changes` holds only the fields the form sent (dates as datetimes)."""
    now = now or now_local()
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return Update(get(conn, event_id), [], [])
        actor, old = lifecycle.load_for_change(conn, actor, "event", event_id, version)
        if old["status"] == "cancelled":
            raise ServiceError("Отменённое событие не редактируется", 409, "cancelled")
        new: dict = {}
        if "title" in changes:
            new["title"] = _clean_title(changes["title"])
        if "description" in changes:
            new["description_html"], new["description"] = clean_description(changes["description"])
        if "prize" in changes:
            new["prize"] = (changes["prize"] or "").strip()[:200] or None
        if "prize_type" in changes:
            new["prize_type"] = lifecycle.clean_prize_type(changes["prize_type"])
        if "prize_photo" in changes:
            new["prize_photo"] = lifecycle.clean_file_id(changes["prize_photo"])
            new["prize_media_kind"] = clean_media_kind(changes.get("prize_media_kind"))
        if "raffle_auto_min" in changes and old["mode"] == RAFFLE:  # 10.12: the wheel's own timer
            new["raffle_auto_min"] = _check_auto(changes["raffle_auto_min"])
        for k in ("starts_at", "ends_at"):
            if changes.get(k) is not None:
                new[k] = lifecycle.iso_minutes(changes[k])
        if "target" in changes and old["mode"] in (RACE, RAFFLE):
            _check_target(old["mode"], changes["target"])
            new["target"] = changes["target"]
        for k in ("max_winners", "max_attempts"):
            if changes.get(k) is not None:
                _check_limits(changes[k])
                new[k] = changes[k]
        new = lifecycle.diff(old, new)
        if not new:
            return Update(old, [], [])
        if "starts_at" in new:
            new["reminded_start_at"] = None  # 10.12: a new start — «Сегодня в… стартует» comes again before it
        if "starts_at" in new and now >= _dt(old["starts_at"]):
            raise ServiceError("Событие уже началось — дату старта менять нельзя", 409, "started")
        merged = {**old, **new}
        _check_range(_dt(merged["starts_at"]), _dt(merged["ends_at"]))
        winners = _winners(conn, event_id)
        if old["mode"] in (RACE, RAFFLE):
            if "target" in new and winners:
                raise ServiceError(f"{'У гонки уже есть победители' if old['mode'] == RACE else 'У колеса уже есть подтверждённые результаты'}"
                                   " — порог не меняется. Сначала отмените их результат", 409, "has_winners")
            if old["mode"] == RACE and merged["max_winners"] < winners:
                raise ServiceError(f"Победителей уже {winners} — меньше поставить нельзя", 409, "below_winners")
        race_full = old["mode"] == RACE and winners >= merged["max_winners"]
        end = _dt(merged["ends_at"])
        pending = conn.execute("SELECT 1 FROM event_entries WHERE event_id = ? AND status = 'pending_review'",
                               (event_id,)).fetchone()
        # a finish in the past ends it now; entries still under review keep the usual buffer
        over = now >= end + timedelta(minutes=merged["buffer_min"]) or (now >= end and not pending)
        finished = restarted = False
        if old["status"] == "finished":
            if "ends_at" in new and now < end:  # answer 5: a later finish restarts the event
                if race_full:
                    raise ServiceError("Все победители уже определены — увеличьте число победителей", 409, "race_full")
                if old["mode"] == RAFFLE and old["raffle_spin"]:
                    raise ServiceError("Колесо уже крутилось — событие не перезапускается. Повторите его новым", 409, "raffle_spun")
                new.update(status="active", finished_at=None)
                restarted = True
        elif over or race_full:
            new.update(status="finished", finished_at=now.isoformat(timespec="seconds"))
            finished = True
        lifecycle.save(conn, "event", event_id, new)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="EVENT_UPDATED", key=key,
                  old={k: old.get(k) for k in new}, new={"event": event_id, **new}, description=merged["title"])
    # the formatting and the media kind ride along with the description and the prize file
    changed = list(dict.fromkeys({"description_html": "description", "prize_media_kind": "prize_photo"}.get(k, k)
                                 for k in new if k not in ("status", "finished_at", "reminded_start_at")))
    return Update(get(conn, event_id), changed, [k for k in changed if k in CRITICAL], finished, restarted, old)


def annul_entry(conn: sqlite3.Connection, actor: dict, entry_id: int, reason: str | None, key: str,
                now: datetime | None = None) -> Review:
    """«Отменить результат»: a confirmed entry stops counting (conditions changed or the work was dishonest).
    It doesn't use up an attempt. A race that was over by winners reopens while its timer runs."""
    now = now or now_local()
    reason = (reason or "").strip()[:300] or None
    if not reason:
        raise ServiceError("Укажите причину", 422, "reason_required")
    _check_key(key)
    with transaction(conn):
        entry = get_entry(conn, entry_id)
        if entry is None:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        if _seen(conn, key):
            return Review(entry, get(conn, entry["event_id"]), False)
        actor, event = lifecycle.load_for_change(conn, actor, "event", entry["event_id"], None)
        if entry["status"] != "confirmed":
            return Review(entry, event, False)
        conn.execute("""UPDATE event_entries SET status = 'rejected', reason = ?, annulled_at = ?, reviewed_by = ?,
                        reviewed_at = ? WHERE id = ?""", (reason, now_iso(), actor["telegram_id"], now.isoformat(), entry_id))
        reopen = event["status"] == "finished" and event["mode"] == RACE and now < _dt(event["ends_at"])
        lifecycle.save(conn, "event", event["id"], {"status": "active", "finished_at": None} if reopen else {})
        log_event(conn, user_id=entry["user_id"], actor_id=actor["telegram_id"], event_type="EVENT_RESULT_CANCELLED",
                  key=key, new={"entry": entry_id, "reopened": reopen}, description=reason)
    return Review(get_entry(conn, entry_id), get(conn, event["id"]), True, reopened=reopen)


def finish_due(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """Timer + buffer passed: the event is finished (scheduler). Returns the finished events."""
    now = now or now_local()
    done = []
    for e in [dict(r) for r in conn.execute("SELECT * FROM events WHERE status = 'active' AND deleted_at IS NULL")]:
        if e.get("product") and not products.PRODUCTS_ENABLED:  # 18.11: the products are switched off
            continue
        if now >= _dt(e["ends_at"]) + timedelta(minutes=e["buffer_min"]):
            with transaction(conn):
                flipped = conn.execute("UPDATE events SET status = 'finished', finished_at = ? WHERE id = ? AND status = 'active'",
                                       (now.isoformat(timespec="seconds"), e["id"])).rowcount
            if flipped:  # only the run that finished it announces it
                done.append(get(conn, e["id"]))
    return done


# ---------------------------------------------------------------- the wheel of fortune (10.12)


def last_spin(conn: sqlite3.Connection, event_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM event_raffles WHERE event_id = ? ORDER BY spin DESC LIMIT 1", (event_id,)).fetchone()
    return dict(row) if row else None


def spin_left(spin: dict, now: datetime | None = None) -> float:
    """How many seconds the wheel of this turn is still turning, by the real clock — the winner's message waits
    for them, so Telegram doesn't name the winner while the wheel turns on the screens."""
    left = (_dt(spin["spun_at"]) + timedelta(seconds=RAFFLE_SPIN_S) - (now or now_local())).total_seconds()
    return min(float(RAFFLE_SPIN_S), max(0.0, left))


def _draw(conn: sqlite3.Connection, event: dict, exclude_previous: bool, spun_by: int | None,
          now: datetime) -> tuple[dict, bool]:
    """Inside a transaction: one turn of the wheel. The threshold people who haven't won yet go first; when
    they are all former winners, the wheel takes everyone. `spun_by` — the manager's Telegram id, None for the timer."""
    if event["mode"] != RAFFLE:
        raise ServiceError("Это событие без колеса", 409, "not_raffle")
    if event["status"] != "finished":
        raise ServiceError("Заявки ещё не закрыты — колесо после проверки последних заявок", 409, "not_finished")
    wheel = wheel_ids(conn, event)
    if not wheel:
        raise ServiceError("До порога никто не дошёл — розыгрыша не из кого", 409, "nobody")
    if not event["raffle_invited_at"]:
        raise ServiceError("Сначала позовите участников — иначе никто не увидит розыгрыш", 409, "not_invited")
    if event["raffle_spun_at"] and now < _dt(event["raffle_spun_at"]) + timedelta(seconds=RAFFLE_SPIN_S):
        raise ServiceError("Колесо уже крутится — дождитесь, пока оно остановится", 409, "spinning")
    pool = wheel
    if exclude_previous:
        previous = {r[0] for r in conn.execute("SELECT winner_id FROM event_raffles WHERE event_id = ?", (event["id"],))}
        pool = [user_id for user_id in wheel if user_id not in previous] or wheel
    winner = secrets.choice(pool)
    stamp = now.isoformat(timespec="seconds")
    # UNIQUE (event_id, spin) inside BEGIN IMMEDIATE: two taps at once make one turn, not two
    cur = conn.execute("INSERT INTO event_raffles (event_id, spin, winner_id, spun_at, spun_by) VALUES (?, ?, ?, ?, ?)",
                       (event["id"], event["raffle_spin"] + 1, winner, stamp, spun_by))
    conn.execute("""UPDATE events SET raffle_spin = raffle_spin + 1, raffle_winner_id = ?, raffle_spun_at = ?,
                    raffle_at = NULL, version = version + 1, updated_at = ? WHERE id = ?""", (winner, stamp, now_iso(), event["id"]))
    return dict(conn.execute("SELECT * FROM event_raffles WHERE id = ?", (cur.lastrowid,)).fetchone()), True


def raffle_invite(conn: sqlite3.Connection, actor: dict, event_id: int, key: str,
                  now: datetime | None = None) -> tuple[dict, list[dict], bool]:
    """«Позвать на розыгрыш»: the people in the wheel are called to the app; with a timer set, the wheel spins
    by itself so many minutes after the call. Again — not sooner than ten minutes, so a slip can't spam people."""
    now = now or now_local()
    _check_key(key)
    with transaction(conn):
        event = get(conn, event_id)
        if event is None:
            raise ServiceError("Событие не найдено", 404, "not_found")
        if _seen(conn, key):
            return event, [], False
        actor, event = lifecycle.load_for_change(conn, actor, "event", event_id, None)
        if event["mode"] != RAFFLE:
            raise ServiceError("Это событие без колеса", 409, "not_raffle")
        if event["status"] != "finished":
            raise ServiceError("Заявки ещё не закрыты — позовите участников после проверки последних заявок", 409, "not_finished")
        wheel = wheel_ids(conn, event)
        if not wheel:
            raise ServiceError("До порога никто не дошёл — розыгрыша не из кого", 409, "nobody")
        if event["raffle_invited_at"] and now < _dt(event["raffle_invited_at"]) + timedelta(minutes=REINVITE_AFTER_MIN):
            raise ServiceError(f"Людей уже позвали — снова можно через "
                               f"{_plural(REINVITE_AFTER_MIN, 'минуту', 'минуты', 'минут')} после прошлого раза", 409, "already_invited")
        called = now.isoformat(timespec="seconds")
        # the timer is armed by the first call only: after a spin a new call gathers people, the wheel waits for the hand
        auto = event["raffle_auto_min"] if not event["raffle_spin"] else None
        at = (now + timedelta(minutes=auto)).isoformat(timespec="seconds") if auto else None
        lifecycle.save(conn, "event", event_id, {"raffle_invited_at": called, "raffle_at": at})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="EVENT_RAFFLE_INVITED", key=key,
                  new={"event": event_id, "at": called, "auto": at}, description=event["title"])
    return get(conn, event_id), [u for u in (svc.get_user(conn, i) for i in wheel) if u is not None], True


def raffle_spin(conn: sqlite3.Connection, actor: dict, event_id: int, exclude_previous: bool, key: str,
                now: datetime | None = None) -> tuple[dict, dict, bool]:
    """«Крутить колесо» — by the manager's hand. A re-spin draws a new winner; the old one stays in the history."""
    now = now or now_local()
    _check_key(key)
    with transaction(conn):
        event = get(conn, event_id)
        if event is None:
            raise ServiceError("Событие не найдено", 404, "not_found")
        if _seen(conn, key):
            return event, last_spin(conn, event_id), False
        actor, event = lifecycle.load_for_change(conn, actor, "event", event_id, None)
        spin, changed = _draw(conn, event, exclude_previous, actor["telegram_id"], now)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="EVENT_RAFFLE_SPUN", key=key,
                  new={"event": event_id, "spin": spin["spin"], "winner": spin["winner_id"], "by": "hand"},
                  description=event["title"])
    return get(conn, event_id), spin, True


def raffle_due(conn: sqlite3.Connection, now: datetime | None = None) -> list[tuple[dict, dict]]:
    """The scheduler's step: the wheels whose time has come spin by themselves (former winners are left out
    while there is anybody new). Returns the events that have just been spun, with their spin."""
    now = now or now_local()
    done = []
    for row in conn.execute("SELECT id FROM events WHERE status = 'finished' AND deleted_at IS NULL AND mode = ? "
                            "AND raffle_at IS NOT NULL", (RAFFLE,)).fetchall():
        with transaction(conn):
            event = get(conn, row["id"])
            if event is None or not event["raffle_at"] or _dt(event["raffle_at"]) > now:
                continue
            try:
                spin, _ = _draw(conn, event, True, None, now)
            except ServiceError:  # e.g. the last result was cancelled after the call and nobody is left in the wheel
                conn.execute("UPDATE events SET raffle_at = NULL WHERE id = ?", (event["id"],))
                continue
            log_event(conn, user_id=spin["winner_id"], actor_id=0, event_type="EVENT_RAFFLE_SPUN", key=svc.new_key(),
                      new={"event": event["id"], "spin": spin["spin"], "winner": spin["winner_id"], "by": "timer"},
                      description=event["title"])
        done.append((get(conn, event["id"]), spin))
    return done


def raffle_bonus(conn: sqlite3.Connection, actor: dict, event_id: int, amount: int, key: str) -> dict:
    """«Начислить победителю бонус»: the wheel's last winner gets a money bonus — to the finance journal and the
    next payout. One person — once per event: the bonus always goes under the same key (`event-prize:N:user`), so
    two taps at once, a retry or a re-spin onto the same person return the one bonus made first, never a second."""
    _check_key(key)
    if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= 100_000_000:
        raise ServiceError("Сумма — целое число рублей", 422, "bad_amount")
    from . import finance

    with transaction(conn):
        event = get(conn, event_id)
        if event is None:
            raise ServiceError("Событие не найдено", 404, "not_found")
        actor, event = lifecycle.load_for_change(conn, actor, "event", event_id, None)
        winner_id = event["raffle_winner_id"]
        if not winner_id:
            raise ServiceError("Колесо ещё не крутилось — победителя нет", 409, "no_winner")
        paid = conn.execute("SELECT * FROM event_prizes WHERE event_id = ? AND user_id = ?", (event_id, winner_id)).fetchone()
        if paid is not None and paid["tx_id"] and paid["key"] != key:
            raise ServiceError("Победителю уже начислен бонус за это событие", 409, "already_paid")
        if paid is None:
            conn.execute("INSERT INTO event_prizes (event_id, user_id, amount, created_at, created_by, key) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (event_id, winner_id, amount, now_iso(), actor["telegram_id"], key))
        title = event["title"]
    result = finance.create(conn, actor, winner_id, "bonus", amount,
                            f"Победа в колесе удачи — событие «{title}»", f"event-prize:{event_id}:{winner_id}")
    with transaction(conn):
        conn.execute("UPDATE event_prizes SET tx_id = ? WHERE event_id = ? AND user_id = ?", (result.tx["id"], event_id, winner_id))
        if result.changed:
            log_event(conn, user_id=winner_id, actor_id=actor["telegram_id"], event_type="EVENT_PRIZE_PAID",
                      key=svc.new_key(), new={"event": event_id, "tx": result.tx["id"], "amount": amount}, description=title)
    return {"prize": dict(conn.execute("SELECT * FROM event_prizes WHERE event_id = ? AND user_id = ?",
                                       (event_id, winner_id)).fetchone()), "tx": result.tx, "changed": result.changed}


def pending_entries(conn: sqlite3.Connection, viewer: dict) -> list[dict]:
    out = []
    for r in conn.execute(
            """SELECT x.*, e.title, e.mode, e.target, e.starts_at FROM event_entries x JOIN events e ON e.id = x.event_id
               WHERE x.status = 'pending_review' AND e.status = 'active' AND e.deleted_at IS NULL ORDER BY x.id"""):
        r = dict(r)
        user = svc.get_user(conn, r["user_id"])
        if not perms.can(viewer, "review", user):
            continue
        elapsed, pace = _pace(r["value"], r["starts_at"], r["submitted_at"])
        out.append({"id": r["id"], "event_id": r["event_id"], "event": r["title"], "mode": r["mode"], "target": r["target"],
                    "user_id": r["user_id"], "name": svc.full_name(user), "value": r["value"], "attempt": r["attempt"],
                    "submitted_at": r["submitted_at"], "photo_url": entry_photo_url(r["id"]),
                    # 10.12: how long since the start the result came, and the pace
                    "elapsed_min": elapsed, "pace": pace})
    return out


def entry_photo_url(entry_id: int) -> str:
    return photo_url(entry_id, kind="event")
