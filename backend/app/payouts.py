"""SBP payment profile and the payout registry (ТЗ модули 9–10). Owners only, except one's own profile.

A payout is manual (18.11): the owner enters each person's amount by hand (the accountant's report rules);
the units for the trainers'/instructors' commission are amount / the person's rate, and only the people ticked
in the wizard count. The period's plan and approved fact stay as a reference (план/факт), they no longer pay.

    base      = the entered amount + the commission (the trainer's/instructor's share of the included units)
    trainers  += the included team volume × the step rate (the ladder or the personal one), within the delta
    the «налог на лень» pool pays at the lazy rate only in the legacy auto count; 19.11 hotfix: a hand-entered
    amount is the pay in full — nothing fact-derived nibbles at it, the pool neither taxes it nor is consumed
    bonuses, fines, deductions — everything still active settles at the nearest payout, whatever its date
Money is settled oldest first while it fits: deductions, then fines. What doesn't fit stays active —
the debt is kept and the payout never goes below zero. Settled entries become 'offset' with the payout id.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date

from . import app_settings, finance, networks, pricing, products, recruiting
from .rates import Book, for_user
from . import permissions as perms
from . import services as svc
from .db import transaction
from .services import ACTIVE, ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, now_local, today_local

BANKS = ["Сбербанк", "Т-Банк", "ВТБ", "Альфа-Банк", "Газпромбанк", "Райффайзенбанк", "Совкомбанк", "Озон Банк",
         "Яндекс Банк", "Почта Банк", "МТС Банк", "Промсвязьбанк", "Россельхозбанк", "Другой банк"]
PHONE_RE = re.compile(r"^\+7\d{10}$")


# ---------------------------------------------------------------- SBP profile (ТЗ модуль 9)


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits[0] in "78":
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    phone = "+" + digits
    if not PHONE_RE.match(phone):
        raise ServiceError("Телефон в формате +7 900 123-45-67", 422, "bad_phone")
    return phone


def pretty_phone(phone: str) -> str:
    d = phone[2:]
    return f"+7 {d[:3]} {d[3:6]}-{d[6:8]}-{d[8:]}"


def mask_phone(phone: str | None) -> str | None:
    return f"+7 *** ***-{phone[-4:-2]}-{phone[-2:]}" if phone else None


def get_profile(conn: sqlite3.Connection, user_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM payment_profiles WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def public_profile(profile: dict | None, full: bool) -> dict | None:
    if profile is None:
        return None
    bank = profile["bank"]
    if bank == "Другой банк" and profile.get("bank_name"):
        bank = profile["bank_name"]  # В22: the name the person wrote
    return {"phone": pretty_phone(profile["phone"]) if full else mask_phone(profile["phone"]),
            "bank": bank, "bank_option": profile["bank"], "bank_name": profile.get("bank_name"),
            "recipient": profile["recipient"] if full else None, "updated_at": profile["updated_at"]}


def can_see(viewer: dict, user: dict) -> bool:
    """The person themself and owners (stage 6 decision); lists elsewhere show a masked phone."""
    return viewer["id"] == user["id"] or perms.can(viewer, "money")


def save_profile(conn: sqlite3.Connection, actor: dict, user_id: int, phone: str, bank: str, recipient: str,
                 key: str, bank_name: str | None = None) -> dict:
    """Saves the details now: an owner's edit, or an approved request (ТЗ 28.10 §7). Employees send requests."""
    phone = normalize_phone(phone)
    if bank not in BANKS:
        raise ServiceError("Выберите банк из списка", 422, "bad_bank")
    recipient = " ".join((recipient or "").split())[:120]
    if len(recipient.split()) < 2:
        raise ServiceError("ФИО получателя — как в банке, минимум имя и фамилия", 422, "bad_recipient")
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return get_profile(conn, user_id)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Реквизиты сразу сохраняет только владелец — сотрудник отправляет их на одобрение", 403, "forbidden")
        bank_name = (" ".join((bank_name or "").split())[:60] or None) if bank == "Другой банк" else None
        old = get_profile(conn, user_id)
        new = {"phone": phone, "bank": bank, "recipient": recipient, "bank_name": bank_name}
        if old and all(old.get(k) == v for k, v in new.items()):
            return old
        conn.execute(
            """INSERT INTO payment_profiles (user_id, phone, bank, recipient, updated_at, updated_by, bank_name)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET phone = excluded.phone, bank = excluded.bank, bank_name = excluded.bank_name,
                    recipient = excluded.recipient, updated_at = excluded.updated_at, updated_by = excluded.updated_by""",
            (user_id, phone, bank, recipient, now_iso(), actor["telegram_id"], bank_name),
        )
        # audit of requisites changes (ТЗ 10.2)
        conn.execute("INSERT INTO payment_profile_log (user_id, old_value, new_value, actor, created_at) VALUES (?, ?, ?, ?, ?)",
                     (user_id, json.dumps({k: old.get(k) for k in new}, ensure_ascii=False) if old else None,
                      json.dumps(new, ensure_ascii=False), actor["telegram_id"], now_iso()))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="PAYMENT_PROFILE_SAVED", key=key,
                  new={"bank": bank, "phone": mask_phone(phone)})
    return get_profile(conn, user_id)


def profile_history(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM payment_profile_log WHERE user_id = ? ORDER BY id DESC", (user_id,))]


# ---------------------------------------------------------------- payout registry (ТЗ модуль 10)


@dataclass
class Rates:
    rate_base: int
    rate_lazy: int
    lazy_threshold: int
    trainer_commission: int
    instructor_commission: int = pricing.DEFAULTS["instructor_commission"]
    piece_cap: int = pricing.DEFAULTS["piece_cap"]

    @classmethod
    def from_dict(cls, d: dict | None) -> "Rates":
        base = pricing.current()
        d = {**base, **{k: v for k, v in (d or {}).items() if v is not None}}
        keys = ("rate_base", "rate_lazy", "lazy_threshold", "trainer_commission", "instructor_commission", "piece_cap")
        for k in keys:
            v = d[k]
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100_000:
                raise ServiceError("Ставки — целые числа от 0", 422, "bad_rates")
        return cls(*(d[k] for k in keys))

    def as_dict(self) -> dict:
        return {"rate_base": self.rate_base, "rate_lazy": self.rate_lazy, "lazy_threshold": self.lazy_threshold,
                "trainer_commission": self.trainer_commission, "instructor_commission": self.instructor_commission,
                "piece_cap": self.piece_cap}


def _approved(conn, user_ids: list[int], date_from: date, date_to: date) -> list[dict]:
    if not user_ids:
        return []
    return [dict(r) for r in conn.execute(
        f"""SELECT user_id, shift_date, fact_volume FROM shifts WHERE status IN {ACTIVE} AND report_state = 'approved'
            AND fact_volume IS NOT NULL AND training = 0 AND shift_date BETWEEN ? AND ?
            AND user_id IN ({','.join('?' * len(user_ids))})""",
        (date_from.isoformat(), date_to.isoformat(), *user_ids))]


def _planned(conn, user_ids: list[int], date_from: date, date_to: date) -> dict[int, int]:
    """18.11: what the team PLANNED for the period — a reference next to the fact, for the owner's eye."""
    if not user_ids:
        return {}
    return {r["user_id"]: r["v"] for r in conn.execute(
        f"""SELECT user_id, COALESCE(SUM(volume), 0) AS v FROM shifts WHERE status IN {ACTIVE} AND training = 0
            AND shift_date BETWEEN ? AND ? AND user_id IN ({','.join('?' * len(user_ids))}) GROUP BY user_id""",
        (date_from.isoformat(), date_to.isoformat(), *user_ids))}


def _open_money(conn, user_id: int, date_to: date) -> list[dict]:
    """18.11: everything still open settles at the nearest payout — bonuses and fines of any date, like deductions."""
    return [dict(r) for r in conn.execute(
        """SELECT * FROM financial_transactions WHERE user_id = ? AND status = 'active'
           ORDER BY event_date, id""", (user_id,))]


def _pool_since(conn: sqlite3.Connection) -> str:
    """18.11: the day the lazy pools were reset for everyone ('' — count from the very beginning). A threshold
    change then never recalculates the past: the pool only accrues from this day on."""
    return app_settings.get_raw(conn, "lazy_pool_since") or ""


def _pool_since_user(conn: sqlite3.Connection, user_id: int) -> str:
    """09.12: день точечного сброса копилки одного человека ('' — не сбрасывалась)."""
    return app_settings.get_raw(conn, f"lazy_pool_since:{user_id}") or ""


def reset_lazy_pool_user(conn: sqlite3.Connection, actor: dict, user_id: int, key: str) -> str:
    """09.12: «Обнулить копилку» одного человека в «Деньгах» — его налог на лень считается с сегодня;
    копилки остальных не затрагиваются."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return _pool_since_user(conn, user_id) or _pool_since(conn)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Копилки сбрасывает только владелец", 403, "owner_only")
        if svc.get_user(conn, user_id) is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        today = now_local().date().isoformat()
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (f"raw:lazy_pool_since:{user_id}", today))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LAZY_POOL_RESET", key=key,
                  new={"since": today, "user": user_id})
    return today


def reset_lazy_pools(conn: sqlite3.Connection, actor: dict, key: str) -> str:
    """«Сбросить копилки налога на лень» (18.11): the accumulated pools are wiped for everyone and count from
    today on — set a new threshold first, then reset, and it applies going forward only."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return _pool_since(conn)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Копилки сбрасывает только владелец", 403, "owner_only")
        today = now_local().date().isoformat()
        # app_settings.set_raw opens its own transaction — we are inside one already, so write directly
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES ('raw:lazy_pool_since', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (today,))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="LAZY_POOL_RESET", key=key,
                  new={"since": today})
    return today


def _lazy_since(conn, user_id: int) -> str | None:
    """The last day paid before the pool existed: those payouts already paid lazy days at the lazy rate."""
    row = conn.execute(
        """SELECT MAX(b.period_to) FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
           WHERE i.user_id = ? AND i.lazy_before IS NULL AND b.product IS NULL AND i.voided = 0""", (user_id,)).fetchone()
    return row[0]


