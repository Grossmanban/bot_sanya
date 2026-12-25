"""Внутренний магазин (25.12, ТЗ «Пешеходы» №11): баланс в рабочих единицах и покупки из каталога подписок.

Вторая системы не создаётся: товар магазина — обычная подписка с price_kind 'units' (фикс) или 'dynamic'
(единицы из рублёвой цены по личной ставке), флагом shop=1. Покупка — согласие + период того же движка
(fund_subscriptions), только без обязательства в рублях: единицы списаны балансом сразу, период снимает
цену, ставку и формулу на момент покупки (своя строка на каждое продление — §23 п. 8). Начисление единиц
— владелец и держатели права «money» (как у мастера выплат), по принятым к оплате единицам периода
(fact_volume одобренных смен); правка и отмена — только корректирующей записью (старая не стирается).

Баланс человека = Σ units начислений + Σ units корректировок (со знаком) − Σ units_price купленных и
продлённых периодов. `balance()` — единственный источник правды; поле balance_after у периода — снимок
для истории, не источник."""

import json
import sqlite3
from datetime import date, timedelta

from . import events, fund, fund_subscriptions, payouts, pricing
from . import permissions as perms
from . import services as svc
from .db import transaction
from .services import ServiceError, _check_key, full_name, log_event, now_iso

MAX_UNITS = 1_000_000
SHOP_FIELDS = ("id", "title", "description", "description_html", "cover_kind", "period_days", "price",
               "price_kind", "price_units", "market_price", "auto_renew")


# ---------------------------------------------------------------- цена


def rate_of(conn: sqlite3.Connection, user_id: int) -> int:
    """Личная базовая ставка сотрудника (для динамической цены); нет личной — общая."""
    row = svc.get_user(conn, user_id) or {}
    return row.get("personal_rate") if row.get("personal_rate") is not None else pricing.current()["rate_base"]


def units_for(price_rub: int, rate: int) -> int:
    """Рубли → единицы: округление до целого, 0,5 — вверх (§23 п. 8). Целая арифметика без float:
    3600/150 = 24; 45/30 = 1,5 → 2; 44/30 = 1,47 → 1."""
    if rate <= 0:
        return 0
    return (2 * price_rub + rate) // (2 * rate)


def price_of(conn: sqlite3.Connection, s: dict, terms: dict | None = None, user_id: int | None = None) -> dict:
    """Цена позиции для этого сотрудника: единицы, ставка, формула — на текущих условиях.
    terms=None — читать текущую версию условий (карточка, покупка); для снимка передают свою."""
    t = terms or fund_subscriptions._terms_of(conn, s)
    kind = s["price_kind"]
    if kind == "units":
        units, rate = t["price_units"] or 0, None
        formula = f"фиксированная цена: {units} ед."
    elif kind == "dynamic":
        rate = rate_of(conn, user_id) if user_id is not None else pricing.current()["rate_base"]
        units = units_for(t["price"], rate)
        formula = f"{t['price']} ₽ ÷ {rate} ₽ = {units} ед. (0,5 — вверх)"
    else:  # 'rub' — прежний рублёвый путь, единиц нет
        units, rate, formula = None, None, None
    return {"kind": kind, "units": units, "rate": rate, "formula": formula, "price_rub": t["price"]}


def economy(s: dict, price: dict) -> int | None:
    """Экономия против рыночной цены (₽): рынок − внутренняя; нет рынка — None. Единицы пересчитаны
    по ставке снимка — для карточки берём рублёвый эквивалент рынка как есть."""
    market = s.get("market_price")
    if market is None:
        return None
    return max(0, market - price["price_rub"])


# ---------------------------------------------------------------- баланс


def balance(conn: sqlite3.Connection, user_id: int) -> int:
    """Единственный источник баланса: начисления + корректировки − покупки/продления (периоды с units_price)."""
    accrued = conn.execute("SELECT COALESCE(SUM(units), 0) FROM shop_accruals WHERE user_id = ?", (user_id,)).fetchone()[0]
    spent = conn.execute("""SELECT COALESCE(SUM(p.units_price), 0) FROM subscription_periods p
                            JOIN subscription_members m ON m.id = p.member_id
                            WHERE m.user_id = ? AND p.units_price IS NOT NULL""", (user_id,)).fetchone()[0]
    return accrued - spent


def _validate_units(value, what: str = "Единицы") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < abs(value) <= MAX_UNITS:
        raise ServiceError(f"{what} — целое число единиц", 422, "bad_units")
    return value


# ---------------------------------------------------------------- начисление единиц


