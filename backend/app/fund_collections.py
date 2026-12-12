"""Командные сборы (11.12, ТЗ финансовой системы §13, этап 3 фонда).

Владелец объявляет сбор или платное мероприятие; сотрудник соглашается в приложении — и только его согласие
создаёт обязательство: обычный вычет журнала денег (finance.record, link_kind='collection', link_id=сбор),
который забирает мастер выплат целиком или частями. Без согласия обязательства не возникает никогда: владелец
только приглашает. Возврат удержанного — бонус со ссылкой на обязательство, следующей выплатой. В фонд идёт
ровно удержанное (источник «Сборы», 100 % по умолчанию) через fund.sync_events; целевой сбор со своим бюджетом
(fund_tasks.category) вносится одной строкой в этот бюджет. Условия версионируются: новая версия — только для
будущих участников, согласившийся остаётся при своей. Имя файла именно fund_collections.py: collections.py
внутри пакета перекрыл бы стандартную библиотеку."""

import json
import sqlite3
import time
from datetime import datetime

from . import app_settings, events, finance, fund, media
from . import services as svc
from .config import settings
from .db import transaction
from .services import ServiceError, _check_key, full_name, log_event, now_iso

MODES = ("voluntary", "paid_event")
KINDS = ("target", "fixed", "free")
P_ACTIVE = ("invited", "requested", "joined")  # действующая запись участника
TERM_FIELDS = ("mode", "kind", "goal", "amount", "recommended", "allow_more", "min_amount", "max_amount",
               "deadline_at", "free_cancel_until", "late_cancel", "late_refund", "cancel_refund", "organizer_id")
ORG_FIELDS = ("title", "description", "cover_file_id", "cover_kind", "links", "network_id", "audience", "limit",
              "approval", "anonymous", "show_participants", "category")
MAX_TITLE = 120
MAX_PHOTOS = 10
MAX_LINKS = 10
MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
             "ноября", "декабря")


# ---------------------------------------------------------------- helpers


def _get(conn, collection_id: int) -> dict:
    return fund._get(conn, "collections", collection_id, "Сбор")


def _require_write(conn, owner: bool = True) -> None:
    if not fund.enabled(conn):
        raise ServiceError("Финансовая система выключена — включите её в настройках раздела", 409,
                           "finance_disabled" if owner else "collections_disabled")
    if not fund.settings(conn)["finance_mod_collections"]:
        raise ServiceError("Модуль сборов выключен — включите его в настройках фонда", 409, "collections_disabled")