def _rule_v2_since(conn: sqlite3.Connection) -> str:
    """10.12: день вступления правила v2 (миграция 73); более ранние дни считаются по старому правилу —
    прошлое не переписывается (решение владельца)."""
    return app_settings.get_raw(conn, "lazy_rule_v2_since") or ""


def _day_tolerance(conn: sqlite3.Connection) -> int:
    """10.12: допуск недобора выдачи команды, % — день копится при выдаче ≥ (100 − допуск)% плана дня."""
    return app_settings.get_all(conn)["lazy_day_tolerance"]


def lazy_pool(conn: sqlite3.Connection, user_id: int, threshold: int, upto: date) -> int:
    """L: pieces of approved lazy days up to `upto`, minus what payouts took at the lazy rate.
    Kept across weeks and months; a person with «не применять налог на лень» (threshold 0) has none.
    18.11: days before the owner's pool reset never count (a changed threshold must not rewrite the past).
    10.12 (правило владельца v2, с raw:lazy_rule_v2_since): день копится, когда сделано меньше порога
    ИЛИ меньше своего запроса, И команде выдали не меньше (100 − lazy_day_tolerance)% плана дня.
    Более ранние дни — по старому правилу 09.12: меньше порога И меньше запроса, выдача ≥ плана.
    Без внесённой выдачи день не копится — нет доказательства, что объёма хватило."""
    if threshold <= 0:
        return 0
    since = max(_lazy_since(conn, user_id) or "", _pool_since(conn), _pool_since_user(conn, user_id))
    v2, tol = _rule_v2_since(conn), _day_tolerance(conn)
    accrued = conn.execute(
        f"""SELECT COALESCE(SUM(s.fact_volume), 0) FROM shifts s WHERE s.user_id = ? AND s.status IN {ACTIVE}
            AND s.report_state = 'approved' AND s.training = 0 AND s.fact_volume IS NOT NULL AND s.volume IS NOT NULL
            AND s.shift_date > ? AND s.shift_date <= ?
            AND (CASE WHEN s.shift_date >= ? THEN (s.fact_volume < ? OR s.fact_volume < s.volume)
                      ELSE (s.fact_volume < ? AND s.fact_volume < s.volume) END)
            AND EXISTS (SELECT 1 FROM day_actuals da WHERE da.day = s.shift_date AND da.actual * 100 >=
                (SELECT COALESCE(SUM(s2.volume), 0) FROM shifts s2 WHERE s2.shift_date = s.shift_date
                 AND s2.status IN {ACTIVE} AND s2.start_time IS NOT NULL AND s2.volume IS NOT NULL)
                * (CASE WHEN s.shift_date >= ? THEN 100 - ? ELSE 100 END))
            """, (user_id, since, upto.isoformat(), v2, threshold, threshold, v2, tol)).fetchone()[0]
    # an edited or annulled payout gives its lazy pieces back (ТЗ 28.10 §25): only live rows count
    taken = conn.execute("SELECT COALESCE(SUM(lazy_units), 0) FROM payout_items WHERE user_id = ? AND voided = 0",
                         (user_id,)).fetchone()[0]
    return max(0, accrued - taken)


def lazy_history(conn: sqlite3.Connection, user_id: int, threshold: int, limit: int = 120) -> list[dict]:
    """09.12: история налога на лень с причинами — запрос команды, выдано, личный план/факт, порог и копится ли день.
    10.12: дни отбираются по правилу своего дня (v2 — ниже порога ИЛИ запроса, выдача с допуском), `tolerance`
    показывает допуск этого дня (у старых дней 0)."""
    v2, tol = _rule_v2_since(conn), _day_tolerance(conn)
    rows = conn.execute(
        f"""SELECT s.shift_date, s.volume AS plan, s.fact_volume AS fact,
                   (SELECT COALESCE(SUM(s2.volume), 0) FROM shifts s2 WHERE s2.shift_date = s.shift_date
                    AND s2.status IN {ACTIVE} AND s2.start_time IS NOT NULL AND s2.volume IS NOT NULL) AS team_plan,
                   (SELECT da.actual FROM day_actuals da WHERE da.day = s.shift_date) AS issued
            FROM shifts s WHERE s.user_id = ? AND s.status IN {ACTIVE} AND s.report_state = 'approved'
              AND s.training = 0 AND s.fact_volume IS NOT NULL AND s.volume IS NOT NULL
              AND (CASE WHEN s.shift_date >= ? THEN (s.fact_volume < ? OR s.fact_volume < s.volume)
                        ELSE (s.fact_volume < ? AND s.fact_volume < s.volume) END)
              AND s.shift_date <= ?
            ORDER BY s.shift_date DESC LIMIT ?""",
        (user_id, v2, threshold, threshold, today_local().isoformat(), limit)).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        r["threshold"] = threshold
        r["tolerance"] = tol if r["shift_date"] >= v2 else 0
        r["accrued"] = r["issued"] is not None and r["issued"] * 100 >= r["team_plan"] * (100 - r["tolerance"])
        out.append(r)
    return out


def split_lazy(pieces: int, pool: int, own: dict) -> dict:
    """ТЗ 27.10 §21: min(P, L) pieces at the lazy rate, the rest at the person's rate."""
    lazy = min(pieces, pool) if own["lazy_threshold"] > 0 else 0
    full = pieces - lazy
    return {"lazy_units": lazy, "full_units": full, "lazy_before": pool, "lazy_after": pool - lazy,
            "rate_base": own["rate_base"], "rate_lazy": own["rate_lazy"],
            "pieces_pay": full * own["rate_base"] + lazy * own["rate_lazy"]}


def employee_view(conn: sqlite3.Connection, user_id: int, today: date) -> dict:
    """The employee's side (ТЗ 27.10 §19–20): approved pieces after the last payout and the pool.
    Pieces, not rubles: the payout may come out lower (fines, the pool, deductions)."""
    paid_through = conn.execute(
        """SELECT MAX(b.period_to) FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
           WHERE i.user_id = ? AND b.product IS NULL AND i.voided = 0""",  # a product's payout pays executions
        (user_id,)).fetchone()[0] or ""
    pieces = conn.execute(
        f"""SELECT COALESCE(SUM(fact_volume), 0) FROM shifts WHERE user_id = ? AND status IN {ACTIVE}
            AND report_state = 'approved' AND training = 0 AND fact_volume IS NOT NULL AND shift_date > ?""",
        (user_id, paid_through)).fetchone()[0]
    own = for_user(conn, user_id)  # one row — this is asked for every person of «Команда»
    return {"to_pay_pieces": pieces, "paid_through": paid_through or None,
            "lazy_units": lazy_pool(conn, user_id, own["lazy_threshold"], today)}