def _period_bound(value: str, what: str) -> date:
    return svc.parse_date(value)


def proposed(conn: sqlite3.Connection, user_ids: list[int], date_from: date, date_to: date) -> dict[int, int]:
    """Принятые к оплате единицы периода — тот же расчёт, что у мастера выплат (fact_volume одобренных смен);
    не запрос и не предварительный объём (ТЗ №11)."""
    if not user_ids:
        return {}
    out: dict[int, int] = {uid: 0 for uid in user_ids}
    for r in payouts._approved(conn, user_ids, date_from, date_to):
        out[r["user_id"]] += r["fact_volume"]
    return out


def accrual_preview(conn: sqlite3.Connection, actor: dict, date_from: str, date_to: str) -> dict:
    if not perms.can(actor, "money"):
        raise ServiceError("Начисления единиц делают владелец и держатели права «Выплаты и деньги»", 403, "forbidden")
    d_from, d_to = _period_bound(date_from, "Дата «с»"), _period_bound(date_to, "Дата «по»")
    if d_to < d_from:
        raise ServiceError("Дата «по» раньше даты «с»", 422, "bad_range")
    if (d_to - d_from).days > 92:
        raise ServiceError("Период от 1 дня до 3 месяцев", 422, "bad_range")
    people = [u for u in svc.list_users(conn) if not u["hidden_at"] and not u.get("payout_exempt")
              and u["account_state"] != "blocked"]
    prop = proposed(conn, [u["id"] for u in people], d_from, d_to)
    items = [{"user_id": u["id"], "name": full_name(u), "network_id": u.get("network_id"),
              "proposed_units": prop[u["id"]], "balance": balance(conn, u["id"])} for u in people]
    items.sort(key=lambda r: (r["name"] or "", r["user_id"]))
    return {"date_from": d_from.isoformat(), "date_to": d_to.isoformat(), "items": items}


def accrue(conn: sqlite3.Connection, actor: dict, date_from: str, date_to: str, items: list[dict],
           proof_media: list[str] | None, note: str | None, key: str) -> dict:
    """Подтверждение начисления: units ≤ предложенных, иначе 422 over_proposed (ТЗ №11, §23 п. 9)."""
    if not perms.can(actor, "money"):
        raise ServiceError("Начисления единиц делают владелец и держатели права «Выплаты и деньги»", 403, "forbidden")
    _check_key(key)
    d_from, d_to = _period_bound(date_from, "Дата «с»"), _period_bound(date_to, "Дата «по»")
    if d_to < d_from or (d_to - d_from).days > 92:
        raise ServiceError("Период — от 1 дня до 3 месяцев, «по» не раньше «с»", 422, "bad_range")
    if not items:
        raise ServiceError("Выберите хотя бы одного сотрудника", 422, "empty")
    prop = proposed(conn, [i["user_id"] for i in items], d_from, d_to)
    clean = []
    for i in items:
        user = svc.get_user(conn, i["user_id"])
        if user is None or user["status"] != "approved":
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        units = _validate_units(i["units"])
        if units < 0:
            raise ServiceError("Начисление — положительное число единиц (правка — корректировкой)", 422, "bad_units")
        if units > prop[i["user_id"]]:
            raise ServiceError(f"{full_name(user)}: {units} ед. больше принятых к оплате ({prop[i['user_id']]} ед.)",
                               422, "over_proposed")
        if units == 0:
            continue  # 0 предложенных — строку не пишем
        clean.append((user, units))
    if not clean:
        raise ServiceError("Нечего начислять: единицы не проставлены", 422, "empty")
    with transaction(conn):
        rep = fund._repeat(conn, key, "SHOP_ACCRUED")
        if rep is not None:
            return {"batch_id": rep.get("batch", 0)}
        stamp = now_iso()
        media = json.dumps(proof_media, ensure_ascii=False) if proof_media else None
        ids = []
        for user, units in clean:
            cur = conn.execute("""INSERT INTO shop_accruals (user_id, kind, period_from, period_to, proposed_units,
                                  units, status, proof_media, note, batch_id, created_by, created_at)
                                  VALUES (?, 'accrual', ?, ?, ?, ?, 'confirmed', ?, ?, 0, ?, ?)""",
                                (user["id"], d_from.isoformat(), d_to.isoformat(), prop[user["id"]], units,
                                 media, fund._text(note, "Заметка"), actor["telegram_id"], stamp))
            ids.append(cur.lastrowid)
        batch_id = ids[0] if ids else 0
        for aid in ids:  # одна операция — один batch (id первой строки)
            conn.execute("UPDATE shop_accruals SET batch_id = ? WHERE id = ?", (batch_id, aid))
        for (user, units), aid in zip(clean, ids):
            log_event(conn, user_id=user["id"], actor_id=actor["telegram_id"], event_type="SHOP_ACCRUED",
                      key=f"{key}:{user['id']}", new={"accrual": aid, "units": units, "batch": batch_id},
                      description=f"Начислено {units} ед. за {d_from.isoformat()}–{d_to.isoformat()}")
        # мастер-ключ операции: повтор запроса возвращает тот же batch без повторного начисления
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="SHOP_ACCRUED",
                  key=key, new={"batch": batch_id})
        fund._audit(conn, actor, "shop_accrued", "shop_accrual", batch_id,
                    new={"users": len(ids), "units": sum(u for _, u in clean)})
    return {"batch_id": batch_id}