def _dt(value: str, what: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ServiceError(f"{what} — дата и время в формате ISO", 422, "bad_date")
    return dt if dt.tzinfo else dt.replace(tzinfo=settings.tz)


def _date_text(value: str | None) -> str | None:
    if not value:
        return None
    dt = _dt(value, "Дата")
    return f"{dt.day} {MONTHS_RU[dt.month - 1]}"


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


def _clean_links(links) -> str | None:
    if links in (None, []):
        return None
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        raise ServiceError(f"Ссылок — не больше {MAX_LINKS}", 422, "bad_link")
    out = []
    for item in links:
        if not isinstance(item, dict):
            raise ServiceError("Ссылка — название и адрес", 422, "bad_link")
        url = (item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ServiceError("Ссылки — только http:// и https://", 422, "bad_link")
        out.append({"title": " ".join((item.get("title") or "").split())[:MAX_TITLE] or url, "url": url})
    return json.dumps(out, ensure_ascii=False)


def _validate(conn, actor: dict, v: dict, creating: bool) -> dict:
    """Итоговые значения полей (новые поверх прежних) — проверка всех правил раздела 4 промпта."""
    out = dict(v)
    out["title"] = fund._title(v.get("title"))
    if v.get("mode") not in MODES:
        raise ServiceError("Режим — добровольный сбор или платное мероприятие", 422, "bad_mode")
    if v.get("kind") not in KINDS:
        raise ServiceError("Тип — целевой, фиксированный или свободный", 422, "bad_kind")
    if v["mode"] == "paid_event" and v["kind"] == "free":
        raise ServiceError("У платного мероприятия взнос обязателен — свободный тип не подходит", 422, "bad_kind")
    goal, amount = v.get("goal"), v.get("amount")
    if v["kind"] == "target":
        goal = _money(goal, "Цель сбора")
        if amount is not None:
            raise ServiceError("У целевого сбора участник выбирает взнос сам — фиксированной суммы нет", 422, "bad_amount")
    elif v["kind"] == "fixed":
        amount = _money(amount, "Взнос")
        if goal is not None:
            goal = _money(goal, "Цель сбора")
    else:  # free
        if goal is not None or amount is not None:
            raise ServiceError("У свободного сбора нет цели и обязательной суммы", 422, "bad_amount")
    out["goal"], out["amount"] = goal, amount
    out["recommended"] = _flag(v.get("recommended", 0), "Рекомендуемый взнос")
    out["allow_more"] = _flag(v.get("allow_more", 0), "Взнос можно увеличить")
    if v["kind"] != "fixed" and (out["recommended"] or out["allow_more"]):
        raise ServiceError("Рекомендуемый взнос и увеличение — только у фиксированного", 422, "bad_amount")
    if out["recommended"] and out["allow_more"]:
        raise ServiceError("Рекомендуемый взнос и так можно увеличить — отдельное разрешение не нужно", 422, "bad_amount")
    lo, hi = v.get("min_amount"), v.get("max_amount")
    if v["kind"] == "fixed" and not out["allow_more"]:
        if lo is not None or hi is not None:
            raise ServiceError("У фиксированного взноса без увеличения границы не задаются", 422, "bad_amount")
    if lo is not None:
        lo = _money(lo, "Минимальный взнос", 0)
    if hi is not None:
        hi = _money(hi, "Максимальный взнос")
    if lo is not None and hi is not None and lo > hi:
        raise ServiceError("Минимальный взнос не больше максимального", 422, "bad_amount")
    out["min_amount"], out["max_amount"] = lo, hi
    limit = v.get("limit")
    out["limit"] = None if limit is None else _money(limit, "Лимит участников")
    for k in ("approval", "anonymous", "show_participants", "late_cancel", "late_refund", "cancel_refund"):
        out[k] = _flag(v.get(k, 1 if k == "cancel_refund" else 0), k)
    for k in ("deadline_at", "free_cancel_until"):
        if v.get(k):
            dt = _dt(v[k], "Срок")
            if creating and k == "deadline_at" and dt <= svc.now_local():
                raise ServiceError("Срок сбора — в будущем", 422, "bad_deadline")
            out[k] = dt.isoformat(timespec="seconds")
        else:
            out[k] = None
    if v.get("category") not in (None, *fund.CATEGORIES):
        raise ServiceError("Бюджет: операционные, команда или резерв", 422, "bad_category")
    if v.get("network_id") is not None and not conn.execute(
            "SELECT 1 FROM networks WHERE id = ?", (v["network_id"],)).fetchone():
        raise ServiceError("Сеть не найдена", 422, "bad_network")
    out["audience"] = events._clean_audience(conn, actor, v.get("audience"))
    organizer = v.get("organizer_id") or actor["id"]
    if svc.get_user(conn, organizer) is None:
        raise ServiceError("Организатор не найден", 404, "not_found")
    out["organizer_id"] = organizer
    out["description_html"], out["description"] = events.clean_description(v.get("description"))
    cover = v.get("cover_file_id") or None
    out["cover_file_id"] = cover
    out["cover_kind"] = events.clean_media_kind(v.get("cover_kind")) if cover else None
    out["links"] = _clean_links(v.get("links"))
    return out


def _terms_row(conn, collection_id: int, version: int) -> dict:
    row = conn.execute("SELECT * FROM collection_terms WHERE collection_id = ? AND version = ?",
                       (collection_id, version)).fetchone()
    if row is None:
        raise ServiceError("Версия условий не найдена", 404, "not_found")
    return dict(row)


def _terms_of(conn, c: dict, version: int | None = None) -> dict:
    return json.loads(_terms_row(conn, c["id"], version or c["version"])["terms"])


def _snapshot(conn, collection_id: int, version: int, values: dict, actor_tg: int) -> int:
    cur = conn.execute("INSERT INTO collection_terms (collection_id, version, terms, created_by, created_at) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (collection_id, version, json.dumps({k: values[k] for k in TERM_FIELDS}, ensure_ascii=False),
                        actor_tg, now_iso()))
    return cur.lastrowid


def _history(conn, collection_id: int, text: str, actor_tg: int = 0) -> None:
    conn.execute("INSERT INTO collection_history (collection_id, text, created_by, created_at) VALUES (?, ?, ?, ?)",
                 (collection_id, text, actor_tg, now_iso()))


def _audit(conn, actor_tg: int, action: str, entity: str, entity_id, old=None, new=None, comment=None) -> None:
    fund._audit(conn, {"telegram_id": actor_tg}, action, entity, entity_id, old=old, new=new, comment=comment)


def tx_amounts(conn, p: dict) -> dict:
    """Суммы участника со строки журнала (второй раз не хранятся): обещано — amount участника; остаток —
    tx.amount у активной строки, иначе 0; внесено — обещано минус остаток (у снятой строки — реально удержанное,
    TX_PARTIAL живых версий); возвращено — бонусы со ссылкой на обязательство."""
    promised = p.get("amount") or 0
    tx = finance.get(conn, p["tx_id"]) if p.get("tx_id") else None
    if tx is None:
        return {"promised": promised, "left": 0, "paid": 0, "refunded": 0}
    if tx["status"] == "active":
        left = tx["amount"] or 0
        paid = max(0, promised - left)
    elif tx["status"] == "offset":
        left, paid = 0, promised
    else:
        left, paid = 0, finance._eaten_by_payouts(conn, tx)
    refunded = conn.execute("""SELECT COALESCE(SUM(amount), 0) FROM financial_transactions
                               WHERE linked_tx_id = ? AND type = 'bonus' AND status IN ('active','paid','offset')""",
                            (tx["id"],)).fetchone()[0]
    return {"promised": promised, "left": left, "paid": paid, "refunded": int(refunded)}


def tx_payout(conn, tx: dict) -> tuple[int | None, int | None]:
    """Выплата, удержавшая последнюю часть: у offset — tx.payout_id, иначе последняя живая TX_PARTIAL."""
    if tx["status"] == "offset" and tx["payout_id"]:
        row = conn.execute("SELECT version FROM payout_batches WHERE id = ?", (tx["payout_id"],)).fetchone()
        return tx["payout_id"], row["version"] if row else None
    last = None
    for r in conn.execute("SELECT new_value FROM event_logs WHERE user_id = ? AND event_type = 'TX_PARTIAL' ORDER BY id",
                          (tx["user_id"],)):
        d = json.loads(r[0] or "{}")
        if d.get("tx") != tx["id"]:
            continue
        live = conn.execute("SELECT status, version FROM payout_batches WHERE id = ?", (d.get("batch"),)).fetchone()
        if live is not None and live["status"] != "annulled" and live["version"] == d.get("version"):
            last = (d.get("batch"), d.get("version"))
    return last if last else (None, None)


def totals(conn, c: dict) -> dict:
    confirmed = received = expected = refunds = free_count = 0
    for p in conn.execute("SELECT * FROM collection_participants WHERE collection_id = ? AND status = 'joined'",
                          (c["id"],)):
        am = tx_amounts(conn, dict(p))
        confirmed += am["promised"]
        received += am["paid"]
        expected += am["left"]
        refunds += am["refunded"]
        if not am["promised"]:
            free_count += 1
    goal = c.get("goal")
    return {"confirmed": confirmed, "received": received, "expected": expected, "refunds": refunds,
            "free_count": free_count, "progress": min(1.0, received / goal) if goal else None}


def expected_total(conn) -> int:
    """Аналитика фонда: сколько ещё ожидается по открытым сборам — сумма остатков обязательств участников."""
    total = 0
    for c in conn.execute("SELECT * FROM collections WHERE status IN ('open','paused')"):
        for p in conn.execute("SELECT * FROM collection_participants WHERE collection_id = ? AND status = 'joined'",
                              (c["id"],)):
            total += tx_amounts(conn, dict(p))["left"]
    return total


def rules(conn, c: dict, terms: dict | None = None) -> list[str]:
    """Короткие строки для человека — одни и те же в сообщении бота и в карточке приложения."""
    t = terms or _terms_of(conn, c)
    organizer = svc.get_user(conn, t["organizer_id"])
    lines = ["Сбор «{}»{}{}".format(c["title"], f", цель {t['goal']} ₽" if t.get("goal") else "",
                                    f", до {_date_text(t['deadline_at'])}" if t.get("deadline_at") else "")]
    if t["kind"] == "fixed" and not t["recommended"]:
        more = f" (можно больше, до {t['max_amount']} ₽)" if t["allow_more"] and t.get("max_amount") else \
            " (можно больше)" if t["allow_more"] else ""
        lines.append(f"Взнос {t['amount']} ₽{more} удержится из ближайшей выплаты")
    elif t["kind"] == "free":
        lines.append("Взнос — на ваше усмотрение, можно без взноса; удержится из ближайшей выплаты")
    else:
        bounds = ""
        if t.get("min_amount") is not None or t.get("max_amount") is not None:
            lo = t.get("min_amount") or 0
            bounds = f" от {lo} ₽" + (f" до {t['max_amount']} ₽" if t.get("max_amount") else "")
        rec = f" Рекомендуемый взнос {t['amount']} ₽." if t["kind"] == "fixed" else ""
        lines.append(f"Взнос — любой{bounds}, удержится из ближайшей выплаты.{rec}")
    lines.append(f"Организатор: {full_name(organizer) if organizer else '—'}")
    if t.get("free_cancel_until"):
        lines.append(f"Выйти без последствий можно до {_date_text(t['free_cancel_until'])}")
    else:
        lines.append("Выйти без последствий можно, пока сбор идёт")
    if t.get("free_cancel_until") and t["late_cancel"]:
        lines.append("Позже выйти тоже можно; уже удержанное " +
                     ("вернётся в следующей выплате" if t["late_refund"] else "не возвращается"))
    elif t.get("free_cancel_until"):
        lines.append("После этого срока выход — через организатора; уже удержанное не возвращается")
    lines.append("Если сбор отменят, уже удержанное " +
                 ("вернётся в следующей выплате" if t["cancel_refund"] else "не возвращается"))
    lines.append("Если вы не согласитесь, ничего не произойдёт")
    return lines


def media_url(collection_id: int, index: int) -> str:
    exp = (int(time.time() // 600) * 600) + media.LINK_TTL
    sig = media._sig(collection_id, exp, f"collection{index}")
    return f"/api/media/collection/{collection_id}/{index}?exp={exp}&sig={sig}"


def in_audience(conn, user: dict, c: dict) -> bool:
    if c["network_id"] and user.get("network_id") != c["network_id"]:
        return False
    ids = events.audience_ids(c)
    return not ids or user["id"] in ids


def can_view(conn, user: dict, c: dict) -> bool:
    from . import permissions as perms

    if perms.is_owner(user):
        return True
    if conn.execute("SELECT 1 FROM collection_participants WHERE collection_id = ? AND user_id = ?",
                    (c["id"], user["id"])).fetchone():
        return True
    return (user["status"] == "approved" and user["account_state"] == "active" and not user.get("hidden_at")
            and in_audience(conn, user, c))


def _participant(conn, collection_id: int, user_id: int) -> dict | None:
    return fund._row(conn.execute("SELECT * FROM collection_participants WHERE collection_id = ? AND user_id = ?",
                                  (collection_id, user_id)).fetchone())


def _check_amount(conn, c: dict, terms: dict, amount, invited_amount=None) -> int:
    """Сумма согласия по типу сбора; у приглашённого без суммы — предложенная."""
    if amount is None:
        amount = invited_amount
    if amount is None:
        if terms["kind"] == "free":
            amount = 0
        elif terms["kind"] == "fixed" and not terms["recommended"]:
            amount = terms["amount"]
        else:
            raise ServiceError("Укажите сумму взноса", 422, "bad_amount")
    amount = _money(amount, "Взнос", 0)
    if c["mode"] == "paid_event" and amount == 0:
        raise ServiceError("У платного мероприятия взнос обязателен", 422, "bad_amount")
    if terms["kind"] == "fixed" and not terms["recommended"]:
        if amount < terms["amount"] or (not terms["allow_more"] and amount != terms["amount"]):
            raise ServiceError(f"Взнос — ровно {terms['amount']} ₽" +
                               (" или больше" if terms["allow_more"] else ""), 422, "bad_amount")
        if terms["allow_more"] and terms.get("max_amount") and amount > terms["max_amount"]:
            raise ServiceError(f"Взнос не больше {terms['max_amount']} ₽", 422, "bad_amount")
    else:
        if terms.get("min_amount") is not None and amount < terms["min_amount"]:
            raise ServiceError(f"Взнос не меньше {terms['min_amount']} ₽", 422, "bad_amount")
        if terms.get("max_amount") is not None and amount > terms["max_amount"]:
            raise ServiceError(f"Взнос не больше {terms['max_amount']} ₽", 422, "bad_amount")
    return amount


def _refund_withheld(conn, c: dict, p: dict, actor_tg: int) -> int:
    """Возврат удержанного — бонус со ссылкой на обязательство, следующей выплатой. До снятия строки.
    У полностью взятой (offset) строки удержанное — вся сумма (_taken), у активной — съеденная часть."""
    tx = finance.get(conn, p["tx_id"]) if p.get("tx_id") else None
    if tx is None or tx["status"] not in ("active", "offset"):
        return 0
    eaten = finance._taken(conn, tx)
    if eaten > 0:
        finance.record(conn, user_id=p["user_id"], type="bonus", amount=eaten,
                       reason=f"Возврат взноса в сбор «{c['title']}»", actor_tg=actor_tg, linked_tx_id=tx["id"])
    return eaten


def _release_obligation(conn, p: dict, actor_tg: int, reason: str) -> None:
    if p.get("tx_id"):
        tx = finance.get(conn, p["tx_id"])
        if tx and tx["status"] == "active":
            finance.release(conn, tx["id"], actor_tg=actor_tg, reason=reason)


def _set_participant(conn, p: dict, **fields) -> dict:
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE collection_participants SET {sets}, updated_at = ? WHERE id = ?",
                 (*fields.values(), now_iso(), p["id"]))
    return _participant(conn, p["collection_id"], p["user_id"])


def _decline_undecided(conn, c: dict, actor_tg: int, why: str) -> int:
    n = 0
    for r in conn.execute("SELECT * FROM collection_participants WHERE collection_id = ? "
                          "AND status IN ('invited','requested')", (c["id"],)):
        p = dict(r)
        _set_participant(conn, p, status="declined", decided_by=actor_tg, decided_at=now_iso(), reason=why)
        _history(conn, c["id"], f"Приглашение/заявка №{p['id']} отклонены: {why}", actor_tg)
        n += 1
    return n


def _notify_owners(conn, notifier, text: str, c: dict) -> None:
    if notifier is not None and fund.settings(conn)["finance_mod_notify"]:
        notifier.spawn(notifier.collection_owner_notice(text, c))


# ---------------------------------------------------------------- views


def _participant_view(conn, p: dict, show_names: bool) -> dict:
    am = tx_amounts(conn, p)
    user = svc.get_user(conn, p["user_id"])
    version = None
    if p["terms_id"]:
        row = conn.execute("SELECT version FROM collection_terms WHERE id = ?", (p["terms_id"],)).fetchone()
        version = row["version"] if row else None
    return {**p, "name": full_name(user) if show_names and user else "Участник",
            "promised": am["promised"], "paid": am["paid"], "left": am["left"], "refunded": am["refunded"],
            "terms_version": version}


def _media_urls(c: dict) -> list[str]:
    files = json.loads(c["media"]) if c["media"] else []
    urls = [media_url(c["id"], 0)] if c["cover_file_id"] else []
    return urls + [media_url(c["id"], i + 1) for i in range(len(files))]


def _base_view(conn, c: dict) -> dict:
    organizer = svc.get_user(conn, c["organizer_id"])
    return {**c, "limit": c["limit"], "audience": events.audience_ids(c),
            "links": json.loads(c["links"]) if c["links"] else [],
            "media": _media_urls(c), "organizer_name": full_name(organizer) if organizer else None,
            "totals": totals(conn, c)}


def owner_list(conn, status: str | None = None, q: str | None = None, limit: int = fund.LIST_LIMIT,
               offset: int = 0) -> dict:
    lim, off = fund._page(limit, offset)
    where, params = [], []
    if status == "open":
        where.append("status IN ('open','paused')")
    elif status:
        where.append("status = ?")
        params.append(status)
    if q:
        where.append("title LIKE ?")
        params.append(f"%{q}%")
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM collections{sql}", params).fetchone()[0]
    items = [_base_view(conn, dict(r)) for r in conn.execute(
        f"SELECT * FROM collections{sql} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    return {"items": items, "total": total, "enabled": fund.enabled(conn)}


def owner_card(conn, collection_id: int) -> dict:
    c = _get(conn, collection_id)
    versions = [{"version": r["version"], "created_at": r["created_at"], "created_by": r["created_by"],
                 "terms": json.loads(r["terms"])}
                for r in conn.execute("SELECT * FROM collection_terms WHERE collection_id = ? ORDER BY version",
                                      (collection_id,))]
    participants = [_participant_view(conn, dict(r), True) for r in conn.execute(
        "SELECT * FROM collection_participants WHERE collection_id = ? ORDER BY id", (collection_id,))]
    history = [dict(r) for r in conn.execute(
        "SELECT * FROM collection_history WHERE collection_id = ? ORDER BY id", (collection_id,))]
    return {**_base_view(conn, c), "terms": _terms_of(conn, c), "versions": versions,
            "participants": participants, "history": history}


def my_list(conn, user: dict) -> dict:
    items = []
    for r in conn.execute("SELECT * FROM collections ORDER BY id DESC"):
        c = dict(r)
        mine = _participant(conn, c["id"], user["id"])
        visible = (c["status"] in ("open", "paused") and in_audience(conn, user, c)) or mine is not None
        if not visible:
            continue
        items.append({**_employee_view(conn, c, user), "me": _participant_view(conn, mine, True) if mine else None})
    return {"items": items, "enabled": fund.enabled(conn)}


def _employee_view(conn, c: dict, user: dict) -> dict:
    """Карточка для сотрудника: без полей фонда (проценты, источник, задачи, бюджет)."""
    out = {k: c[k] for k in ("id", "status", "title", "description", "description_html", "cover_kind", "mode",
                             "kind", "goal", "amount", "recommended", "allow_more", "min_amount", "max_amount",
                             "deadline_at", "free_cancel_until", "late_cancel", "late_refund", "cancel_refund",
                             "approval", "anonymous", "show_participants", "version", "created_at", "closed_at")}
    out["limit"] = c["limit"]
    out["links"] = json.loads(c["links"]) if c["links"] else []
    out["media"] = _media_urls(c)
    organizer = svc.get_user(conn, c["organizer_id"])
    out["organizer_name"] = full_name(organizer) if organizer else None
    out["totals"] = totals(conn, c)
    out["participants_count"] = conn.execute(
        "SELECT COUNT(*) FROM collection_participants WHERE collection_id = ? AND status = 'joined'",
        (c["id"],)).fetchone()[0]
    return out


def my_card(conn, user: dict, collection_id: int) -> dict:
    c = _get(conn, collection_id)
    if not can_view(conn, user, c):
        raise ServiceError("Сбор не найден", 404, "not_found")
    mine = _participant(conn, collection_id, user["id"])
    if mine and mine["terms_id"]:
        row = conn.execute("SELECT version, terms FROM collection_terms WHERE id = ?", (mine["terms_id"],)).fetchone()
        terms, terms_version = json.loads(row["terms"]), row["version"]
    else:
        terms, terms_version = _terms_of(conn, c), c["version"]
    out = _employee_view(conn, c, user)
    out["terms"] = terms
    out["terms_version"] = terms_version
    out["rules"] = rules(conn, c, terms)
    out["me"] = _participant_view(conn, mine, True) if mine else None
    out["can"] = _can(conn, user, c, mine)
    show = c["show_participants"] and not c["anonymous"]
    if show:
        names = bool(app_settings.get_all(conn)["show_colleague_names"])
        out["participants"] = [_participant_view(conn, dict(r), names) for r in conn.execute(
            "SELECT * FROM collection_participants WHERE collection_id = ? AND status = 'joined' ORDER BY id",
            (collection_id,))]
    return out


def _can(conn, user: dict, c: dict, mine: dict | None) -> dict:
    now = svc.now_local()
    join, why = True, None
    if c["status"] != "open":
        join, why = False, "Сбор не идёт"
    elif c["deadline_at"] and _dt(c["deadline_at"], "Срок") <= now:
        join, why = False, "Срок сбора прошёл"
    elif not in_audience(conn, user, c):
        join, why = False, "Сбор не для вас"
    elif mine and mine["status"] in ("requested", "joined"):
        join, why = False, "Вы уже участвуете"
    elif c["limit"] and conn.execute(
            "SELECT COUNT(*) FROM collection_participants WHERE collection_id = ? AND status IN ('invited','requested','joined')",
            (c["id"],)).fetchone()[0] >= c["limit"]:
        join, why = False, "Мест нет"
    leave, leave_why = False, "Вы не участник"
    decline, decline_why = False, "Нет приглашения или заявки"
    if mine and mine["status"] == "joined":
        terms = json.loads(conn.execute("SELECT terms FROM collection_terms WHERE id = ?",
                                        (mine["terms_id"],)).fetchone()[0]) if mine["terms_id"] else _terms_of(conn, c)
        if c["status"] not in ("open", "paused"):
            leave_why = "Сбор закрыт — напишите организатору"
        elif not terms.get("free_cancel_until") or _dt(terms["free_cancel_until"], "Срок") > now:
            leave = True
        elif terms["late_cancel"]:
            leave = True
        else:
            leave_why = "Срок отмены прошёл — напишите организатору"
    if mine and mine["status"] in ("invited", "requested"):
        decline = True
    return {"join": join, "join_why": why, "leave": leave, "leave_why": None if leave else leave_why,
            "decline": decline, "decline_why": None if decline else decline_why}


# ---------------------------------------------------------------- owner actions


def create(conn, actor: dict, data: dict, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_CREATED")
        if rep is not None:
            return owner_card(conn, rep["collection"])
        defaults = {"recommended": 0, "allow_more": 0, "approval": 0, "anonymous": 0, "show_participants": 1,
                    "late_cancel": 0, "late_refund": 0, "cancel_refund": 1, "goal": None, "amount": None,
                    "min_amount": None, "max_amount": None, "limit": None, "deadline_at": None,
                    "free_cancel_until": None, "category": None, "network_id": None, "audience": None,
                    "cover_file_id": None, "cover_kind": None, "links": None, "description": None,
                    "organizer_id": None, "mode": data.get("mode"), "kind": data.get("kind")}
        v = _validate(conn, actor, {**defaults, **data}, creating=True)
        stamp = now_iso()
        cols = ("status, title, description, description_html, cover_file_id, cover_kind, media, links, network_id, "
                "audience, organizer_id, mode, kind, goal, amount, recommended, allow_more, min_amount, max_amount, "
                '"limit", approval, anonymous, show_participants, deadline_at, free_cancel_until, late_cancel, '
                "late_refund, cancel_refund, category, version, created_by, created_at, updated_at")
        cur = conn.execute(f"""INSERT INTO collections ({cols}) VALUES ('open', ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?,
                               ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
                           (v["title"], v["description"], v["description_html"], v["cover_file_id"], v["cover_kind"],
                            v["links"], v["network_id"], json.dumps(v["audience"]) if v["audience"] else None,
                            v["organizer_id"], v["mode"], v["kind"], v["goal"], v["amount"], v["recommended"],
                            v["allow_more"], v["min_amount"], v["max_amount"], v["limit"], v["approval"],
                            v["anonymous"], v["show_participants"], v["deadline_at"], v["free_cancel_until"],
                            v["late_cancel"], v["late_refund"], v["cancel_refund"], v["category"],
                            actor["telegram_id"], stamp, stamp))
        cid = cur.lastrowid
        _snapshot(conn, cid, 1, v, actor["telegram_id"])
        _history(conn, cid, "Сбор создан", actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "collection_created", "collection", cid, new={"title": v["title"]})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_COLLECTION_CREATED",
                  key=key, new={"collection": cid})
    return owner_card(conn, cid)


def patch(conn, actor: dict, collection_id: int, data: dict, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_PATCHED")
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        if c["status"] not in ("open", "paused"):
            raise ServiceError("В закрытом и отменённом сборе ничего не меняется", 409, "bad_status")
        terms = _terms_of(conn, c)
        candidate = {**c, **terms, **data}
        candidate["audience"] = data.get("audience", events.audience_ids(c))
        candidate["links"] = data.get("links", json.loads(c["links"]) if c["links"] else None)
        v = _validate(conn, actor, candidate, creating=False)
        term_changes = {k: v[k] for k in TERM_FIELDS if v[k] != terms[k]}
        org_changes = {}
        for k in ORG_FIELDS:
            if k not in data:
                continue
            new = v[k]
            if k in ("audience", "links"):
                new_raw = json.dumps(new, ensure_ascii=False) if new else None
                if new_raw != c[k]:
                    org_changes[k] = new
            elif new != c[k]:
                org_changes[k] = new
        if "description" in org_changes:
            org_changes["description_html"] = v["description_html"]
        if not term_changes and not org_changes:
            raise ServiceError("Нечего менять", 422, "nothing")
        version = c["version"]
        if term_changes:
            version += 1
            _snapshot(conn, collection_id, version, v, actor["telegram_id"])
            _history(conn, collection_id, f"Условия изменены — версия {version} (только для новых участников)",
                     actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_terms", "collection", collection_id,
                   old={k: terms[k] for k in term_changes}, new={k: v[k] for k in term_changes})
        if org_changes:
            stored = dict(org_changes)
            if "audience" in stored:
                stored["audience"] = json.dumps(stored["audience"]) if stored["audience"] else None
            sets = ", ".join(f'"{k}" = ?' for k in stored)
            conn.execute(f"UPDATE collections SET {sets}, updated_at = ? WHERE id = ?",
                         (*stored.values(), now_iso(), collection_id))
            _audit(conn, actor["telegram_id"], "collection_updated", "collection", collection_id,
                   old={k: c[k] for k in org_changes}, new=org_changes)
        if term_changes:
            conn.execute("UPDATE collections SET version = ?, updated_at = ? WHERE id = ?",
                         (version, now_iso(), collection_id))
            # поля условий хранятся и в самой строке сбора (текущая версия)
            tset = ", ".join(f'"{k}" = ?' for k in TERM_FIELDS)
            conn.execute(f"UPDATE collections SET {tset} WHERE id = ?",
                         (*[v[k] for k in TERM_FIELDS], collection_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_COLLECTION_PATCHED",
                  key=key, new={"collection": collection_id, "version": version})
    return owner_card(conn, collection_id)


def set_status(conn, actor: dict, collection_id: int, action: str, key: str, reason: str | None = None) -> dict:
    """pause/resume/close/annul — один вход, переходы по разделу 8."""
    _require_write(conn)
    _check_key(key)
    event = {"pause": "FUND_COLLECTION_PAUSED", "resume": "FUND_COLLECTION_RESUMED",
             "close": "FUND_COLLECTION_CLOSED", "annul": "FUND_COLLECTION_ANNULLED"}[action]
    with transaction(conn):
        rep = fund._repeat(conn, key, event)
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        if action == "pause" and c["status"] == "open":
            _set_status(conn, c, "paused", actor["telegram_id"])
            _history(conn, c["id"], "Пауза", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_paused", "collection", c["id"])
        elif action == "resume" and c["status"] == "paused":
            _set_status(conn, c, "open", actor["telegram_id"])
            _history(conn, c["id"], "Возобновлён", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_resumed", "collection", c["id"])
        elif action == "close" and c["status"] in ("open", "paused"):
            _close(conn, c, reason or "Закрыт досрочно", actor["telegram_id"])
        elif action == "annul" and c["status"] in ("open", "paused", "closed"):
            reason = fund._reason(reason)
            _annul(conn, c, reason, actor["telegram_id"])
        else:
            raise ServiceError("Невозможный переход статуса", 409, "bad_status")
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type=event, key=key,
                  new={"collection": collection_id})
    return owner_card(conn, collection_id)


def _set_status(conn, c: dict, status: str, actor_tg: int, reason: str | None = None) -> None:
    conn.execute("UPDATE collections SET status = ?, updated_at = ?, closed_at = ?, close_reason = ? WHERE id = ?",
                 (status, now_iso(), now_iso() if status in ("closed", "cancelled") else None, reason, c["id"]))


def _close(conn, c: dict, reason: str, actor_tg: int) -> dict:
    _set_status(conn, c, "closed", actor_tg, reason)
    _decline_undecided(conn, c, actor_tg, "Сбор закрыт")
    _history(conn, c["id"], reason, actor_tg)
    _audit(conn, actor_tg, "collection_closed", "collection", c["id"], comment=reason)
    return _get(conn, c["id"])


def _annul(conn, c: dict, reason: str, actor_tg: int) -> None:
    _set_status(conn, c, "cancelled", actor_tg, reason)
    _decline_undecided(conn, c, actor_tg, "Сбор отменён")
    for p in [dict(r) for r in conn.execute(
            "SELECT * FROM collection_participants WHERE collection_id = ? AND status = 'joined'", (c["id"],))]:
        refunded = _refund_withheld(conn, c, p, actor_tg) if c["cancel_refund"] else 0
        _release_obligation(conn, p, actor_tg, f"Сбор отменён: {reason}")
        _set_participant(conn, p, status="removed", decided_by=actor_tg, decided_at=now_iso(),
                         reason=f"Сбор отменён: {reason}")
        _history(conn, c["id"], f"Участник №{p['user_id']} снят: сбор отменён" +
                 (f", возвращено {refunded} ₽" if refunded else ""), actor_tg)
    _history(conn, c["id"], f"Сбор отменён: {reason}", actor_tg)
    _audit(conn, actor_tg, "collection_annulled", "collection", c["id"], comment=reason)


def invite(conn, actor: dict, collection_id: int, user_id: int, amount, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_INVITED")
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        if c["status"] not in ("open", "paused"):
            raise ServiceError("Сбор не идёт", 409, "collection_closed")
        user = svc.get_user(conn, user_id)
        if user is None or user["status"] != "approved" or user["account_state"] == "blocked" or user["hidden_at"]:
            raise ServiceError("Сотрудник не найден", 404, "not_found")
        terms = _terms_of(conn, c)
        if amount is not None:
            amount = _check_amount(conn, c, terms, amount)
        p = _participant(conn, collection_id, user_id)
        if p and p["status"] in P_ACTIVE:
            raise ServiceError("Человек уже участвует или приглашён", 409, "already_participant")
        terms_id = _terms_row(conn, collection_id, c["version"])["id"]
        if p:
            _set_participant(conn, p, status="invited", amount=amount, terms_id=terms_id, tx_id=None, consent_at=None,
                             decided_by=None, decided_at=None, reason=None)
        else:
            conn.execute("""INSERT INTO collection_participants (collection_id, user_id, status, terms_id, amount,
                               created_at, updated_at) VALUES (?, ?, 'invited', ?, ?, ?, ?)""",
                         (collection_id, user_id, terms_id, amount, now_iso(), now_iso()))
        _history(conn, collection_id, f"Приглашён {full_name(user)}" + (f", взнос {amount} ₽" if amount else ""),
                 actor["telegram_id"])
        _audit(conn, actor["telegram_id"], "collection_participant_invited", "collection_participant", user_id,
               new={"collection": collection_id, "amount": amount})
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="FUND_COLLECTION_INVITED",
                  key=key, new={"collection": collection_id, "user": user_id})
    return owner_card(conn, collection_id)


def decide_participant(conn, actor: dict, collection_id: int, pid: int, action: str, key: str,
                       reason: str | None = None, refund: bool = True) -> dict:
    """approve / decline / remove — действия владельца над участником."""
    _require_write(conn)
    _check_key(key)
    event = {"approve": "FUND_COLLECTION_APPROVED", "decline": "FUND_COLLECTION_DECLINED",
             "remove": "FUND_COLLECTION_REMOVED"}[action]
    with transaction(conn):
        rep = fund._repeat(conn, key, event)
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        p = fund._get(conn, "collection_participants", pid, "Участник")
        if p["collection_id"] != collection_id:
            raise ServiceError("Участник не найден", 404, "not_found")
        user = svc.get_user(conn, p["user_id"])
        if action == "approve":
            if p["status"] != "requested":
                raise ServiceError("Одобрить можно только заявку", 409, "bad_status")
            tx_id = None
            if p["amount"]:
                tx = finance.record(conn, user_id=p["user_id"], type="deduction", amount=p["amount"],
                                    reason=f"Взнос в сбор «{c['title']}»", actor_tg=user["telegram_id"],
                                    link_kind="collection", link_id=collection_id)
                tx_id = tx["id"]
            _set_participant(conn, p, status="joined", tx_id=tx_id, decided_by=actor["telegram_id"],
                             decided_at=now_iso())
            _history(conn, collection_id, f"Заявка {full_name(user)} одобрена ({p['amount']} ₽)", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_participant_approved", "collection_participant", pid,
                   new={"amount": p["amount"], "tx": tx_id})
        elif action == "decline":
            if p["status"] not in ("invited", "requested"):
                raise ServiceError("Отклонить можно приглашение или заявку", 409, "bad_status")
            _set_participant(conn, p, status="declined", decided_by=actor["telegram_id"], decided_at=now_iso(),
                             reason=reason)
            _history(conn, collection_id, f"Приглашение/заявка {full_name(user)} отклонены", actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_participant_declined", "collection_participant", pid,
                   comment=reason)
        else:  # remove
            if p["status"] != "joined":
                raise ServiceError("Исключить можно участника", 409, "bad_status")
            reason = fund._reason(reason)
            refunded = _refund_withheld(conn, c, p, actor["telegram_id"]) if refund else 0
            _release_obligation(conn, p, actor["telegram_id"], f"Исключён из сбора: {reason}")
            _set_participant(conn, p, status="removed", decided_by=actor["telegram_id"], decided_at=now_iso(),
                             reason=reason)
            _history(conn, collection_id, f"{full_name(user)} исключён: {reason}" +
                     (f", возвращено {refunded} ₽" if refunded else ""), actor["telegram_id"])
            _audit(conn, actor["telegram_id"], "collection_participant_removed", "collection_participant", pid,
                   comment=reason, new={"refunded": refunded})
        log_event(conn, user_id=p["user_id"], actor_id=actor["telegram_id"], event_type=event, key=key,
                  new={"collection": collection_id, "participant": pid})
    return owner_card(conn, collection_id)


def ensure_media(conn, collection_id: int) -> dict:
    """Проверки ДО приёма фото: система и модуль включены, сбор существует, фото допустимо (open/paused)."""
    _require_write(conn)
    c = _get(conn, collection_id)
    if c["status"] not in ("open", "paused"):
        raise ServiceError("В закрытом и отменённом сборе ничего не меняется", 409, "bad_status")
    return c


def add_media(conn, actor: dict, collection_id: int, file_id: str, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_MEDIA_ADDED")
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        if c["status"] not in ("open", "paused"):
            raise ServiceError("В закрытом и отменённом сборе ничего не меняется", 409, "bad_status")
        files = json.loads(c["media"]) if c["media"] else []
        if len(files) >= MAX_PHOTOS:
            raise ServiceError(f"Не больше {MAX_PHOTOS} фотографий", 422, "too_many")
        files.append(file_id)
        conn.execute("UPDATE collections SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), collection_id))
        _audit(conn, actor["telegram_id"], "collection_media_added", "collection", collection_id,
               new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_COLLECTION_MEDIA_ADDED",
                  key=key, new={"collection": collection_id, "index": len(files)})
    return owner_card(conn, collection_id)


def remove_media(conn, actor: dict, collection_id: int, index: int, key: str) -> dict:
    _require_write(conn)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_MEDIA_REMOVED")
        if rep is not None:
            return owner_card(conn, collection_id)
        c = _get(conn, collection_id)
        if c["status"] not in ("open", "paused"):
            raise ServiceError("В закрытом и отменённом сборе ничего не меняется", 409, "bad_status")
        files = json.loads(c["media"]) if c["media"] else []
        if not 1 <= index <= len(files):
            raise ServiceError("Фото не найдено", 404, "not_found")
        files.pop(index - 1)
        conn.execute("UPDATE collections SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), collection_id))
        _audit(conn, actor["telegram_id"], "collection_media_removed", "collection", collection_id,
               new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_COLLECTION_MEDIA_REMOVED",
                  key=key, new={"collection": collection_id, "removed": index})
    return owner_card(conn, collection_id)


# ---------------------------------------------------------------- employee actions


def join(conn, user: dict, collection_id: int, amount, version: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_JOINED")
        if rep is not None:
            return my_card(conn, user, collection_id)
        c = _get(conn, collection_id)
        if not can_view(conn, user, c) or not in_audience(conn, user, c):
            raise ServiceError("Сбор не найден", 404, "not_found")
        if c["status"] != "open" or (c["deadline_at"] and _dt(c["deadline_at"], "Срок") <= svc.now_local()):
            raise ServiceError("Сбор не идёт", 409, "collection_closed")
        p = _participant(conn, collection_id, user["id"])
        if p and p["status"] in ("requested", "joined"):
            raise ServiceError("Вы уже участвуете", 409, "already_participant")
        if c["limit"] and conn.execute(
                "SELECT COUNT(*) FROM collection_participants WHERE collection_id = ? "
                "AND status IN ('invited','requested','joined')", (collection_id,)).fetchone()[0] >= c["limit"]:
            raise ServiceError("Мест нет", 409, "collection_full")
        if version != c["version"]:
            raise ServiceError("Условия изменились — прочитайте новые", 409, "terms_changed")
        terms = _terms_of(conn, c)
        amount = _check_amount(conn, c, terms, amount, p["amount"] if p and p["status"] == "invited" else None)
        terms_id = _terms_row(conn, collection_id, c["version"])["id"]
        requested = bool(c["approval"]) and not (p and p["status"] == "invited")
        tx_id = None
        if not requested and amount:
            tx = finance.record(conn, user_id=user["id"], type="deduction", amount=amount,
                                reason=f"Взнос в сбор «{c['title']}»", actor_tg=user["telegram_id"],
                                link_kind="collection", link_id=collection_id)
            tx_id = tx["id"]
        status = "requested" if requested else "joined"
        if p:
            _set_participant(conn, p, status=status, amount=amount, terms_id=terms_id, tx_id=tx_id,
                             consent_at=now_iso(), decided_by=None, decided_at=None, reason=None)
        else:
            conn.execute("""INSERT INTO collection_participants (collection_id, user_id, status, terms_id, amount,
                               tx_id, consent_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (collection_id, user["id"], status, terms_id, amount, tx_id, now_iso(), now_iso(), now_iso()))
        _history(conn, collection_id, f"{full_name(user)} " + ("подал заявку" if requested else "участвует") +
                 (f" ({amount} ₽)" if amount else " (без взноса)"), user["telegram_id"])
        _audit(conn, user["telegram_id"],
               "collection_participant_requested" if requested else "collection_participant_joined",
               "collection_participant", user["id"], new={"collection": collection_id, "amount": amount, "tx": tx_id})
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"],
                  event_type="FUND_COLLECTION_REQUESTED" if requested else "FUND_COLLECTION_JOINED",
                  key=key, new={"collection": collection_id, "amount": amount})
    return my_card(conn, user, collection_id)


def leave(conn, user: dict, collection_id: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_LEFT")
        if rep is not None:
            return my_card(conn, user, collection_id)
        c = _get(conn, collection_id)
        p = _participant(conn, collection_id, user["id"])
        if p is None or p["status"] != "joined":
            raise ServiceError("Вы не участник сбора", 409, "bad_status")
        if c["status"] not in ("open", "paused"):
            raise ServiceError("Срок отмены прошёл — напишите организатору", 409, "cancel_closed")
        terms = json.loads(conn.execute("SELECT terms FROM collection_terms WHERE id = ?",
                                        (p["terms_id"],)).fetchone()[0]) if p["terms_id"] else _terms_of(conn, c)
        now = svc.now_local()
        if not terms.get("free_cancel_until") or _dt(terms["free_cancel_until"], "Срок") > now:
            refund = True
        elif terms["late_cancel"]:
            refund = bool(terms["late_refund"])
        else:
            raise ServiceError("Срок отмены прошёл — напишите организатору", 409, "cancel_closed")
        refunded = _refund_withheld(conn, c, p, user["telegram_id"]) if refund else 0
        _release_obligation(conn, p, user["telegram_id"], "Выход из сбора")
        _set_participant(conn, p, status="left", decided_by=user["telegram_id"], decided_at=now_iso())
        _history(conn, collection_id, f"{full_name(user)} вышел из сбора" +
                 (f", возвращено {refunded} ₽" if refunded else ""), user["telegram_id"])
        _audit(conn, user["telegram_id"], "collection_participant_left", "collection_participant", p["id"],
               new={"refunded": refunded})
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_COLLECTION_LEFT",
                  key=key, new={"collection": collection_id})
    return my_card(conn, user, collection_id)


def decline(conn, user: dict, collection_id: int, key: str) -> dict:
    _require_write(conn, owner=False)
    _check_key(key)
    with transaction(conn):
        rep = fund._repeat(conn, key, "FUND_COLLECTION_DECLINED")
        if rep is not None:
            return my_card(conn, user, collection_id)
        c = _get(conn, collection_id)
        p = _participant(conn, collection_id, user["id"])
        if p is None or p["status"] not in ("invited", "requested"):
            raise ServiceError("Нет приглашения или заявки", 409, "bad_status")
        _set_participant(conn, p, status="declined", decided_by=user["telegram_id"], decided_at=now_iso())
        _history(conn, collection_id, f"{full_name(user)} отклонил приглашение/отозвал заявку", user["telegram_id"])
        _audit(conn, user["telegram_id"], "collection_participant_declined", "collection_participant", p["id"])
        log_event(conn, user_id=user["id"], actor_id=user["telegram_id"], event_type="FUND_COLLECTION_DECLINED",
                  key=key, new={"collection": collection_id})
    return my_card(conn, user, collection_id)


def on_tx_cancelled(conn, tx: dict, actor: dict, reason: str) -> None:
    """Зацепка finance.cancel: обязательство аннулировано владельцем прямо в журнале денег. Участник получает
    removed; удержанное в этом пути само не возвращается — это решение владельца. Внутри транзакции cancel."""
    p = fund._row(conn.execute("SELECT * FROM collection_participants WHERE tx_id = ?", (tx["id"],)).fetchone())
    if p is None or p["status"] != "joined":
        return
    c = _get(conn, p["collection_id"])
    why = f"Аннулировано в журнале денег: {reason}"
    _set_participant(conn, p, status="removed", decided_by=actor["telegram_id"], decided_at=now_iso(), reason=why)
    _history(conn, c["id"], f"Обязательство участника №{p['user_id']} аннулировано в журнале денег: {reason}",
             actor["telegram_id"])
    _audit(conn, actor["telegram_id"], "collection_participant_removed", "collection_participant", p["id"], comment=why)


# ---------------------------------------------------------------- scheduler


async def close_due(conn, notifier, now: datetime | None = None) -> list[dict]:
    """Сборы open/paused с прошедшим deadline_at закрываются сами (шаг планировщика, раз в минуту)."""
    now = now or svc.now_local()
    closed = []
    for r in list(conn.execute("SELECT * FROM collections WHERE status IN ('open','paused') AND deadline_at IS NOT NULL "
                               "AND deadline_at <= ?", (now.isoformat(timespec="seconds"),))):
        c = dict(r)
        with transaction(conn):
            _close(conn, c, "Закрыт по сроку", 0)
        closed.append(_get(conn, c["id"]))
        for p in conn.execute("SELECT * FROM collection_participants WHERE collection_id = ? AND status = 'joined'",
                              (c["id"],)):
            am = tx_amounts(conn, dict(p))
            if am["left"] > 0:
                user = svc.get_user(conn, p["user_id"])
                if user is not None:
                    notifier.spawn(notifier.collection_closed(_get(conn, c["id"]), user, am["left"]))
        _notify_owners(conn, notifier, f"Сбор «{c['title']}» закрылся по сроку.", _get(conn, c["id"]))
    return closed