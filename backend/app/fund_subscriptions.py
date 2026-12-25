"""Подписки (11.12, ТЗ финансовой системы §14, этап 4 фонда).

Владелец объявляет услугу с ценой за период; сотрудник соглашается в приложении — и только его согласие
создаёт период и обязательство. Оплата периода — удержанием из выплаты (обычный вычет журнала денег со ссылкой
link_kind='subscription'/link_id=период, забирает мастер выплат) либо вручную с подтверждением владельца
(система не проверяет банк). С оплаченного в фонд идёт отчисление по проценту, записанному у периода
(источник «Подписки» — значение по умолчанию для новых подписок). Условия версионируются: новая цена и условия —
только для будущих периодов; цена выросла — автопродления нет. Льготное окно первой активации (ручная оплата)
работает один раз для пары подписка+человек; при нехватке заработка — льготный период grace_days, затем unpaid.
Прекращение работы приостанавливает подключение само. Услуга с продуктом открывает/закрывает доступ к продукту
(products.access_by_system). Выдачу услуги подтверждает право subscription_delivery (очередь без денег)."""

import json
import sqlite3
import time
from datetime import datetime, timedelta

from . import app_settings, events, finance, fund, media, products
from . import permissions as perms
from . import services as svc
from .config import settings
from .db import transaction
from .services import ServiceError, _check_key, full_name, log_event, now_iso

TERM_FIELDS = ("price", "period_days", "pay_payout", "pay_manual", "payment_note", "grace_minutes", "grace_days",
               "refund_days", "refund_mode", "delivery",
               # 25.12 (ТЗ «Пешеходы» №11): цена магазина снимается версиями, как рублёвая
               "price_kind", "price_units", "market_price")
ORG_FIELDS = ("title", "description", "cover_file_id", "cover_kind", "limit", "self_subscribe", "auto_renew",
              "network_id", "audience", "product", "fund_percent", "currency",
              "shop")  # 25.12 (ТЗ «Пешеходы» №11): показывать сотрудникам в магазине
LIVE_PERIOD = ("awaiting_payment", "unpaid", "awaiting_activation", "active")
AUTO_PAUSE = "auto:not_working"
MAX_PHOTOS = 10
MAX_TITLE = 120


# ---------------------------------------------------------------- helpers


def _get(conn, subscription_id: int) -> dict:
    return fund._get(conn, "subscriptions", subscription_id, "Подписка")


def _require_write(conn, owner: bool = True) -> None:
    if not fund.enabled(conn):
        raise ServiceError("Финансовая система выключена — включите её в настройках раздела", 409,
                           "finance_disabled" if owner else "subscriptions_disabled")
    if not fund.settings(conn)["finance_mod_subscriptions"]:
        raise ServiceError("Модуль подписок выключен — включите его в настройках фонда", 409, "subscriptions_disabled")


def _dt(value: str, what: str = "Дата") -> datetime:
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ServiceError(f"{what} — дата и время в формате ISO", 422, "bad_date")
    return dt if dt.tzinfo else dt.replace(tzinfo=settings.tz)


def _flag(value, what: str) -> int:
    if isinstance(value, bool):
        return int(value)
    if value in (0, 1):
        return value
    raise ServiceError(f"{what} — да/нет", 422, "bad_flag")


def _money(value, what: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ServiceError(f"{what} — целое число рублей не меньше {minimum}", 422, "bad_amount")
    return value


def _member(conn, subscription_id: int, user_id: int) -> dict | None:
    return fund._row(conn.execute("SELECT * FROM subscription_members WHERE subscription_id = ? AND user_id = ?",
                                  (subscription_id, user_id)).fetchone())


def _period(conn, period_id: int) -> dict:
    return fund._get(conn, "subscription_periods", period_id, "Период")


def _current_period(conn, member_id: int) -> dict | None:
    """Живой период подключения (последний по номеру)."""
    return fund._row(conn.execute(
        f"SELECT * FROM subscription_periods WHERE member_id = ? AND status IN ({','.join('?' * len(LIVE_PERIOD))}) "
        "ORDER BY n DESC LIMIT 1", (member_id, *LIVE_PERIOD)).fetchone())


def _terms_row(conn, subscription_id: int, version: int) -> dict:
    row = conn.execute("SELECT * FROM subscription_terms WHERE subscription_id = ? AND version = ?",
                       (subscription_id, version)).fetchone()
    if row is None:
        raise ServiceError("Версия условий не найдена", 404, "not_found")
    return dict(row)


def _terms_of(conn, s: dict, version: int | None = None) -> dict:
    return json.loads(_terms_row(conn, s["id"], version or s["version"])["terms"])


def _snapshot(conn, subscription_id: int, version: int, values: dict, actor_tg: int) -> int:
    cur = conn.execute("INSERT INTO subscription_terms (subscription_id, version, terms, created_by, created_at) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (subscription_id, version, json.dumps({k: values[k] for k in TERM_FIELDS}, ensure_ascii=False),
                        actor_tg, now_iso()))
    return cur.lastrowid


def _history(conn, subscription_id: int, text: str, actor_tg: int = 0) -> None:
    conn.execute("INSERT INTO subscription_history (subscription_id, text, created_by, created_at) VALUES (?, ?, ?, ?)",
                 (subscription_id, text, actor_tg, now_iso()))


def _audit(conn, actor_tg: int, action: str, entity: str, entity_id, old=None, new=None, comment=None) -> None:
    fund._audit(conn, {"telegram_id": actor_tg}, action, entity, entity_id, old=old, new=new, comment=comment)


def _default_percent(conn) -> int:
    rule = fund._auto_rule(conn, "subscription")
    return rule["percent"] if rule and rule["percent"] is not None else 20


def _validate(conn, actor: dict, v: dict, creating: bool) -> dict:
    out = dict(v)
    out["title"] = fund._title(v.get("title"))
    out["price"] = _money(v.get("price"), "Цена")
    if v.get("currency", "RUB") != "RUB":
        raise ServiceError("Валюта — только рубли", 422, "bad_currency")
    out["currency"] = "RUB"
    # 25.12 (ТЗ «Пешеходы» №11): цена магазина — 'rub' как прежде, 'units' фикс в единицах,
    # 'dynamic' — единицы из рублёвой цены по личной ставке (считает shop.price_of при покупке)
    kind = v.get("price_kind") or "rub"
    if kind not in ("rub", "units", "dynamic"):
        raise ServiceError("Вид цены — рубли, фикс в единицах или по ставке сотрудника", 422, "bad_price_kind")
    out["price_kind"] = kind
    pu = v.get("price_units")
    if kind == "units":
        if isinstance(pu, bool) or not isinstance(pu, int) or not 0 < pu <= 1_000_000:
            raise ServiceError("Цена в единицах — целое число от 1", 422, "bad_price_units")
    else:
        pu = None
    out["price_units"] = pu
    mp = v.get("market_price")
    if mp is not None and (isinstance(mp, bool) or not isinstance(mp, int) or mp < 0):
        raise ServiceError("Рыночная цена — целое число рублей от 0", 422, "bad_market_price")
    out["market_price"] = mp
    out["shop"] = _flag(v.get("shop", 0), "Показывать в магазине")
    days = v.get("period_days")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
        raise ServiceError("Период — целое число дней от 1 до 365", 422, "bad_period")
    out["period_days"] = days
    limit = v.get("limit")
    out["limit"] = None if limit is None else _money(limit, "Лимит подключений")
    for k in ("self_subscribe", "auto_renew", "pay_payout", "pay_manual"):
        out[k] = _flag(v.get(k, 1 if k in ("self_subscribe", "auto_renew", "pay_payout") else 0), k)
    if not out["pay_payout"] and not out["pay_manual"]:
        raise ServiceError("Нужен хотя бы один способ оплаты", 422, "bad_pay_method")
    out["payment_note"] = fund._text(v.get("payment_note"), "Как оплатить")
    if out["pay_manual"] and not out["payment_note"]:
        raise ServiceError("Для ручной оплаты напишите, как оплатить (реквизиты, способ)", 422, "bad_pay_method")
    gm = v.get("grace_minutes", 60)
    if gm is not None:
        gm = _money(gm, "Льготное окно, минуты")
    out["grace_minutes"] = gm
    gd = v.get("grace_days", 3)
    if isinstance(gd, bool) or not isinstance(gd, int) or gd < 0:
        raise ServiceError("Льготный период — целое число дней от 0", 422, "bad_amount")
    out["grace_days"] = gd
    rd = v.get("refund_days", 0)
    if isinstance(rd, bool) or not isinstance(rd, int) or rd < 0:
        raise ServiceError("Срок возврата — целое число дней от 0", 422, "bad_amount")
    out["refund_days"] = rd
    if v.get("refund_mode", "full") not in ("full", "prorated"):
        raise ServiceError("Возврат — вся сумма или за неиспользованные дни", 422, "bad_refund_mode")
    out["refund_mode"] = v.get("refund_mode", "full")
    if v.get("delivery", "auto") not in ("auto", "manual"):
        raise ServiceError("Выдача — автоматическая или человеком", 422, "bad_delivery")
    out["delivery"] = v.get("delivery", "auto")
    product = v.get("product") or None
    if product is not None:
        if product not in ("alice", "plus"):
            raise ServiceError("Продукт — «Алиса» или «Плюс»", 422, "bad_product")
        if not products.PRODUCTS_ENABLED:
            raise ServiceError("Продукты «Работа» выключены — подписку с продуктом создать нельзя", 422,
                               "products_disabled")
    out["product"] = product
    percent = v.get("fund_percent")
    if percent is None:
        percent = _default_percent(conn)
    if isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
        raise ServiceError("Процент отчисления — целое число от 0 до 100", 422, "bad_percent")
    out["fund_percent"] = percent
    if v.get("network_id") is not None and not conn.execute(
            "SELECT 1 FROM networks WHERE id = ?", (v["network_id"],)).fetchone():
        raise ServiceError("Сеть не найдена", 422, "bad_network")
    out["audience"] = events._clean_audience(conn, actor, v.get("audience"))
    out["description_html"], out["description"] = events.clean_description(v.get("description"))
    cover = v.get("cover_file_id") or None
    out["cover_file_id"] = cover
    out["cover_kind"] = events.clean_media_kind(v.get("cover_kind")) if cover else None
    return out