def correct(conn: sqlite3.Connection, actor: dict, accrual_id: int, units: int, note: str | None, key: str) -> dict:
    """Правка/отмена начисления — корректирующей записью с parent_id; старая не стирается
    (§23 п. 9). Сумма корректировок не выводит остаток ниже нуля."""
    if not perms.can(actor, "money"):
        raise ServiceError("Корректировки делают владелец и держатели права «Выплаты и деньги»", 403, "forbidden")
    _check_key(key)
    units = _validate_units(units)
    note = fund._text(note, "Причина")
    if not note:
        raise ServiceError("Укажите причину корректировки", 422, "reason_required")
    with transaction(conn):
        rep = fund._repeat(conn, key, "SHOP_CORRECTED")
        if rep is not None:
            return {"accrual": fund._get(conn, "shop_accruals", rep["accrual"], "Начисление")}
        parent = fund._get(conn, "shop_accruals", accrual_id, "Начисление")
        if parent["kind"] != "accrual":
            raise ServiceError("Корректировать можно начисление, а не корректировку", 422, "bad_parent")
        if balance(conn, parent["user_id"]) + units < 0:
            raise ServiceError("Итог будет ниже нуля — списать нельзя", 422, "negative_balance")
        stamp = now_iso()
        cur = conn.execute("""INSERT INTO shop_accruals (user_id, kind, period_from, period_to, proposed_units,
                              units, status, proof_media, note, parent_id, batch_id, created_by, created_at)
                              VALUES (?, 'correction', ?, ?, NULL, ?, 'confirmed', NULL, ?, ?, ?, ?, ?)""",
                            (parent["user_id"], parent["period_from"], parent["period_to"], units, note,
                             accrual_id, parent["batch_id"], actor["telegram_id"], stamp))
        log_event(conn, user_id=parent["user_id"], actor_id=actor["telegram_id"], event_type="SHOP_CORRECTED",
                  key=key, new={"accrual": cur.lastrowid, "parent": accrual_id, "units": units},
                  old={"units": parent["units"]}, description=f"Корректировка начисления №{accrual_id}: {units:+d} ед.")
        fund._audit(conn, actor, "shop_corrected", "shop_accrual", accrual_id, new={"units": units}, comment=note)
    return {"accrual": fund._get(conn, "shop_accruals", accrual_id, "Начисление")}


def accruals_view(conn: sqlite3.Connection, actor: dict, limit: int = fund.LIST_LIMIT, offset: int = 0,
                  user_id: int | None = None) -> dict:
    """История начислений с корректировками (вкладка «История начислений»)."""
    if not perms.can(actor, "money"):
        raise ServiceError("Недостаточно прав", 403, "forbidden")
    lim, off = fund._page(limit, offset)
    where, params = [], []
    if user_id is not None:
        where.append("user_id = ?")
        params.append(user_id)
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM shop_accruals{sql}", params).fetchone()[0]
    names = {r["id"]: full_name(dict(r)) for r in conn.execute("SELECT * FROM users")}
    items = []
    for r in conn.execute(f"SELECT * FROM shop_accruals{sql} ORDER BY id DESC LIMIT ? OFFSET ?",
                          (*params, lim, off)):
        row = dict(r)
        row["name"] = names.get(row["user_id"])
        row["proof_media"] = json.loads(row["proof_media"]) if row["proof_media"] else []
        items.append(row)
    return {"items": items, "total": total}


# ---------------------------------------------------------------- каталог и покупка


def shop_items(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM subscriptions WHERE shop = 1 AND status = 'active' AND price_kind IN ('units','dynamic') "
        "ORDER BY id DESC")]


