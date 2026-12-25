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

import hashlib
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


# ------------------------------------------------- conversion of the pool into fine units (ТЗ «Пешеходы» №7)


def _conversion_math(units: int, delta: int, unit_rate: int) -> tuple[int, int, int]:
    """№7 (§23 п. 5): штрафные единицы = пол(единицы × (ставка − ставка лени) ÷ личная ставка); дробный
    остаток остаётся в копилке целыми штуками: written = units − (fine × unit_rate) ÷ delta (вниз).
    Пример владельца: 60 × (120 − 100) ÷ 120 = 10. Returns (fine_units, written_units, remainder_units)."""
    if delta <= 0 or unit_rate <= 0:
        return 0, 0, units
    fine = units * delta // unit_rate
    written = fine * unit_rate // delta
    return fine, written, units - written


def _conversion_view(conn: sqlite3.Connection, row: dict) -> dict:
    user = svc.get_user(conn, row["user_id"])
    tx = finance.get(conn, row["tx_id"]) if row.get("tx_id") else None
    delta = row["rate_base"] - row["rate_lazy"]
    written = (row["fine_units"] * row["unit_rate"] // delta) if delta > 0 else 0
    return {**row, "name": svc.full_name(user) if user else None, "written_units": written,
            "tx_pieces": tx.get("pieces") if tx else None, "tx_status": tx.get("status") if tx else None}


def lazy_convert_preview(conn: sqlite3.Connection, actor: dict, user_id: int) -> dict:
    """№7: расчёт конвертации копилки налога на лень в штрафные единицы — ТОЛЬКО предпросмотр, ничего
    не списывается и не создаётся. Операция всегда ручная: предпросмотр → подтверждение (lazy_convert)."""
    actor = _fresh_actor(conn, actor)
    if not perms.can(actor, "money"):
        raise ServiceError("Конвертирует копилку только владелец", 403, "owner_only")
    user = svc.get_user(conn, user_id)
    if user is None:
        raise ServiceError("Сотрудник не найден", 404, "not_found")
    own = for_user(conn, user_id)
    today = today_local()
    units = lazy_pool(conn, user_id, own["lazy_threshold"], today)
    delta, unit_rate = own["rate_base"] - own["rate_lazy"], finance.unit_rate(conn, user_id)
    fine, written, remainder = _conversion_math(units, delta, unit_rate)
    return {"user_id": user_id, "name": svc.full_name(user), "units": units,
            "rate_base": own["rate_base"], "rate_lazy": own["rate_lazy"], "unit_rate": unit_rate,
            "fine_units": fine, "written_units": written, "remainder_units": remainder,
            "rub_equivalent": units * delta, "formula": f"{units} шт. × ({own['rate_base']} − {own['rate_lazy']}) "
                                                        f"÷ {unit_rate} = {fine} штрафных единиц"}


def lazy_convert(conn: sqlite3.Connection, actor: dict, user_id: int, key: str) -> dict:
    """№7: конвертация копилки налога на лень в штрафные единицы — отдельная операция с идемпотентностью.
    Списанные единицы уходят из копилки таблицей lazy_writes (lazy_pool их вычитает) — двойного учёта нет:
    при выплате они больше не оплачиваются по ставке лени (payout_items.lazy_units не трогается). Штрафные
    единицы создаются через finance.record_fine (source='lazy_conversion') — ставка замораживается на момент.
    ВАЖНО: конвертация НЕ откатывается при правке или аннулировании выплаты — это отдельная операция.
    Дробный остаток (§23 п. 5) остаётся в копилке целыми штуками (см. _conversion_math)."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT new_value FROM event_logs WHERE idempotency_key = ?", (key,)).fetchone()
            cid = json.loads(row[0] or "{}").get("conversion") if row else None
            found = conn.execute("SELECT * FROM lazy_conversions WHERE id = ?", (cid,)).fetchone() if cid else None
            if found is None:
                raise ServiceError("Конвертация уже обрабатывается — обновите данные", 409, "in_progress")
            return _conversion_view(conn, dict(found))
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Конвертирует копилку только владелец", 403, "owner_only")
        user = svc.get_user(conn, user_id)
        if user is None:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        own = for_user(conn, user_id)
        today = today_local()
        units = lazy_pool(conn, user_id, own["lazy_threshold"], today)
        if units <= 0:
            raise ServiceError("Копилка налога на лень пуста", 409, "empty_pool")
        delta, unit_rate = own["rate_base"] - own["rate_lazy"], finance.unit_rate(conn, user_id)
        fine, written, remainder = _conversion_math(units, delta, unit_rate)
        if fine <= 0:
            raise ServiceError("Эквивалент копилки меньше одной штрафной единицы — конвертировать нечего",
                               409, "nothing_to_convert")
        cur = conn.execute(
            """INSERT INTO lazy_conversions (user_id, pool_units, rate_base, rate_lazy, unit_rate, fine_units,
                                             remainder_units, created_by, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, units, own["rate_base"], own["rate_lazy"], unit_rate, fine, remainder,
             actor["telegram_id"], now_iso()))
        cid = cur.lastrowid
        reason = (f"Конвертация копилки налога на лень: {units} шт. × ({own['rate_base']} − {own['rate_lazy']}) "
                  f"÷ {unit_rate} = {fine} штрафных единиц")
        tx = finance.record_fine(conn, user_id=user_id, units=fine, reason=reason, actor_tg=actor["telegram_id"],
                                 source="lazy_conversion", event_date=today.isoformat())
        conn.execute("UPDATE lazy_conversions SET tx_id = ? WHERE id = ?", (tx["id"], cid))
        conn.execute("INSERT INTO lazy_writes (user_id, units, kind, conversion_id, created_at) VALUES (?, ?, ?, ?, ?)",
                     (user_id, written, "lazy_conversion", cid, now_iso()))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="LAZY_CONVERTED", key=key,
                  old={"pool": units}, new={"conversion": cid, "tx": tx["id"], "fine_units": fine,
                                            "written_units": written, "remainder_units": remainder})
    return _conversion_view(conn, dict(conn.execute("SELECT * FROM lazy_conversions WHERE id = ?", (cid,)).fetchone()))