def period_paid(conn, p: dict) -> int:
    """Оплаченная сумма периода: из выплаты — удержанное (_taken), вручную — вся цена после подтверждения.
    Покупка за единицы (25.12, ТЗ «Пешеходы» №11) оплачена сразу — рублёвого остатка не бывает."""
    if p["pay_method"] == "units":
        return p["price"]
    if p["pay_method"] == "manual":
        return p["price"] if p["paid_at"] else 0
    tx = finance.get(conn, p["tx_id"]) if p.get("tx_id") else None
    return finance._taken(conn, tx) if tx else 0


def period_left(conn, p: dict) -> int:
    if p["status"] == "cancelled":
        return 0
    return max(0, p["price"] - period_paid(conn, p))


def expected_total(conn) -> int:
    """Аналитика фонда: сколько ещё ожидается по подпискам — остатки неоплаченных живых периодов."""
    marks = ",".join("?" * len(LIVE_PERIOD))
    return sum(period_left(conn, dict(r)) for r in conn.execute(
        f"SELECT * FROM subscription_periods WHERE status IN ({marks})", LIVE_PERIOD))


def service_works(conn, s: dict, m: dict, p: dict | None) -> bool:
    """Услуга работает: подключение не приостановлено, подписка не закрыта, период из списка раздела 5."""
    if p is None or m["paused"] or s["status"] == "closed" or p["status"] not in LIVE_PERIOD:
        return False
    now = svc.now_local()
    if p["status"] == "active":
        return True
    if p["status"] == "awaiting_payment":
        if p["pay_method"] == "payout":
            return not p["grace_until"] or _dt(p["grace_until"]) > now
        return bool(p["grace_until"]) and _dt(p["grace_until"]) > now
    return False


def _sync_product(conn, user_id: int, product: str | None, reason: str) -> None:
    """Доступ к продукту: открыт, если есть хоть один работающий период с этим продуктом."""
    if not product or not products.PRODUCTS_ENABLED:
        return
    allow = False
    for r in conn.execute("""SELECT p.*, m.paused, s.status AS sub_status, s.product FROM subscription_periods p
                             JOIN subscription_members m ON m.id = p.member_id
                             JOIN subscriptions s ON s.id = m.subscription_id
                             WHERE m.user_id = ? AND s.product = ?""", (user_id, product)):
        row = dict(r)
        if service_works(conn, {"status": row["sub_status"]}, {"paused": row["paused"]}, row):
            allow = True
            break
    products.access_by_system(conn, user_id, product, allow, reason)


def _notify_owners(conn, notifier, text: str, s: dict) -> None:
    if notifier is not None and fund.settings(conn)["finance_mod_notify"]:
        notifier.spawn(notifier.subscription_owner_notice(text, s))


def _notify_delivery(conn, notifier, s: dict, user: dict, p: dict) -> None:
    if notifier is None:
        return
    holders = set(svc.admin_telegram_ids(conn)) | svc.granted_telegram_ids(conn, "subscription_delivery")
    for chat_id in sorted(holders):
        notifier.spawn(notifier.subscription_delivery_notice(s, user, p, chat_id))