def _shop_view(conn: sqlite3.Connection, s: dict, user: dict) -> dict:
    t = fund_subscriptions._terms_of(conn, s)
    price = price_of(conn, s, t, user["id"])
    out = {k: s[k] for k in SHOP_FIELDS}
    out["media"] = fund_subscriptions._media_urls(s)
    out["price_units_now"] = price["units"]
    out["rate_snapshot"] = price["rate"]
    out["formula"] = price["formula"]
    out["market_price"] = s["market_price"]
    out["economy"] = economy(s, price)
    out["pay_kind_title"] = {"units": "фиксированная цена в единицах", "dynamic": "цена по вашей ставке"}[s["price_kind"]]
    out["regular_title"] = (f"разовая покупка на {s['period_days']} "
                            f"{events._plural(s['period_days'], 'день', 'дня', 'дней')}"
                            + ("" if not s["auto_renew"] else f", продлевается автоматически каждые "
                               f"{s['period_days']} {events._plural(s['period_days'], 'день', 'дня', 'дней')}"))
    return out


def catalog(conn: sqlite3.Connection, user: dict) -> dict:
    items = [_shop_view(conn, s, user) for s in shop_items(conn) if fund_subscriptions.in_audience(conn, user, s)]
    return {"items": items, "balance": balance(conn, user["id"]), "enabled": fund.enabled(conn)}


def card(conn: sqlite3.Connection, user: dict, subscription_id: int) -> dict:
    s = fund_subscriptions._get(conn, subscription_id)
    if not s["shop"] or s["price_kind"] not in ("units", "dynamic"):
        raise ServiceError("Позиция магазина не найдена", 404, "not_found")
    if s["status"] != "active" or not fund_subscriptions.in_audience(conn, user, s):
        raise ServiceError("Позиция магазина недоступна", 404, "not_found")
    out = _shop_view(conn, s, user)
    out["rules"] = shop_rules(conn, s)
    out["balance"] = balance(conn, user["id"])
    m = fund_subscriptions._member(conn, s["id"], user["id"])
    out["me"] = {"connected": bool(m and fund_subscriptions._current_period(conn, m["id"]))}
    return out


def shop_rules(conn: sqlite3.Connection, s: dict) -> list[str]:
    """Условия получения для карточки магазина — словами, без рублёвых правил подписок."""
    days = f"{s['period_days']} {events._plural(s['period_days'], 'день', 'дня', 'дней')}"
    lines = [f"Покупка за рабочие единицы, срок действия — {days}"]
    if s["description"]:
        lines.append("Условия получения — в описании позиции")
    lines.append("Продление — автоматически, пока не выключите" if s["auto_renew"]
                 else "Продление — не продлевается, покупается заново")
    lines.append("Выдача — сразу после покупки" if s["delivery"] == "auto"
                 else "Выдача — после подтверждения сотрудником команды")
    lines.append("Если единиц не хватит, продления не будет — услуга закончится, мы пришлём уведомление")
    return lines


def buy(conn: sqlite3.Connection, user: dict, subscription_id: int, key: str) -> dict:
    """Покупка за единицы: проверка баланса → списание (период с units_price) → период движка подписок
    со снимком цены. Нехватка — 409 insufficient_units, ничего не списано. Повтор ключа — та же покупка.
    Возвращает карточку позиции и id периода (для уведомлений маршрута)."""
    fund_subscriptions._require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "SHOP_PURCHASED")
        if rep is not None:
            s = fund_subscriptions._get(conn, subscription_id)
            if not s["shop"]:
                raise ServiceError("Позиция магазина не найдена", 404, "not_found")
            return {"card": card(conn, user, s["id"]), "period_id": rep.get("period")}
        s = fund_subscriptions._get(conn, subscription_id)
        if not s["shop"] or s["price_kind"] not in ("units", "dynamic") or s["status"] != "active":
            raise ServiceError("Позиция магазина не найдена", 404, "not_found")
        if not fund_subscriptions.in_audience(conn, user, s):
            raise ServiceError("Позиция магазина не для вас", 404, "not_found")
        if s["limit"] and fund_subscriptions._limit_count(conn, s["id"]) >= s["limit"]:
            raise ServiceError("Мест нет", 409, "subscription_full")
        price = price_of(conn, s, None, user["id"])
        units = price["units"]
        if not units or units <= 0:
            raise ServiceError("Цена позиции не настроена — сообщите руководителю", 409, "bad_price")
        bal = balance(conn, user["id"])
        if bal < units:
            raise ServiceError(f"Не хватает единиц: нужно {units}, на балансе {bal}", 409, "insufficient_units")
        p = _buy_period(conn, s, user, price, units, bal - units, user["telegram_id"])
        fund_subscriptions._history(conn, s["id"],
                                    f"{full_name(user)} купил в магазине за {units} ед. (период №{p['n']})",
                                    user["telegram_id"])
        fund_subscriptions._audit(conn, user["telegram_id"], "shop_purchased", "subscription_period", p["id"],
                                  new={"units": units, "rate": price["rate"], "formula": price["formula"]})
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="SHOP_PURCHASED", key=key,
                  new={"subscription": s["id"], "period": p["id"], "units": units})
    return {"card": card(conn, user, s["id"]), "period_id": p["id"]}