def lazy_conversions(conn: sqlite3.Connection, user_id: int, limit: int = 50) -> list[dict]:
    """№7: история конвертаций человека — что списано, во что превращено, ставка, кто и когда."""
    return [_conversion_view(conn, dict(r)) for r in conn.execute(
        "SELECT * FROM lazy_conversions WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit))]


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


def _rule_v3_since(conn: sqlite3.Connection) -> str:
    """25.12 (ТЗ «Пешеходы» №1): день включения правила v3 («налог на недобор», raw:lazy_rule_v3_since);
    более ранние дни — по прежним правилам (v2/старое), прошлое не переписывается. '' — правило выключено."""
    return app_settings.get_raw(conn, "lazy_rule_v3_since") or ""


def _v3_params(conn: sqlite3.Connection) -> tuple[int, int]:
    """25.12 (№1): личный допуск недовыполнения, % и кратность налога (единицы = пол(недобор × кратность))."""
    s = app_settings.get_all(conn)
    return s["lazy_allowance_pct"], s["lazy_tax_multiplier"]


def _lazy_days(conn: sqlite3.Connection, user_id: int, threshold: int, since: str, upto: str) -> list[dict]:
    """The lazy-candidate days of one person with the day's team numbers. The base selection is the rule-of-day
    lazy predicate (fact below the threshold and/or the request) — every day any of the rules can tax passes it,
    so the per-day rules are applied on top in Python (v3 needs arithmetic, not a flat sum). `threshold` is the
    caller's effective one (personal, exempt — 0; the payout wizard may set its own for one payout)."""
    rows = conn.execute(
        f"""SELECT s.shift_date, s.volume AS request, s.fact_volume AS fact,
                   (SELECT COALESCE(SUM(s2.volume), 0) FROM shifts s2 WHERE s2.shift_date = s.shift_date
                    AND s2.status IN {ACTIVE} AND s2.start_time IS NOT NULL AND s2.volume IS NOT NULL) AS team_plan,
                   (SELECT da.actual FROM day_actuals da WHERE da.day = s.shift_date) AS issued
            FROM shifts s WHERE s.user_id = ? AND s.status IN {ACTIVE} AND s.report_state = 'approved'
              AND s.training = 0 AND s.fact_volume IS NOT NULL AND s.volume IS NOT NULL
              AND s.shift_date > ? AND s.shift_date <= ?
              AND (CASE WHEN s.shift_date >= ? THEN (s.fact_volume < ? OR s.fact_volume < s.volume)
                        ELSE (s.fact_volume < ? AND s.fact_volume < s.volume) END)
            ORDER BY s.shift_date""",
        (user_id, since, upto, _rule_v2_since(conn), threshold, threshold)).fetchall()
    return [dict(r) for r in rows]


def _day_units(day: str, request: int, fact: int, team_plan: int, issued: int | None, *, threshold: int,
               v2: str, v3: str, tol: int, allowance: int, multiplier: int) -> tuple[int, dict]:
    """25.12 (№1): сколько единиц день добавляет в копилку по правилу своего дня (0 — не копится) и справка
    для истории: правило, личная цель, недобор, % недобора, допуски. Всё на целых числах — без дробных рублей.
    Командный гейт у всех правил один (включительно): выдача × 100 ≥ план команды × (100 − допуск);
    у дней до v2 допуск 0. Без внесённой выдачи день не копится — нет доказательства, что объёма хватило.
    v3 (с дня включения): цель = запрос × min(1, выдано ÷ план команды); недобор = max(0, цель − факт);
    недобор ≤ допуск% цели (включительно) — налога нет, иначе пол(недобор × кратность)."""
    info = {"rule": "old" if day < v2 else ("v3" if v3 and day >= v3 else "v2"), "goal": 0.0, "shortfall": 0.0,
            "shortfall_pct": 0.0, "allowance": 0, "multiplier": 0, "gate_ok": False}
    if issued is None:
        return 0, info
    if day < v2:  # старое правило 09.12: меньше порога И меньше запроса, выдача ≥ всего плана
        info["gate_ok"] = issued * 100 >= team_plan * 100
        return (fact if info["gate_ok"] else 0), info
    info["allowance"], info["multiplier"] = (0, 0) if day < v3 or not v3 else (allowance, multiplier)
    if day < v3 or not v3:  # правило v2: ниже порога ИЛИ запроса — в копилку идут все штуки дня
        info["gate_ok"] = issued * 100 >= team_plan * (100 - tol)
        return (fact if info["gate_ok"] else 0), info
    # v3: командный гейт прежний, дальше — личный недобор от цели с поправкой на выданное
    info["gate_ok"] = issued * 100 >= team_plan * (100 - tol)
    if not info["gate_ok"]:
        return 0, info
    # план команды 0 — выданного не было, цели нет (№3: не наказываем за объём, который не выдали)
    got, den = (0, 1) if team_plan <= 0 else (min(issued, team_plan), team_plan)
    s_num = request * got - fact * den  # недобор × den, целые
    if s_num <= 0:
        return 0, info
    goal_num = request * got  # цель = goal_num / den
    info["goal"] = round(goal_num / den, 1)
    info["shortfall"] = round(s_num / den, 1)
    info["shortfall_pct"] = round(s_num * 100 / goal_num, 1) if goal_num > 0 else 0.0
    if s_num * 100 <= goal_num * allowance:  # недобор ≤ допуск% цели — включительно, налога нет
        return 0, info
    return (s_num * multiplier // den), info


def lazy_pool(conn: sqlite3.Connection, user_id: int, threshold: int, upto: date) -> int:
    """L: pieces of approved lazy days up to `upto`, minus what payouts took at the lazy rate and what a
    conversion wrote off. Kept across weeks and months; a person with «не применять налог на лень» (threshold 0)
    has none. 18.11: days before the owner's pool reset never count (a changed threshold must not rewrite the past).
    10.12 (правило v2, с raw:lazy_rule_v2_since): день копится, когда сделано меньше порога ИЛИ меньше своего
    запроса, И команде выдали не меньше (100 − lazy_day_tolerance)% плана дня. Более ранние дни — по старому
    правилу 09.12: меньше порога И меньше запроса, выдача ≥ плана. Без внесённой выдачи день не копится.
    25.12 (№1, правило v3 с raw:lazy_rule_v3_since): день добавляет не все штуки, а пол(недобор × кратность),
    где недобор — от личной цели с поправкой на выданное команде; дни до границы считаются по прежним правилам.
    Единица копилки — та же валюта при любой выплате (split_lazy): min(штук, копилка) по ставке лени,
    остаток копилки переносится на следующую выплату."""
    if threshold <= 0:
        return 0
    since = max(_lazy_since(conn, user_id) or "", _pool_since(conn), _pool_since_user(conn, user_id))
    v2, tol, v3 = _rule_v2_since(conn), _day_tolerance(conn), _rule_v3_since(conn)
    allowance, multiplier = _v3_params(conn) if v3 else (0, 0)
    accrued = 0
    for d in _lazy_days(conn, user_id, threshold, since, upto.isoformat()):
        units, _ = _day_units(d["shift_date"], d["request"], d["fact"], d["team_plan"], d["issued"],
                              threshold=threshold, v2=v2, v3=v3, tol=tol, allowance=allowance, multiplier=multiplier)
        accrued += units
    # an edited or annulled payout gives its lazy pieces back (ТЗ 28.10 §25): only live rows count;
    # a conversion's write-off (№7) removes its units from the pool for good — they are fines now
    taken = conn.execute("SELECT COALESCE(SUM(lazy_units), 0) FROM payout_items WHERE user_id = ? AND voided = 0",
                         (user_id,)).fetchone()[0]
    taken += conn.execute("SELECT COALESCE(SUM(units), 0) FROM lazy_writes WHERE user_id = ?", (user_id,)).fetchone()[0]
    return max(0, accrued - taken)


def lazy_history(conn: sqlite3.Connection, user_id: int, threshold: int, limit: int = 120) -> list[dict]:
    """09.12: история налога на лень с причинами — запрос команды, выдано, личный план/факт, порог и копится ли день.
    10.12: дни отбираются по правилу своего дня (v2 — ниже порога ИЛИ запроса, выдача с допуском), `tolerance`
    показывает допуск этого дня (у старых дней 0).
    25.12 (№1): у дня нового правила v3 показываются ещё запрос/факт/выдано, личная цель, недобор, % недобора,
    личный допуск, кратность и единицы налога; `accrued` — день попал в копилку, `units` — сколько единиц."""
    v2, tol, v3 = _rule_v2_since(conn), _day_tolerance(conn), _rule_v3_since(conn)
    allowance, multiplier = _v3_params(conn) if v3 else (0, 0)
    rows = _lazy_days(conn, user_id, threshold, "", today_local().isoformat())
    out = []
    for r in reversed(rows[-limit:]):
        r["threshold"] = threshold
        old_day = r["shift_date"] < v2
        r["tolerance"] = 0 if old_day else tol
        r["rule"] = "old" if old_day else ("v3" if v3 and r["shift_date"] >= v3 else "v2")
        units, info = _day_units(r["shift_date"], r["request"], r["fact"], r["team_plan"], r["issued"],
                                 threshold=threshold, v2=v2, v3=v3, tol=tol, allowance=allowance,
                                 multiplier=multiplier)
        r.update(info)
        r["plan"] = r["request"]  # «plan» — прежнее имя запроса смены в истории (клиенты и тесты)
        if r["rule"] == "v3" and r["allowance"] == 0:
            r["allowance"], r["multiplier"] = allowance, multiplier  # справка о правиле дня, даже если гейт не прошёл
        r["units"] = units
        r["accrued"] = units > 0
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


def _period_quality(conn: sqlite3.Connection, user_id: int, date_from: str, date_to: str) -> int | None:
    """25.12 (№13): % качества за период — среднее оценок недель, пересекающих период (quality_marks
    понедельно, последняя оценка недели), или None — оценок нет. Сохранённые значения, без пересчёта."""
    from .analytics import quality

    weeks = quality(conn, user_id, date.fromisoformat(date_from), date.fromisoformat(date_to))["weeks"]
    marks = [w["pct"] for w in weeks if w["pct"] is not None]
    return round(sum(marks) / len(marks)) if marks else None


def _fine_units_taken(conn: sqlite3.Connection, user_id: int, batch_id: int) -> int:
    """№13: штрафные единицы, удержанные этой выплатой, — по сохранённым записям «учтён в выплате»
    (payout_id). Штрафы старого формата без единиц не пересчитываются (§23 п. 17)."""
    return conn.execute(
        "SELECT COALESCE(SUM(pieces), 0) FROM financial_transactions WHERE user_id = ? AND payout_id = ? "
        "AND type = 'fine'", (user_id, batch_id)).fetchone()[0]


def employee_payout_view(conn: sqlite3.Connection, item: dict) -> dict:
    """№13: одна выплата глазами сотрудника — разбивка без рублей штрафов (ТЗ 27.10 §19): выполненные и
    принятые штуки, качество периода, начислено, налог в штуках, бонусы и вычеты в рублях (с оговоркой,
    что выплата может быть ниже), итого. Строго сохранённые значения — ничего не пересчитывается (§23 п. 17)."""
    lazy_units = item["lazy_units"] or 0
    accepted = item["entered_units"] if item["entered_units"] is not None else item["personal_volume"]
    rate_base, rate_lazy = item["rate_base"], item["rate_lazy"]
    full_units = max(0, (accepted or 0) - lazy_units)
    return {
        "id": item["id"], "batch_id": item["batch_id"], "title": item["title"],
        "period_from": item["period_from"], "period_to": item["period_to"], "fixed_at": item["fixed_at"],
        "personal_volume": item["personal_volume"], "accepted_units": accepted,
        "quality_pct": _period_quality(conn, item["user_id"], item["period_from"], item["period_to"]),
        "earned": (item["base"] or 0) + (item["bonuses"] or 0),
        "base": item["base"], "commission": item["commission"], "team_volume": item["team_volume"],
        "pieces_pay": item["pieces_pay"], "lazy_units": lazy_units, "full_units": full_units,
        "rate_base": rate_base, "rate_lazy": rate_lazy,
        "fine_units": _fine_units_taken(conn, item["user_id"], item["batch_id"]),
        "bonuses": item["bonuses"], "deductions": item["deductions"], "total": item["total"],
        "formula": (f"{item['pieces_pay'] or 0} ₽ = {full_units} шт. × {rate_base} ₽"
                    + (f" + {lazy_units} шт. × {rate_lazy} ₽ (налог на лень)" if lazy_units else "")
                    + (f" + команда {item['commission']} ₽" if item["commission"] else "")),
    }


def employee_payouts(conn: sqlite3.Connection, user_id: int) -> dict:
    """№13: история выплат сотрудника (без аннулированных версий и без продуктовых выплат «Алисы»/«Плюса» —
    это другой контур) и суммы «заработано / выплачено / к выплате». Рублёвого баланса тут нет (ТЗ 27.10 §19):
    суммы — факты прошедших выплат, «к выплате» — штуки по принятым отчётам."""
    rows = [dict(r) for r in conn.execute(
        """SELECT i.*, b.title, b.period_from, b.period_to, b.created_at AS fixed_at
           FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
           WHERE i.user_id = ? AND i.voided = 0 AND b.product IS NULL
           ORDER BY b.period_to DESC, i.id DESC""", (user_id,))]
    items = [employee_payout_view(conn, it) for it in rows]
    today = today_local()
    mine = employee_view(conn, user_id, today)
    return {"items": items,
            "totals": {"earned": sum(i["earned"] for i in items), "paid": sum(i["total"] or 0 for i in items),
                       "to_pay_pieces": mine["to_pay_pieces"], "paid_through": mine["paid_through"],
                       "lazy_units": mine["lazy_units"]}}


def employee_payout(conn: sqlite3.Connection, user_id: int, item_id: int) -> dict:
    """№13: карточка выплаты с расчётом — та же разбивка плюс ставки и формула. Чужая выплата — 404."""
    row = conn.execute(
        """SELECT i.*, b.title, b.period_from, b.period_to, b.created_at AS fixed_at
           FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
           WHERE i.id = ? AND i.user_id = ? AND i.voided = 0 AND b.product IS NULL""", (item_id, user_id)).fetchone()
    if row is None:
        raise ServiceError("Выплата не найдена", 404, "not_found")
    return employee_payout_view(conn, dict(row))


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
    # 25.12 (ТЗ «Пешеходы» №15): the trainer's/instructor's earning breakdown — one card with the team's
    # volume, the fines/deductions taken off, the payable units, the step, the formula and the money
    for r in rows:
        r["team_math"] = _team_math(book, led, r, rows, included if manual else None)
    return sorted(rows, key=lambda r: r["name"])


def _team_math(book, led: dict[int, int], row: dict, rows: list[dict], included: set[int] | None) -> dict | None:
    """The breakdown of a trainer's/instructor's commission in the wizard (C in ТЗ №15): the same numbers the
    commission was counted from — the team's gross units, what the fines and deductions (and the internship)
    took off, the payable volume, the step rate and the paid rate within the delta, the formula's money."""
    kind, detail = row.get("commission_kind"), row.get("commission_detail")
    if kind not in ("trainer", "instructor") or not detail:
        return None
    uid = row["user_id"]
    if kind == "trainer":
        net = book.nets.get(led.get(uid))
        members = {m for m, u in book.users.items() if net is not None and u["network_id"] == net["id"]
                   and (m != net["trainer_id"] or net["ladder_counts_trainer"])}
    else:
        members = set(book.instructor_people(uid))
    mine = [r for r in rows if r["user_id"] in members and r.get("entered_units")
            and (included is None or r["user_id"] in included)]
    gross = sum(int(r["entered_units"] or 0) for r in mine)
    intern = sum(float((r.get("internship") or {}).get("take") or 0) for r in mine)
    lost = round(gross - detail["volume"] - intern, 2)  # what fines and deductions took off the team's units
    return {"kind": kind,
            "gross_units": gross,
            "intern_units": round(intern, 2),
            "lost_units": max(0.0, lost),
            "fines": sum(r["fines"] for r in mine),
            "deductions": sum(r["deductions"] for r in mine),
            "volume": detail["volume"], "step_rate": detail["step_rate"], "rate": detail["rate"],
            "delta": book.delta(), "amount": detail["amount"]}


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
           network_id: int | None, choices: list[dict], proof: list[str], deduction_proof: list[str], key: str,
           expected: dict[int, int] | None = None) -> dict:
    """«Зафиксировать выплату» (ТЗ 11.3): recalculated on the server; the checkbox-chosen people with their
    hand-entered amounts (18.11); bonuses, fines and deductions of any date settle here.
    25.12 (ТЗ «Пешеходы» №15): `expected` — the totals the owner confirmed in the last preview; if the live
    recalculation differs (a fine arrived meanwhile), nothing is fixed — 409 calc_changed with the new rows."""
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
        # 25.12 (ТЗ «Пешеходы» №15): the final check — the confirmed preview and the fresh recalculation must
        # agree to the ruble; a drift means fines/deductions/pools moved since the owner last saw the grid
        if expected is not None:
            changed = {r["user_id"]: r["total"] for r in rows
                       if r["user_id"] in expected and r["total"] != expected[r["user_id"]]}
            if changed:
                raise ServiceError("Расчёт изменился с последнего предпросмотра — проверьте новые суммы", 409,
                                   "calc_changed",
                                   {"rows": [{k: v for k, v in r.items() if k != "tx_ids"} for r in rows],
                                    "total": sum(r["total"] for r in rows)})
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
        # 25.12 (ТЗ «Пешеходы» №15): the wizard's draft is done — reopening it shows the result, not a new wizard
        conn.execute("""UPDATE payout_drafts SET committed_batch_id = ?, committed_at = ?
                        WHERE user_id = ? AND committed_batch_id IS NULL""",
                     (batch_id, now_iso(), actor["id"]))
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


def bank_groups(b: dict) -> list[tuple[str, int, int]]:
    """(bank, people, rubles) of the payout's transferable rows (total > 0), «Реквизиты не указаны» last.
    25.12 (ТЗ «Пешеходы» №15): shared by bank_text and the commit-notice template's {banks}."""
    groups: dict[str, list[dict]] = {}
    for it in b["items"]:
        if it["total"] > 0:
            groups.setdefault(it["bank"] or "Реквизиты не указаны", []).append(it)
    return [(bank, len(items), sum(it["total"] for it in items))
            for bank, items in sorted(groups.items(), key=lambda kv: (kv[0] == "Реквизиты не указаны", kv[0]))]


def commit_notice(conn, actor: dict, batch: dict, notify_all: bool):
    """08.12: «Сообщение от администратора» после успешной фиксации выплаты — обычная рассылка
    (квитанции и повтор неотправленных работают как у всех). Автор — владелец: текст от администрации,
    держатель гранта `money` без права рассылки всё равно уведомляет всю команду.
    25.12 (ТЗ «Пешеходы» №15): the text is the editable template «payout_commit_notice» (period, total,
    people, banks); sending itself is switched by the setting payout_commit_notice_enabled (checked by the route)."""
    from . import notify
    from . import templates
    from .config import settings

    if not notify_all and not batch["items"]:
        return None
    owner = svc.get_user_by_tg(conn, min(settings.admin_ids)) if settings.admin_ids else None
    author = owner if owner is not None and owner["status"] == "approved" else actor
    d1 = f"{batch['period_from'][8:10]}.{batch['period_from'][5:7]}"
    d2 = f"{batch['period_to'][8:10]}.{batch['period_to'][5:7]}"
    banks = "; ".join(f"{bank} — {rub} ₽ ({people} чел.)" for bank, people, rub in bank_groups(batch))
    html = templates.render(conn, "payout_commit_notice", period=f"{d1}–{d2}", total=f"{batch['total']} ₽",
                            people=str(len(batch["items"])), banks=banks)
    row, recipients = svc.create_broadcast(
        conn, author, "all" if notify_all else [], html,
        user_ids=None if notify_all else [it["user_id"] for it in batch["items"]],
        signature=notify.ADMIN_SIGNATURE)
    conn.execute("UPDATE payout_batches SET notify_broadcast_id = ?, notify_all = ? WHERE id = ?",
                 (row["id"], int(notify_all), batch["id"]))
    return row, recipients


# ---------------------------------------------------------------- the wizard's server-side draft (ТЗ «Пешеходы» №15)

MAX_DRAFT_STATE = 400_000  # a JSON body cap: the wizard's fields, OCR rows and picks — no photos here


def draft_get(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """The owner's last draft (or None): state JSON, revision, and if it was already committed — which payout
    came out of it (reopening shows the result, not a fresh wizard)."""
    row = conn.execute("SELECT * FROM payout_drafts WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["state"] = json.loads(d["state"])
    return d


def draft_put(conn: sqlite3.Connection, actor: dict, revision: int, state: dict) -> dict:
    """Autosave: {revision, state}; a stale revision — 409 stale_revision, so two open tabs never overwrite
    each other blindly. The photos are stored separately (draft_photo_save), their ids live inside the state."""
    body = json.dumps(state, ensure_ascii=False) if isinstance(state, dict) else None
    if body is None:
        raise ServiceError("Состояние мастера — объект", 422, "bad_state")
    if len(body) > MAX_DRAFT_STATE:
        raise ServiceError("Черновик слишком велик — уберите лишнее из состояния", 422, "too_large")
    if isinstance(revision, bool) or not isinstance(revision, int) or not 0 <= revision <= 1_000_000:
        raise ServiceError("Ревизия — целое число", 422, "bad_revision")
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Мастер выплат ведёт только владелец", 403, "owner_only")
        row = conn.execute("SELECT * FROM payout_drafts WHERE user_id = ?", (actor["id"],)).fetchone()
        if row is not None and row["committed_batch_id"]:
            raise ServiceError("Этот черновик уже зафиксирован выплатой — начните новый", 409, "committed",
                               {"draft": draft_get(conn, actor["id"])})
        if row is None:
            if revision != 0:
                raise ServiceError("Черновик уже создан в другой вкладке — обновите страницу", 409, "stale_revision",
                                   {"draft": draft_get(conn, actor["id"])})
            conn.execute(
                "INSERT INTO payout_drafts (user_id, state, revision, created_at, updated_at) VALUES (?, ?, 1, ?, ?)",
                (actor["id"], body, now_iso(), now_iso()))
            return {"revision": 1, "draft": draft_get(conn, actor["id"])}
        if row["revision"] != revision:
            raise ServiceError("Черновик сохранён в другой вкладке с новой ревизией", 409, "stale_revision",
                               {"draft": draft_get(conn, actor["id"])})
        conn.execute("UPDATE payout_drafts SET state = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
                     (body, now_iso(), row["id"]))
    return {"revision": revision + 1, "draft": draft_get(conn, actor["id"])}


def draft_delete(conn: sqlite3.Connection, actor: dict) -> dict:
    """«Начать заново»: the draft and its photos are gone (a committed draft is deleted the same way —
    the payout itself stays)."""
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Мастер выплат ведёт только владелец", 403, "owner_only")
        conn.execute("DELETE FROM payout_draft_files WHERE user_id = ?", (actor["id"],))
        conn.execute("DELETE FROM payout_drafts WHERE user_id = ?", (actor["id"],))
    return {"deleted": True}


def draft_photo_save(conn: sqlite3.Connection, actor: dict, data: bytes, mime: str) -> dict:
    """The wizard's photo into the database (ocr._cache is process memory and dies with the restart);
    the same photo is stored once — the sha256 keys it. Shown through a signed /api/media/draft link."""
    sha = hashlib.sha256(data).hexdigest()
    with transaction(conn):
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Мастер выплат ведёт только владелец", 403, "owner_only")
        row = conn.execute("SELECT id FROM payout_draft_files WHERE user_id = ? AND sha256 = ?",
                           (actor["id"], sha)).fetchone()
        if row is not None:
            fid = row["id"]
        else:
            cur = conn.execute(
                "INSERT INTO payout_draft_files (user_id, mime, data, sha256, created_at) VALUES (?, ?, ?, ?, ?)",
                (actor["id"], mime, data, sha, now_iso()))
            fid = cur.lastrowid
    from . import media
    return {"id": fid, "url": media.photo_url(fid, kind="draft"), "sha256": sha}


# ---------------------------------------------------------------- «Выплачено» marks of the transfers (§23 п. 12–13)

def _marks_of(conn, item_ids: list[int]) -> tuple[dict[int, int], dict[int, list[dict]]]:
    """item_id → (the sum of the live marks, the full history with names). Nothing is deleted: an undone mark
    keeps who/when — that is the history §23 п. 13 asks for."""
    paid, history = {}, {}
    if not item_ids:
        return paid, history
    marks = [dict(r) for r in conn.execute(
        f"SELECT * FROM payout_marks WHERE payout_item_id IN ({','.join('?' * len(item_ids))}) ORDER BY id",
        item_ids)]
    names = {r["telegram_id"]: svc.full_name(dict(r)) for r in conn.execute(
        "SELECT telegram_id, first_name, last_name FROM users")}
    for m in marks:
        history.setdefault(m["payout_item_id"], []).append({
            "id": m["id"], "amount": m["amount"], "comment": m["comment"],
            "marked_by_name": names.get(m["marked_by"]), "marked_at": m["marked_at"],
            "undone_at": m["undone_at"], "undone_by_name": names.get(m["undone_by"]) if m["undone_by"] else None})
        if m["undone_at"] is None:
            paid[m["payout_item_id"]] = paid.get(m["payout_item_id"], 0) + m["amount"]
    return paid, history


def transfers(conn: sqlite3.Connection, batch_id: int) -> dict:
    """Экран «Переводы» (ТЗ №15): строки выплаты с отметками, группы по банкам («Банк закрыт» — все его люди
    отмечены) и общий прогресс. Отметки не меняют расчёт — выплата зафиксирована до переводов (§23 п. 12)."""
    b = batch(conn, batch_id)
    if b is None:
        raise ServiceError("Выплата не найдена", 404, "not_found")
    items = [it for it in b["items"] if it["total"] > 0]
    paid, history = _marks_of(conn, [it["id"] for it in items])
    rows = []
    for it in items:
        p = paid.get(it["id"], 0)
        remaining = max(0, int(it["total"]) - p)
        rows.append({"id": it["id"], "user_id": it["user_id"], "name": it["name"], "recipient": it["recipient"],
                     "phone": it["phone"], "bank": it["bank"], "amount": int(it["total"]), "paid": p,
                     "remaining": remaining,
                     "status": "paid" if remaining == 0 else "partial" if p > 0 else "unpaid",
                     "marks": history.get(it["id"], [])})
    banks: dict[str, dict] = {}
    for it in rows:
        g = banks.setdefault(it["bank"] or "Реквизиты не указаны",
                             {"bank": it["bank"] or "Реквизиты не указаны", "people": 0, "paid_people": 0,
                              "total": 0, "paid": 0, "closed": False})
        g["people"] += 1
        g["total"] += it["amount"]
        g["paid"] += it["paid"]
        g["paid_people"] += it["status"] == "paid"
    for g in banks.values():
        g["closed"] = g["people"] > 0 and g["paid_people"] == g["people"]
    return {"batch_id": batch_id, "title": b["title"], "status": b["status"], "items": rows,
            "banks": sorted(banks.values(), key=lambda g: (g["bank"] == "Реквизиты не указаны", g["bank"])),
            "progress": {"people": len(rows), "paid_people": sum(1 for i in rows if i["status"] == "paid"),
                         "total": sum(i["amount"] for i in rows), "paid": sum(i["paid"] for i in rows),
                         "left_transfers": sum(1 for i in rows if i["remaining"] > 0)}}


def mark_paid(conn: sqlite3.Connection, actor: dict, batch_id: int, item_id: int, amount: int | None,
              comment: str | None, key: str) -> dict:
    """Ручная отметка «Выплачено» (§23 п. 12–13): банковской интеграции нет, подтверждает владелец.
    `amount` None — вся оставшаяся сумма строки; частичная — меньше; сумма отметок строки не больше
    самой строки (422 overpay). Отметка не трогает ни расчёт, ни финансовые операции."""
    _check_key(key)
    comment = " ".join((comment or "").split())[:300] or None
    with transaction(conn):
        if _seen(conn, key):
            return transfers(conn, batch_id)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Отметить выплату может только владелец", 403, "owner_only")
        b = conn.execute("SELECT status FROM payout_batches WHERE id = ?", (batch_id,)).fetchone()
        if b is None:
            raise ServiceError("Выплата не найдена", 404, "not_found")
        if b["status"] == "annulled":
            raise ServiceError("Выплата аннулирована — отмечать переводы нельзя", 409, "annulled")
        it = conn.execute("SELECT * FROM payout_items WHERE id = ? AND batch_id = ? AND voided = 0",
                          (item_id, batch_id)).fetchone()
        if it is None:
            raise ServiceError("Строка выплаты не найдена", 404, "not_found")
        it = dict(it)
        paid = _marks_of(conn, [item_id])[0].get(item_id, 0)
        remaining = int(it["total"]) - paid
        if amount is None:
            amount = remaining
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ServiceError("Сумма отметки — целое число рублей больше нуля", 422, "bad_amount")
        if amount > remaining:
            raise ServiceError(f"Отметка больше остатка: по строке осталось {remaining} ₽ из {it['total']} ₽",
                               422, "overpay")
        conn.execute(
            "INSERT INTO payout_marks (payout_item_id, user_id, amount, marked_by, marked_at, comment) "
            "VALUES (?, ?, ?, ?, ?, ?)", (item_id, it["user_id"], amount, actor["telegram_id"], now_iso(), comment))
        log_event(conn, user_id=it["user_id"], actor_id=actor["telegram_id"], event_type="PAYOUT_MARKED", key=key,
                  new={"batch": batch_id, "item": item_id, "amount": amount, "marked": paid + amount,
                       "total": int(it["total"])}, description=comment)
    return transfers(conn, batch_id)


def unmark_paid(conn: sqlite3.Connection, actor: dict, batch_id: int, item_id: int, mark_id: int | None,
                comment: str | None, key: str) -> dict:
    """Снять ошибочную отметку — разрешено всегда (даже частичную и задним числом), в историю пишутся
    кто/когда/комментарий. Без mark_id снимаются все живые отметки строки."""
    _check_key(key)
    comment = " ".join((comment or "").split())[:300] or None
    with transaction(conn):
        if _seen(conn, key):
            return transfers(conn, batch_id)
        actor = _fresh_actor(conn, actor)
        if not perms.can(actor, "money"):
            raise ServiceError("Снимать отметку может только владелец", 403, "owner_only")
        if conn.execute("SELECT 1 FROM payout_batches WHERE id = ?", (batch_id,)).fetchone() is None:
            raise ServiceError("Выплата не найдена", 404, "not_found")
        it = conn.execute("SELECT user_id FROM payout_items WHERE id = ? AND batch_id = ?",
                          (item_id, batch_id)).fetchone()
        if it is None:
            raise ServiceError("Строка выплаты не найдена", 404, "not_found")
        filter_sql = " AND id = ?" if mark_id is not None else ""
        params = (item_id,) if mark_id is None else (item_id, mark_id)
        rows = conn.execute(f"SELECT * FROM payout_marks WHERE payout_item_id = ? AND undone_at IS NULL{filter_sql}",
                            params).fetchall()
        if not rows:
            raise ServiceError("Активных отметок у этой строки нет", 404, "not_found")
        now = now_iso()
        for m in rows:
            conn.execute("UPDATE payout_marks SET undone_at = ?, undone_by = ? WHERE id = ?",
                         (now, actor["telegram_id"], m["id"]))
        log_event(conn, user_id=it["user_id"], actor_id=actor["telegram_id"], event_type="PAYOUT_UNMARKED", key=key,
                  new={"batch": batch_id, "item": item_id, "marks": [m["id"] for m in rows],
                       "amount": sum(m["amount"] for m in rows)}, description=comment)
    return transfers(conn, batch_id)