def media_url(subscription_id: int, index: int) -> str:
    exp = (int(time.time() // 600) * 600) + media.LINK_TTL
    sig = media._sig(subscription_id, exp, f"subscription{index}")
    return f"/api/media/subscription/{subscription_id}/{index}?exp={exp}&sig={sig}"


def in_audience(conn, user: dict, s: dict) -> bool:
    if s["network_id"] and user.get("network_id") != s["network_id"]:
        return False
    ids = events.audience_ids(s)
    return not ids or user["id"] in ids


def can_view(conn, user: dict, s: dict) -> bool:
    if perms.is_owner(user):
        return True
    if _member(conn, s["id"], user["id"]):
        return True
    return (user["status"] == "approved" and user["account_state"] == "active" and not user.get("hidden_at")
            and in_audience(conn, user, s))


def rules(conn, s: dict, terms: dict | None = None) -> list[str]:
    t = terms or _terms_of(conn, s)
    period = f"{t['period_days']} {events._plural(t['period_days'], 'день', 'дня', 'дней')}"
    # 25.12 (ТЗ «Пешеходы» №11): позиция магазина — цена в единицах, рублёвых способов оплаты нет
    if s["price_kind"] == "units":
        lines = [f"{t['price_units']} ед. за {period}", "Оплата — рабочими единицами, спишутся с баланса при покупке"]
    elif s["price_kind"] == "dynamic":
        lines = [f"Цена — в рабочих единицах по вашей ставке (внутренняя цена {t['price']} ₽), срок — {period}",
                 "Оплата — рабочими единицами, спишутся с баланса при покупке"]
    else:
        lines = [f"{t['price']} ₽ за {period}"]
    pay = []
    if s["price_kind"] == "rub":  # рублёвые правила — только для обычных подписок
        if t["pay_payout"]:
            pay.append("удержанием из ближайшей выплаты")
        if t["pay_manual"]:
            pay.append(f"самостоятельно: {t['payment_note']}")
        lines.append("Оплата — " + " или ".join(pay))
    lines.append("Продление — автоматически, пока не выключите" if s["auto_renew"] else "Продление — не продлевается")
    if s["price_kind"] == "rub":
        if t["refund_days"]:
            what = "вся сумма" if t["refund_mode"] == "full" else "сумма за неиспользованные дни"
            lines.append(f"Отказ в первые {t['refund_days']} дней — вернётся {what}")
        else:
            lines.append("Отказ — без возврата оплаченного")
    lines.append("Выдача услуги — сразу после оплаты" if t["delivery"] == "auto"
                 else "Выдача услуги — после подтверждения сотрудником")
    if s["price_kind"] == "rub":
        lines.append(f"При нехватке заработка остаток удержится следующей выплатой; если оплаты не будет "
                     f"{t['grace_days']} {events._plural(t['grace_days'], 'день', 'дня', 'дней')}, "
                     f"услуга приостановится до оплаты")
    lines.append("Если вы не согласитесь, ничего не произойдёт")
    return lines


# ---------------------------------------------------------------- views


def _media_urls(s: dict) -> list[str]:
    files = json.loads(s["media"]) if s["media"] else []
    urls = [media_url(s["id"], 0)] if s["cover_file_id"] else []
    return urls + [media_url(s["id"], i + 1) for i in range(len(files))]


def stats(conn, s: dict) -> dict:
    members = working = awaiting = activation = paid_total = expected = 0
    for m in conn.execute("SELECT * FROM subscription_members WHERE subscription_id = ?", (s["id"],)):
        m = dict(m)
        if m["status"] in ("invited", "active"):
            members += 1
        p = _current_period(conn, m["id"])
        if p is None:
            continue
        if service_works(conn, s, m, p):
            working += 1
        if p["status"] == "awaiting_payment":
            awaiting += 1
        if p["status"] == "awaiting_activation":
            activation += 1
        # 25.12 (ТЗ «Пешеходы» №11): покупки за единицы рублей фонду не приносят — в рублёвую статистику не считаем
        if p["pay_method"] != "units":
            paid_total += period_paid(conn, p)
            expected += period_left(conn, p)
    return {"members": members, "working": working, "awaiting_payment": awaiting,
            "awaiting_activation": activation, "paid_total": paid_total, "expected": expected}


def _base_view(conn, s: dict) -> dict:
    return {**s, "audience": events.audience_ids(s), "media": _media_urls(s), "stats": stats(conn, s)}


def owner_list(conn, status: str | None = None, q: str | None = None, limit: int = fund.LIST_LIMIT,
               offset: int = 0) -> dict:
    lim, off = fund._page(limit, offset)
    where, params = [], []
    if status:
        where.append("status = ?")
        params.append(status)
    if q:
        where.append("title LIKE ?")
        params.append(f"%{q}%")
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM subscriptions{sql}", params).fetchone()[0]
    items = [_base_view(conn, dict(r)) for r in conn.execute(
        f"SELECT * FROM subscriptions{sql} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    return {"items": items, "total": total, "enabled": fund.enabled(conn)}


def _member_view(conn, m: dict, s: dict, employee: bool = False) -> dict:
    user = svc.get_user(conn, m["user_id"])
    p = _current_period(conn, m["id"])
    out = {**m, "name": full_name(user) if user else None,
           "display_status": "paused" if m["paused"] else m["status"]}
    if p:
        out["period"] = {**p, "paid": period_paid(conn, p), "left": period_left(conn, p)}
        if employee:
            out["period"].pop("fund_percent", None)  # процент отчисления — только владельцу
    else:
        out["period"] = None
    return out


def owner_card(conn, subscription_id: int) -> dict:
    s = _get(conn, subscription_id)
    versions = [{"version": r["version"], "created_at": r["created_at"], "created_by": r["created_by"],
                 "terms": json.loads(r["terms"])}
                for r in conn.execute("SELECT * FROM subscription_terms WHERE subscription_id = ? ORDER BY version",
                                      (subscription_id,))]
    members = [_member_view(conn, dict(r), s) for r in conn.execute(
        "SELECT * FROM subscription_members WHERE subscription_id = ? ORDER BY id", (subscription_id,))]
    history = [dict(r) for r in conn.execute(
        "SELECT * FROM subscription_history WHERE subscription_id = ? ORDER BY id", (subscription_id,))]
    return {**_base_view(conn, s), "terms": _terms_of(conn, s), "versions": versions,
            "members": members, "history": history}


def _employee_view(conn, s: dict) -> dict:
    out = {k: s[k] for k in ("id", "status", "title", "description", "description_html", "cover_kind", "price",
                             "currency", "period_days", "limit", "self_subscribe", "auto_renew", "pay_payout",
                             "pay_manual", "payment_note", "grace_minutes", "grace_days", "refund_days",
                             "refund_mode", "delivery", "version", "created_at", "closed_at",
                             "price_kind", "price_units", "market_price")}  # 25.12: цена магазина
    out["media"] = _media_urls(s)
    return out


def my_list(conn, user: dict) -> dict:
    items = []
    for r in conn.execute("SELECT * FROM subscriptions ORDER BY id DESC"):
        s = dict(r)
        m = _member(conn, s["id"], user["id"])
        visible = (s["status"] in ("active", "paused") and in_audience(conn, user, s)) or m is not None
        if not visible:
            continue
        items.append({**_employee_view(conn, s), "me": _member_view(conn, m, s, employee=True) if m else None})
    return {"items": items, "enabled": fund.enabled(conn)}


def my_card(conn, user: dict, subscription_id: int) -> dict:
    s = _get(conn, subscription_id)
    if not can_view(conn, user, s):
        raise ServiceError("Подписка не найдена", 404, "not_found")
    m = _member(conn, subscription_id, user["id"])
    out = _employee_view(conn, s)
    out["terms"] = _terms_of(conn, s)
    out["rules"] = rules(conn, s)
    out["me"] = _member_view(conn, m, s, employee=True) if m else None
    out["can"] = _can(conn, user, s, m)
    return out


def _can(conn, user: dict, s: dict, m: dict | None) -> dict:
    p = _current_period(conn, m["id"]) if m else None
    subscribe, why = True, None
    if s["status"] != "active":
        subscribe, why = False, "Подписка недоступна"
    elif not s["self_subscribe"]:
        subscribe, why = False, "Подключение только по приглашению"
    elif not in_audience(conn, user, s):
        subscribe, why = False, "Подписка не для вас"
    elif m and m["status"] == "invited":
        subscribe, why = False, "У вас приглашение — примите его"
    elif p is not None:
        subscribe, why = False, "Вы уже подключены"
    elif s["limit"] and _limit_count(conn, s["id"]) >= s["limit"]:
        subscribe, why = False, "Мест нет"
    accept = bool(m and m["status"] == "invited")
    cancel = bool(p is not None)
    mark_paid = bool(p and p["pay_method"] == "manual" and p["status"] in ("awaiting_payment", "unpaid"))
    auto_renew = bool(m and m["status"] == "active")
    return {"subscribe": subscribe, "subscribe_why": why, "accept": accept,
            "accept_why": None if accept else "Нет приглашения", "cancel": cancel,
            "cancel_why": None if cancel else "Нет текущего периода", "mark_paid": mark_paid,
            "mark_paid_why": None if mark_paid else "Нет периода с ручной оплатой", "auto_renew": auto_renew,
            "auto_renew_why": None if auto_renew else "Вы не подключены"}


def _limit_count(conn, subscription_id: int) -> int:
    """Лимит: подключения с живым периодом и приглашённые, кто ещё не ответил."""
    return conn.execute("""SELECT COUNT(*) FROM subscription_members m WHERE m.subscription_id = ? AND
                           (m.status = 'invited' OR (m.status = 'active' AND EXISTS
                           (SELECT 1 FROM subscription_periods p WHERE p.member_id = m.id
                            AND p.status IN ('awaiting_payment','unpaid','awaiting_activation','active'))))""",
                        (subscription_id,)).fetchone()[0]


# ---------------------------------------------------------------- period machinery


def _create_period(conn, s: dict, m: dict, pay_method: str, actor_tg: int, window: bool = False,
                   starts: datetime | None = None) -> dict:
    now = starts or svc.now_local()
    n = (conn.execute("SELECT COALESCE(MAX(n), 0) FROM subscription_periods WHERE member_id = ?",
                      (m["id"],)).fetchone()[0]) + 1
    terms = _terms_of(conn, s)
    ends = now + timedelta(days=terms["period_days"])
    cur = conn.execute("""INSERT INTO subscription_periods (member_id, n, status, starts_at, ends_at, price,
                             fund_percent, terms_version, pay_method, created_at, updated_at)
                          VALUES (?, ?, 'awaiting_payment', ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (m["id"], n, now.isoformat(timespec="seconds"), ends.isoformat(timespec="seconds"),
                        terms["price"], s["fund_percent"], s["version"], pay_method, now_iso(), now_iso()))
    pid = cur.lastrowid
    if pay_method == "payout":
        user = svc.get_user(conn, m["user_id"])
        tx = finance.record(conn, user_id=m["user_id"], type="deduction", amount=terms["price"],
                            reason=f"Оплата подписки «{s['title']}»: {now:%d.%m} – {ends:%d.%m}",
                            actor_tg=user["telegram_id"], link_kind="subscription", link_id=pid)
        conn.execute("UPDATE subscription_periods SET tx_id = ? WHERE id = ?", (tx["id"], pid))
    elif window and not m["window_used"] and terms["grace_minutes"]:
        until = now + timedelta(minutes=terms["grace_minutes"])
        conn.execute("UPDATE subscription_periods SET grace_until = ? WHERE id = ?",
                     (until.isoformat(timespec="seconds"), pid))
        conn.execute("UPDATE subscription_members SET window_used = 1, updated_at = ? WHERE id = ?",
                     (now_iso(), m["id"]))
        _history(conn, s["id"], f"Льготное окно открыто до {until:%d.%m %H:%M} (подключение №{m['id']})", actor_tg)
    _history(conn, s["id"], f"Период №{n} подключения №{m['id']} создан ({terms['price']} ₽, {pay_method})", actor_tg)
    _audit(conn, actor_tg, "subscription_period_created", "subscription_period", pid,
           new={"price": terms["price"], "pay_method": pay_method, "n": n})
    p = _period(conn, pid)
    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
    return p


def _activate_paid(conn, s: dict, m: dict, p: dict, by: str, actor_tg: int) -> dict:
    """Период оплачен: active при автовыдаче, awaiting_activation при ручной; закончился — completed."""
    now = svc.now_local()
    status = "completed" if _dt(p["ends_at"]) <= now else ("active" if s["delivery"] == "auto" else "awaiting_activation")
    conn.execute("UPDATE subscription_periods SET status = ?, paid_at = ?, paid_by = ?, grace_until = NULL, "
                 "updated_at = ? WHERE id = ?", (status, now_iso(), by, now_iso(), p["id"]))
    p = _period(conn, p["id"])
    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
    return p


def _refund_amount(conn, terms: dict, p: dict, paid: int) -> int:
    if not terms["refund_days"] or paid <= 0:
        return 0
    starts = _dt(p["starts_at"])
    now = svc.now_local()
    if now > starts + timedelta(days=terms["refund_days"]):
        return 0
    if terms["refund_mode"] == "full":
        return paid
    used = max(0, (now - starts).days)
    unused = max(0, terms["period_days"] - used)
    return paid * unused // terms["period_days"]


def _refund(conn, s: dict, m: dict, p: dict, amount: int, actor_tg: int, reason: str) -> int:
    """Возврат — бонусом следующей выплатой; у периода с обязательством — со ссылкой на него."""
    if amount <= 0:
        return 0
    finance.record(conn, user_id=m["user_id"], type="bonus", amount=amount,
                   reason=f"Возврат оплаты подписки «{s['title']}»", actor_tg=actor_tg,
                   linked_tx_id=p["tx_id"])
    conn.execute("UPDATE subscription_periods SET refunded = refunded + ?, updated_at = ? WHERE id = ?",
                 (amount, now_iso(), p["id"]))
    return amount


def _cancel_period(conn, s: dict, m: dict, p: dict, actor_tg: int, reason: str, refund: bool) -> int:
    terms = _terms_of(conn, s, p["terms_version"])
    paid = period_paid(conn, p)
    # 25.12 (ТЗ «Пешеходы» №11): покупка за единицы рублей не возвращается — возврат единиц делает
    # владелец корректировкой баланса (shop.correct), след сохраняется
    amount = 0 if p["pay_method"] == "units" else (_refund_amount(conn, terms, p, paid) if refund else 0)
    _refund(conn, s, m, p, amount, actor_tg, reason)
    if p["tx_id"]:
        tx = finance.get(conn, p["tx_id"])
        if tx and tx["status"] == "active":
            finance.release(conn, tx["id"], actor_tg=actor_tg, reason=reason)
    conn.execute("UPDATE subscription_periods SET status = 'cancelled', closed_at = ?, close_reason = ?, "
                 "updated_at = ? WHERE id = ?", (now_iso(), reason, now_iso(), p["id"]))
    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
    return amount


def _complete_period(conn, s: dict, m: dict, p: dict, reason: str) -> None:
    conn.execute("UPDATE subscription_periods SET status = 'completed', closed_at = ?, close_reason = ?, "
                 "updated_at = ? WHERE id = ?", (now_iso(), reason, now_iso(), p["id"]))
    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")


# ---------------------------------------------------------------- owner actions


def create(conn, actor: dict, data: dict, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_CREATED")
        if rep is not None:
            return owner_card(conn, rep["subscription"])
        defaults = {"currency": "RUB", "limit": None, "self_subscribe": 1, "auto_renew": 1, "pay_payout": 1,
                    "pay_manual": 0, "payment_note": None, "grace_minutes": 60, "grace_days": 3, "refund_days": 0,
                    "refund_mode": "full", "delivery": "auto", "product": None, "fund_percent": None,
                    "network_id": None, "audience": None, "cover_file_id": None, "cover_kind": None,
                    "description": None, "price_kind": "rub", "price_units": None, "market_price": None,
                    "shop": 0}
        v = _validate(conn, actor, {**defaults, **data}, creating=True)
        stamp = now_iso()
        cols = ("status, title, description, description_html, cover_file_id, cover_kind, media, price, currency, "
                'period_days, "limit", self_subscribe, auto_renew, pay_payout, pay_manual, payment_note, '
                "grace_minutes, grace_days, refund_days, refund_mode, delivery, product, fund_percent, network_id, "
                "audience, version, created_by, created_at, updated_at, price_kind, price_units, market_price, shop")
        cur = conn.execute(f"""INSERT INTO subscriptions ({cols}) VALUES ('active', ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?,
                               ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)""",
                           (v["title"], v["description"], v["description_html"], v["cover_file_id"], v["cover_kind"],
                            v["price"], v["currency"], v["period_days"], v["limit"], v["self_subscribe"],
                            v["auto_renew"], v["pay_payout"], v["pay_manual"], v["payment_note"], v["grace_minutes"],
                            v["grace_days"], v["refund_days"], v["refund_mode"], v["delivery"], v["product"],
                            v["fund_percent"], v["network_id"],
                            json.dumps(v["audience"]) if v["audience"] else None,
                            actor["telegram_id"], stamp, stamp,
                            v["price_kind"], v["price_units"], v["market_price"], v["shop"]))
        sid = cur.lastrowid
        _snapshot(conn, sid, 1, v, actor["telegram_id"])
        _history(conn, sid, "Подписка создана", actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_created", "subscription", sid, new={"title": v["title"]})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_CREATED",
                  key=key, new={"subscription": sid})
    return owner_card(conn, sid)


def patch(conn, actor: dict, subscription_id: int, data: dict, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_PATCHED")
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        if s["status"] == "closed":
            raise ServiceError("Закрытая подписка не меняется", 409, "bad_status")
        terms = _terms_of(conn, s)
        # 25.12 (ТЗ «Пешеходы» №11): в версиях, снятых до магазина, новых полей нет — дополняем текущими
        # колонками, чтобы сравнение с ними не ломало старые подписки
        for k in ("price_kind", "price_units", "market_price"):
            terms.setdefault(k, s[k])
        candidate = {**s, **terms, **data}
        candidate["audience"] = data.get("audience", events.audience_ids(s))
        v = _validate(conn, actor, candidate, creating=False)
        term_changes = {k: v[k] for k in TERM_FIELDS if v[k] != terms[k]}
        org_changes = {}
        for k in ORG_FIELDS:
            if k not in data:
                continue
            new = v[k]
            if k == "audience":
                new_raw = json.dumps(new, ensure_ascii=False) if new else None
                if new_raw != s[k]:
                    org_changes[k] = new
            elif new != s[k]:
                org_changes[k] = new
        if "description" in org_changes:
            org_changes["description_html"] = v["description_html"]
        if not term_changes and not org_changes:
            raise ServiceError("Нечего менять", 422, "nothing")
        version = s["version"]
        if term_changes:
            version += 1
            _snapshot(conn, subscription_id, version, v, actor["telegram_id"])
            _history(conn, subscription_id, f"Условия изменены — версия {version} (только для будущих периодов)",
                     actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "subscription_terms", "subscription", subscription_id,
                   old={k: terms[k] for k in term_changes}, new={k: v[k] for k in term_changes})
            tset = ", ".join(f'"{k}" = ?' for k in TERM_FIELDS)
            conn.execute(f"UPDATE subscriptions SET {tset}, version = ?, updated_at = ? WHERE id = ?",
                         (*[v[k] for k in TERM_FIELDS], version, now_iso(), subscription_id))
        if org_changes:
            stored = dict(org_changes)
            if "audience" in stored:
                stored["audience"] = json.dumps(stored["audience"]) if stored["audience"] else None
            sets = ", ".join(f'"{k}" = ?' for k in stored)
            conn.execute(f"UPDATE subscriptions SET {sets}, updated_at = ? WHERE id = ?",
                         (*stored.values(), now_iso(), subscription_id))
            _audit(conn, actor["telegram_id"], "subscription_updated", "subscription", subscription_id,
                   old={k: s[k] for k in org_changes}, new=org_changes)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_PATCHED",
                  key=key, new={"subscription": subscription_id, "version": version})
    return owner_card(conn, subscription_id)


def set_status(conn, actor: dict, subscription_id: int, action: str, key: str, reason: str | None = None) -> dict:
    _require_write(conn)
    _check_key(key)
    event = {"pause": "FUND_SUBSCRIPTION_PAUSED", "resume": "FUND_SUBSCRIPTION_RESUMED",
             "close": "FUND_SUBSCRIPTION_CLOSED"}[action]
    with transaction(conn):
        rep = fund._repeat(conn, key, event)
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        if action == "pause" and s["status"] == "active":
            conn.execute("UPDATE subscriptions SET status = 'paused', updated_at = ? WHERE id = ?",
                         (now_iso(), subscription_id))
            _history(conn, subscription_id, "Пауза: новых подключений и продлений нет, текущие периоды идут",
                     actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "subscription_paused", "subscription", subscription_id)
        elif action == "resume" and s["status"] == "paused":
            conn.execute("UPDATE subscriptions SET status = 'active', updated_at = ? WHERE id = ?",
                         (now_iso(), subscription_id))
            _history(conn, subscription_id, "Возобновлена", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "subscription_resumed", "subscription", subscription_id)
        elif action == "close" and s["status"] in ("active", "paused"):
            reason = fund._reason(reason)
            conn.execute("UPDATE subscriptions SET status = 'closed', closed_at = ?, close_reason = ?, "
                         "updated_at = ? WHERE id = ?", (now_iso(), reason, now_iso(), subscription_id))
            s = _get(conn, subscription_id)
            for m in [dict(r) for r in conn.execute(
                    "SELECT * FROM subscription_members WHERE subscription_id = ? AND status = 'active'",
                    (subscription_id,))]:
                p = _current_period(conn, m["id"])
                if p:
                    refunded = _cancel_period(conn, s, m, p, actor["telegram_id"], f"Подписка закрыта: {reason}", True)
                    _history(conn, subscription_id, f"Период №{p['n']} подключения №{m['id']} отменён" +
                             (f", возвращено {refunded} ₽" if refunded else ""), actor["telegram_id"])
            _history(conn, subscription_id, f"Подписка закрыта: {reason}", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "subscription_closed", "subscription", subscription_id, comment=reason)
        else:
            raise ServiceError("Невозможный переход статуса", 409, "bad_status")
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type=event, key=key,
                  new={"subscription": subscription_id})
    return owner_card(conn, subscription_id)


def invite(conn, actor: dict, subscription_id: int, user_id: int, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_INVITED")
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        if s["status"] != "active":
            raise ServiceError("Подписка не принимает подключений", 409, "subscription_closed")
        # 25.12 (ТЗ «Пешеходы» №11): позиция магазина не приглашением — сотрудник покупает её сам
        if s["price_kind"] != "rub":
            raise ServiceError("Позицию магазина не приглашают — сотрудник покупает её сам за единицы",
                               409, "shop_item")
        user = svc.get_user(conn, user_id)
        if user is None or user["status"] != "approved" or user["account_state"] == "blocked" or user["hidden_at"]:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        m = _member(conn, subscription_id, user_id)
        if m and m["status"] in ("invited", "active") and (m["status"] == "invited" or _current_period(conn, m["id"])):
            raise ServiceError("Человек уже подключён или приглашён", 409, "already_subscribed")
        if s["limit"] and _limit_count(conn, subscription_id) >= s["limit"]:
            raise ServiceError("Мест нет", 409, "subscription_full")
        if m:
            conn.execute("UPDATE subscription_members SET status = 'invited', invited_at = ?, paused = 0, "
                         "pause_reason = NULL, updated_at = ? WHERE id = ?", (now_iso(), now_iso(), m["id"]))
        else:
            conn.execute("""INSERT INTO subscription_members (subscription_id, user_id, status, auto_renew,
                               pay_method, invited_at, created_at, updated_at) VALUES (?, ?, 'invited', ?, ?, ?, ?, ?)""",
                         (subscription_id, user_id, s["auto_renew"], "payout" if s["pay_payout"] else "manual",
                          now_iso(), now_iso(), now_iso()))
        _history(conn, subscription_id, f"Приглашён {full_name(user)}", actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_member_invited", "subscription_member", user_id,
               new={"subscription": subscription_id})
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_INVITED",
                  key=key, new={"subscription": subscription_id, "user": user_id})
    return owner_card(conn, subscription_id)


def member_pause(conn, actor: dict, subscription_id: int, member_id: int, pause: bool, key: str,
                 reason: str | None = None) -> dict:
    _require_write(conn)
    _check_key(key)
    event = "FUND_SUBSCRIPTION_MEMBER_PAUSED" if pause else "FUND_SUBSCRIPTION_MEMBER_RESUMED"
    with transaction(conn):
        rep = fund._repeat(conn, key, event)
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        m = fund._get(conn, "subscription_members", member_id, "Подключение")
        if m["subscription_id"] != subscription_id:
            raise ServiceError("Подключение не найдено", 404, "not_found")
        if bool(m["paused"]) == pause:
            raise ServiceError("Невозможный переход статуса", 409, "bad_status")
        conn.execute("UPDATE subscription_members SET paused = ?, pause_reason = ?, updated_at = ? WHERE id = ?",
                     (int(pause), (reason or "owner") if pause else None, now_iso(), member_id))
        _history(conn, subscription_id, f"Подключение №{member_id} " + ("приостановлено" if pause else "возобновлено") +
                 (f": {reason}" if pause and reason else ""), actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_member_paused" if pause else "subscription_member_resumed",
               "subscription_member", member_id, comment=reason)
        _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
        log_event(conn, user_id=m["user_id"], actor_id=actor["telegram_id"], event_type=event, key=key,
                  new={"subscription": subscription_id, "member": member_id})
    return owner_card(conn, subscription_id)


def disconnect(conn, actor: dict, subscription_id: int, member_id: int, reason: str, refund: bool, key: str) -> dict:
    _require_write(conn)
    reason = fund._reason(reason)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_MEMBER_DISCONNECTED")
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        m = fund._get(conn, "subscription_members", member_id, "Подключение")
        if m["subscription_id"] != subscription_id:
            raise ServiceError("Подключение не найдено", 404, "not_found")
        p = _current_period(conn, m["id"])
        refunded = 0
        if p:
            refunded = _cancel_period(conn, s, m, p, actor["telegram_id"], f"Отключён владельцем: {reason}", refund)
        conn.execute("UPDATE subscription_members SET status = 'disconnected', paused = 0, pause_reason = NULL, "
                     "updated_at = ? WHERE id = ?", (now_iso(), member_id))
        _history(conn, subscription_id, f"Подключение №{member_id} отключено: {reason}" +
                 (f", возвращено {refunded} ₽" if refunded else ""), actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_member_disconnected", "subscription_member", member_id,
               comment=reason, new={"refunded": refunded})
        log_event(conn, user_id=m["user_id"], actor_id=actor["telegram_id"],
                  event_type="FUND_SUBSCRIPTION_MEMBER_DISCONNECTED", key=key,
                  new={"subscription": subscription_id, "member": member_id})
    return owner_card(conn, subscription_id)


def confirm_payment(conn, actor: dict, period_id: int, key: str) -> dict:
    """«Оплата получена» — только подтверждение владельца считается оплатой вручную (ТЗ: система не проверяет банк)."""
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_PERIOD_PAID")
        if rep is not None:
            return owner_card(conn, rep["subscription"])
        p = _period(conn, period_id)
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        if p["pay_method"] != "manual" or p["status"] not in ("awaiting_payment", "unpaid"):
            raise ServiceError("Этот период не ждёт ручной оплаты", 409, "bad_status")
        now = svc.now_local()
        window_live = p["grace_until"] and _dt(p["grace_until"]) > now
        if not window_live:
            # окно кончилось (или его не было) — период начинается с момента подтверждения
            ends = now + timedelta(days=_terms_of(conn, s, p["terms_version"])["period_days"])
            conn.execute("UPDATE subscription_periods SET starts_at = ?, ends_at = ? WHERE id = ?",
                         (now.isoformat(timespec="seconds"), ends.isoformat(timespec="seconds"), period_id))
            p = _period(conn, period_id)
        if p["grace_until"]:
            _history(conn, s["id"], f"Льготное окно периода №{p['n']} закрыто оплатой", actor["telegram_id"])
        p = _activate_paid(conn, s, m, p, "manual", actor["telegram_id"])
        _history(conn, s["id"], f"Оплата периода №{p['n']} подтверждена владельцем ({p['price']} ₽)",
                 actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_period_paid", "subscription_period", period_id,
               new={"paid_by": "manual", "price": p["price"]})
        log_event(conn, user_id=m["user_id"], actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_PERIOD_PAID",
                  key=key, new={"period": period_id, "subscription": s["id"]})
    return owner_card(conn, s["id"])


def refund_period(conn, actor: dict, period_id: int, amount: int, reason: str, key: str) -> dict:
    """Возврат без отказа: сумма не больше оплаченного минус возвращённого, комментарий обязателен."""
    _require_write(conn)
    amount = _money(amount, "Сумма возврата")
    reason = fund._reason(reason)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_PERIOD_REFUNDED")
        if rep is not None:
            return owner_card(conn, rep["subscription"])
        p = _period(conn, period_id)
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        paid = period_paid(conn, p)
        if amount > paid - p["refunded"]:
            raise ServiceError("Возврат больше оплаченного минус возвращённого", 422, "too_much")
        _refund(conn, s, m, p, amount, actor["telegram_id"], reason)
        _history(conn, s["id"], f"Возврат {amount} ₽ по периоду №{p['n']}: {reason}", actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_period_refunded", "subscription_period", period_id,
               new={"amount": amount}, comment=reason)
        log_event(conn, user_id=m["user_id"], actor_id=actor["telegram_id"],
                  event_type="FUND_SUBSCRIPTION_PERIOD_REFUNDED", key=key,
                  new={"period": period_id, "amount": amount, "subscription": s["id"]})
    return owner_card(conn, s["id"])


def activate(conn, actor: dict, period_id: int, key: str) -> dict:
    """Подтверждение выдачи услуги (право subscription_delivery; у владельца — тоже)."""
    if not perms.can(actor, "subscription_delivery"):
        raise ServiceError("Выдачу услуги подтверждают владелец, администраторы и держатели тумблера «Выдача подписок»",
                           403, "forbidden")
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_PERIOD_ACTIVATED")
        if rep is not None:
            return {"period": _period(conn, rep["period"])}
        p = _period(conn, period_id)
        if p["status"] != "awaiting_activation":
            raise ServiceError("Период не ждёт выдачи", 409, "bad_status")
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        conn.execute("UPDATE subscription_periods SET status = 'active', activated_at = ?, activated_by = ?, "
                     "updated_at = ? WHERE id = ?", (now_iso(), actor["telegram_id"], now_iso(), period_id))
        _history(conn, s["id"], f"Услуга по периоду №{p['n']} выдана", actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "subscription_period_activated", "subscription_period", period_id)
        _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
        log_event(conn, user_id=m["user_id"], actor_id=actor["telegram_id"],
                  event_type="FUND_SUBSCRIPTION_PERIOD_ACTIVATED", key=key, new={"period": period_id})
    return {"period": _period(conn, period_id)}


def delivery_queue(conn) -> dict:
    """Очередь выдачи: только имя человека, название услуги и срок периода — без денег."""
    items = []
    for r in conn.execute("""SELECT p.id, p.n, p.starts_at, p.ends_at, m.user_id, s.title FROM subscription_periods p
                             JOIN subscription_members m ON m.id = p.member_id
                             JOIN subscriptions s ON s.id = m.subscription_id
                             WHERE p.status = 'awaiting_activation' ORDER BY p.id"""):
        user = svc.get_user(conn, r["user_id"])
        items.append({"period_id": r["id"], "n": r["n"], "starts_at": r["starts_at"], "ends_at": r["ends_at"],
                      "user_id": r["user_id"], "name": full_name(user) if user else None,
                      "subscription_title": r["title"]})
    return {"items": items}


def add_media(conn, actor: dict, subscription_id: int, file_id: str, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_MEDIA_ADDED")
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        if s["status"] == "closed":
            raise ServiceError("Закрытая подписка не меняется", 409, "bad_status")
        files = json.loads(s["media"]) if s["media"] else []
        if len(files) >= MAX_PHOTOS:
            raise ServiceError(f"Не больше {MAX_PHOTOS} фотографий", 422, "too_many")
        files.append(file_id)
        conn.execute("UPDATE subscriptions SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), subscription_id))
        _audit(conn, actor["telegram_id"], "subscription_media_added", "subscription", subscription_id,
               new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_MEDIA_ADDED",
                  key=key, new={"subscription": subscription_id, "index": len(files)})
    return owner_card(conn, subscription_id)


def remove_media(conn, actor: dict, subscription_id: int, index: int, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_MEDIA_REMOVED")
        if rep is not None:
            return owner_card(conn, subscription_id)
        s = _get(conn, subscription_id)
        if s["status"] == "closed":
            raise ServiceError("Закрытая подписка не меняется", 409, "bad_status")
        files = json.loads(s["media"]) if s["media"] else []
        if not 1 <= index <= len(files):
            raise ServiceError("Фото не найдено", 404, "not_found")
        files.pop(index - 1)
        conn.execute("UPDATE subscriptions SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), subscription_id))
        _audit(conn, actor["telegram_id"], "subscription_media_removed", "subscription", subscription_id,
               new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBSCRIPTION_MEDIA_REMOVED",
                  key=key, new={"subscription": subscription_id, "removed": index})
    return owner_card(conn, subscription_id)


def ensure_media(conn, subscription_id: int) -> dict:
    _require_write(conn)
    s = _get(conn, subscription_id)
    if s["status"] == "closed":
        raise ServiceError("Закрытая подписка не меняется", 409, "bad_status")
    return s


# ---------------------------------------------------------------- employee actions


def _subscribe(conn, user: dict, s: dict, pay_method: str | None, actor_tg: int, invited: bool = False) -> dict:
    """Общая часть согласия: подключение и первый/следующий период. Внутри транзакции вызывающего."""
    if pay_method is None:
        pay_method = "payout" if s["pay_payout"] else "manual"
    if pay_method not in ("payout", "manual") or not s[f"pay_{pay_method}"]:
        raise ServiceError("Этот способ оплаты недоступен", 422, "bad_pay_method")
    m = _member(conn, s["id"], user["id"])
    now = now_iso()
    if m:
        conn.execute("UPDATE subscription_members SET status = 'active', pay_method = ?, accepted_at = ?, "
                     "paused = 0, pause_reason = NULL, updated_at = ? WHERE id = ?",
                     (pay_method, now, now, m["id"]))
        m = _member(conn, s["id"], user["id"])
    else:
        conn.execute("""INSERT INTO subscription_members (subscription_id, user_id, status, auto_renew, pay_method,
                           accepted_at, created_at, updated_at) VALUES (?, ?, 'active', ?, ?, ?, ?, ?)""",
                     (s["id"], user["id"], s["auto_renew"], pay_method, now, now, now))
        m = _member(conn, s["id"], user["id"])
    p = _create_period(conn, s, m, pay_method, actor_tg, window=(pay_method == "manual"))
    _history(conn, s["id"], f"{full_name(user)} подключился ({p['price']} ₽, {pay_method})", actor_tg)
    _audit(conn, actor_tg, "subscription_member_joined", "subscription_member", m["id"],
           new={"subscription": s["id"], "pay_method": pay_method})
    return p


def subscribe(conn, user: dict, subscription_id: int, pay_method: str | None, version: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_JOINED")
        if rep is not None:
            return my_card(conn, user, subscription_id)
        s = _get(conn, subscription_id)
        if not can_view(conn, user, s) or not in_audience(conn, user, s):
            raise ServiceError("Подписка не найдена", 404, "not_found")
        if s["status"] != "active":
            raise ServiceError("Подписка не принимает подключений", 409, "subscription_closed")
        # 25.12 (ТЗ «Пешеходы» №11): позиция магазина покупается за единицы через /api/shop, не согласием
        if s["price_kind"] != "rub":
            raise ServiceError("Эта позиция покупается в магазине за рабочие единицы", 409, "shop_item")
        if not s["self_subscribe"]:
            raise ServiceError("Подключение только по приглашению владельца", 409, "bad_status")
        m = _member(conn, subscription_id, user["id"])
        if m and m["status"] == "invited":
            raise ServiceError("У вас приглашение — примите его", 409, "already_subscribed")
        if m and _current_period(conn, m["id"]):
            raise ServiceError("Вы уже подключены", 409, "already_subscribed")
        if s["limit"] and _limit_count(conn, subscription_id) >= s["limit"]:
            raise ServiceError("Мест нет", 409, "subscription_full")
        if version != s["version"]:
            raise ServiceError("Условия изменились — прочитайте новые", 409, "terms_changed")
        p = _subscribe(conn, user, s, pay_method, user["telegram_id"])
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_SUBSCRIPTION_JOINED",
                  key=key, new={"subscription": subscription_id, "period": p["id"]})
    return my_card(conn, user, subscription_id)


def accept(conn, user: dict, member_id: int, pay_method: str | None, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_JOINED")
        if rep is not None:
            m = fund._get(conn, "subscription_members", member_id, "Подключение")
            return my_card(conn, user, m["subscription_id"])
        m = fund._get(conn, "subscription_members", member_id, "Подключение")
        if m["user_id"] != user["id"] or m["status"] != "invited":
            raise ServiceError("Приглашение не найдено", 404, "not_found")
        s = _get(conn, m["subscription_id"])
        if s["status"] != "active":
            raise ServiceError("Подписка не принимает подключений", 409, "subscription_closed")
        if s["limit"] and _limit_count(conn, s["id"]) >= s["limit"]:
            raise ServiceError("Мест нет", 409, "subscription_full")
        p = _subscribe(conn, user, s, pay_method, user["telegram_id"], invited=True)
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_SUBSCRIPTION_JOINED",
                  key=key, new={"subscription": s["id"], "period": p["id"]})
    return my_card(conn, user, s["id"])


def decline(conn, user: dict, member_id: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_DECLINED")
        if rep is not None:
            m = fund._get(conn, "subscription_members", member_id, "Подключение")
            return my_card(conn, user, m["subscription_id"])
        m = fund._get(conn, "subscription_members", member_id, "Подключение")
        if m["user_id"] != user["id"] or m["status"] != "invited":
            raise ServiceError("Приглашение не найдено", 404, "not_found")
        conn.execute("UPDATE subscription_members SET status = 'declined', updated_at = ? WHERE id = ?",
                     (now_iso(), member_id))
        _history(conn, m["subscription_id"], f"{full_name(user)} отклонил приглашение", user["telegram_id"])
        _audit(conn, user["telegram_id"], "subscription_member_declined", "subscription_member", member_id)
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_SUBSCRIPTION_DECLINED",
                  key=key, new={"subscription": m["subscription_id"]})
    return my_card(conn, user, m["subscription_id"])


def set_auto_renew(conn, user: dict, member_id: int, on: bool, key: str) -> dict:
    _require_write(conn, owner=False)
    if not isinstance(on, bool):
        raise ServiceError("Ожидается да/нет", 422, "bad_flag")
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_AUTO_RENEW")
        if rep is not None:
            m = fund._get(conn, "subscription_members", member_id, "Подключение")
            return my_card(conn, user, m["subscription_id"])
        m = fund._get(conn, "subscription_members", member_id, "Подключение")
        if m["user_id"] != user["id"] or m["status"] != "active":
            raise ServiceError("Подключение не найдено", 404, "not_found")
        conn.execute("UPDATE subscription_members SET auto_renew = ?, updated_at = ? WHERE id = ?",
                     (int(on), now_iso(), member_id))
        _history(conn, m["subscription_id"], f"{full_name(user)} " +
                 ("включил автопродление" if on else "выключил автопродление"), user["telegram_id"])
        _audit(conn, user["telegram_id"], "subscription_auto_renew", "subscription_member", member_id,
               new={"auto_renew": int(on)})
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_SUBSCRIPTION_AUTO_RENEW",
                  key=key, new={"subscription": m["subscription_id"], "on": on})
    return my_card(conn, user, m["subscription_id"])


def mark_paid(conn, user: dict, period_id: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_CLAIMED")
        if rep is not None:
            p = _period(conn, period_id)
            m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
            return my_card(conn, user, m["subscription_id"])
        p = _period(conn, period_id)
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        if m["user_id"] != user["id"]:
            raise ServiceError("Период не найден", 404, "not_found")
        if p["pay_method"] != "manual" or p["status"] not in ("awaiting_payment", "unpaid"):
            raise ServiceError("Этот период не ждёт ручной оплаты", 409, "bad_status")
        conn.execute("UPDATE subscription_periods SET claimed_paid_at = ?, updated_at = ? WHERE id = ?",
                     (now_iso(), now_iso(), period_id))
        _history(conn, m["subscription_id"], f"{full_name(user)} сообщил об оплате периода №{p['n']}",
                 user["telegram_id"])
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_SUBSCRIPTION_CLAIMED",
                  key=key, new={"period": period_id})
    return my_card(conn, user, m["subscription_id"])


def cancel_period(conn, user: dict, period_id: int, key: str) -> dict:
    """Отказ сотрудника от текущего периода: возврат по условиям его версии."""
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_SUBSCRIPTION_PERIOD_CANCELLED")
        if rep is not None:
            p = _period(conn, period_id)
            m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
            return my_card(conn, user, m["subscription_id"])
        p = _period(conn, period_id)
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        if m["user_id"] != user["id"]:
            raise ServiceError("Период не найден", 404, "not_found")
        if p["status"] not in LIVE_PERIOD:
            raise ServiceError("Период уже завершён", 409, "bad_status")
        s = _get(conn, m["subscription_id"])
        refunded = _cancel_period(conn, s, m, p, user["telegram_id"], "Отказ от периода", True)
        _history(conn, s["id"], f"{full_name(user)} отказался от периода №{p['n']}" +
                 (f", возвращено {refunded} ₽" if refunded else ""), user["telegram_id"])
        _audit(conn, user["telegram_id"], "subscription_period_cancelled", "subscription_period", period_id,
               new={"refunded": refunded})
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"],
                  event_type="FUND_SUBSCRIPTION_PERIOD_CANCELLED", key=key, new={"period": period_id})
    return my_card(conn, user, m["subscription_id"])


def on_tx_cancelled(conn, tx: dict, actor: dict, reason: str) -> None:
    """Зацепка finance.cancel: обязательство периода аннулировано в журнале денег — период возвращается
    в неоплаченные с новым льготным периодом. Внутри транзакции cancel; сборов не касается."""
    p = fund._row(conn.execute("SELECT * FROM subscription_periods WHERE tx_id = ?", (tx["id"],)).fetchone())
    if p is None or p["status"] not in LIVE_PERIOD:
        return
    m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
    s = _get(conn, m["subscription_id"])
    now = svc.now_local()
    until = now + timedelta(days=s["grace_days"])
    conn.execute("UPDATE subscription_periods SET status = 'awaiting_payment', paid_at = NULL, paid_by = NULL, "
                 "grace_until = ?, updated_at = ? WHERE id = ?",
                 (until.isoformat(timespec="seconds"), now_iso(), p["id"]))
    _history(conn, s["id"], f"Обязательство периода №{p['n']} аннулировано в журнале денег: {reason}",
             actor["telegram_id"])
    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")


# ---------------------------------------------------------------- scheduler and payout hook


async def after_payout(conn, notifier, batch_id: int) -> list[dict]:
    """Пересчёт периодов людей выплаты (раздел 6): оплачен целиком, льготный период при нехватке,
    возврат в ожидание после аннулирования/уменьшения. Вызывается до fund.sync_events по batch.
    Выключенный модуль — ничего не делает и не уведомляет (обязательство выплата забирает как прежде)."""
    if not fund.enabled(conn) or not fund.settings(conn)["finance_mod_subscriptions"]:
        return []
    b = fund._row(conn.execute("SELECT * FROM payout_batches WHERE id = ?", (batch_id,)).fetchone())
    if b is None:
        return []
    users = [r["user_id"] for r in conn.execute(
        "SELECT DISTINCT user_id FROM payout_items WHERE batch_id = ?", (batch_id,))]
    if not users:
        return []
    marks = ",".join("?" * len(users))
    done = []
    periods = [dict(r) for r in conn.execute(
        f"""SELECT p.* FROM subscription_periods p JOIN subscription_members m ON m.id = p.member_id
            WHERE m.user_id IN ({marks}) AND p.pay_method = 'payout'
            AND p.status IN ('awaiting_payment','unpaid','active','awaiting_activation')""", users)]
    for p in periods:
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        user = svc.get_user(conn, m["user_id"])
        tx = finance.get(conn, p["tx_id"]) if p["tx_id"] else None
        taken = finance._taken(conn, tx) if tx else 0
        now = svc.now_local()
        with transaction(conn):
            if taken >= p["price"] and not p["paid_at"]:
                p = _activate_paid(conn, s, m, p, "payout", 0)
                _history(conn, s["id"], f"Период №{p['n']} оплачен выплатой №{batch_id}", 0)
                _audit(conn, 0, "subscription_period_paid", "subscription_period", p["id"],
                       new={"paid_by": "payout", "batch": batch_id})
                done.append({"period": p["id"], "action": "paid"})
                if notifier is not None and user:
                    notifier.spawn(notifier.subscription_paid(s, user, p, "payout"))
                    if p["status"] == "awaiting_activation":
                        _notify_delivery(conn, notifier, s, user, p)
            elif taken < p["price"] and p["paid_at"] and p["paid_by"] == "payout":
                until = now + timedelta(days=s["grace_days"])
                conn.execute("UPDATE subscription_periods SET status = 'awaiting_payment', paid_at = NULL, "
                             "paid_by = NULL, grace_until = ?, updated_at = ? WHERE id = ?",
                             (until.isoformat(timespec="seconds"), now_iso(), p["id"]))
                _history(conn, s["id"], f"Выплата №{batch_id} вернула оплату периода №{p['n']} — снова ждёт оплаты", 0)
                _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
                done.append({"period": p["id"], "action": "reverted"})
                if notifier is not None and user:
                    notifier.spawn(notifier.subscription_shortfall(s, user, _period(conn, p["id"]), taken, until))
            elif taken < p["price"] and b["status"] != "annulled" and not p["grace_until"] \
                    and p["status"] == "awaiting_payment":
                until = (_dt(b["period_to"] + "T00:00:00") + timedelta(days=s["grace_days"])).replace(
                    hour=23, minute=59, second=59)
                conn.execute("UPDATE subscription_periods SET grace_until = ?, updated_at = ? WHERE id = ?",
                             (until.isoformat(timespec="seconds"), now_iso(), p["id"]))
                _history(conn, s["id"], f"Выплата №{batch_id} не покрыла период №{p['n']}: льготный период до "
                         f"{until:%d.%m}", 0)
                done.append({"period": p["id"], "action": "grace"})
                if notifier is not None and user:
                    notifier.spawn(notifier.subscription_shortfall(s, user, _period(conn, p["id"]), taken, until))
    return done


async def renew_due(conn, notifier, now: datetime | None = None) -> list[dict]:
    """Закончившиеся периоды: продление (автопродление, подписка active, подключение не приостановлено,
    цена не выросла) или completed. Раз в минуту. Выключенный модуль — ничего не делает."""
    if not fund.enabled(conn) or not fund.settings(conn)["finance_mod_subscriptions"]:
        return []
    now = now or svc.now_local()
    done = []
    periods = [dict(r) for r in conn.execute(
        f"SELECT * FROM subscription_periods WHERE status IN ({','.join('?' * len(LIVE_PERIOD))}) AND ends_at <= ?",
        (*LIVE_PERIOD, now.isoformat(timespec="seconds")))]
    for p in periods:
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        user = svc.get_user(conn, m["user_id"])
        working = service_works(conn, s, m, p)
        # 25.12 (ТЗ «Пешеходы» №11): позиция магазина продлевается за единицы — свой путь с проверкой баланса
        if p["pay_method"] == "units":
            from . import shop
            with transaction(conn):
                if working and m["auto_renew"] and s["status"] == "active" and not m["paused"]:
                    price = shop.price_of(conn, s, None, m["user_id"])
                    need = price["units"] or 0
                    bal = shop.balance(conn, m["user_id"])
                    if need <= 0 or need > p["units_price"]:
                        _complete_period(conn, s, m, p, "Цена в единицах изменилась — продления нет")
                        _history(conn, s["id"], f"Период №{p['n']} завершён: цена выросла "
                                 f"{p['units_price']} → {need or '?'} ед.", 0)
                        done.append({"period": p["id"], "action": "units_price_changed"})
                        if notifier is not None and user:
                            notifier.spawn(notifier.shop_renew_price_changed(s, user, p["units_price"], need))
                    elif bal < need:
                        _complete_period(conn, s, m, p, "Продления нет: не хватило единиц")
                        _history(conn, s["id"], f"Продление периода №{p['n']} не состоялось: нужно {need} ед., "
                                 f"на балансе {bal} ед.", 0)
                        _audit(conn, 0, "shop_renew_shortfall", "subscription_period", p["id"],
                               new={"need": need, "balance": bal})
                        done.append({"period": p["id"], "action": "units_shortfall"})
                        if notifier is not None and user:
                            notifier.spawn(notifier.shop_renew_shortfall(s, user, need, bal))
                    else:
                        _complete_period(conn, s, m, p, "Продлён")
                        np = shop._buy_period(conn, s, user, price, need, bal - need, 0, starts=_dt(p["ends_at"]))
                        _history(conn, s["id"], f"Период №{p['n']} продлён за {need} ед. (период №{np['n']}, "
                                 f"{price['formula']})", 0)
                        _audit(conn, 0, "shop_renewed", "subscription_period", np["id"],
                               new={"units": need, "rate": price["rate"]})
                        done.append({"period": p["id"], "action": "units_renewed", "new": np["id"]})
                        if notifier is not None and user:
                            notifier.spawn(notifier.shop_renewed(s, user, np, need))
                else:
                    _complete_period(conn, s, m, p, "Период закончился, продления нет")
                    done.append({"period": p["id"], "action": "completed"})
                    if notifier is not None and user and p["status"] in ("active", "awaiting_payment"):
                        notifier.spawn(notifier.subscription_completed(s, user, p))
            continue
        with transaction(conn):
            if working and m["auto_renew"] and s["status"] == "active" and not m["paused"]:
                if s["price"] > p["price"]:
                    _complete_period(conn, s, m, p, "Цена изменилась — продления нет")
                    _history(conn, s["id"], f"Период №{p['n']} завершён: цена выросла {p['price']} → {s['price']} ₽", 0)
                    done.append({"period": p["id"], "action": "price_changed"})
                    if notifier is not None and user:
                        notifier.spawn(notifier.subscription_price_changed(s, user, p["price"], s["price"]))
                else:
                    _complete_period(conn, s, m, p, "Продлён")
                    np = _create_period(conn, s, m, p["pay_method"], 0, starts=_dt(p["ends_at"]))
                    done.append({"period": p["id"], "action": "renewed", "new": np["id"]})
                    if notifier is not None and user:
                        notifier.spawn(notifier.subscription_renewed(s, user, np))
            else:
                _complete_period(conn, s, m, p, "Период закончился, продления нет")
                done.append({"period": p["id"], "action": "completed"})
                if notifier is not None and user and p["status"] in ("active", "awaiting_payment"):
                    notifier.spawn(notifier.subscription_completed(s, user, p))
    return done


async def grace_due(conn, notifier, now: datetime | None = None) -> list[dict]:
    """Наступившие grace_until у неоплаченных периодов → unpaid, услуга выключается. Раз в минуту.
    Выключенный модуль — ничего не делает."""
    if not fund.enabled(conn) or not fund.settings(conn)["finance_mod_subscriptions"]:
        return []
    now = now or svc.now_local()
    done = []
    for r in list(conn.execute("SELECT * FROM subscription_periods WHERE status = 'awaiting_payment' "
                               "AND grace_until IS NOT NULL AND grace_until <= ?",
                               (now.isoformat(timespec="seconds"),))):
        p = dict(r)
        m = fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        s = _get(conn, m["subscription_id"])
        user = svc.get_user(conn, m["user_id"])
        with transaction(conn):
            conn.execute("UPDATE subscription_periods SET status = 'unpaid', updated_at = ? WHERE id = ?",
                         (now_iso(), p["id"]))
            if p["pay_method"] == "manual":
                _history(conn, s["id"], f"Льготное окно периода №{p['n']} кончилось без оплаты", 0)
            _audit(conn, 0, "subscription_period_unpaid", "subscription_period", p["id"])
            _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
        done.append({"period": p["id"], "action": "unpaid"})
        if notifier is not None and user:
            notifier.spawn(notifier.subscription_unpaid(s, user, _period(conn, p["id"])))
    return done


async def sync_work_status(conn, notifier, now: datetime | None = None) -> list[dict]:
    """Прекращение работы приостанавливает подключение само; возвращение к работе снимает автоприостановку
    (приостановку владельца не трогает). Раз в 5 минут. Выключенный модуль — ничего не делает."""
    if not fund.enabled(conn) or not fund.settings(conn)["finance_mod_subscriptions"]:
        return []
    now = now or svc.now_local()
    done = []
    for r in list(conn.execute("SELECT * FROM subscription_members WHERE status = 'active'")):
        m = dict(r)
        user = svc.get_user(conn, m["user_id"])
        s = _get(conn, m["subscription_id"])
        working = (user is not None and user["status"] == "approved" and user["account_state"] == "active"
                   and not user["hidden_at"] and user["work_status"] == "working")
        if not working and not m["paused"]:
            with transaction(conn):
                conn.execute("UPDATE subscription_members SET paused = 1, pause_reason = ?, updated_at = ? WHERE id = ?",
                             (AUTO_PAUSE, now_iso(), m["id"]))
                _history(conn, s["id"], f"Подключение №{m['id']} приостановлено: человек не работает", 0)
                _audit(conn, 0, "subscription_member_paused", "subscription_member", m["id"], comment=AUTO_PAUSE)
                _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
            done.append({"member": m["id"], "action": "paused"})
            if notifier is not None and user:
                notifier.spawn(notifier.subscription_paused_auto(s, user))
        elif working and m["paused"] and m["pause_reason"] == AUTO_PAUSE:
            p = _current_period(conn, m["id"])
            if p and _dt(p["ends_at"]) > now:
                with transaction(conn):
                    conn.execute("UPDATE subscription_members SET paused = 0, pause_reason = NULL, updated_at = ? "
                                 "WHERE id = ?", (now_iso(), m["id"]))
                    _history(conn, s["id"], f"Подключение №{m['id']} возобновлено: человек снова работает", 0)
                    _audit(conn, 0, "subscription_member_resumed", "subscription_member", m["id"])
                    _sync_product(conn, m["user_id"], s["product"], f"Подписка «{s['title']}»")
                done.append({"member": m["id"], "action": "resumed"})
                if notifier is not None and user:
                    notifier.spawn(notifier.subscription_resumed(s, user))
    return done