def _buy_period(conn: sqlite3.Connection, s: dict, user: dict, price: dict, units: int, balance_after: int,
                actor_tg: int, starts=None) -> dict:
    """Период покупки/продления за единицы: оплачен сразу (paid_by='units'), снимок цены, ставки и формулы.
    Внутри транзакции вызывающего. Обязательства в рублях нет — единицы списаны балансом."""
    m = fund_subscriptions._member(conn, s["id"], user["id"])
    now = now_iso()
    if m:
        conn.execute("UPDATE subscription_members SET status = 'active', pay_method = 'units', accepted_at = ?, "
                     "paused = 0, pause_reason = NULL, updated_at = ? WHERE id = ?", (now, now, m["id"]))
        m = fund_subscriptions._member(conn, s["id"], user["id"])
    else:
        conn.execute("""INSERT INTO subscription_members (subscription_id, user_id, status, auto_renew, pay_method,
                          accepted_at, created_at, updated_at) VALUES (?, ?, 'active', ?, 'units', ?, ?, ?)""",
                     (s["id"], user["id"], s["auto_renew"], now, now, now))
        m = fund_subscriptions._member(conn, s["id"], user["id"])
    n = (conn.execute("SELECT COALESCE(MAX(n), 0) FROM subscription_periods WHERE member_id = ?",
                      (m["id"],)).fetchone()[0]) + 1
    terms = fund_subscriptions._terms_of(conn, s)
    start = starts or svc.now_local()
    ends = start + timedelta(days=terms["period_days"])
    status = "active" if s["delivery"] == "auto" else "awaiting_activation"
    cur = conn.execute("""INSERT INTO subscription_periods (member_id, n, status, starts_at, ends_at, price,
                           fund_percent, terms_version, pay_method, units_price, rate_snapshot, formula,
                           market_price, balance_after, paid_at, paid_by, created_at, updated_at)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'units', ?, ?, ?, ?, ?, ?, 'units', ?, ?)""",
                        (m["id"], n, status, start.isoformat(timespec="seconds"), ends.isoformat(timespec="seconds"),
                         terms["price"], s["fund_percent"], s["version"], units, price["rate"], price["formula"],
                         s["market_price"], balance_after, now, now, now))
    p = fund_subscriptions._period(conn, cur.lastrowid)
    fund_subscriptions._sync_product(conn, user["id"], s["product"], f"Покупка «{s['title']}»")
    return p


def purchases(conn: sqlite3.Connection, user_id: int, limit: int = 50) -> list[dict]:
    """История покупок сотрудника: периоды с ценой в единицах — со снимком цены и формулой."""
    items = []
    for r in conn.execute("""SELECT p.*, s.title, s.delivery FROM subscription_periods p
                             JOIN subscription_members m ON m.id = p.member_id
                             JOIN subscriptions s ON s.id = m.subscription_id
                             WHERE m.user_id = ? AND p.units_price IS NOT NULL
                             ORDER BY p.id DESC LIMIT ?""", (user_id, int(limit))):
        row = dict(r)
        items.append({"period_id": row["id"], "title": row["title"], "n": row["n"], "status": row["status"],
                      "starts_at": row["starts_at"], "ends_at": row["ends_at"], "units_price": row["units_price"],
                      "rate_snapshot": row["rate_snapshot"], "formula": row["formula"],
                      "market_price": row["market_price"], "balance_after": row["balance_after"],
                      "created_at": row["created_at"]})
    return items


def my_units(conn: sqlite3.Connection, user: dict) -> dict:
    """Баланс сотрудника, его начисления/корректировки (без чужих данных и медиа) и покупки со снимками."""
    accruals = [dict(r) for r in conn.execute(
        "SELECT id, kind, units, period_from, period_to, note, parent_id, created_at FROM shop_accruals "
        "WHERE user_id = ? ORDER BY id DESC LIMIT 100", (user["id"],))]
    return {"balance": balance(conn, user["id"]), "accruals": accruals, "purchases": purchases(conn, user["id"])}