def calculate(conn: sqlite3.Connection, date_from: date, date_to: date, rates: Rates,
              network_id: int | None = None, amounts: dict[int, int] | None = None,
              included: set[int] | None = None, show_blocked: bool = False, everyone: bool = False) -> list[dict]:
    """The wizard grid (18.11: the owner enters each person's amount by hand; the accountant's report rules).
    `amounts is None` — the legacy auto mode (pieces × the rates of the day); with `amounts` the manual one:
    entered rubles are the pay, the units for the trainers'/instructors' commission are amount / the person's rate,
    and only the checkbox-`included` people's units count. The period's plan/fact stay as a reference.
    `rates` are the common rates (the wizard may change them for one payout); personal rates still apply over them.
    30.11: `show_blocked` also lists the blocked (their open debts can be settled by a payout); commit/edit pass
    it so a ticked blocked person is present — only the checkbox-`picked` people actually get paid.
    12.12: `everyone` (the wizard's own listing) keeps every active person in the grid — also the one with no work,
    plan or money in the period: the owner sees the whole team, such a person sits below without the tick. Without
    it (commit/edit) an empty person is still absent, so a ticked one is asked for a sum."""
    if date_to < date_from or (date_to - date_from).days > 92:
        raise ServiceError("Период от 1 дня до 3 месяцев", 422, "bad_range")
    manual = amounts is not None
    # 12.12 (просьба владельца): копилка налога на лень выплата берёт всю, на сегодня — как штрафы и вычеты: всё
    # активное гасит ближайшая выплата, какой бы период она ни закрывала. Считалась на конец периода, и ленивый
    # день после его конца (11.12 при выплате за 30.11–06.12) оставался ждать следующей выплаты.
    pool_upto = max(date_to, today_local())
    book = Book.load(conn, rates.as_dict())
    # 01.12: hidden members are out of the team — never in the wizard, even with show_blocked (debts stay in the journal)
    # 12.12: «Не учитывать в выплатах» — человек вообще не появляется в мастере (долги и история остаются)
    people = [u for u in svc.list_users(conn)
              if not u["hidden_at"] and not u.get("payout_exempt") and (show_blocked or u["account_state"] != "blocked")]
    if network_id is not None:
        people = [u for u in people if u["network_id"] == network_id]
    # first pass — everyone's units at once: a trainer's row may come before his people's (name order)
    units_of = {}
    internship_take_of: dict[int, float] = {}
    if manual:
        for u in people:
            own = book.user_rates(u["id"])
            amount = int(amounts.get(u["id"]) or 0)
            units = int(amount // own["rate_base"]) if amount and own["rate_base"] else 0
            paid_units = units
            if units:
                # 09.12: сначала налог на лень, потом штрафы/вычеты; в зачёт тренеру — штуки после долгов
                # 12.12: стажёру налог на лень не начисляется — только штрафы/вычеты уменьшают штуки
                pool = lazy_pool(conn, u["id"], own["lazy_threshold"], pool_upto)
                intern = recruiting.open_internship(conn, u["id"]) is not None
                lazy_units = 0 if intern else (min(units, pool) if own["lazy_threshold"] > 0 else 0)
                pay = lazy_units * own["rate_lazy"] + (units - lazy_units) * own["rate_base"]
                s = settle(pay, _open_money(conn, u["id"], date_to))
                # 12.12 (правило владельца): штуки в зачёт = (сумма − взятые штрафы − взятые вычеты) ÷ ставка,
                # ОДНО округление вниз в конце (не «штуки минус округлённые вверх долги» — так терялись штуки)
                paid_units = max(0, (amount - s["deductions"] - s["fines"]) // own["rate_base"])
            # 12.12: штуки, уходящие в зачёт стажировки, НЕ идут в комиссию тренеру/инструктору
            app = recruiting.open_internship(conn, u["id"])
            take = recruiting.internship_take(conn, app, paid_units) if app is not None else 0.0
            internship_take_of[u["id"]] = take
            units_of[u["id"]] = float(max(0.0, paid_units - take))
    nets = networks.names(conn)
    led = {n["trainer_id"]: nid for nid, n in book.nets.items() if n["trainer_id"] and not n["owner_led"]}
    rows = []
    approved = _approved(conn, [u["id"] for u in svc.list_users(conn)], date_from, date_to)
    planned = _planned(conn, [u["id"] for u in svc.list_users(conn)], date_from, date_to) if manual else {}
    for u in people:
        mine = [a for a in approved if a["user_id"] == u["id"]]
        personal = sum(a["fact_volume"] for a in mine)
        own = book.user_rates(u["id"])
        pool = lazy_pool(conn, u["id"], own["lazy_threshold"], pool_upto)
        amount = int(amounts.get(u["id"]) or 0) if manual else 0
        units = units_of.get(u["id"], 0.0)
        # 18.11: a trainee's payout advances the internship's goal — as much of the payout's units as the
        # goal is still missing; the goal counts what was PAID, so the units are the payout's own
        application = recruiting.open_internship(conn, u["id"])
        if manual:
            # 09.12 (решение владельца, заменяет 19.11): ручная выплата считается от целых штук
            # (сумма ÷ ставка, вниз); налог на лень применяется первым — min(штуки, копилка) по ставке лени,
            # остальные по ставке человека; копилка списывается фиксацией (lazy_units в payout_items).
            # Штрафы/вычеты гасятся уже с уменьшенной выплаты. Справка «по отчётам» остаётся под полем.
            gross_units = int(amount // own["rate_base"]) if amount and own["rate_base"] else 0
            # 12.12: пока стажировка открыта, налог на лень не применяется; закрылась — сразу работает
            lazy_units = 0 if application is not None else (min(gross_units, pool) if own["lazy_threshold"] > 0 else 0)
            full_units = gross_units - lazy_units
            pieces_pay = lazy_units * own["rate_lazy"] + full_units * own["rate_base"]
            lazy = {"lazy_units": lazy_units, "full_units": full_units, "lazy_before": pool,
                    "lazy_after": pool - lazy_units, "rate_base": own["rate_base"], "rate_lazy": own["rate_lazy"],
                    "pieces_pay": pieces_pay}
            lazy["auto_pay"] = split_lazy(personal, pool, own)["pieces_pay"]
        else:
            lazy = split_lazy(personal, 0 if application is not None else pool, own)
            if application is not None:
                lazy["lazy_before"], lazy["lazy_after"] = pool, pool  # копилка есть, но стажёру не применяется
            pieces_pay = lazy["pieces_pay"]
        team, commission, share, detail = 0, 0, [], None
        kind = None
        internship = None
        if application is not None:
            # 12.12: в ручном режиме зачёт уже посчитан в первом проходе (и вычтен из комиссии)
            take = internship_take_of.get(u["id"], 0.0) if manual else recruiting.internship_take(
                conn, application, round(pieces_pay / own["rate_base"], 2) if own["rate_base"] else 0.0)
            internship = {"app_id": application["id"], "target": recruiting.internship_target(conn),
                          "left": round(max(0.0, recruiting.internship_target(conn)
                                            - recruiting.paid_total(conn, application)), 2),
                          "take": take}
        if manual:
            if u["id"] in led:
                detail, kind = book.trainer_share_manual(led[u["id"]], units_of, included or set()), "trainer"
            elif perms.role_of(u) == perms.INSTRUCTOR:
                detail, kind = book.instructor_share_manual(u["id"], units_of, included or set()), "instructor"
            if detail:
                team, commission = detail["volume"], detail["amount"]
        else:
            if u["id"] in led:
                share, kind = book.trainer_share(conn, led[u["id"]], date_from, date_to), "trainer"
            elif perms.role_of(u) == perms.INSTRUCTOR:
                share, kind = book.instructor_share(conn, u["id"], date_from, date_to), "instructor"
            if share:
                team = sum(d["volume"] for d in share)
                commission = sum(d["amount"] for d in share)
        # 12.12: команда тренера/инструктора работала в периоде (принятые штуки) — галочка включается сама,
        # даже если он сам не работал: комиссия появится, когда владелец впишет суммы его людям
        team_active = False
        if u["id"] in led:
            team_active = any(d["volume"] > 0 for d in book.trainer_share(conn, led[u["id"]], date_from, date_to))
        elif perms.role_of(u) == perms.INSTRUCTOR:
            team_active = any(d["volume"] > 0 for d in book.instructor_share(conn, u["id"], date_from, date_to))
        base = pieces_pay + commission
        money = _open_money(conn, u["id"], date_to)
        staffish = perms.role_of(u) in (perms.TRAINER, perms.INSTRUCTOR)
        if not (personal or planned.get(u["id"]) or amount or team or money or staffish):
            if not (everyone and u["account_state"] != "blocked"):
                continue  # the blocked stay as on 30.11: listed with the toggle only when there is something to pay
        profile = get_profile(conn, u["id"])
        rows.append({
            "user_id": u["id"],
            "name": svc.full_name(u),
            "role": perms.role_of(u),
            "blocked": u["account_state"] == "blocked",
            "network": nets.get(u["network_id"]),
            "network_id": u["network_id"],
            "instructor_id": u.get("instructor_id"),
            "phone": pretty_phone(profile["phone"]) if profile else None,
            "bank": profile["bank"] if profile else None,
            "recipient": profile["recipient"] if profile else None,
            "plan_volume": planned.get(u["id"], 0),
            "personal_volume": personal,
            "team_volume": team,
            "entered_amount": amount if manual else None,
            "entered_units": gross_units if manual else None,
            "pieces_pay": pieces_pay,
            "commission": commission,
            "commission_days": share,          # legacy: the per-day ladder (shift-based payouts)
            "commission_detail": detail,        # 18.11: the manual aggregate {volume, rate, amount}
            "commission_kind": kind,  # trainer / instructor: whose ladder and which people
            "delta": book.delta(),
            "rates": own,
            "internship": internship,
            "team_active": team_active,
            # 12.12: три показателя — план, сделанные (отчёт) и оплаченные прошлыми выплатами за период
            "paid_volume": int(conn.execute(
                f"""SELECT COALESCE(SUM(paid_volume), 0) FROM shifts WHERE user_id = ? AND shift_date BETWEEN ? AND ?
                    AND {svc.LIVE} AND training = 0 AND report_state = 'approved'""",
                (u["id"], date_from.isoformat(), date_to.isoformat())).fetchone()[0]),
            **lazy,
            "base_calc": base,
            # 24.11: the open deductions and fines (oldest first) — the wizard subtracts them from the
            # typed amount live, before any «Пересчитать»; the same list settle() walks on the server
            "open_debts": [{"id": t["id"], "type": t["type"], "amount": t["amount"], "pieces": t["pieces"],
                            "event_date": t["event_date"],
                            "link_kind": t.get("link_kind"), "link_id": t.get("link_id")}
                           for t in money if t["type"] in ("deduction", "fine")],
            **settle(base, money),
        })
    return sorted(rows, key=lambda r: r["name"])


def summary(conn: sqlite3.Connection, rows: list[dict], date_from: date, date_to: date,
            network_id: int | None = None) -> dict:
    """The owner's side (customer round B): revenue for every piece minus what people get.
    18.11: in a manual payout the pieces are the units derived from the entered amounts."""
    revenue_rate = app_settings.get_all(conn)["revenue_per_piece"]
    if any(r.get("entered_units") is not None for r in rows):
        pieces = round(sum(r.get("entered_units") or 0 for r in rows))
    else:
        scope = [u["id"] for u in svc.list_users(conn) if network_id is None or u["network_id"] == network_id]
        pieces = sum(a["fact_volume"] for a in _approved(conn, scope, date_from, date_to))
    paid = sum(r["total"] for r in rows)
    return {
        "pieces": pieces,
        "revenue_per_piece": revenue_rate,
        "revenue": pieces * revenue_rate,
        "pieces_pay": sum(r.get("pieces_pay", 0) for r in rows),
        "commission": sum(r.get("commission", 0) for r in rows),
        "bonuses": sum(r["bonuses"] for r in rows),
        "withheld": sum(r["fines"] + r["deductions"] for r in rows),
        "paid": paid,
        "owner": pieces * revenue_rate - paid,
    }


def settle(base: int, money: list[dict]) -> dict:
    """What a payout takes: bonuses add up; deductions, then fines (oldest first) are taken while they fit.
    18.11: a fine or a deduction that doesn't fit eats everything the payout still has — the remainder of that
    entry stays active (`partial`: settle_txs writes the smaller amount back), so nothing is counted twice."""
    bonuses = [t for t in money if t["type"] == "bonus"]
    available = base + sum(t["amount"] for t in bonuses)
    used = [t["id"] for t in bonuses]
    taken = {"deduction": 0, "fine": 0}
    partial: dict[int, int] = {}
    carried = 0
    for kind in ("deduction", "fine"):
        for t in (x for x in money if x["type"] == kind):
            if t["amount"] <= available and available > 0:
                available -= t["amount"]
                taken[kind] += t["amount"]
                used.append(t["id"])
            elif available > 0:
                taken[kind] += available
                partial[t["id"]] = t["amount"] - available
                carried += t["amount"] - available
                available = 0
            else:
                partial[t["id"]] = t["amount"]
                carried += t["amount"]
    fine_units = sum(t.get("pieces") or 0 for t in money if t["type"] == "fine" and t["id"] in used)
    return {"bonuses": sum(t["amount"] for t in bonuses), "fines": taken["fine"], "fine_units": fine_units,
            "deductions": taken["deduction"], "partial": partial,
            "total": available, "carried_debt": carried, "tx_ids": used,
            "has_deductions": any(t["type"] == "deduction" for t in money)}


def batch_by_key(conn: sqlite3.Connection, key: str) -> int | None:
    """The payout a repeated «Зафиксировать» already made (never just «the last one» — ТЗ 28.10 §25)."""
    row = conn.execute("SELECT new_value FROM event_logs WHERE idempotency_key = ?", (key,)).fetchone()
    return json.loads(row[0] or "{}").get("batch") if row else None


def _overlap(conn, user_ids: list[int], date_from: date, date_to: date, exclude: int | None = None) -> list[str]:
    """В55: a live regular payout of the same person over the same days would pay the same pieces twice."""
    if not user_ids:
        return []
    rows = conn.execute(
        f"""SELECT DISTINCT i.user_id, b.id, b.title FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
            WHERE b.product IS NULL AND b.status != 'annulled' AND i.voided = 0 AND b.id != ?
            AND b.period_from <= ? AND b.period_to >= ? AND i.user_id IN ({','.join('?' * len(user_ids))})""",
        (exclude or 0, date_to.isoformat(), date_from.isoformat(), *user_ids)).fetchall()
    return [f"{svc.full_name(svc.get_user(conn, r[0]))} — уже в выплате №{r[1]} «{r[2]}»" for r in rows]


def _write_regular(conn, actor: dict, batch_id: int, rows: list[dict], picked: dict, date_from: date, date_to: date) -> int:
    """The items and the settled money of a regular payout (a new one, or a new version of an edited one)."""
    grand = 0
    for r in rows:
        override = picked[r["user_id"]].get("base_override")
        if override is not None:
            if isinstance(override, bool) or not isinstance(override, int) or not 0 <= override <= 10_000_000:
                raise ServiceError("База — целое число рублей", 422, "bad_base")
            money = [finance.get(conn, t) for t in r["tx_ids"]] + [
                t for t in _open_money(conn, r["user_id"], date_to) if t["id"] not in r["tx_ids"]]
            r = {**r, **settle(override, sorted(money, key=lambda t: (t["event_date"], t["id"])))}
        base = override if override is not None else r["base_calc"]
        conn.execute(
            """INSERT INTO payout_items (batch_id, user_id, role, network, phone, bank, recipient, personal_volume,
                   team_volume, base_calc, base, bonuses, fines, deductions, total, carried_debt, pieces_pay, commission,
                   lazy_units, lazy_before, rate_base, rate_lazy, entered_amount, entered_units, internship_units)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (batch_id, r["user_id"], r["role"], r["network"], r["phone"], r["bank"], r["recipient"], r["personal_volume"],
             r["team_volume"], r["base_calc"], base, r["bonuses"], r["fines"], r["deductions"], r["total"],
             r["carried_debt"], r["pieces_pay"], r["commission"],
             # the pool is written off here, inside the payout's transaction — never by a preview
             r["lazy_units"], r["lazy_before"], r["rate_base"], r["rate_lazy"],
             r.get("entered_amount"), r.get("entered_units"),
             # 18.11: how much of this payout goes to the trainee's internship goal
             (r.get("internship") or {}).get("take")),
        )
        settle_txs(conn, batch_id, r["tx_ids"], actor, r.get("partial") or {})
        grand += r["total"]
    return grand


def settle_txs(conn, batch_id: int, tx_ids: list[int], actor: dict, partial: dict[int, int] | None = None) -> None:
    """Fines, deductions and bonuses taken by a payout: «учтён в выплате». Who approved a fine stays (§25).
    18.11: a partly eaten entry keeps what's left active with the smaller amount — the next payout takes the rest.
    10.12: what was eaten goes to the journal (TX_PARTIAL): the entry is still active, and a later decision
    about it must know that part of it was already withheld (finance._taken)."""
    if tx_ids:
        conn.execute(
            f"""UPDATE financial_transactions SET status = 'offset', payout_id = ?, settled_by = ?, settled_at = ?
                WHERE id IN ({','.join('?' * len(tx_ids))}) AND status = 'active'""",
            (batch_id, actor["telegram_id"], now_iso(), *tx_ids))
    if not partial:
        return
    version = conn.execute("SELECT version FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()[0]
    for tx_id, leftover in partial.items():
        row = conn.execute("SELECT user_id, amount, shift_id FROM financial_transactions WHERE id = ? AND status = 'active'",
                           (tx_id,)).fetchone()
        if row is None:
            continue
        conn.execute("UPDATE financial_transactions SET amount = ? WHERE id = ? AND status = 'active'", (leftover, tx_id))
        eaten = (row["amount"] or 0) - leftover
        if eaten > 0:
            log_event(conn, user_id=row["user_id"], actor_id=actor["telegram_id"], event_type="TX_PARTIAL",
                      key=svc.new_key(), shift_id=row["shift_id"],
                      new={"tx": tx_id, "taken": eaten, "left": leftover, "batch": batch_id, "version": version})


def _check_rows(rows: list[dict], picked: dict) -> None:
    no_details = [r["name"] for r in rows if r["phone"] is None
                  and (r.get("entered_amount") or picked[r["user_id"]].get("base_override") or r["total"]) > 0]
    if no_details:  # ТЗ 28.10 §7 (В21): money goes only to approved payment details
        raise ServiceError("Нет одобренных реквизитов: " + ", ".join(no_details) +
                           ". Одобрите их или уберите людей из выплаты", 409, "no_requisites")


def _amounts_of(choices: list[dict]) -> tuple[dict[int, int] | None, set[int]]:
    """18.11: the checkbox-included people and their hand-entered amounts. None — no choice carries the «amount»
    key at all: the legacy auto count from the shifts (the API before 18.11; the wizard always sends amounts)."""
    picked = {c["user_id"]: c for c in choices if c.get("include", True)}
    if not any("amount" in c for c in choices):
        return None, set(picked)
    amounts: dict[int, int] = {}
    for uid, c in picked.items():
        v = c.get("amount")
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10_000_000:
            raise ServiceError("Сумма — целое число рублей", 422, "bad_amount")
        amounts[uid] = v
    return amounts, set(picked)


def _require_amounts(conn: sqlite3.Connection, rows: list[dict], picked: dict[int, dict]) -> None:
    """18.11: a ticked person with no amount, no commission and no open money would silently drop out — say so."""
    seen = {r["user_id"] for r in rows}
    missing = [svc.full_name(svc.get_user(conn, uid)) for uid in picked if uid not in seen]
    if missing:
        raise ServiceError("Укажите сумму (или снимите галочку): " + ", ".join(missing), 422, "amount_required")


def _close_internships(conn, actor: dict, rows: list[dict], batch_id: int) -> list[dict]:
    """18.11: a trainee whose goal is paid up by this payout is accepted into the team by itself —
    the same writes «Принять в команду» does, minus the referrer's bonus (that stays staff's decision)."""
    closed = []
    for r in rows:
        internship = r.get("internship")
        if not internship or not internship["take"]:
            continue
        app = recruiting.get(conn, internship["app_id"])
        if app is None or app["status"] != "internship":
            continue
        if recruiting.paid_total(conn, app) >= recruiting.internship_target(conn):
            closed.append(recruiting.close_internship(conn, actor, app["id"], batch_id))
    return closed


def apply_paid_volumes(conn: sqlite3.Connection, user_id: int, date_from: date, date_to: date,
                       paid: int, batch_id: int | None, actor_tg: int) -> list[dict]:
    """12.12 (заменяет правило 09.12 «факт = оплаченное»): три показателя раздельно — план (volume),
    сделанные (fact_volume из отчёта, НЕ перезаписывается) и оплаченные (paid_volume). Оплаченные штуки
    выплаты ((сумма − штрафы − вычеты) ÷ ставка, вниз) распределяются пропорционально сделанному по сменам
    периода (целые, остаток — крупнейшим дробям) и пишутся в paid_volume. Сделанное и недели LADDER не трогаются."""
    shifts = [dict(r) for r in conn.execute(
        f"""SELECT id, shift_date, fact_volume, paid_volume FROM shifts
            WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {svc.LIVE} AND training = 0
              AND report_state = 'approved' AND fact_volume IS NOT NULL
            ORDER BY id""", (user_id, date_from.isoformat(), date_to.isoformat()))]
    total = sum(s["fact_volume"] for s in shifts)
    if not shifts or total <= 0 or paid <= 0:
        return []
    base = [(s, int(s["fact_volume"] * paid / total)) for s in shifts]
    rem = paid - sum(f for _, f in base)
    order = sorted(base, key=lambda x: (-(x[0]["fact_volume"] * paid / total - x[1]), x[0]["id"]))
    changes = []
    for i, (s, f) in enumerate(order):
        new = f + (1 if i < rem else 0)
        if new != s["paid_volume"]:
            conn.execute("UPDATE shifts SET paid_volume = ?, updated_at = ? WHERE id = ?", (new, now_iso(), s["id"]))
            changes.append({"shift": s["id"], "date": s["shift_date"], "was": s["paid_volume"], "paid": new})
    if changes:
        log_event(conn, user_id=user_id, actor_id=actor_tg, event_type="PAID_RECORDED_BY_PAYOUT", key=svc.new_key(),
                  new={"batch": batch_id, "period": [date_from.isoformat(), date_to.isoformat()],
                       "reported": total, "paid": paid, "shifts": changes})
    return changes


def _apply_paid_volumes(conn: sqlite3.Connection, items: list[dict], date_from: date, date_to: date, batch_id: int,
                        actor: dict) -> None:
    """12.12: the paid pieces of the period are recorded per shift (paid_volume) — by the committed items
    (the entered amount minus the debts, ÷ the person's rate, one floor). Called for a new payout and for
    each new version of an edited one (the previous version's paid_volume is cleared first)."""
    for it in items:
        if it["entered_amount"] and it["entered_units"]:
            rate = it["rate_base"] or 0
            debts = (it["fines"] or 0) + (it["deductions"] or 0)
            paid = max(0, (int(it["entered_amount"]) - debts) // rate) if rate else 0
            apply_paid_volumes(conn, it["user_id"], date_from, date_to, paid, batch_id, actor["telegram_id"])


def restore_paid_volumes(conn: sqlite3.Connection, batch_id: int, actor_tg: int) -> list[dict]:
    """12.12: the payout is annulled (or a new version is counted) — its paid_volume is cleared for the
    people and days it covered; the reported fact was never touched. Periods of one person never overlap,
    so the batch's people+period identify exactly its shifts. The clearing is PAID_CLEARED_BY_PAYOUT."""
    r = conn.execute("SELECT period_from, period_to FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()
    if r is None:
        return []
    b = dict(r)
    done = []
    users = [r["user_id"] for r in conn.execute("SELECT DISTINCT user_id FROM payout_items WHERE batch_id = ?",
                                                (batch_id,))]
    for uid in users:
        shifts = [dict(r) for r in conn.execute(
            f"""SELECT id, shift_date, paid_volume FROM shifts
                WHERE user_id = ? AND shift_date BETWEEN ? AND ? AND {svc.LIVE} AND training = 0
                  AND paid_volume IS NOT NULL ORDER BY id""",
            (uid, b["period_from"], b["period_to"]))]
        for s in shifts:
            conn.execute("UPDATE shifts SET paid_volume = NULL, updated_at = ? WHERE id = ?", (now_iso(), s["id"]))
            done.append({"user": uid, "shift": s["id"], "date": s["shift_date"], "was": s["paid_volume"]})
        if shifts:
            log_event(conn, user_id=uid, actor_id=actor_tg, event_type="PAID_CLEARED_BY_PAYOUT", key=svc.new_key(),
                      new={"batch": batch_id, "shifts": [{k: v for k, v in d.items() if k != "user"} for d in done
                                                         if d["user"] == uid]})
    return done


def commit(conn: sqlite3.Connection, actor: dict, title: str, date_from: date, date_to: date, rates: Rates,
           network_id: int | None, choices: list[dict], proof: list[str], deduction_proof: list[str], key: str) -> dict:
    """«Зафиксировать выплату» (ТЗ 11.3): recalculated on the server; the checkbox-chosen people with their
    hand-entered amounts (18.11); bonuses, fines and deductions of any date settle here."""
    title = " ".join((title or "").split())[:100]
    if not title:
        raise ServiceError("Назовите выплату, например «Зарплата, октябрь 1–15»", 422, "title_required")
    _check_key(key)
    picked = {c["user_id"]: c for c in choices if c.get("include", True)}
    if not picked:
        raise ServiceError("Выберите хотя бы одного человека", 422, "nobody")
    amounts, included = _amounts_of(choices)
    with transaction(conn):
        if _seen(conn, key):
            done = batch_by_key(conn, key)
            if done is None:
                raise ServiceError("Выплата уже обрабатывается — обновите список", 409, "in_progress")
            return {**batch(conn, done), "repeated": True}
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Выплаты фиксирует только владелец", 403, "owner_only")
        rows = [r for r in calculate(conn, date_from, date_to, rates, network_id, amounts, included, show_blocked=True)
                if r["user_id"] in picked]
        if amounts is not None:
            _require_amounts(conn, rows, picked)
        if not rows:
            raise ServiceError("Нечего выплачивать за этот период", 409, "nothing")
        _check_rows(rows, picked)
        clash = _overlap(conn, [r["user_id"] for r in rows], date_from, date_to)
        if clash:
            raise ServiceError("Период пересекается с действующей выплатой: " + "; ".join(clash[:5]), 409, "overlap")
        cur = conn.execute(
            """INSERT INTO payout_batches (title, period_from, period_to, network_id, rates, proof_media, deduction_media,
                                           total, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (title, date_from.isoformat(), date_to.isoformat(), network_id, json.dumps(rates.as_dict()),
             json.dumps(proof[:10]), json.dumps(deduction_proof[:10]), actor["telegram_id"], now_iso()),
        )
        batch_id = cur.lastrowid
        grand = _write_regular(conn, actor, batch_id, rows, picked, date_from, date_to)
        closed = _close_internships(conn, actor, rows, batch_id)
        committed = [dict(i) for i in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = 0", (batch_id,))]
        _apply_paid_volumes(conn, committed, date_from, date_to, batch_id, actor)
        conn.execute("UPDATE payout_batches SET total = ?, summary = ? WHERE id = ?",
                     (grand, json.dumps(summary(conn, committed, date_from, date_to, network_id)), batch_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="PAYOUT_COMMITTED", key=key,
                  new={"batch": batch_id, "total": grand, "people": len(rows)}, description=title)
    result = batch(conn, batch_id)
    if closed:
        result["internship_closed"] = closed
    return result


# ---------------------------------------------------------------- edit and annul (ТЗ 28.10 §25)


def _live(conn, batch_id: int) -> dict:
    b = conn.execute("SELECT * FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()
    if b is None:
        raise ServiceError("Выплата не найдена", 404, "not_found")
    if b["status"] == "annulled":
        raise ServiceError("Выплата уже аннулирована", 409, "annulled")
    return dict(b)


def _later(conn, b: dict) -> list[str]:
    """В53: only the latest payout of these people (for «Алиса» — of these QR codes) may change: a later one was
    counted on top of it (the lazy pool, debts, paid tasks)."""
    if b["product"] in ("alice", "plus"):  # by QR codes: «Алиса» and «Яндекс Плюс»
        rows = conn.execute(
            """SELECT DISTINCT b2.id, b2.title FROM alice_tasks t JOIN alice_tasks t2 ON t2.qr_id = t.qr_id
               JOIN payout_batches b2 ON b2.id = t2.payout_id WHERE t.payout_id = ? AND b2.id > ? AND b2.status != 'annulled'""",
            (b["id"], b["id"])).fetchall()
    else:
        rows = conn.execute(
            """SELECT DISTINCT b2.id, b2.title FROM payout_items i JOIN payout_items i2 ON i2.user_id = i.user_id AND i2.voided = 0
               JOIN payout_batches b2 ON b2.id = i2.batch_id WHERE i.batch_id = ? AND i.voided = 0 AND b2.id > ?
               AND b2.status != 'annulled' AND (b2.product IS NULL) = (? IS NULL)""",
            (b["id"], b["id"], b["product"])).fetchall()
    return [f"№{r[0]} «{r[1]}»" for r in rows]


def revert(conn, b: dict, voided: int) -> None:
    """Undo what a payout did, inside the caller's transaction: its money back to active (to be taken again only
    once), its lazy pieces back to the pool, its «Алиса» tasks back to «Принято, ожидает оплаты».
    10.12: a debt the payout could only take partly is made whole again — the part it ate is given back; the
    journal lines of the undone version (TX_PARTIAL) stop counting (finance._eaten_by_payouts looks at the
    payout's current version)."""
    conn.execute("""UPDATE financial_transactions SET status = 'active', payout_id = NULL, settled_by = NULL, settled_at = NULL
                    WHERE payout_id = ? AND status = 'offset'""", (b["id"],))
    conn.execute("UPDATE payout_items SET voided = ? WHERE batch_id = ? AND voided = 0", (voided, b["id"]))
    conn.execute("""UPDATE alice_tasks SET status = 'accepted', payout_id = NULL, paid_at = NULL
                    WHERE payout_id = ? AND status IN ('paid', 'yandex_rejected')""", (b["id"],))
    for r in conn.execute("SELECT new_value FROM event_logs WHERE event_type = 'TX_PARTIAL' ORDER BY id"):
        d = json.loads(r[0] or "{}")
        if d.get("batch") == b["id"] and d.get("version") == b["version"]:
            conn.execute("UPDATE financial_transactions SET amount = amount + ? WHERE id = ? AND status = 'active'",
                         (int(d["taken"]), d["tx"]))


def snapshot(conn, b: dict, actor: dict, note: str | None) -> None:
    items = [dict(r) for r in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = 0", (b["id"],))]
    tasks = [dict(r) for r in conn.execute("SELECT id, status FROM alice_tasks WHERE payout_id = ?", (b["id"],))]
    conn.execute("""INSERT INTO payout_versions (batch_id, version, snapshot, created_at, created_by, note)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                 (b["id"], b["version"], json.dumps({"batch": {k: b[k] for k in ("title", "total", "rates", "summary")},
                                                     "items": items, "tasks": tasks}, ensure_ascii=False),
                  now_iso(), actor["telegram_id"], note))


def edit(conn: sqlite3.Connection, actor: dict, batch_id: int, choices: list[dict], key: str, note: str | None = None) -> dict:
    """§25: the same payout, recalculated — who is in it and the amounts (18.11); the money taken is redone
    (only the current deductions, each once); the previous version is kept."""
    _check_key(key)
    picked = {c["user_id"]: c for c in choices if c.get("include", True)}
    if not picked:
        raise ServiceError("Выберите хотя бы одного человека", 422, "nobody")
    amounts, included = _amounts_of(choices)
    with transaction(conn):
        if _seen(conn, key):
            return batch(conn, batch_id)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Выплаты меняет только владелец", 403, "owner_only")
        b = _live(conn, batch_id)
        if b["product"]:
            raise ServiceError("Выплату «Алисы» или «Яндекс Плюса» меняют в её мастере", 409, "wrong_kind")
        later = _later(conn, b)
        if later:
            raise ServiceError("Сначала измените более позднюю выплату: " + ", ".join(later), 409, "not_latest")
        snapshot(conn, b, actor, note)
        revert(conn, b, 1)
        # the new version is counted from here: the journal lines of what it takes belong to it
        conn.execute("UPDATE payout_batches SET version = version + 1 WHERE id = ?", (batch_id,))
        # 12.12: the previous version's paid_volume is cleared first — a person who leaves the payout keeps
        # no paid mark, the rest are recorded again by what the new version really pays
        restore_paid_volumes(conn, batch_id, actor["telegram_id"])
        date_from, date_to = date.fromisoformat(b["period_from"]), date.fromisoformat(b["period_to"])
        rows = [r for r in calculate(conn, date_from, date_to, Rates.from_dict(json.loads(b["rates"])), b["network_id"],
                                     amounts, included, show_blocked=True)
                if r["user_id"] in picked]
        if amounts is not None:
            _require_amounts(conn, rows, picked)
        if not rows:
            raise ServiceError("Нечего выплачивать за этот период", 409, "nothing")
        _check_rows(rows, picked)
        clash = _overlap(conn, [r["user_id"] for r in rows], date_from, date_to, exclude=batch_id)
        if clash:
            raise ServiceError("Период пересекается с действующей выплатой: " + "; ".join(clash[:5]), 409, "overlap")
        grand = _write_regular(conn, actor, batch_id, rows, picked, date_from, date_to)
        closed = _close_internships(conn, actor, rows, batch_id)
        committed = [dict(i) for i in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = 0", (batch_id,))]
        _apply_paid_volumes(conn, committed, date_from, date_to, batch_id, actor)
        conn.execute("""UPDATE payout_batches SET total = ?, summary = ?, updated_at = ?, updated_by = ?
                        WHERE id = ?""",
                     (grand, json.dumps(summary(conn, committed, date_from, date_to, b["network_id"])), now_iso(),
                      actor["telegram_id"], batch_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="PAYOUT_EDITED", key=key,
                  old={"total": b["total"], "version": b["version"]}, new={"batch": batch_id, "total": grand}, description=note)
    result = batch(conn, batch_id)
    if closed:
        result["internship_closed"] = closed
    return result


def annul(conn: sqlite3.Connection, actor: dict, batch_id: int, reason: str | None, money_sent: bool, key: str) -> tuple[dict, list[dict]]:
    """«Аннулировать выплату» (§25): status «Аннулирована», into «Архив», nothing deleted. Its fines, deductions
    and lazy pieces count again from the next payout; «Алиса» tasks wait for payment again. Money already sent
    (В54): a deduction «Переплата по выплате №…» per person — the usual correction, not a silent refund.
    Returns (batch, the deductions made)."""
    from . import templates

    reason = templates.require_reason(reason, "Укажите причину аннулирования")
    _check_key(key)
    made: list[dict] = []
    with transaction(conn):
        if _seen(conn, key):
            return batch(conn, batch_id), []
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Аннулирует выплату только владелец", 403, "owner_only")
        b = _live(conn, batch_id)
        later = _later(conn, b)
        if later:
            raise ServiceError("Сначала аннулируйте более позднюю выплату: " + ", ".join(later), 409, "not_latest")
        items = [dict(r) for r in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = 0", (batch_id,))]
        revert(conn, b, 2)
        # 12.12: the payout's paid_volume marks are cleared — the reported fact was never touched;
        # the next payout for these days records its own paid pieces
        restore_paid_volumes(conn, batch_id, actor["telegram_id"])
        conn.execute("""UPDATE payout_batches SET status = 'annulled', annulled_at = ?, annulled_by = ?, annul_reason = ?,
                        money_sent = ? WHERE id = ?""", (now_iso(), actor["telegram_id"], reason, int(money_sent), batch_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="PAYOUT_ANNULLED", key=key,
                  new={"batch": batch_id, "total": b["total"], "money_sent": money_sent}, description=reason)
        # 10.12: the overpayment deductions are written in the same transaction — before, they were made after the
        # annulment had been committed, and a failure on one of them left the payout annulled without the rest
        for it in items:
            if money_sent and it["total"] > 0:
                tx = finance.record(conn, user_id=it["user_id"], type="deduction", amount=it["total"],
                                    reason=f"Переплата по аннулированной выплате №{batch_id} «{b['title']}»",
                                    actor_tg=actor["telegram_id"])
                log_event(conn, user_id=it["user_id"], actor_id=actor["telegram_id"], event_type="DEDUCTION_CREATED",
                          key=f"{key}:{it['user_id']}", new={"tx": tx["id"], "amount": it["total"], "status": "active"},
                          description=tx["reason"])
                made.append(tx)
    return batch(conn, batch_id), made


def batch(conn: sqlite3.Connection, batch_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()
    if row is None:
        return None
    b = dict(row)
    b["rates"] = json.loads(b["rates"])
    b["proof_media"] = json.loads(b["proof_media"])
    b["deduction_media"] = json.loads(b["deduction_media"])
    b["summary"] = json.loads(b["summary"]) if b.get("summary") else None
    shown = 2 if b["status"] == "annulled" else 0  # an annulled payout keeps showing what it was
    b["items"] = [{**dict(r), "name": svc.full_name(svc.get_user(conn, r["user_id"]))}
                  for r in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = ? ORDER BY id",
                                        (batch_id, shown))]
    names = {r["telegram_id"]: svc.full_name(dict(r)) for r in conn.execute("SELECT telegram_id, first_name, last_name FROM users")}
    b["annulled_by_name"] = names.get(b.get("annulled_by")) if b.get("annulled_by") else None
    b["versions"] = [{"version": r["version"], "created_at": r["created_at"], "by": names.get(r["created_by"]), "note": r["note"]}
                     for r in conn.execute("SELECT * FROM payout_versions WHERE batch_id = ? ORDER BY version DESC", (batch_id,))]
    if b.get("product") in ("alice", "plus"):
        b["tasks"] = [{"id": r["id"], "status": r["status"], "user_id": r["user_id"]} for r in conn.execute(
            "SELECT id, status, user_id FROM alice_tasks WHERE payout_id = ? ORDER BY id", (batch_id,))]
    return b


def history(conn: sqlite3.Connection, limit: int = 60) -> list[dict]:
    """The registry; annulled payouts go to its «Архив» (the client splits by status)."""
    product_filter = "" if products.PRODUCTS_ENABLED else "WHERE b.product IS NULL"  # 18.11: products off —
    # their payouts stay in the database but don't show in the registry until the flag is back
    return [{**dict(r), "people": r["people"]} for r in conn.execute(
        f"""SELECT b.id, b.title, b.period_from, b.period_to, b.total, b.created_at, b.product, b.status, b.version,
                  b.annulled_at, b.annul_reason,
                  (SELECT COUNT(*) FROM payout_items i WHERE i.batch_id = b.id
                   AND i.voided = CASE WHEN b.status = 'annulled' THEN 2 ELSE 0 END) AS people
           FROM payout_batches b {product_filter} ORDER BY b.id DESC LIMIT ?""", (limit,))]


def bank_text(b: dict) -> str:
    """Copy-paste list for the bank, grouped by bank (ТЗ 11.3 step 4). 18.11: every field on its own line —
    a long tap in Telegram copies just the phone or just the amount, never «phone — сумма» glued with a dash."""
    groups: dict[str, list[dict]] = {}
    for it in b["items"]:
        if it["total"] > 0:
            groups.setdefault(it["bank"] or "Реквизиты не указаны", []).append(it)
    out = [f"💵 {b['title']} ({b['period_from'][8:10]}.{b['period_from'][5:7]}–{b['period_to'][8:10]}.{b['period_to'][5:7]})"]
    for bank in sorted(groups, key=lambda x: (x == "Реквизиты не указаны", x)):
        items = groups[bank]
        out += ["", f"🏦 {bank} — {len(items)} чел. — {sum(it['total'] for it in items)} ₽"]
        for it in items:
            out += ["", it["recipient"] or it["name"], it["phone"] or "нет телефона", f"{it['total']} ₽"]
    out += ["", f"Всего к выплате: {b['total']} ₽"]
    return "\n".join(out)


def payout_math(b: dict) -> list[str]:
    """12.12: «Расчёт выплаты» — по каждому человеку вся математика (вписано ÷ ставка, налог на лень, командные,
    бонусы/штрафы/вычеты, итог, остаток долга, штуки в зачёт тренеру, стажировка). Длинные простыни режутся на
    сообщения до 3500 знаков. 12.12 (просьба владельца): уходит только в архив, в личку владельцу — нет."""
    from html import escape

    from .export import ROLE_RU

    period = f"{b['period_from'][8:10]}.{b['period_from'][5:7]}–{b['period_to'][8:10]}.{b['period_to'][5:7]}"
    head = (f"🧮 <b>РАСЧЁТ ВЫПЛАТЫ: {escape(b['title'])}</b>\n"
            f"Период {period} · {len(b['items'])} чел. · итого {b['total']} ₽\n"
            f"Правило: штуки = (вписанная сумма − штрафы − вычеты) ÷ ставка человека, округление вниз; "
            f"выплата считается от вписанных сумм, не от отчётов.")
    blocks = []
    for it in b["items"]:
        role = ROLE_RU.get(it["role"], it["role"])
        lines = [f"• <b>{escape(it['name'])}</b> ({role}{', ' + escape(it['network']) if it.get('network') else ''})"]
        amount = it.get("entered_amount") or 0
        rate = it.get("rate_base") or 0
        if amount and rate:
            lines.append(f"Вписано {amount} ₽ ÷ ставка {rate} ₽ = {it.get('entered_units') or 0:g} шт.")
            lz = it.get("lazy_units") or 0
            if lz and it.get("rate_lazy") is not None:
                lines.append(f"Налог на лень: {lz:g} шт. × {it['rate_lazy']} ₽ = {lz * it['rate_lazy']} ₽ "
                             f"(копилка {it.get('lazy_before') or 0:g} → {(it.get('lazy_before') or 0) - lz:g})")
            if it.get("pieces_pay"):
                lines.append(f"По штукам: {it['pieces_pay']} ₽")
        if it.get("team_volume"):
            lines.append(f"Команда: {it['team_volume']:g} шт. → командные +{it['commission']} ₽")
        elif it.get("commission"):
            lines.append(f"Командные: +{it['commission']} ₽")
        if it["bonuses"]:
            lines.append(f"Бонусы: +{it['bonuses']} ₽")
        if it["fines"]:
            lines.append(f"Штрафы: −{it['fines']} ₽")
        if it["deductions"]:
            lines.append(f"Вычеты: −{it['deductions']} ₽")
        if amount and rate and it["role"] not in ("trainer", "instructor"):
            net = max(0, (amount - (it["fines"] or 0) - (it["deductions"] or 0)) // rate)
            lines.append(f"В зачёт тренеру: {net:g} шт. (({amount} − {it['fines'] or 0} − {it['deductions'] or 0}) ÷ {rate}, вниз)")
        if it.get("internship_units"):
            lines.append(f"В зачёт стажировки: +{it['internship_units']:g} шт.")
        lines.append(f"<b>Итого к выплате: {it['total']} ₽</b>")
        if it["carried_debt"]:
            lines.append(f"Остаток долга на следующую выплату: {it['carried_debt']} ₽")
        blocks.append("\n".join(lines))
    messages, cur = [], head
    for block in blocks:
        if len(cur) + len(block) + 2 > 3500:
            messages.append(cur)
            cur = f"🧮 <b>РАСЧЁТ ВЫПЛАТЫ: {escape(b['title'])}</b> (продолжение, период {period})"
        cur += "\n\n" + block
    messages.append(cur)
    return messages


# ---------------------------------------------------------------- personal payout reports (ТЗ владельца 12.12)

NBSP = "\u00a0"  # the thousands separator and the space before «₽»/«шт.»: a number never breaks across lines
MINUS = "−"


def _whole(v) -> int:
    """Pieces and rubles sit in float columns here and there (99.0) — a report shows whole numbers."""
    return int(round(v or 0))


def _num(v) -> str:
    v = v or 0
    if isinstance(v, float) and not v.is_integer():
        return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return f"{_whole(v):,}".replace(",", NBSP)


def _money(v) -> str:
    return f"{_num(v)}{NBSP}₽"


def _pcs(v) -> str:
    return f"{_num(v)}{NBSP}шт."


def _intern_take(it: dict) -> float:
    """Pieces of a payout row that went into the person's internship goal: a stored item carries `internship_units`,
    a calculated row — `internship.take`."""
    if "internship_units" in it:
        return float(it["internship_units"] or 0)
    return float(((it.get("internship") or {}).get("take")) or 0)


def credited_pieces(it: dict) -> float:
    """The pieces of a payout row that count for the trainer or the instructor (12.12, the owner's rule):
    (amount − fines − deductions) ÷ the person's rate, one floor at the end; an internship's pieces don't count."""
    amount, rate = _whole(it.get("entered_amount")), _whole(it.get("rate_base"))
    if not amount or not rate:
        return 0.0
    paid = max(0, (amount - _whole(it.get("fines")) - _whole(it.get("deductions"))) // rate)
    return max(0.0, paid - _intern_take(it))


def _band(low: int, high: int | None) -> str:
    """One step of a ladder as the ТЗ writes it: «До 750 шт.» / «От 750 до 999 шт.» / «От 1 000 шт.»."""
    if high is None:
        return "Любой объём" if low <= 1 else f"От {_num(low)} шт."
    return f"До {_num(high + 1)} шт." if low <= 1 else f"От {_num(low)} до {_num(high)} шт."


def personal_ledger(it: dict, done: str = "Начислено") -> dict:
    """12.12 (ТЗ владельца §1, §4): the personal result of a payout row — the pieces and the arithmetic that
    really produced the money. Pieces = the entered amount ÷ the person's rate (вниз); the lazy tax takes its
    pieces first; fines and deductions are withheld in rubles from what is left. Fines in whole pieces
    («Начислено / Штрафы / К выплате») leave the calculation to the pieces paid; any other fine leaves it to all
    the pieces and follows as its own line in rubles. Returns the lines; `own` — the money of the personal result
    after its own fines and deductions (never below 0); `spill` — what they couldn't cover and the team's pay
    gave; `lazy` — the lazy tax is in the lines; `earned` — there was own pay or a bonus. The lines always
    add up to `own`."""
    amount, n = _whole(it.get("entered_amount")), _whole(it.get("entered_units"))
    rate, lazy_rate = _whole(it.get("rate_base")), _whole(it.get("rate_lazy"))
    lazy = _whole(it.get("lazy_units"))
    fines, ded = _whole(it.get("fines")), _whole(it.get("deductions"))
    bonus, pay, total = _whole(it.get("bonuses")), _whole(it.get("pieces_pay")), _whole(it.get("total"))
    withheld = fines + ded
    credited = max(0, (amount - withheld) // rate) if rate and amount else 0
    own = max(0, min(total, pay + bonus - withheld))
    spill = max(0, withheld - pay - bonus)
    lines, shown, whole = [], False, False
    if n > 0:
        held = n - credited
        # the withheld rubles are a whole number of the person's full pieces — the ТЗ's «Штрафы: −20 шт.»
        whole = withheld > 0 and held >= 1 and withheld == held * rate and credited >= lazy
        lines.append(f"{done}: {_pcs(n)}")
        if whole:
            fine_u = fines // rate if fines and fines % rate == 0 else None
            ded_u = ded // rate if ded and ded % rate == 0 else None
            if fine_u is not None and ded_u is not None:
                lines += [f"Штрафы: {MINUS}{_pcs(fine_u)}", f"Вычеты: {MINUS}{_pcs(ded_u)}"]
            else:
                word = "Штрафы и вычеты" if fines and ded else ("Вычеты" if ded else "Штрафы")
                lines.append(f"{word}: {MINUS}{_pcs(held)}")
            lines.append(f"К выплате: {_pcs(credited)}")
        lines.append("")
        pieces = credited if whole else n
        if lazy and rate:
            shown = True
            lines.append("Разбивка по ставкам:")
            if pieces - lazy > 0:
                lines.append(f"- {_pcs(pieces - lazy)} × {rate} ₽ = {_money((pieces - lazy) * rate)}")
            lines.append(f"- {_pcs(lazy)} × {lazy_rate} ₽ = {_money(lazy * lazy_rate)}")
            verb = "оплачивается" if lazy % 10 == 1 and lazy % 100 != 11 else "оплачиваются"
            lines.append(f"Налог на лень: {_pcs(lazy)} {verb} по пониженной ставке {lazy_rate} ₽ вместо {rate} ₽."
                         if lazy_rate < rate else f"Налог на лень: {_pcs(lazy)} × {lazy_rate} ₽.")
        elif rate:
            lines += ["Расчёт:", f"{_pcs(pieces)} × {rate} ₽ = {_money(pieces * rate)}"]
    elif pay:  # a payout of the old automatic kind: its pieces were the approved reports
        lines.append(f"По штукам: {_money(pay)}")
    # the owner typed the payout's base by hand — the pieces don't explain the money then
    if None not in (it.get("base"), it.get("base_calc")) and _whole(it["base"]) != _whole(it["base_calc"]):
        lines += ["", f"База выплаты: {_money(it['base'])} (вписана вручную)"]
    if not whole:
        if fines:
            lines.append(f"Штрафы: {MINUS}{_money(fines)}")
        if ded:
            lines.append(f"Вычеты: {MINUS}{_money(ded)}")
    if bonus:
        lines.append(f"Бонусы: +{_money(bonus)}")
    if spill and (n or pay or bonus):
        lines.append(f"Штрафы и вычеты больше личного заработка на {_money(spill)} — удержаны из командных")
    return {"lines": lines, "own": own, "spill": spill, "lazy": shown, "earned": bool(n or pay or bonus)}


class PayoutReport:
    """12.12 (ТЗ владельца): the personal financial reports of one payout — the arithmetic the wizard committed,
    told to each person in pieces: the personal result; for a trainer or an instructor the result of their team
    (the pieces of their people after their fines and deductions, paid by the step of the person's own ladder),
    the way to the next step and the memo of their tariff. `people` are the payout's rows (stored items or
    the wizard's calculated rows) — the team's pieces are summed from them; `common` is the payout's rates.
    Nothing here decides money: it only reads back what `calculate` counted."""

    def __init__(self, conn, common: dict | None, people: list[dict]):
        self.conn = conn
        self.book = Book.load(conn, {**pricing.current(), **(common or {})})
        self.people = {p["user_id"]: p for p in people}
        self.pieces = {uid: credited_pieces(p) for uid, p in self.people.items()}
        self.included = set(self.people)

    def _lead(self, uid: int):
        """('trainer', network) — the person leads an active network; ('instructor', network) — an instructor."""
        me = self.book.users.get(uid) or {}
        if perms.role_of(me) == perms.INSTRUCTOR and me.get("network_id") in self.book.nets:
            return "instructor", self.book.nets[me["network_id"]]
        for net in self.book.nets.values():
            if net["trainer_id"] == uid and not net["owner_led"]:
                return "trainer", net
        return None, None

    def team(self, it: dict, alone: bool) -> dict | None:
        """The team result of a trainer or an instructor: the lines, the money and the tariff tail (the way to
        the next step, the memo). None — no team pay in this payout (nothing is shown then). The volume and
        the rate are read again with the rules the payout was counted by (`rates.Book`) over the pieces of this
        payout, and must match the payout's own team volume and money — otherwise the rate isn't printed.
        `alone` — the block stands on its own (a leader without own work): as in the ТЗ, with the heading
        «Результат команды:» and bullets; next to the personal block — without them."""
        uid = it["user_id"]
        kind, net = self._lead(uid)
        money, volume = _whole(it.get("commission")), _whole(it.get("team_volume"))
        if kind is None or money <= 0 or volume <= 0:
            return None
        me = self.book.users[uid]
        own = me.get("personal_commission")
        if kind == "trainer":
            ids = {m for m, u in self.book.users.items() if u["network_id"] == net["id"]
                   and (m != uid or net["ladder_counts_trainer"])}
            detail = self.book.trainer_share_manual(net["id"], self.pieces, self.included)
            steps, limit, done, whose, what = net["steps"], self.book.delta(), "командой", "команды", "команды"
            note = ""
        else:
            ids = set(self.book.instructor_people(uid))
            detail = self.book.instructor_share_manual(uid, self.pieces, self.included)
            trainer = self.book.trainer_share_manual(net["id"], self.pieces, self.included)
            steps, limit, done, whose, what = (net["isteps"], self.book.delta() - (trainer["rate"] if trainer else 0),
                                               "вашими людьми", "ваших людей", "ваших людей")
            note = (f"Ставка инструктора не больше {limit} ₽ за шт.: предел {self.book.common['piece_cap']} ₽ "
                    f"минус ставка сотрудника и ставка тренера.") if limit < self.book.delta() else ""
        if detail is not None and _whole(detail["volume"]) == volume and _whole(detail["amount"]) == money:
            now = detail["rate"]
        else:  # the settings changed after the payout was stored: the money stays theirs, the rate is derived
            now = money // volume if money % volume == 0 else None
        rate = now if now is not None and volume * now == money else None

        def eff(r):
            return max(0, min(r, limit))

        mine = [self.people[m] for m in ids if m in self.people]
        gross = sum(_whole(p.get("entered_units")) for p in mine)
        intern = sum(_intern_take(p) for p in mine)
        lost = round(gross - volume - intern, 2)  # what fines and deductions took off the team's pieces
        worked = [p for p in mine if _whole(p.get("entered_units"))]
        fines = sum(_whole(p.get("fines")) for p in worked)
        deds = sum(_whole(p.get("deductions")) for p in worked)
        word = "Штрафы и вычеты" if fines and deds else ("Вычеты" if deds else "Штрафы")
        mark = "- " if alone else ""
        lines = [f"Результат {what}:"] if alone else []
        if gross > 0:
            lines.append(f"{mark}Выполнено{'' if alone else ' ' + done}: {_pcs(gross)}")
            if lost > 0:
                lines.append(f"{mark}{word}: {MINUS}{_pcs(lost)}")
            if round(intern, 2) > 0:
                lines.append(f"{mark}В зачёт стажировки: {MINUS}{_pcs(intern)}")
            if round(gross - volume, 2) > 0:
                lines.append(f"{mark}Оплачиваемый объём: {_pcs(volume)}")
        else:  # the people's rows aren't at hand (an old payout) — only the volume the money was paid for
            lines.append(f"{mark}Оплачиваемый объём: {_pcs(volume)}")
        lines += (["", "Расчёт командной выплаты:" if alone else "Расчёт:",
                   f"{_pcs(volume)} × {rate} ₽ = {_money(money)}"] if rate is not None
                  else ["", f"Командные: {_money(money)}"])
        steps = [] if own is not None else steps
        tail: list[str] = []  # the sections after the total, each already laid out
        after = [s for s in steps if s["from"] > volume]
        if after and now is not None and eff(after[0]["rate"]) > eff(now):
            tail.append("\n".join([
                "📈 ДО СЛЕДУЮЩЕЙ СТУПЕНИ", "",
                f"Текущий результат: {_pcs(volume)}",
                f"Следующий порог: {_pcs(after[0]['from'])}", "",
                f"Не хватило всего {_pcs(after[0]['from'] - volume)} до перехода на ставку "
                f"{eff(after[0]['rate'])} ₽ за каждую единицу!"]))
        memo = ["📌 ПАМЯТКА ПО СИСТЕМЕ ОПЛАТЫ", ""]
        if steps:
            memo.append(f"Ставка зависит от общего оплачиваемого объёма {whose} за период выплаты:")
            if steps[0]["from"] > 1:
                memo.append(f"- {_band(1, steps[0]['from'] - 1)} — не оплачивается")
            for i, s in enumerate(steps):
                high = steps[i + 1]["from"] - 1 if i + 1 < len(steps) else None
                line = f"- {_band(s['from'], high)} — {eff(s['rate'])} ₽/шт."
                if eff(s["rate"]) != s["rate"]:
                    line += f" (в сетке {s['rate']} ₽ — сработал предел)"
                memo.append(line)
            memo += ["", "Как работает система:", "",
                     "При достижении нового порога соответствующая ставка применяется ко всему оплачиваемому объёму, "
                     "а не только к единицам сверх порога.", "",
                     "Важно:",
                     f"- Штрафы и вычеты {whose} не включаются в оплачиваемый объём.",
                     "- При переходе на следующую ступень ставка пересчитывается для всего оплачиваемого объёма.",
                     "- Тарифные пороги и ставки индивидуальны для каждого тренера и инструктора."]
        else:
            flat = own if own is not None else self.book.common[
                "trainer_commission" if kind == "trainer" else "instructor_commission"]
            memo.append(f"Ставка с оплачиваемого объёма {whose} фиксированная: {eff(flat)} ₽/шт."
                        + (" Личная ставка — ступени сети не применяются." if own is not None else ""))
            memo += ["", "Важно:", f"- Штрафы и вычеты {whose} не включаются в оплачиваемый объём."]
        if note:
            memo.append(f"- {note}")
        tail.append("\n".join(memo))
        return {"lines": lines, "money": money, "tail": tail, "kind": kind}

    def _paid_team(self, it: dict) -> bool:
        """The row carries a team pay — the condition `team` shows the block by."""
        kind, _ = self._lead(it["user_id"])
        return kind is not None and _whole(it.get("commission")) > 0 and _whole(it.get("team_volume")) > 0

    def text(self, it: dict, period: str) -> str:
        """The message for one person: the editable template «payout_paid» filled with the report."""
        from . import templates

        uid = it["user_id"]
        role = perms.role_of(self.book.users.get(uid) or {})
        kind, _ = self._lead(uid)
        lead = kind is not None or role in (perms.TRAINER, perms.INSTRUCTOR)
        personal = personal_ledger(it, "Выполнено" if lead else "Начислено")
        has_personal, has_team = bool(personal["lines"]), self._paid_team(it)
        debt = []
        if has_team and has_personal and not personal["earned"]:
            # a leader with no own work, only a fine or a deduction: the personal block stays empty (ТЗ §4),
            # the withheld money is shown where it was taken from — from the team's pay
            debt, has_personal = personal["lines"], False
        team = self.team(it, alone=not has_personal)
        if has_team or lead:
            instructor = kind == "instructor" or (kind is None and role == perms.INSTRUCTOR)
            word = "ИНСТРУКТОРА" if instructor else "ТРЕНЕРА" if role == perms.TRAINER else "РУКОВОДИТЕЛЯ"
            title = f"📊 ОТЧЁТ {word}"
        else:
            title = "💰 РАСЧЁТ ЗАРАБОТКА СОТРУДНИКА"
        header = f"<b>{title}</b>" + ("\nС учётом налога на лень" if personal["lazy"] else "")
        blocks = []
        if has_personal:
            body = "\n".join(personal["lines"])
            blocks.append(f"<b>👤 ЛИЧНЫЙ РЕЗУЛЬТАТ</b>\n\n{body}" if has_team else body)
        if has_team:
            lines = list(team["lines"]) + (["", *debt] if debt else [])
            blocks.append(("<b>👥 КОМАНДНЫЙ РЕЗУЛЬТАТ</b>\n\n" if has_personal else "") + "\n".join(lines))
        after = []
        if has_team and has_personal:
            after = ["\n".join([f"Личный заработок: {_money(personal['own'])}",
                                f"Командный заработок: {_money(max(0, team['money'] - personal['spill']))}"])]
        memo = ("\n\n" + "\n\n".join(after + team["tail"])) if has_team and (after or team["tail"]) else ""
        saved = templates.text(self.conn, "payout_paid")
        debt_left = it.get("carried_debt") or 0
        body = templates.render(self.conn, "payout_paid", header=header, period=period, math="\n\n".join(blocks),
                                total=_money(it["total"]),
                                debt=f"\nОстаток долга на следующую выплату: {_money(debt_left)}" if debt_left else "",
                                memo=memo)
        # a text saved before these placeholders existed still gets its title and memo
        if "{header}" not in saved:
            body = f"{header}\n\n{body}"
        if "{memo}" not in saved:
            body += memo
        return body


def payout_paid_text(conn, it: dict, period: str, common: dict | None = None, people: list[dict] | None = None) -> str:
    """12.12 (ТЗ владельца): the personal financial report a person gets after the payout is committed — the
    editable template «payout_paid» («Настройки → Тексты сообщений», preview in the wizard) filled with the report:
    the title by role, the period, the pieces, the arithmetic, the total and, for a trainer or an instructor,
    the way to the next step and the memo of their own tariff. `people` / `common` default to the payout's
    stored rows and rates."""
    batch_id = it.get("batch_id")
    if common is None and batch_id:
        row = conn.execute("SELECT rates FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()
        common = json.loads(row[0]) if row and row[0] else None
    if people is None:
        people = [dict(r) for r in conn.execute("SELECT * FROM payout_items WHERE batch_id = ? AND voided = 0",
                                                (batch_id,))] if batch_id else []
    people = [dict(p) for p in people]
    if all(p["user_id"] != it["user_id"] for p in people):
        people.append(dict(it))
    return PayoutReport(conn, common, people).text(it, period)


def commit_notice(conn, actor: dict, batch: dict, notify_all: bool):
    """08.12: «Сообщение от администратора» после успешной фиксации выплаты — обычная рассылка
    (квитанции и повтор неотправленных работают как у всех). Автор — владелец: текст от администрации,
    держатель гранта `money` без права рассылки всё равно уведомляет всю команду."""
    from . import notify
    from .config import settings

    if not notify_all and not batch["items"]:
        return None
    owner = svc.get_user_by_tg(conn, min(settings.admin_ids)) if settings.admin_ids else None
    author = owner if owner is not None and owner["status"] == "approved" else actor
    d1 = f"{batch['period_from'][8:10]}.{batch['period_from'][5:7]}"
    d2 = f"{batch['period_to'][8:10]}.{batch['period_to'][5:7]}"
    html = f"‼️ За период с {d1}–{d2} выплатил за вычетом стажировочных, штрафов, вычетов и налогов на лень!"
    row, recipients = svc.create_broadcast(
        conn, author, "all" if notify_all else [], html,
        user_ids=None if notify_all else [it["user_id"] for it in batch["items"]],
        signature=notify.ADMIN_SIGNATURE)
    conn.execute("UPDATE payout_batches SET notify_broadcast_id = ?, notify_all = ? WHERE id = ?",
                 (row["id"], int(notify_all), batch["id"]))
    return row, recipients
