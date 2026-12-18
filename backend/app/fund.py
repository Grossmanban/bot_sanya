"""«Финансы владельца» (11.12, ТЗ финансовой системы): безопасная основа.

Отдельный журнал фонда fund_ops (только дополняется) — НЕ журнал денег сотрудника (finance.py):
фонд в financial_transactions не пишет. Три бюджета (ops/team/reserve), распределение поступлений
версиями (сумма ровно 100, новая версия — только будущие взносы), начисления (одно исходное событие =
одна строка, event_key уникален), задачи пополнения («Деньги внесены» полностью/частично, объединение,
аннулирование невнесённой части), расходы с возвратами и фото чеков, ручная сверка, корректировки,
аудит (только дополняется). Право finance — только владелец (permissions.py), грантом не выдаётся.
Автоматические источники (этап 2): налог на лень, штрафы компании и рефералы начисляются сверкой
sync_events — событие = сам факт, ключ вида lazy:<выплата>:<сотрудник> (версия выплаты — в колонке
payout_version), fine:<штраф>:<выплата|manual>, referral:<заявка>:<этап>, collection:<обязательство>,
subscription:<период> (процент — индивидуальный, записанный у периода).
Каждое изменение — одна транзакция + строка аудита + event_logs с ключом идемпотентности (сверка в event_logs
не пишет: её идемпотентность — уникальный event_key и сравнение с текущим состоянием).
Чтение всегда возвращает настоящие данные владельцу (enabled в ответах показывает, включена ли система);
изменяющие запросы при выключенной системе — 409 finance_disabled, кроме настроек фонда."""

import json
import sqlite3
import time
from bisect import bisect_right
from datetime import date, timedelta

from . import app_settings
from . import media
from .db import transaction
from .services import ServiceError, _check_key, full_name, get_user, log_event, now_iso, parse_date

CATEGORIES = ("ops", "team", "reserve")
CATEGORY_TITLES = {"ops": "Операционные", "team": "Команда", "reserve": "Резерв"}
MODULES = ("finance_mod_calc", "finance_mod_payouts", "finance_mod_subscriptions", "finance_mod_referrals",
           "finance_mod_fines", "finance_mod_collections", "finance_mod_notify", "finance_mod_analytics")
FINANCE_KEYS = ("finance_enabled", *MODULES, "finance_reserve_target", "finance_big_expense",
                "finance_lazy_mode", "finance_referral_mode")
TASK_OPEN = ("pending", "partial", "check")
TASK_LEFT_OPEN = ("pending", "partial", "check")  # остаток больше нуля только у открытых задач
SYSTEM = {"id": 0, "telegram_id": 0}  # действия сверки — от «Системы» (created_by = 0)
AUTO_KINDS = ("lazy_tax", "company_fine", "referral", "collection", "subscription")  # начисления сверки (не ручные)
OP_KINDS = ("inflow", "expense", "refund", "correction", "annul")
KIND_TITLES = {"inflow": "Поступление", "expense": "Расход", "refund": "Возврат", "correction": "Корректировка",
               "annul": "Аннулирование"}
TASK_TITLES = {"pending": "Ждёт взноса", "partial": "Внесено частично", "full": "Внесено полностью",
               "check": "Требует проверки", "adjusted": "Скорректирована", "annulled": "Аннулирована"}
EXPENSE_TITLES = {"draft": "Черновик", "planned": "Запланирован", "posted": "Проведён", "annulled": "Аннулирован",
                  "partial_refund": "Частичный возврат", "refunded": "Возвращён"}
EXPENSE_FREE = ("draft", "planned")  # правятся свободно, журнал не трогают, только у них фото чеков
MAX_TITLE = 120
MAX_TEXT = 500
MAX_MEDIA = 10
LIST_LIMIT = 50
LIST_MAX = 200


# ---------------------------------------------------------------- helpers


def settings(conn: sqlite3.Connection) -> dict:
    values = app_settings.get_all(conn)
    return {k: values[k] for k in FINANCE_KEYS}


def enabled(conn: sqlite3.Connection) -> bool:
    return settings(conn)["finance_enabled"]


def _require_enabled(conn: sqlite3.Connection) -> None:
    if not enabled(conn):
        raise ServiceError("Финансовая система выключена — включите её в настройках раздела", 409, "finance_disabled")


def _audit(conn, actor, action, entity, entity_id=None, old=None, new=None, comment=None) -> None:
    conn.execute("""INSERT INTO fund_audit (created_at, created_by, action, entity, entity_id, old_value, new_value,
                       comment) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                 (now_iso(), actor["telegram_id"], action, entity, entity_id,
                  json.dumps(old, ensure_ascii=False) if old is not None else None,
                  json.dumps(new, ensure_ascii=False) if new is not None else None, comment))


def _op(conn, actor, *, kind, category, delta, comment=None, source_id=None, task_id=None, accrual_id=None,
        expense_id=None, payment_id=None, split_rule_id=None, reverses_id=None, corrects_id=None) -> int:
    cur = conn.execute("""INSERT INTO fund_ops (kind, category, delta, source_id, task_id, accrual_id, expense_id,
                             payment_id, split_rule_id, reverses_id, corrects_id, comment, created_at, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (kind, category, delta, source_id, task_id, accrual_id, expense_id, payment_id, split_rule_id,
                        reverses_id, corrects_id, comment, now_iso(), actor["telegram_id"]))
    return cur.lastrowid


def balances(conn: sqlite3.Connection) -> dict:
    sums = {r["category"]: r["s"] for r in conn.execute("SELECT category, SUM(delta) AS s FROM fund_ops GROUP BY category")}
    out = {c: int(sums.get(c) or 0) for c in CATEGORIES}
    out["total"] = sum(out.values())
    return out


def _row(r) -> dict | None:
    return dict(r) if r is not None else None


def _get(conn, table: str, entity_id: int, what: str) -> dict:
    row = _row(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (entity_id,)).fetchone())
    if row is None:
        raise ServiceError(f"{what} не найден", 404, "not_found")
    return row


def _loads(value, default):
    return json.loads(value) if value else default


def _split(conn) -> dict:
    return _row(conn.execute("SELECT * FROM fund_split_rules ORDER BY id DESC LIMIT 1").fetchone())


def _source(conn, source_id: int) -> dict:
    return _get(conn, "fund_sources", source_id, "Источник")


def _accrual(conn, accrual_id: int) -> dict:
    return _get(conn, "fund_accruals", accrual_id, "Начисление")


def _task(conn, task_id: int) -> dict:
    return _get(conn, "fund_tasks", task_id, "Задача")


def _expense(conn, expense_id: int) -> dict:
    return _get(conn, "fund_expenses", expense_id, "Расход")


def _names(conn) -> dict:
    return {r["telegram_id"]: full_name(dict(r)) for r in conn.execute("SELECT telegram_id, first_name, last_name FROM users")}


def _actor_name(names: dict, created_by: int) -> str:
    if created_by == 0:
        return "Система"
    return names.get(created_by, str(created_by))


def _repeat(conn, key: str, event_type: str) -> dict | None:
    """Общий guard повтора для всех изменяющих маршрутов фонда. Ключа нет — None (действие выполняется).
    Ключ занят этим же действием — записанный результат. Ключ занят другим действием (фонда или чужого
    модуля) — 409 idempotency_key_reused, ничего не меняется."""
    rows = conn.execute("SELECT event_type, new_value FROM event_logs WHERE idempotency_key = ?", (key,)).fetchall()
    if not rows:
        return None
    for r in rows:
        if r["event_type"] == event_type:
            return _loads(r["new_value"], {})
    raise ServiceError("Ключ уже использован другим действием", 409, "idempotency_key_reused")


def _int(value, what: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ServiceError(f"{what} — целое число рублей", 422, "bad_amount")
    if minimum is not None and value < minimum:
        raise ServiceError(f"{what} — не меньше {minimum}", 422, "bad_amount")
    return value


def _text(value, what: str, limit: int = MAX_TEXT) -> str | None:
    value = " ".join((value or "").split())[:limit]
    return value or None


def _title(value) -> str:
    value = " ".join((value or "").split())[:MAX_TITLE]
    if not value:
        raise ServiceError("Напишите название", 422, "title_required")
    return value


def _reason(value) -> str:
    value = _text(value, "Причина")
    if not value:
        raise ServiceError("Укажите причину", 422, "reason_required")
    return value


def _page(limit, offset) -> tuple[int, int]:
    return min(max(limit, 1), LIST_MAX), max(offset, 0)


def _history(conn, task: dict, text: str) -> None:
    # история читается из базы свежей: две записи подряд не затирают друг друга
    row = conn.execute("SELECT history FROM fund_tasks WHERE id = ?", (task["id"],)).fetchone()
    history = _loads(row[0], [])
    history.append({"at": now_iso(), "text": text})
    conn.execute("UPDATE fund_tasks SET history = ?, updated_at = ? WHERE id = ?",
                 (json.dumps(history, ensure_ascii=False), now_iso(), task["id"]))


def _detail(conn, accruals: list[dict], category: str | None = None) -> list[dict]:
    """Разбор задачи по источникам: сколько начислений и рублей от каждого. Строка сборов несёт category
    задачи (бюджет целевого взноса), если он есть."""
    by_source: dict[int, dict] = {}
    for a in accruals:
        src = _source_of(conn, a)
        key = src["id"] if src else 0
        d = by_source.setdefault(key, {"source_id": src["id"] if src else None,
                                       "kind": src["kind"] if src else a["kind"],
                                       "title": src["title"] if src else a["kind"], "count": 0, "amount": 0})
        d["count"] += 1
        d["amount"] += a["amount"]
        if a["kind"] == "collection" and category:
            d["category"] = category
    return list(by_source.values())


def _source_of(conn, accrual: dict) -> dict | None:
    if accrual["rule_id"] is None:
        return None
    return _row(conn.execute("""SELECT s.* FROM fund_sources s JOIN fund_source_rules r ON r.source_id = s.id
                                WHERE r.id = ?""", (accrual["rule_id"],)).fetchone())


def _task_left(t: dict) -> int:
    return t["amount"] - t["paid"] if t["status"] in TASK_LEFT_OPEN else 0


def _recalc_task(conn, task_id: int) -> dict:
    """Единый пересчёт суммы и статуса открытой задачи: paid = 0 → pending, 0 < paid < amount → partial,
    paid ≥ amount (и paid > 0) → full с closed_at. Вызывается везде, где меняются сумма задачи или взносы.
    Этап 2: detail всегда свежий (разбор по живым начислениям); пустая открытая задача без взносов закрывается
    сама (annulled); живое начисление с excess > 0 ставит задаче check — взнос и правка его не сбрасывают."""
    task = _task(conn, task_id)
    accruals = [_row(r) for r in conn.execute(
        "SELECT * FROM fund_accruals WHERE task_id = ? AND status != 'void' ORDER BY id", (task_id,))]
    amount = sum(a["amount"] for a in accruals)
    excess = sum(a["excess"] for a in accruals)
    status, closed_at = task["status"], task["closed_at"]
    if excess > 0 and task["status"] in ("full", "adjusted"):
        # деньги уже внесены, а событие вернуло меньше ожидаемого — задача снова требует проверки
        status, closed_at = "check", None
        _history(conn, task, f"Выплата изменилась после взноса: внесено {task['paid']} ₽, "
                             f"ожидается теперь {amount - excess} ₽")
        _audit(conn, SYSTEM, "task_check", "task", task_id,
               old={"status": task["status"]}, new={"status": "check", "excess": excess})
    elif task["status"] in TASK_OPEN:
        paid = task["paid"]
        if not accruals and paid == 0:
            status, closed_at = "annulled", now_iso()
            _history(conn, task, "Закрыта: начислений не осталось")
            _audit(conn, SYSTEM, "task_auto_closed", "task", task_id,
                   old={"status": task["status"]}, new={"status": "annulled"})
        elif excess > 0:
            status, closed_at = "check", None
            if task["status"] != "check":
                _history(conn, task, f"Выплата изменилась после взноса: внесено {paid} ₽, "
                                     f"ожидается теперь {amount - excess} ₽")
                _audit(conn, SYSTEM, "task_check", "task", task_id,
                       old={"status": task["status"]}, new={"status": "check", "excess": excess})
        elif paid == 0:
            status, closed_at = "pending", None
        elif paid < amount:
            status, closed_at = "partial", None
        else:
            status = "full"
            closed_at = closed_at or now_iso()
    conn.execute("UPDATE fund_tasks SET amount = ?, status = ?, closed_at = ?, detail = ?, updated_at = ? WHERE id = ?",
                 (amount, status, closed_at, json.dumps(_detail(conn, accruals, task["category"]), ensure_ascii=False),
                  now_iso(), task_id))
    return _task(conn, task_id)


# ---------------------------------------------------------------- settings (работают и при выключенной системе)


def update_settings(conn, actor, changes: dict, key: str) -> dict:
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SETTINGS") is not None:
            return settings(conn)
        old = settings(conn)
        clean: dict = {}
        for k, v in changes.items():
            if k not in FINANCE_KEYS:
                raise ServiceError(f"Не настройка фонда: {k}", 422, "bad_setting")
            kind = app_settings.SCHEMA[k][1]
            if kind == "bool":
                if not isinstance(v, bool):
                    raise ServiceError("Ожидается да/нет", 422, "bad_setting")
            elif kind.startswith("choice:"):
                if v not in kind[7:].split("|"):
                    raise ServiceError("Недопустимое значение режима", 422, "bad_value")
            else:
                _int(v, "Сумма", 0)
                if v > 10_000_000:
                    raise ServiceError("Сумма от 0 до 10000000", 422, "bad_setting")
            clean[k] = v
        if not clean:
            raise ServiceError("Нечего менять", 422, "nothing")
        new_enabled = clean.get("finance_enabled", old["finance_enabled"])
        for m in MODULES:
            if clean.get(m) and not old[m] and not new_enabled:
                raise ServiceError("Модуль нельзя включить, пока выключена вся система", 422,
                                   "finance_module_requires_system")
        # выключение системы флажки модулей не меняет — они просто не трогаются
        conn.executemany(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [(k, "1" if v is True else "0" if v is False else str(v)) for k, v in clean.items()])
        new = settings(conn)
        _audit(conn, actor, "settings", "settings", None, old={k: old[k] for k in clean},
               new={k: new[k] for k in clean})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SETTINGS", key=key,
                  new={k: new[k] for k in clean})
    return settings(conn)


# ---------------------------------------------------------------- split


def split_view(conn) -> dict:
    return {"current": _split(conn),
            "history": [_row(r) for r in conn.execute("SELECT * FROM fund_split_rules ORDER BY id DESC LIMIT 20")]}


def set_split(conn, actor, ops: int, team: int, reserve: int, note: str | None, key: str) -> dict:
    _require_enabled(conn)
    for v in (ops, team, reserve):
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
            raise ServiceError("Проценты — целые числа от 0 до 100", 422, "bad_split")
    if ops + team + reserve != 100:
        raise ServiceError("Сумма распределения должна быть ровно 100 %", 422, "bad_split")
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SPLIT") is not None:
            return split_view(conn)
        cur = conn.execute("INSERT INTO fund_split_rules (ops_pct, team_pct, reserve_pct, created_at, created_by, note) "
                           "VALUES (?, ?, ?, ?, ?, ?)",
                           (ops, team, reserve, now_iso(), actor["telegram_id"], _text(note, "Заметка")))
        _audit(conn, actor, "split", "split", cur.lastrowid, new={"ops": ops, "team": team, "reserve": reserve})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SPLIT", key=key,
                  new={"split": cur.lastrowid})
    return split_view(conn)


# ---------------------------------------------------------------- sources


def sources_view(conn) -> dict:
    return {"items": [_row(r) for r in conn.execute("SELECT * FROM fund_sources ORDER BY builtin DESC, id")],
            "rules": [_row(r) for r in conn.execute("SELECT * FROM fund_source_rules ORDER BY id DESC LIMIT 20")]}


def add_source(conn, actor, title: str, key: str) -> dict:
    _require_enabled(conn)
    title = _title(title)
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_SOURCE_CREATED")
        if rep is not None:
            return {"source": _source(conn, rep["source"])}
        cur = conn.execute("INSERT INTO fund_sources (kind, title, builtin, created_at) VALUES ('custom', ?, 0, ?)",
                           (title, now_iso()))
        source_id = cur.lastrowid
        conn.execute("INSERT INTO fund_source_rules (source_id, percent, fixed_amount, created_at, created_by) "
                     "VALUES (?, NULL, NULL, ?, ?)", (source_id, now_iso(), actor["telegram_id"]))
        _audit(conn, actor, "source_created", "source", source_id, new={"title": title, "kind": "custom"})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SOURCE_CREATED", key=key,
                  new={"source": source_id})
    return {"source": _source(conn, source_id)}


def patch_source(conn, actor, source_id: int, changes: dict, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SOURCE_PATCHED") is not None:
            return {"source": _source(conn, source_id)}
        source = _source(conn, source_id)
        if source["archived"]:
            raise ServiceError("Источник в архиве", 409, "archived")
        allowed = {"title"}
        if source["kind"] == "referral":
            allowed.add("fixed_amount")
        elif source["kind"] in ("subscription", "lazy_tax", "company_fine", "collection"):
            allowed.add("percent")
        # custom и manual — только название; встроенному можно менять только то, что у него есть
        clean = {}
        for k, v in changes.items():
            if k not in allowed:
                raise ServiceError(f"У этого источника нельзя менять {k}", 422, "bad_field")
            if k == "title":
                clean[k] = _title(v)
            elif k == "percent":
                if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 100:
                    raise ServiceError("Процент — целое число от 0 до 100", 422, "bad_percent")
                clean[k] = v
            else:
                clean[k] = _int(v, "Сумма", 0)
        if not clean:
            raise ServiceError("Нечего менять", 422, "nothing")
        sets = ", ".join(f"{k} = ?" for k in clean)
        conn.execute(f"UPDATE fund_sources SET {sets} WHERE id = ?", (*clean.values(), source_id))
        updated = _source(conn, source_id)
        conn.execute("INSERT INTO fund_source_rules (source_id, percent, fixed_amount, created_at, created_by) "
                     "VALUES (?, ?, ?, ?, ?)",
                     (source_id, updated["percent"], updated["fixed_amount"], now_iso(), actor["telegram_id"]))
        _audit(conn, actor, "source_patched", "source", source_id,
               old={k: source[k] for k in clean}, new={k: updated[k] for k in clean})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SOURCE_PATCHED", key=key,
                  new={"source": source_id, **clean})
    return {"source": _source(conn, source_id)}


def archive_source(conn, actor, source_id: int, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SOURCE_ARCHIVED") is not None:
            return {"source": _source(conn, source_id)}
        source = _source(conn, source_id)
        if source["builtin"]:
            raise ServiceError("Встроенный источник нельзя убрать", 422, "builtin_source")
        used = conn.execute("""SELECT 1 FROM fund_ops WHERE source_id = ?
                               UNION SELECT 1 FROM fund_accruals a JOIN fund_source_rules r ON a.rule_id = r.id
                               WHERE r.source_id = ? LIMIT 1""", (source_id, source_id)).fetchone()
        if used:
            raise ServiceError("На источник уже есть ссылки — его нельзя убрать в архив", 409, "in_use")
        conn.execute("UPDATE fund_sources SET archived = 1 WHERE id = ?", (source_id,))
        _audit(conn, actor, "source_archived", "source", source_id, old={"archived": 0}, new={"archived": 1})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SOURCE_ARCHIVED", key=key,
                  new={"source": source_id})
    return {"source": _source(conn, source_id)}


# ---------------------------------------------------------------- accruals


def accrual_view(conn, a: dict, names: dict | None = None) -> dict:
    src = _source_of(conn, a)
    user = _row(conn.execute("SELECT * FROM users WHERE id = ?", (a["user_id"],)).fetchone()) if a["user_id"] else None
    left = a["amount"] - a["paid"] if a["status"] in ("queued", "in_task") else 0
    out = {**a, "source": {"id": src["id"], "title": src["title"]} if src else None,
           "user_name": full_name(user) if user else None, "left": left,
           "changes": [_row(r) for r in conn.execute("SELECT * FROM fund_accrual_changes WHERE accrual_id = ? ORDER BY id",
                                                     (a["id"],))]}
    if a["kind"] == "collection":
        c = _accrual_collection(conn, a)
        out["collection_id"] = c["id"] if c else None
        out["collection_title"] = c["title"] if c else None
    if a["kind"] == "subscription":
        s = _row(conn.execute("""SELECT s.id, s.title FROM subscriptions s JOIN subscription_members m
                                 ON m.subscription_id = s.id JOIN subscription_periods p ON p.member_id = m.id
                                 WHERE p.id = ?""", (int(a["event_key"].split(":")[1]),)).fetchone())
        out["subscription_id"] = s["id"] if s else None
        out["subscription_title"] = s["title"] if s else None
    return out


def accruals_view(conn, status: str | None = None, kind: str | None = None, task_id: int | None = None,
                  limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    where, params = [], []
    if status:
        where.append("status = ?")
        params.append(status)
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if task_id is not None:
        where.append("task_id = ?")
        params.append(task_id)
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM fund_accruals{sql}", params).fetchone()[0]
    items = [accrual_view(conn, _row(r)) for r in conn.execute(
        f"SELECT * FROM fund_accruals{sql} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    return {"items": items, "total": total, "enabled": enabled(conn)}


def add_accrual(conn, actor, source_id: int, amount: int, comment: str | None, place: str, key: str) -> dict:
    _require_enabled(conn)
    amount = _int(amount, "Сумма начисления", 1)
    if place not in ("queue", "task"):
        raise ServiceError("Куда положить начисление: queue или task", 422, "bad_place")
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_ACCRUAL_CREATED")
        if rep is not None:
            a = _accrual(conn, rep["accrual"])
            return {"accrual": accrual_view(conn, a), "task": task_view(conn, rep["task"]) if rep.get("task") else None}
        source = _source(conn, source_id)
        if source["archived"] or source["kind"] not in ("manual", "custom"):
            raise ServiceError("Ручное начисление — только из источника «Ручное пополнение» или своего", 422,
                               "bad_source")
        rule_id = conn.execute("SELECT id FROM fund_source_rules WHERE source_id = ? ORDER BY id DESC LIMIT 1",
                               (source_id,)).fetchone()[0]
        cur = conn.execute("""INSERT INTO fund_accruals (event_key, kind, amount, rule_id, status, created_at)
                              VALUES (?, ?, ?, ?, 'queued', ?)""",
                           (f"manual:{key}", source["kind"], amount, rule_id, now_iso()))
        accrual_id = cur.lastrowid
        task = None
        if place == "task":
            task = _make_task(conn, actor, [_accrual(conn, accrual_id)], comment)
        _audit(conn, actor, "accrual_created", "accrual", accrual_id,
               new={"amount": amount, "source": source_id, "place": place}, comment=_text(comment, "Комментарий"))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_ACCRUAL_CREATED", key=key,
                  new={"accrual": accrual_id, "task": task["id"] if task else None})
    return {"accrual": accrual_view(conn, _accrual(conn, accrual_id)),
            "task": task_view(conn, task["id"]) if task else None}


def void_accrual(conn, actor, accrual_id: int, reason: str | None, key: str) -> dict:
    _require_enabled(conn)
    reason = _reason(reason)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_ACCRUAL_VOIDED") is not None:
            return {"accrual": accrual_view(conn, _accrual(conn, accrual_id))}
        a = _accrual(conn, accrual_id)
        if a["status"] != "queued":
            raise ServiceError("Аннулировать можно только ожидающее начисление (в задаче — через задачу)", 422,
                               "not_queued")
        conn.execute("UPDATE fund_accruals SET status = 'void', voided_at = ?, void_reason = ? WHERE id = ?",
                     (now_iso(), reason, accrual_id))
        _audit(conn, actor, "accrual_voided", "accrual", accrual_id, old={"status": a["status"]},
               new={"status": "void"}, comment=reason)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_ACCRUAL_VOIDED", key=key,
                  new={"accrual": accrual_id})
    return {"accrual": accrual_view(conn, _accrual(conn, accrual_id))}


def adjust_accrual(conn, actor, accrual_id: int, amount: int, reason: str | None, key: str) -> dict:
    _require_enabled(conn)
    amount = _int(amount, "Новая сумма", 1)
    reason = _reason(reason)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_ACCRUAL_ADJUSTED") is not None:
            a = _accrual(conn, accrual_id)
            return {"accrual": accrual_view(conn, a), "task": task_view(conn, a["task_id"]) if a["task_id"] else None}
        a = _accrual(conn, accrual_id)
        if a["status"] not in ("queued", "in_task"):
            raise ServiceError("Менять сумму можно только у ожидающего начисления", 422, "not_adjustable")
        if amount < a["paid"]:
            raise ServiceError("Новая сумма не может быть меньше уже внесённого", 422, "below_paid")
        status = "filled" if a["status"] == "in_task" and a["paid"] >= amount else a["status"]
        conn.execute("UPDATE fund_accruals SET amount = ?, status = ? WHERE id = ?", (amount, status, accrual_id))
        conn.execute("""INSERT INTO fund_accrual_changes (accrual_id, old_amount, new_amount, reason, created_at,
                           created_by) VALUES (?, ?, ?, ?, ?, ?)""",
                     (accrual_id, a["amount"], amount, reason, now_iso(), actor["telegram_id"]))
        task = None
        if a["task_id"]:
            old_status = _task(conn, a["task_id"])["status"]
            task = _recalc_task(conn, a["task_id"])
            if old_status in TASK_OPEN and task["status"] == "full":
                _history(conn, task, "Сумма изменилась, внесено всё — задача закрыта")
                _audit(conn, actor, "task_closed_by_adjust", "task", task["id"],
                       old={"status": old_status}, new={"status": "full"})
            _history(conn, task, f"Начисление № {accrual_id}: сумма {a['amount']} → {amount} ₽ ({reason})")
        _audit(conn, actor, "accrual_adjusted", "accrual", accrual_id, old={"amount": a["amount"]},
               new={"amount": amount}, comment=reason)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_ACCRUAL_ADJUSTED", key=key,
                  new={"accrual": accrual_id, "amount": amount})
    a = _accrual(conn, accrual_id)
    return {"accrual": accrual_view(conn, a), "task": task_view(conn, a["task_id"]) if a["task_id"] else None}


# ---------------------------------------------------------------- tasks


def _make_task(conn, actor, accruals: list[dict], comment: str | None, payout_ids: list | None = None) -> dict:
    amount = sum(a["amount"] for a in accruals)
    # бюджет целевого взноса: если все начисления — от сборов с одним и тем же непустым category, задача
    # получает этот бюджет (взнос пойдёт одной строкой туда); иначе — пусто (по процентам)
    category = None
    if accruals and all(a["kind"] == "collection" for a in accruals):
        cats = {(_accrual_collection(conn, a) or {}).get("category") for a in accruals}
        if len(cats) == 1:
            category = next(iter(cats)) or None
    stamp = now_iso()
    cur = conn.execute("""INSERT INTO fund_tasks (status, amount, paid, detail, payout_ids, category, created_at,
                             updated_at, history) VALUES ('pending', ?, 0, ?, ?, ?, ?, ?, ?)""",
                       (amount, json.dumps(_detail(conn, accruals, category), ensure_ascii=False),
                        json.dumps(payout_ids or []), category, stamp, stamp,
                        json.dumps([{"at": stamp, "text": "Задача создана"}], ensure_ascii=False)))
    task_id = cur.lastrowid
    for a in accruals:
        conn.execute("INSERT INTO fund_task_items (task_id, accrual_id) VALUES (?, ?)", (task_id, a["id"]))
        conn.execute("UPDATE fund_accruals SET status = 'in_task', task_id = ? WHERE id = ?", (task_id, a["id"]))
    task = _recalc_task(conn, task_id)
    if comment:
        text = _text(comment, "Комментарий")
        if text:
            _history(conn, task, text)
    return _task(conn, task_id)


def _task_item(conn, t: dict) -> dict:
    count = conn.execute("SELECT COUNT(*) FROM fund_accruals WHERE task_id = ?", (t["id"],)).fetchone()[0]
    excess = conn.execute("SELECT COALESCE(SUM(excess), 0) FROM fund_accruals WHERE task_id = ? AND status != 'void'",
                          (t["id"],)).fetchone()[0]
    return {**t, "left": _task_left(t), "excess": int(excess), "detail": _loads(t["detail"], []),
            "payout_ids": _loads(t["payout_ids"], []), "history": _loads(t["history"], []),
            "accruals_count": count}


def task_view(conn, task_id: int) -> dict:
    t = _task(conn, task_id)
    accruals = [_row(r) for r in conn.execute("SELECT * FROM fund_accruals WHERE task_id = ? ORDER BY id", (task_id,))]
    return {**_task_item(conn, t),
            "accruals": [accrual_view(conn, a) for a in accruals],
            "payments": [_row(r) for r in conn.execute("SELECT * FROM fund_payments WHERE task_id = ? ORDER BY id",
                                                       (task_id,))]}


def tasks_view(conn, status: str | None = None, limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    where, params = "", []
    if status == "open":
        where = f" WHERE status IN ({','.join('?' * len(TASK_OPEN))})"
        params = list(TASK_OPEN)
    elif status:
        where = " WHERE status = ?"
        params = [status]
    total = conn.execute(f"SELECT COUNT(*) FROM fund_tasks{where}", params).fetchone()[0]
    items = [_task_item(conn, _row(r)) for r in conn.execute(
        f"SELECT * FROM fund_tasks{where} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    return {"items": items, "total": total, "enabled": enabled(conn)}


def create_task(conn, actor, accrual_ids: list[int] | None, comment: str | None, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_TASK_CREATED")
        if rep is not None:
            return {"task": task_view(conn, rep["task"])}
        if accrual_ids:
            accruals = [_accrual(conn, i) for i in dict.fromkeys(accrual_ids)]
            if any(a["status"] != "queued" for a in accruals):
                raise ServiceError("В задачу можно взять только ожидающие начисления", 422, "not_queued")
        else:
            accruals = [_row(r) for r in conn.execute("SELECT * FROM fund_accruals WHERE status = 'queued' ORDER BY id")]
        if not accruals:
            raise ServiceError("Нет ожидающих начислений для задачи", 422, "nothing")
        task = _make_task(conn, actor, accruals, comment)
        _audit(conn, actor, "task_created", "task", task["id"],
               new={"amount": task["amount"], "accruals": [a["id"] for a in accruals]})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_TASK_CREATED", key=key,
                  new={"task": task["id"]})
    return {"task": task_view(conn, task["id"])}


def pay_task(conn, actor, task_id: int, amount: int, comment: str | None, key: str) -> dict:
    _require_enabled(conn)
    amount = _int(amount, "Сумма взноса", 1)
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_TASK_PAID")
        if rep is not None:
            return {"task": task_view(conn, task_id),
                    "payment": _row(conn.execute("SELECT * FROM fund_payments WHERE id = ?",
                                                 (rep.get("payment"),)).fetchone())}
        task = _task(conn, task_id)
        if task["status"] not in TASK_OPEN:
            raise ServiceError("Задача уже закрыта — взнос не принимается", 422, "task_closed")
        left = task["amount"] - task["paid"]
        if amount > left:
            raise ServiceError(f"Взнос больше остатка задачи ({left} ₽) — превышение только отдельной корректировкой",
                               422, "too_much")
        split = _split(conn)
        cur = conn.execute("INSERT INTO fund_payments (task_id, amount, split_rule_id, created_at, created_by) "
                           "VALUES (?, ?, ?, ?, ?)", (task_id, amount, split["id"], now_iso(), actor["telegram_id"]))
        payment_id = cur.lastrowid
        if task["category"]:
            # целевой взнос (сборы с бюджетом): одной строкой в свой бюджет; проценты на него не действуют
            _op(conn, actor, kind="inflow", category=task["category"], delta=amount, task_id=task_id,
                payment_id=payment_id, split_rule_id=split["id"], comment=_text(comment, "Комментарий"))
        else:
            team = amount * split["team_pct"] // 100
            reserve = amount * split["reserve_pct"] // 100
            ops = amount - team - reserve  # остаток деления — в ops, сумма трёх строк ровно равна взносу
            for category, delta in (("ops", ops), ("team", team), ("reserve", reserve)):
                if delta:  # нулевые доли журнал не пишет (CHECK delta != 0): 1 ₽ при 50/20/30 — одна строка ops
                    _op(conn, actor, kind="inflow", category=category, delta=delta, task_id=task_id, payment_id=payment_id,
                        split_rule_id=split["id"], comment=_text(comment, "Комментарий"))
        remaining = amount
        for r in list(conn.execute("""SELECT * FROM fund_accruals WHERE task_id = ? AND status = 'in_task' ORDER BY id""",
                                   (task_id,))):
            a = _row(r)
            cover = min(remaining, a["amount"] - a["paid"])
            if cover <= 0:
                continue
            paid = a["paid"] + cover
            status = "filled" if paid >= a["amount"] else "in_task"
            conn.execute("UPDATE fund_accruals SET paid = ?, status = ? WHERE id = ?", (paid, status, a["id"]))
            # часть взноса: последующие изменения начисления историю поступлений не переписывают
            conn.execute("INSERT INTO fund_payment_parts (payment_id, accrual_id, amount) VALUES (?, ?, ?)",
                         (payment_id, a["id"], cover))
            remaining -= cover
            if remaining == 0:
                break
        conn.execute("UPDATE fund_tasks SET paid = ?, updated_at = ? WHERE id = ?",
                     (task["paid"] + amount, now_iso(), task_id))
        task = _recalc_task(conn, task_id)
        _history(conn, task, f"Взнос {amount} ₽" + (f" ({_text(comment, 'Комментарий')})" if comment else ""))
        _audit(conn, actor, "task_paid", "task", task_id, old={"paid": task["paid"] - amount},
               new={"paid": task["paid"], "status": task["status"]}, comment=_text(comment, "Комментарий"))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_TASK_PAID", key=key,
                  new={"task": task_id, "payment": payment_id, "amount": amount})
    return {"task": task_view(conn, task_id), "payment": _row(conn.execute(
        "SELECT * FROM fund_payments WHERE id = ?", (payment_id,)).fetchone())}


def annul_task(conn, actor, task_id: int, reason: str | None, key: str) -> dict:
    _require_enabled(conn)
    reason = _reason(reason)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_TASK_ANNULLED") is not None:
            return {"task": task_view(conn, task_id)}
        task = _task(conn, task_id)
        if task["status"] not in TASK_OPEN:
            raise ServiceError("Задача уже закрыта", 422, "task_closed")
        voided = 0
        for r in list(conn.execute("SELECT * FROM fund_accruals WHERE task_id = ? AND status = 'in_task'", (task_id,))):
            a = _row(r)
            # полностью внесённое начисление остаётся filled: деньги внесены, событие состоялось
            conn.execute("UPDATE fund_accruals SET status = 'void', voided_at = ?, void_reason = ? WHERE id = ?",
                         (now_iso(), reason, a["id"]))
            voided += 1
        if not voided and task["paid"] == 0:
            raise ServiceError("В задаче нечего аннулировать", 422, "nothing")
        _recalc_task(conn, task_id)
        status = "annulled" if task["paid"] == 0 else "adjusted"
        conn.execute("UPDATE fund_tasks SET status = ?, closed_at = ?, updated_at = ? WHERE id = ?",
                     (status, now_iso(), now_iso(), task_id))
        _history(conn, _task(conn, task_id), f"Аннулирована невнесённая часть ({reason})")
        _audit(conn, actor, "task_annulled", "task", task_id, old={"status": task["status"]},
               new={"status": status, "voided": voided}, comment=reason)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_TASK_ANNULLED", key=key,
                  new={"task": task_id})
    return {"task": task_view(conn, task_id)}


def merge_tasks(conn, actor, task_ids: list[int], key: str) -> dict:
    _require_enabled(conn)
    ids = list(dict.fromkeys(task_ids or []))
    if len(ids) < 2:
        raise ServiceError("Для объединения нужно минимум две задачи", 422, "bad_tasks")
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_TASKS_MERGED")
        if rep is not None:
            return {"task": task_view(conn, rep["task"])}
        tasks = [_task(conn, i) for i in ids]
        if len({t["category"] for t in tasks}) > 1:
            raise ServiceError("Объединять можно только задачи с одним бюджетом взноса", 422, "category_mismatch")
        for t in tasks:
            if t["status"] not in TASK_OPEN or t["paid"] or conn.execute(
                    "SELECT 1 FROM fund_payments WHERE task_id = ?", (t["id"],)).fetchone():
                raise ServiceError("Объединять можно только задачи без взносов", 422, "has_payments")
        accruals = [_row(r) for r in conn.execute(
            f"SELECT * FROM fund_accruals WHERE task_id IN ({','.join('?' * len(ids))}) AND status = 'in_task' ORDER BY id",
            ids)]
        if not accruals:
            raise ServiceError("В задачах нет начислений", 422, "nothing")
        task = _make_task(conn, actor, accruals, None)
        for t in tasks:
            conn.execute("UPDATE fund_tasks SET status = 'annulled', merged_into = ?, closed_at = ?, updated_at = ? "
                         "WHERE id = ?", (task["id"], now_iso(), now_iso(), t["id"]))
            _history(conn, _task(conn, t["id"]), f"Объединена в задачу № {task['id']}")
        _history(conn, _task(conn, task["id"]), "Создана объединением задач " + ", ".join(f"№ {i}" for i in ids))
        _audit(conn, actor, "tasks_merged", "task", task["id"], new={"merged": ids, "amount": task["amount"]})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_TASKS_MERGED", key=key,
                  new={"task": task["id"], "merged": ids})
    return {"task": task_view(conn, task["id"])}


def check_task(conn, actor, task_id: int, key: str) -> dict:
    """«Проверено: внесённое остаётся в фонде» (этап 2): у живых начислений задачи с excess > 0 excess обнуляется,
    начисление становится filled, задача пересчитывается (full или partial). Система не проверяет банковский
    перевод и не возвращает деньги сама — лишнее остаётся в фонде по решению владельца; если он забрал их со
    счёта, это записывается корректировкой журнала."""
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_TASK_CHECKED") is not None:
            return {"task": task_view(conn, task_id)}
        task = _task(conn, task_id)
        if task["status"] != "check":
            raise ServiceError("Задача не требует проверки", 422, "not_check")
        for r in list(conn.execute("SELECT * FROM fund_accruals WHERE task_id = ? AND status != 'void' AND excess > 0",
                                   (task_id,))):
            a = _row(r)
            comment = f"Внесено больше ожидаемого на {a['excess']} ₽ — остаётся в фонде по решению владельца"
            conn.execute("UPDATE fund_accruals SET excess = 0, status = 'filled' WHERE id = ?", (a["id"],))
            conn.execute("""INSERT INTO fund_accrual_changes (accrual_id, old_amount, new_amount, reason, created_at,
                               created_by) VALUES (?, ?, ?, ?, ?, ?)""",
                         (a["id"], a["amount"], a["amount"], comment, now_iso(), actor["telegram_id"]))
            _audit(conn, actor, "task_checked", "accrual", a["id"],
                   old={"excess": a["excess"]}, new={"excess": 0, "status": "filled"}, comment=comment)
        task = _recalc_task(conn, task_id)
        _history(conn, task, "Проверено: внесённое остаётся в фонде")
        _audit(conn, actor, "task_checked", "task", task_id,
               old={"status": "check"}, new={"status": task["status"]})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_TASK_CHECKED", key=key,
                  new={"task": task_id})
    return {"task": task_view(conn, task_id)}


# ---------------------------------------------------------------- automatic sources: сверка с фактами (этап 2)


def _auto_rule(conn, kind: str) -> dict | None:
    """Действующее правило встроенного источника автоматического начисления."""
    return _row(conn.execute("""SELECT r.* FROM fund_source_rules r JOIN fund_sources s ON s.id = r.source_id
                                WHERE s.kind = ? AND s.builtin = 1 ORDER BY r.id DESC LIMIT 1""", (kind,)).fetchone())


def _base_key(event_key: str) -> str:
    """Базовый ключ события: lazy:<выплата>:<сотрудник>, fine:<штраф>:<выплата|manual>, referral:<заявка>:<этап> —
    три части; collection:<обязательство>, subscription:<период> — две. Суффиксы возрождения :2, :3 — следующая часть."""
    parts = event_key.split(":")
    return ":".join(parts[:2 if parts[0] in ("collection", "subscription") else 3])


def _accrual_collection(conn, a: dict) -> dict | None:
    """Сбор начисления вида collection (по ссылке обязательства)."""
    if a["kind"] != "collection":
        return None
    tx_id = int(a["event_key"].split(":")[1])
    return _row(conn.execute("""SELECT c.* FROM collections c JOIN financial_transactions t ON t.link_id = c.id
                                WHERE t.id = ? AND t.link_kind = 'collection'""", (tx_id,)).fetchone())


def _expected_events(conn, scope: dict | None, s: dict) -> dict[str, dict]:
    """Какие события наступили по данным базы (только включённые модули). Ключ — базовый event_key."""
    from . import finance

    batch = scope.get("batch") if scope else None
    user = scope.get("user") if scope else None
    app_id = scope.get("application") if scope else None
    coll = scope.get("collection") if scope else None
    sub = scope.get("subscription") if scope else None
    full = scope is None
    ev: dict[str, dict] = {}
    # налог на лень: действующие строки выплат с lazy_units > 0 (обычные и продуктовые — пишут оба мастера)
    if s["finance_mod_payouts"] and s["finance_mod_fines"] and (full or batch is not None):
        cond, params = ("AND b.id = ?", [batch]) if batch is not None else ("", [])
        for it in conn.execute(f"""SELECT i.user_id, i.lazy_units, i.rate_base, i.rate_lazy, b.id AS batch_id, b.version
                                   FROM payout_items i JOIN payout_batches b ON b.id = i.batch_id
                                   WHERE i.voided = 0 AND b.status != 'annulled' AND i.lazy_units > 0 {cond}""", params):
            base = (it["lazy_units"] * (it["rate_base"] - it["rate_lazy"]) if s["finance_lazy_mode"] == "withheld"
                    else it["lazy_units"] * it["rate_base"])
            ev[f"lazy:{it['batch_id']}:{it['user_id']}"] = {
                "kind": "lazy_tax", "user_id": it["user_id"], "payout_id": it["batch_id"],
                "payout_version": it["version"], "source_amount": max(0, base)}
    # штрафы компании: закрытые выплатой (offset) и погашенные вручную (paid); частично взятые — не закрыты
    if s["finance_mod_fines"] and (full or batch is not None or user is not None):
        cond, params = "", []
        if batch is not None:
            cond, params = "AND payout_id = ?", [batch]
        elif user is not None:
            cond, params = "AND user_id = ?", [user]
        for tx in conn.execute(f"SELECT * FROM financial_transactions WHERE type = 'fine' AND status = 'offset' {cond}",
                               params):
            version = conn.execute("SELECT version FROM payout_batches WHERE id = ?", (tx["payout_id"],)).fetchone()[0]
            base = max(0, finance._taken(conn, tx) - (tx["customer_amount"] or 0))
            ev[f"fine:{tx['id']}:{tx['payout_id']}"] = {
                "kind": "company_fine", "user_id": tx["user_id"], "payout_id": tx["payout_id"],
                "payout_version": version, "source_amount": base}
        if full or user is not None:
            cond, params = ("AND user_id = ?", [user]) if user is not None else ("", [])
            for tx in conn.execute(f"SELECT * FROM financial_transactions WHERE type = 'fine' AND status = 'paid' {cond}",
                                   params):
                base = max(0, finance._taken(conn, tx) - (tx["customer_amount"] or 0))
                ev[f"fine:{tx['id']}:manual"] = {
                    "kind": "company_fine", "user_id": tx["user_id"], "payout_id": None,
                    "payout_version": None, "source_amount": base}
    # рефералы: подтверждённые этапы заявок с пригласившим
    if s["finance_mod_referrals"] and (full or batch is not None or app_id is not None):
        if app_id is not None:
            apps = [_row(conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone())]
        elif batch is not None:
            apps = [_row(r) for r in conn.execute(
                """SELECT a.* FROM applications a WHERE a.user_id IN
                   (SELECT user_id FROM payout_items WHERE batch_id = ?)""", (batch,))]
        else:
            apps = [_row(r) for r in conn.execute("SELECT * FROM applications")]
        rule = _auto_rule(conn, "referral")
        fixed = (rule["fixed_amount"] or 0) if rule else 0
        for app in apps:
            if app is None or not app["referrer_id"]:
                continue
            if app["stage1_at"] and s["finance_referral_mode"] == "each":
                ev[f"referral:{app['id']}:1"] = {"kind": "referral", "user_id": app["user_id"], "payout_id": None,
                                                "payout_version": None, "source_amount": fixed, "fixed": fixed}
            if app["stage2_at"]:
                ev[f"referral:{app['id']}:2"] = {"kind": "referral", "user_id": app["user_id"], "payout_id": None,
                                                "payout_version": None, "source_amount": fixed, "fixed": fixed}
    # сборы: обязательства участников (вычеты со ссылкой), база = внесено минус возвращено
    if s["finance_mod_collections"] and s["finance_mod_payouts"] and (full or batch is not None or user is not None
                                                                      or coll is not None):
        from . import fund_collections

        cond, params = "", []
        if coll is not None:
            cond, params = "AND p.collection_id = ?", [coll]
        elif batch is not None:
            cond, params = "AND p.user_id IN (SELECT user_id FROM payout_items WHERE batch_id = ?)", [batch]
        elif user is not None:
            cond, params = "AND p.user_id = ?", [user]
        for p in conn.execute(f"""SELECT p.* FROM collection_participants p JOIN financial_transactions t
                                  ON t.id = p.tx_id WHERE t.link_kind = 'collection' {cond}""", params):
            tx = finance.get(conn, p["tx_id"])
            am = fund_collections.tx_amounts(conn, dict(p))
            pid, pver = fund_collections.tx_payout(conn, tx)
            ev[f"collection:{p['tx_id']}"] = {
                "kind": "collection", "user_id": p["user_id"], "payout_id": pid, "payout_version": pver,
                "source_amount": max(0, am["paid"] - am["refunded"]), "refunded": am["refunded"],
                "tx_status": tx["status"]}
    # подписки: оплаченная сумма периода минус возвраты; у ручной оплаты база — вся цена после подтверждения
    if s["finance_mod_subscriptions"] and (full or batch is not None or user is not None or sub is not None):
        from . import fund_collections, fund_subscriptions

        cond, params = "", []
        if sub is not None:
            cond, params = "AND m.subscription_id = ?", [sub]
        elif batch is not None:
            cond, params = "AND m.user_id IN (SELECT user_id FROM payout_items WHERE batch_id = ?)", [batch]
        elif user is not None:
            cond, params = "AND m.user_id = ?", [user]
        for p in conn.execute(f"""SELECT p.*, m.user_id FROM subscription_periods p JOIN subscription_members m
                                  ON m.id = p.member_id WHERE 1 = 1 {cond}""", params):
            p = dict(p)
            paid = fund_subscriptions.period_paid(conn, p)
            if p["pay_method"] == "payout" and not s["finance_mod_payouts"]:
                continue
            pid, pver = (None, None)
            if p["tx_id"]:
                tx = finance.get(conn, p["tx_id"])
                if tx:
                    pid, pver = fund_collections.tx_payout(conn, tx)
            ev[f"subscription:{p['id']}"] = {
                "kind": "subscription", "user_id": p["user_id"], "payout_id": pid, "payout_version": pver,
                "source_amount": max(0, paid - p["refunded"]), "refunded": p["refunded"],
                "pay_method": p["pay_method"], "percent": p["fund_percent"]}
    return ev


def _existing_auto(conn, scope: dict | None) -> dict[str, list[dict]]:
    """Автоначисления в области сверки, сгруппированные по базовому ключу (все строки, включая void-историю)."""
    marks = ",".join("?" * len(AUTO_KINDS))
    if scope and "batch" in scope:
        rows = [_row(r) for r in conn.execute(
            f"SELECT * FROM fund_accruals WHERE kind IN ({marks}) AND payout_id = ?", (*AUTO_KINDS, scope["batch"]))]
        rows += [_row(r) for r in conn.execute(
            f"""SELECT * FROM fund_accruals WHERE kind IN ('referral','collection','subscription') AND user_id IN
                (SELECT user_id FROM payout_items WHERE batch_id = ?)""", (scope["batch"],))]
    elif scope and "user" in scope:
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM fund_accruals WHERE kind IN ('company_fine','collection','subscription') AND user_id = ?",
            (scope["user"],))]
    elif scope and "application" in scope:
        rows = [_row(r) for r in conn.execute(
            "SELECT * FROM fund_accruals WHERE kind = 'referral' AND event_key LIKE ?", (f"referral:{scope['application']}:%",))]
    elif scope and "collection" in scope:
        rows = [_row(r) for r in conn.execute(
            """SELECT a.* FROM fund_accruals a WHERE a.kind = 'collection' AND EXISTS
               (SELECT 1 FROM collection_participants p WHERE p.collection_id = ?
                AND (a.event_key = 'collection:' || p.tx_id OR a.event_key LIKE 'collection:' || p.tx_id || ':%'))""",
            (scope["collection"],))]
    elif scope and "subscription" in scope:
        rows = [_row(r) for r in conn.execute(
            """SELECT a.* FROM fund_accruals a WHERE a.kind = 'subscription' AND EXISTS
               (SELECT 1 FROM subscription_periods p JOIN subscription_members m ON m.id = p.member_id
                WHERE m.subscription_id = ?
                AND (a.event_key = 'subscription:' || p.id OR a.event_key LIKE 'subscription:' || p.id || ':%'))""",
            (scope["subscription"],))]
    else:
        rows = [_row(r) for r in conn.execute(f"SELECT * FROM fund_accruals WHERE kind IN ({marks})", AUTO_KINDS)]
    groups: dict[str, list[dict]] = {}
    for a in rows:
        groups.setdefault(_base_key(a["event_key"]), []).append(a)
    return groups


def _create_auto(conn, key: str, ev: dict, rule: dict | None, changes: list[dict]) -> dict | None:
    """Новое начисление события (queued). Нулевая база или нулевой результат — начисления нет."""
    kind = ev["kind"]
    if kind == "referral":
        amount = ev.get("fixed") or 0
        percent = None
    else:
        percent = ev.get("percent") if kind == "subscription" else (rule["percent"] if rule else None)
        amount = ev["source_amount"] * percent // 100 if percent else 0
    if amount <= 0:
        return None
    comment = None
    if kind == "referral":
        invited = get_user(conn, ev["user_id"])
        app = _row(conn.execute("SELECT * FROM applications WHERE id = ?", (int(key.split(":")[1]),)).fetchone())
        referrer = get_user(conn, app["referrer_id"]) if app and app["referrer_id"] else None
        comment = (f"Приглашённый: {full_name(invited) if invited else ev['user_id']}; "
                   f"пригласивший: {full_name(referrer) if referrer else '—'}")
    cur = conn.execute("""INSERT INTO fund_accruals (event_key, kind, user_id, payout_id, payout_version, source_amount,
                             percent, amount, rule_id, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)""",
                       (key, kind, ev["user_id"], ev["payout_id"], ev["payout_version"], ev["source_amount"],
                        percent, amount, rule["id"] if rule else None, now_iso()))
    accrual_id = cur.lastrowid
    _audit(conn, SYSTEM, "accrual_auto", "accrual", accrual_id,
           new={"event_key": key, "kind": kind, "amount": amount, "source_amount": ev["source_amount"]}, comment=comment)
    src = _row(conn.execute("SELECT title FROM fund_sources WHERE id = ?", (rule["source_id"],)).fetchone()) if rule else None
    changes.append({"action": "accrual_auto", "accrual": accrual_id, "event_key": key, "kind": kind,
                    "amount": amount, "title": src["title"] if src else kind})
    return _accrual(conn, accrual_id)


def _void_auto(conn, a: dict, reason: str, changes: list[dict]) -> None:
    conn.execute("UPDATE fund_accruals SET status = 'void', voided_at = ?, void_reason = ? WHERE id = ?",
                 (now_iso(), reason, a["id"]))
    _audit(conn, SYSTEM, "accrual_auto_voided", "accrual", a["id"],
           old={"status": a["status"], "amount": a["amount"]}, new={"status": "void"}, comment=reason)
    changes.append({"action": "accrual_auto_voided", "accrual": a["id"], "event_key": a["event_key"]})


def _recalc_auto(conn, a: dict, expected: int, ev: dict | None, reason: str, changes: list[dict]) -> None:
    """Живое начисление: сумма = ожидаемому (не меньше внесённого), лишнее внесённое — в excess."""
    paid = a["paid"]
    amount = max(expected, paid)
    excess = max(0, paid - expected)
    status = a["status"] if paid == 0 else ("filled" if paid >= amount else "in_task")
    conn.execute("""UPDATE fund_accruals SET amount = ?, excess = ?, status = ?, source_amount = ?, payout_id = ?,
                    payout_version = ? WHERE id = ?""",
                 (amount, excess, status, ev["source_amount"] if ev else a["source_amount"],
                  ev["payout_id"] if ev else a["payout_id"], ev["payout_version"] if ev else a["payout_version"], a["id"]))
    if amount != a["amount"]:
        conn.execute("""INSERT INTO fund_accrual_changes (accrual_id, old_amount, new_amount, reason, created_at,
                           created_by) VALUES (?, ?, ?, ?, ?, 0)""", (a["id"], a["amount"], amount, reason, now_iso()))
        _audit(conn, SYSTEM, "accrual_recalc", "accrual", a["id"],
               old={"amount": a["amount"]}, new={"amount": amount, "excess": excess}, comment=reason)
        changes.append({"action": "accrual_recalc", "accrual": a["id"], "old": a["amount"], "new": amount})


def _gone_reason(conn, ev: dict | None) -> str:
    """Удержанное выплатой исчезло или уменьшилось без возврата: «Выплата аннулирована» — живой версии у
    обязательства больше нет; «Выплата изменена» — выплата действует, но удержала меньше (правка суммы)."""
    if ev and ev.get("payout_id"):
        b = conn.execute("SELECT status FROM payout_batches WHERE id = ?", (ev["payout_id"],)).fetchone()
        return "Выплата аннулирована" if b is None or b["status"] == "annulled" else "Выплата изменена"
    return "Выплата аннулирована"


def _sync_worker(conn, scope: dict | None) -> list[dict]:
    """Сверка фонда с фактами базы — одна транзакция (вызывается внутри transaction). Возвращает изменения."""
    s = settings(conn)
    if not (s["finance_enabled"] and s["finance_mod_calc"]):
        return []
    events = _expected_events(conn, scope, s)
    groups = _existing_auto(conn, scope)
    rules = {k: _auto_rule(conn, k) for k in AUTO_KINDS}
    changes: list[dict] = []
    touched: set[int] = set()
    module_on = {"lazy_tax": s["finance_mod_payouts"] and s["finance_mod_fines"],
                 "company_fine": s["finance_mod_fines"], "referral": s["finance_mod_referrals"],
                 "collection": s["finance_mod_collections"] and s["finance_mod_payouts"],
                 "subscription": s["finance_mod_subscriptions"]}
    for base in sorted(set(events) | set(groups)):
        rows = sorted(groups.get(base, []), key=lambda a: a["id"])
        current = rows[-1] if rows else None
        kind = events[base]["kind"] if base in events else current["kind"]
        if not module_on[kind]:
            continue  # выключенный модуль — событие пропущено молча
        ev = events.get(base)
        if kind == "subscription" and (ev or {}).get("pay_method", "payout") == "payout" \
                and not s["finance_mod_payouts"]:
            continue  # оплата из выплаты требует и модуль выплат
        if kind == "referral" and current is not None and current["status"] != "void" and ev is None:
            # режим after_both: начисление этапа 1, созданное в режиме each, не пересчитывается и не аннулируется,
            # пока этап подтверждён; аннулируется только отмена этапа (stage1_at = NULL)
            app = _row(conn.execute("SELECT * FROM applications WHERE id = ?", (int(base.split(":")[1]),)).fetchone())
            stage = base.split(":")[2]
            if app and app[f"stage{stage}_at"]:
                continue
        if ev is None:
            expected = 0
        elif kind == "referral":
            expected = ev.get("fixed") or 0
        else:
            fresh = current is None or current["status"] == "void"
            if not fresh:
                percent = current["percent"]
            elif kind == "subscription":
                percent = ev.get("percent")  # индивидуальный процент периода, не источника
            else:
                percent = rules[kind]["percent"] if rules[kind] else None
            expected = ev["source_amount"] * percent // 100 if percent else 0
        if current is None or current["status"] == "void":
            if expected > 0:
                key = base
                if current is not None:  # возрождение: первый свободный суффикс :2, :3, …
                    taken = {a["event_key"] for a in rows}
                    n = 2
                    while f"{base}:{n}" in taken:
                        n += 1
                    key = f"{base}:{n}"
                _create_auto(conn, key, ev, rules[kind], changes)
            continue
        # живая строка
        if expected == 0:
            if kind == "subscription":
                reason = "Возврат по подписке" if ev and ev.get("refunded") else _gone_reason(conn, ev)
            elif kind == "collection":
                reason = ("Взнос возвращён участнику" if ev and ev.get("refunded")
                          else "Условие отменено" if ev and ev.get("tx_status") == "cancelled" else _gone_reason(conn, ev))
            elif ev is None and kind in ("lazy_tax", "company_fine") and current["payout_id"]:
                b = _row(conn.execute("SELECT status FROM payout_batches WHERE id = ?",
                                      (current["payout_id"],)).fetchone())
                reason = "Выплата аннулирована" if b and b["status"] == "annulled" else "Выплата изменена"
            else:
                reason = "Условие отменено"
            if current["paid"] == 0:
                _void_auto(conn, current, reason, changes)
            else:
                _recalc_auto(conn, current, 0, ev, reason, changes)
            if current["task_id"]:
                touched.add(current["task_id"])
            continue
        if kind == "referral":
            continue  # рефералы создаются один раз и суммой не пересчитываются
        if kind in ("collection", "subscription"):
            # у сборов и подписок событие изменилось, когда текущая база не равна source_amount строки
            if ev is None or ev["source_amount"] == current["source_amount"]:
                continue
            if ev["source_amount"] > current["source_amount"]:
                reason = ("Выплата удержала взнос" if kind == "collection" else
                          "Оплата подтверждена владельцем" if ev.get("pay_method") == "manual" else
                          "Выплата удержала оплату")
            else:
                reason = ("Взнос возвращён участнику" if kind == "collection" else "Возврат по подписке") \
                    if ev.get("refunded") else _gone_reason(conn, ev)
            _recalc_auto(conn, current, expected, ev, reason, changes)
            if current["task_id"]:
                touched.add(current["task_id"])
            continue
        if current["payout_id"] is None:
            continue  # погашенные вручную штрафы создаются один раз и суммой не пересчитываются
        if current["payout_version"] == ev["payout_version"]:
            continue  # событие не менялось — сумма стоит (в т.ч. ручная правка владельца)
        reason = f"Выплата изменена: версия {current['payout_version']} → {ev['payout_version']}"
        _recalc_auto(conn, current, expected, ev, reason, changes)
        if current["task_id"]:
            touched.add(current["task_id"])
    # задачи: пересчёт затронутых, затем новые задачи из очереди начислений выплат
    for tid in sorted(touched):
        old = _task(conn, tid)
        new = _recalc_task(conn, tid)
        if old["status"] != "check" and new["status"] == "check":
            changes.append({"action": "task_check", "task": tid, "paid": new["paid"],
                            "expected": new["amount"] - _task_item(conn, new)["excess"]})
        elif old["status"] in TASK_OPEN and new["status"] == "annulled":
            changes.append({"action": "task_auto_closed", "task": tid})
    batch = scope.get("batch") if scope else None
    coll = scope.get("collection") if scope else None
    if batch is not None or coll is not None or scope is None:
        if batch is not None:
            cond, params = "AND payout_id = ?", [batch]
        elif coll is not None:
            cond, params = """AND kind = 'collection' AND EXISTS (SELECT 1 FROM collection_participants p
                WHERE p.collection_id = ? AND (fund_accruals.event_key = 'collection:' || p.tx_id
                OR fund_accruals.event_key LIKE 'collection:' || p.tx_id || ':%'))""", [coll]
        else:
            cond, params = "AND payout_id IS NOT NULL", []
        queued = [_row(r) for r in conn.execute(
            f"SELECT * FROM fund_accruals WHERE status = 'queued' {cond} ORDER BY id", params)]
        # начисления не смешиваются: с пустым бюджетом одна задача, с каждым непустым — своя
        by_group: dict[tuple, list[dict]] = {}
        for a in queued:
            cat = (_accrual_collection(conn, a) or {}).get("category") if a["kind"] == "collection" else None
            by_group.setdefault((a["payout_id"], cat), []).append(a)
        for (pid, _cat), accruals in sorted(by_group.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
            task = _make_task(conn, SYSTEM, accruals, f"Автоматически по выплате №{pid}", [pid])
            _audit(conn, SYSTEM, "task_created", "task", task["id"],
                   new={"amount": task["amount"], "accruals": [a["id"] for a in accruals], "payout": pid})
            changes.append({"action": "task_created", "task": task["id"], "amount": task["amount"],
                            "detail": _loads(task["detail"], [])})
    return changes


async def sync_events(conn, notifier, scope: dict | None = None) -> list[dict]:
    """Сверка фонда с тем, что произошло в боте (этап 2): одна транзакция на вызов, повторный запуск ничего не
    меняет. scope: {"batch": id} — элементы выплаты, закрытые ею штрафы и рефералы её людей; {"user": id} —
    закрытые штрафы человека; {"application": id} — этапы заявки; None — всё (догон). После транзакции —
    одно уведомление владельцам, если появилось новое и включён finance_mod_notify."""
    with transaction(conn):
        changes = _sync_worker(conn, scope)
    if notifier is not None:
        _notify_sync(conn, notifier, changes)
    return changes


def _notify_sync(conn, notifier, changes: list[dict]) -> None:
    s = settings(conn)
    if not s["finance_mod_notify"]:
        return
    new_tasks = [c for c in changes if c["action"] == "task_created"]
    checks = [c for c in changes if c["action"] == "task_check"]
    queued = [c for c in changes if c["action"] == "accrual_auto"
              and _accrual(conn, c["accrual"])["status"] == "queued"]
    if not (new_tasks or checks or queued):
        return
    from .notify import app_link

    sections: list[str] = []
    links: list[tuple[str, str]] = []
    for c in new_tasks:
        lines = ["❗️ Требуется пополнение фонда компании"]
        lines += [f"{d['title']}: {d['amount']} ₽" for d in c["detail"] if d["amount"]]
        lines += [f"Итого: {c['amount']} ₽", "Статус: ожидает пополнения"]
        sections.append("\n".join(lines))
        links.append((f"Открыть задачу №{c['task']}", app_link(open="fund", entry=c["task"])))
    for c in checks:
        sections.append(f"🔎 Задача №{c['task']} требует проверки: внесено {c['paid']} ₽, "
                        f"ожидается теперь {c['expected']} ₽ (выплата изменена)")
        links.append((f"Открыть задачу №{c['task']}", app_link(open="fund", entry=c["task"])))
    if queued:
        by_title: dict[str, int] = {}
        for c in queued:
            by_title[c["title"]] = by_title.get(c["title"], 0) + c["amount"]
        lines = ["Новые начисления без задачи: " + ", ".join(f"{t} {a} ₽" for t, a in by_title.items()),
                 f"Итого: {sum(by_title.values())} ₽. Соберите их в задачу"]
        sections.append("\n".join(lines))
        links.append(("Открыть «Фонд»", app_link(open="fund")))
    notifier.spawn(notifier.fund_notice("\n\n".join(sections), links))


# ---------------------------------------------------------------- ops journal, corrections, reconciliation


def _op_view(conn, r: dict, names: dict) -> dict:
    src = _row(conn.execute("SELECT title FROM fund_sources WHERE id = ?", (r["source_id"],)).fetchone()) \
        if r["source_id"] else None
    exp = _row(conn.execute("SELECT title FROM fund_expenses WHERE id = ?", (r["expense_id"],)).fetchone()) \
        if r["expense_id"] else None
    return {**r, "source": src["title"] if src else None, "expense_title": exp["title"] if exp else None,
            "created_by_name": _actor_name(names, r["created_by"])}


def ops_view(conn, kind: str | None = None, category: str | None = None, source_id: int | None = None,
             task_id: int | None = None, expense_id: int | None = None, date_from: str | None = None,
             date_to: str | None = None, limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    where, params = [], []
    for col, val in (("kind", kind), ("category", category), ("source_id", source_id), ("task_id", task_id),
                     ("expense_id", expense_id)):
        if val is not None:
            where.append(f"{col} = ?")
            params.append(val)
    if date_from:
        where.append("substr(created_at, 1, 10) >= ?")
        params.append(date_from)
    if date_to:
        where.append("substr(created_at, 1, 10) <= ?")
        params.append(date_to)
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM fund_ops{sql}", params).fetchone()[0]
    names = _names(conn)
    items = [_op_view(conn, _row(r), names) for r in conn.execute(
        f"SELECT * FROM fund_ops{sql} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    return {"items": items, "total": total, "sums": balances(conn), "enabled": enabled(conn)}


def correct_op(conn, actor, op_id: int, delta: int, comment: str | None, key: str) -> dict:
    _require_enabled(conn)
    comment = _text(comment, "Комментарий")
    if not comment:
        raise ServiceError("Корректировка — только с комментарием", 422, "comment_required")
    if isinstance(delta, bool) or not isinstance(delta, int) or delta == 0:
        raise ServiceError("Корректировка — ненулевое целое число рублей", 422, "bad_delta")
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_OP_CORRECTED")
        if rep is not None:
            return {"op": _op_view(conn, _get(conn, "fund_ops", rep["op"], "Операция"), _names(conn))}
        op = _get(conn, "fund_ops", op_id, "Операция")
        new_id = _op(conn, actor, kind="correction", category=op["category"], delta=delta, corrects_id=op_id,
                     comment=comment)
        _audit(conn, actor, "op_corrected", "op", new_id, old={"corrects": op_id}, new={"delta": delta}, comment=comment)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_OP_CORRECTED", key=key,
                  new={"op": new_id})
    return {"op": _op_view(conn, _get(conn, "fund_ops", new_id, "Операция"), _names(conn))}


def reconcile(conn, actor, entered_amount: int, comment: str | None, key: str) -> dict:
    _require_enabled(conn)
    entered_amount = _int(entered_amount, "Введённая сумма", 0)
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_RECONCILED")
        if rep is not None:
            return {"reconciliation": _get(conn, "fund_reconciliations", rep["reconciliation"], "Сверка")}
        calculated = balances(conn)["total"]
        cur = conn.execute("""INSERT INTO fund_reconciliations (calculated_amount, entered_amount, difference, comment,
                                 created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)""",
                           (calculated, entered_amount, entered_amount - calculated, _text(comment, "Комментарий"),
                            now_iso(), actor["telegram_id"]))
        rec_id = cur.lastrowid
        _audit(conn, actor, "reconciled", "reconciliation", rec_id,
               new={"calculated": calculated, "entered": entered_amount, "difference": entered_amount - calculated})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_RECONCILED", key=key,
                  new={"reconciliation": rec_id})
    return {"reconciliation": _get(conn, "fund_reconciliations", rec_id, "Сверка")}


def reconciliations_view(conn, limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    total = conn.execute("SELECT COUNT(*) FROM fund_reconciliations").fetchone()[0]
    return {"items": [_row(r) for r in conn.execute("SELECT * FROM fund_reconciliations ORDER BY id DESC LIMIT ? OFFSET ?",
                                                    (lim, off))],
            "total": total, "enabled": enabled(conn)}


# ---------------------------------------------------------------- expenses


def expense_media_url(expense_id: int, index: int) -> str:
    exp = (int(time.time() // 600) * 600) + media.LINK_TTL
    sig = media._sig(expense_id, exp, f"fundexpense{index}")
    return f"/api/media/fund-expense/{expense_id}/{index}?exp={exp}&sig={sig}"


def expense_view(conn, e: dict, names: dict | None = None) -> dict:
    names = names if names is not None else _names(conn)
    sub = _row(conn.execute("SELECT * FROM fund_subcategories WHERE id = ?", (e["subcategory_id"],)).fetchone()) \
        if e["subcategory_id"] else None
    files = _loads(e["media"], [])
    threshold = settings(conn)["finance_big_expense"]
    return {**e, "subcategory": sub["title"] if sub else None, "big": bool(threshold and e["amount"] >= threshold),
            "media": [expense_media_url(e["id"], i) for i in range(len(files))],
            "refunds": [_row(r) for r in conn.execute("SELECT * FROM fund_refunds WHERE expense_id = ? ORDER BY id",
                                                      (e["id"],))],
            "created_by_name": names.get(e["created_by"], str(e["created_by"]))}


def _check_subcategory(conn, category: str, subcategory_id: int | None) -> None:
    if subcategory_id is None:
        return
    sub = _get(conn, "fund_subcategories", subcategory_id, "Подкатегория")
    if sub["category"] != category or sub["archived"]:
        raise ServiceError("Подкатегория не подходит этому бюджету", 422, "bad_subcategory")


def _expense_fields(conn, data: dict, current: dict | None = None) -> dict:
    out = {}
    if "title" in data:
        out["title"] = _title(data["title"])
    if "category" in data:
        if data["category"] not in CATEGORIES:
            raise ServiceError("Бюджет: операционные, команда или резерв", 422, "bad_category")
        out["category"] = data["category"]
    if "subcategory_id" in data:
        out["subcategory_id"] = data["subcategory_id"]
    if "description" in data:
        out["description"] = _text(data["description"], "Описание")
    if "comment" in data:
        out["comment"] = _text(data["comment"], "Комментарий")
    if "amount" in data:
        out["amount"] = _int(data["amount"], "Сумма расхода", 1)
    if "expense_date" in data:
        out["expense_date"] = parse_date(data["expense_date"]).isoformat()
    if "media" in data:
        files = data["media"] or []
        if not isinstance(files, list) or any(not isinstance(f, str) for f in files) or len(files) > MAX_MEDIA:
            raise ServiceError("Фото чеков — список file_id, не больше 10", 422, "bad_media")
        out["media"] = json.dumps(files[:MAX_MEDIA])
    # пара (категория, подкатегория) проверяется по итоговым значениям — новым или прежним,
    # когда меняется любое из полей пары (смена бюджета с чужой подкатегорией не проходит)
    if "category" in out or "subcategory_id" in out:
        category = out.get("category", current["category"] if current else None)
        sub = out.get("subcategory_id", current["subcategory_id"] if current else None)
        if category:
            _check_subcategory(conn, category, sub)
    return out


def create_expense(conn, actor, data: dict, key: str) -> dict:
    _require_enabled(conn)
    status = data.get("status", "draft")
    if status not in ("draft", "planned", "posted"):
        raise ServiceError("Статус нового расхода: черновик, запланирован или проведён", 422, "bad_status")
    fields = _expense_fields(conn, data)
    for required in ("title", "category", "amount", "expense_date"):
        if required not in fields:
            raise ServiceError("У расхода нужны название, бюджет, сумма и дата", 422, "fields_required")
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_EXPENSE_CREATED")
        if rep is not None:
            return {"expense": expense_view(conn, _expense(conn, rep["expense"]))}
        stamp = now_iso()
        cols = ", ".join(fields)
        marks = ", ".join("?" * len(fields))
        cur = conn.execute(f"""INSERT INTO fund_expenses ({cols}, status, created_at, created_by, updated_at,
                                  posted_at, posted_by) VALUES ({marks}, ?, ?, ?, ?, ?, ?)""",
                           (*fields.values(), status, stamp, actor["telegram_id"], stamp,
                            stamp if status == "posted" else None, actor["telegram_id"] if status == "posted" else None))
        expense_id = cur.lastrowid
        if status == "posted":
            _op(conn, actor, kind="expense", category=fields["category"], delta=-fields["amount"], expense_id=expense_id,
                comment=fields.get("comment"))
        _audit(conn, actor, "expense_created", "expense", expense_id, new={**fields, "status": status})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_CREATED", key=key,
                  new={"expense": expense_id})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def patch_expense(conn, actor, expense_id: int, data: dict, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_PATCHED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        free = e["status"] in EXPENSE_FREE
        allowed = {"title", "description", "comment", "hidden"} if not free else \
            {"title", "category", "subcategory_id", "description", "comment", "amount", "expense_date", "media"}
        bad = set(data) - allowed - {"status"}
        if bad:
            raise ServiceError("У проведённого расхода правятся только название, описание, комментарий и скрытие",
                               422, "posted_locked")
        if "status" in data and data["status"] != e["status"]:
            raise ServiceError("Статус меняется кнопками проведения/аннулирования/возврата", 422, "bad_status")
        fields = _expense_fields(conn, {k: v for k, v in data.items() if k != "hidden"}, current=e)
        if "hidden" in data:
            if not isinstance(data["hidden"], bool):
                raise ServiceError("Скрытие — да/нет", 422, "bad_hidden")
            fields["hidden"] = int(data["hidden"])
        if not fields:
            raise ServiceError("Нечего менять", 422, "nothing")
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE fund_expenses SET {sets}, updated_at = ? WHERE id = ?",
                     (*fields.values(), now_iso(), expense_id))
        _audit(conn, actor, "expense_patched", "expense", expense_id, old={k: e[k] for k in fields},
               new={k: fields[k] for k in fields})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_PATCHED", key=key,
                  new={"expense": expense_id, **fields})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def post_expense(conn, actor, expense_id: int, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_POSTED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] not in EXPENSE_FREE:
            raise ServiceError("Провести можно черновик или запланированный расход", 422, "not_postable")
        conn.execute("UPDATE fund_expenses SET status = 'posted', posted_at = ?, posted_by = ?, updated_at = ? "
                     "WHERE id = ?", (now_iso(), actor["telegram_id"], now_iso(), expense_id))
        _op(conn, actor, kind="expense", category=e["category"], delta=-e["amount"], expense_id=expense_id,
            comment=e["comment"])
        _audit(conn, actor, "expense_posted", "expense", expense_id, old={"status": e["status"]}, new={"status": "posted"})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_POSTED", key=key,
                  new={"expense": expense_id})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def annul_expense(conn, actor, expense_id: int, reason: str | None, key: str) -> dict:
    _require_enabled(conn)
    reason = _reason(reason)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_ANNULLED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] == "annulled":
            raise ServiceError("Расход уже аннулирован", 422, "already_annulled")
        net = e["amount"] - e["refunded"]
        if e["posted_at"] and net:  # полностью возвращённый расход баланс уже не меняет
            _op(conn, actor, kind="annul", category=e["category"], delta=net, expense_id=expense_id,
                comment=f"Учётная отмена, не доказательство возврата денег: {reason}")
        conn.execute("UPDATE fund_expenses SET status = 'annulled', annulled_at = ?, annul_reason = ?, updated_at = ? "
                     "WHERE id = ?", (now_iso(), reason, now_iso(), expense_id))
        _audit(conn, actor, "expense_annulled", "expense", expense_id, old={"status": e["status"]},
               new={"status": "annulled"}, comment=reason)
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_ANNULLED", key=key,
                  new={"expense": expense_id})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def restore_expense(conn, actor, expense_id: int, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_RESTORED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] != "annulled":
            raise ServiceError("Восстановить можно только аннулированный расход", 422, "not_annulled")
        if e["posted_at"]:
            net = e["amount"] - e["refunded"]
            if net:
                _op(conn, actor, kind="expense", category=e["category"], delta=-net, expense_id=expense_id,
                    comment="Восстановление после аннулирования")
            status = "refunded" if e["refunded"] >= e["amount"] else "partial_refund" if e["refunded"] else "posted"
        else:
            status = "draft"
        conn.execute("UPDATE fund_expenses SET status = ?, annulled_at = NULL, annul_reason = NULL, updated_at = ? "
                     "WHERE id = ?", (status, now_iso(), expense_id))
        _audit(conn, actor, "expense_restored", "expense", expense_id, old={"status": "annulled"}, new={"status": status})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_RESTORED", key=key,
                  new={"expense": expense_id})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def refund_expense(conn, actor, expense_id: int, amount: int, comment: str | None, key: str) -> dict:
    _require_enabled(conn)
    amount = _int(amount, "Сумма возврата", 1)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_REFUNDED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] not in ("posted", "partial_refund"):
            raise ServiceError("Возврат возможен только по проведённому расходу", 422, "not_posted")
        if e["refunded"] + amount > e["amount"]:
            raise ServiceError("Возврат больше суммы расхода", 422, "too_much")
        conn.execute("INSERT INTO fund_refunds (expense_id, amount, comment, created_at, created_by) VALUES (?, ?, ?, ?, ?)",
                     (expense_id, amount, _text(comment, "Комментарий"), now_iso(), actor["telegram_id"]))
        _op(conn, actor, kind="refund", category=e["category"], delta=amount, expense_id=expense_id,
            comment=_text(comment, "Комментарий"))
        refunded = e["refunded"] + amount
        status = "refunded" if refunded >= e["amount"] else "partial_refund"
        conn.execute("UPDATE fund_expenses SET refunded = ?, status = ?, updated_at = ? WHERE id = ?",
                     (refunded, status, now_iso(), expense_id))
        _audit(conn, actor, "expense_refunded", "expense", expense_id, old={"refunded": e["refunded"]},
               new={"refunded": refunded, "status": status}, comment=_text(comment, "Комментарий"))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_REFUNDED", key=key,
                  new={"expense": expense_id, "amount": amount})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def hide_expense(conn, actor, expense_id: int, hidden: bool, key: str) -> dict:
    _require_enabled(conn)
    if not isinstance(hidden, bool):
        raise ServiceError("Скрытие — да/нет", 422, "bad_hidden")
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_HIDDEN") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        conn.execute("UPDATE fund_expenses SET hidden = ?, updated_at = ? WHERE id = ?",
                     (int(hidden), now_iso(), expense_id))
        _audit(conn, actor, "expense_hidden", "expense", expense_id, old={"hidden": e["hidden"]},
               new={"hidden": int(hidden)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_HIDDEN", key=key,
                  new={"expense": expense_id, "hidden": hidden})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def ensure_expense_media(conn, expense_id: int) -> dict:
    """Проверки ДО приёма фото: система включена, расход существует, фото допустимо (черновик/запланированный).
    При выключенной системе в Telegram ничего не уходит."""
    _require_enabled(conn)
    e = _expense(conn, expense_id)
    if e["status"] not in EXPENSE_FREE:
        raise ServiceError("Фото чека — только у черновика и запланированного расхода", 422, "posted_media_locked")
    return e


def add_expense_media(conn, actor, expense_id: int, file_id: str, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_MEDIA_ADDED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] not in EXPENSE_FREE:
            raise ServiceError("Фото чека — только у черновика и запланированного расхода", 422, "posted_media_locked")
        files = _loads(e["media"], [])
        if len(files) >= MAX_MEDIA:
            raise ServiceError("Не больше 10 фото чеков", 422, "too_many")
        files.append(file_id)
        conn.execute("UPDATE fund_expenses SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), expense_id))
        _audit(conn, actor, "expense_media_added", "expense", expense_id, new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_MEDIA_ADDED",
                  key=key, new={"expense": expense_id, "index": len(files) - 1})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def remove_expense_media(conn, actor, expense_id: int, index: int, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPENSE_MEDIA_REMOVED") is not None:
            return {"expense": expense_view(conn, _expense(conn, expense_id))}
        e = _expense(conn, expense_id)
        if e["status"] not in EXPENSE_FREE:
            raise ServiceError("Убирать фото можно только у черновика и запланированного", 422, "posted_media_locked")
        files = _loads(e["media"], [])
        if not 0 <= index < len(files):
            raise ServiceError("Фото не найдено", 404, "not_found")
        files.pop(index)
        conn.execute("UPDATE fund_expenses SET media = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(files), now_iso(), expense_id))
        _audit(conn, actor, "expense_media_removed", "expense", expense_id, new={"media_count": len(files)})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPENSE_MEDIA_REMOVED",
                  key=key, new={"expense": expense_id, "removed": index})
    return {"expense": expense_view(conn, _expense(conn, expense_id))}


def expenses_view(conn, status: str | None = None, category: str | None = None, subcategory_id: int | None = None,
                  q: str | None = None, hidden: bool | None = None, date_from: str | None = None,
                  date_to: str | None = None, limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    where, params = [], []
    if status:
        where.append("status = ?")
        params.append(status)
    if category:
        where.append("category = ?")
        params.append(category)
    if subcategory_id is not None:
        where.append("subcategory_id = ?")
        params.append(subcategory_id)
    if q:
        where.append("(title LIKE ? OR description LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%"])
    if hidden is not None:
        where.append("hidden = ?")
        params.append(int(hidden))
    if date_from:
        where.append("expense_date >= ?")
        params.append(date_from)
    if date_to:
        where.append("expense_date <= ?")
        params.append(date_to)
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM fund_expenses{sql}", params).fetchone()[0]
    names = _names(conn)
    items = [expense_view(conn, _row(r), names) for r in conn.execute(
        f"SELECT * FROM fund_expenses{sql} ORDER BY expense_date DESC, id DESC LIMIT ? OFFSET ?", (*params, lim, off))]
    # суммы по статусам — по всем строкам фильтра, а не по странице
    sums = {r["status"]: {"count": r["n"], "amount": r["s"]} for r in conn.execute(
        f"SELECT status, COUNT(*) AS n, SUM(amount) AS s FROM fund_expenses{sql} GROUP BY status", params)}
    return {"items": items, "total": total, "sums": sums, "enabled": enabled(conn)}


# ---------------------------------------------------------------- subcategories


def subcategories_view(conn) -> dict:
    return {"items": [_row(r) for r in conn.execute("SELECT * FROM fund_subcategories ORDER BY category, id")]}


def add_subcategory(conn, actor, category: str, title: str, key: str) -> dict:
    _require_enabled(conn)
    if category not in CATEGORIES:
        raise ServiceError("Бюджет: операционные, команда или резерв", 422, "bad_category")
    title = _title(title)
    _check_key(key)
    with transaction(conn):
        rep = _repeat(conn, key, "FUND_SUBCATEGORY_CREATED")
        if rep is not None:
            return {"subcategory": _get(conn, "fund_subcategories", rep["subcategory"], "Подкатегория")}
        if conn.execute("SELECT 1 FROM fund_subcategories WHERE category = ? AND title = ?", (category, title)).fetchone():
            raise ServiceError("Такая подкатегория уже есть", 422, "duplicate")
        cur = conn.execute("INSERT INTO fund_subcategories (category, title) VALUES (?, ?)", (category, title))
        sub_id = cur.lastrowid
        _audit(conn, actor, "subcategory_created", "subcategory", sub_id, new={"category": category, "title": title})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBCATEGORY_CREATED",
                  key=key, new={"subcategory": sub_id})
    return {"subcategory": _get(conn, "fund_subcategories", sub_id, "Подкатегория")}


def patch_subcategory(conn, actor, sub_id: int, title: str, key: str) -> dict:
    _require_enabled(conn)
    title = _title(title)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SUBCATEGORY_PATCHED") is not None:
            return {"subcategory": _get(conn, "fund_subcategories", sub_id, "Подкатегория")}
        sub = _get(conn, "fund_subcategories", sub_id, "Подкатегория")
        if conn.execute("SELECT 1 FROM fund_subcategories WHERE category = ? AND title = ? AND id != ?",
                        (sub["category"], title, sub_id)).fetchone():
            raise ServiceError("Такая подкатегория уже есть", 422, "duplicate")
        conn.execute("UPDATE fund_subcategories SET title = ? WHERE id = ?", (title, sub_id))
        _audit(conn, actor, "subcategory_patched", "subcategory", sub_id, old={"title": sub["title"]},
               new={"title": title})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBCATEGORY_PATCHED",
                  key=key, new={"subcategory": sub_id})
    return {"subcategory": _get(conn, "fund_subcategories", sub_id, "Подкатегория")}


def archive_subcategory(conn, actor, sub_id: int, key: str) -> dict:
    _require_enabled(conn)
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_SUBCATEGORY_ARCHIVED") is not None:
            return {"subcategory": _get(conn, "fund_subcategories", sub_id, "Подкатегория")}
        sub = _get(conn, "fund_subcategories", sub_id, "Подкатегория")
        conn.execute("UPDATE fund_subcategories SET archived = 1 WHERE id = ?", (sub_id,))
        _audit(conn, actor, "subcategory_archived", "subcategory", sub_id, old={"archived": sub["archived"]},
               new={"archived": 1})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_SUBCATEGORY_ARCHIVED",
                  key=key, new={"subcategory": sub_id})
    return {"subcategory": _get(conn, "fund_subcategories", sub_id, "Подкатегория")}


# ---------------------------------------------------------------- audit, export, summary


def audit_view(conn, action: str | None = None, entity: str | None = None, entity_id: int | None = None,
               limit: int = LIST_LIMIT, offset: int = 0) -> dict:
    lim, off = _page(limit, offset)
    where, params = [], []
    for col, val in (("action", action), ("entity", entity), ("entity_id", entity_id)):
        if val is not None:
            where.append(f"{col} = ?")
            params.append(val)
    sql = (" WHERE " + " AND ".join(where)) if where else ""
    total = conn.execute(f"SELECT COUNT(*) FROM fund_audit{sql}", params).fetchone()[0]
    names = _names(conn)
    items = []
    for r in conn.execute(f"SELECT * FROM fund_audit{sql} ORDER BY id DESC LIMIT ? OFFSET ?", (*params, lim, off)):
        a = _row(r)
        items.append({**a, "old_value": _loads(a["old_value"], None), "new_value": _loads(a["new_value"], None),
                      "created_by_name": _actor_name(names, a["created_by"])})
    return {"items": items, "total": total, "enabled": enabled(conn)}


def export_fund(conn, actor, kind: str, date_from, date_to, key: str) -> tuple[bytes | None, bool]:
    """Выгрузка журнала/расходов/задач/аудита: собирает Excel и в той же транзакции пишет строку аудита
    (ТЗ раздел 17: экспорт — событие аудита). Возвращает (байты, repeated); отправку в Telegram делает маршрут."""
    from . import export

    _require_enabled(conn)
    if kind not in export.FUND_KINDS:
        raise ServiceError("Вид выгрузки: ops, expenses, tasks, audit или report", 422, "bad_kind")
    if kind == "report":
        if not settings(conn)["finance_mod_analytics"]:
            raise ServiceError("Аналитика выключена — включите модуль в настройках фонда", 409, "analytics_disabled")
        if not date_from or not date_to:
            raise ServiceError("Для отчёта нужны обе даты периода", 422, "bad_range")
    if date_from and date_to and date_to < date_from:
        raise ServiceError("Период: дата конца не раньше начала", 422, "bad_range")
    _check_key(key)
    with transaction(conn):
        if _repeat(conn, key, "FUND_EXPORTED") is not None:
            return None, True
        data = export.fund_xlsx(conn, kind, date_from, date_to)
        _audit(conn, actor, "export", "export", None,
               new={"kind": kind, "from": date_from.isoformat() if date_from else None,
                    "to": date_to.isoformat() if date_to else None})
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="FUND_EXPORTED", key=key,
                  new={"kind": kind})
    return data, False


# ---------------------------------------------------------------- аналитика (этап 5): один ответ для графиков


def _analytics_steps(date_from: date, date_to: date, step: str) -> list[dict]:
    """Шаги ряда: по дням, по неделям (от начала периода) или по календарным месяцам; покрытие без пропусков."""
    steps, d = [], date_from
    while d <= date_to:
        if step == "day":
            end = d
        elif step == "week":
            end = min(d + timedelta(days=6), date_to)
        else:
            nxt = date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)
            end = min(nxt - timedelta(days=1), date_to)
        steps.append({"from": d.isoformat(), "to": end.isoformat()})
        d = end + timedelta(days=1)
    return steps


def _ops_between(conn, d1: str, d2: str) -> list[dict]:
    return [_row(r) for r in conn.execute(
        "SELECT * FROM fund_ops WHERE substr(created_at,1,10) >= ? AND substr(created_at,1,10) <= ? ORDER BY id",
        (d1, d2))]


def _bal_before(conn, day_exclusive: str) -> dict:
    sums = {r["category"]: r["s"] for r in conn.execute(
        "SELECT category, SUM(delta) AS s FROM fund_ops WHERE substr(created_at,1,10) < ? GROUP BY category",
        (day_exclusive,))}
    out = {c: int(sums.get(c) or 0) for c in CATEGORIES}
    out["total"] = sum(out.values())
    return out


def _accrual_entity(conn, a: dict) -> tuple[int, str] | None:
    """Сбор/подписка начисления: (id, название) по ссылкам, как в accrual_view."""
    if a["kind"] == "collection":
        c = _accrual_collection(conn, a)
        return (c["id"], c["title"]) if c else None
    if a["kind"] == "subscription":
        s = _row(conn.execute("""SELECT s.id, s.title FROM subscriptions s JOIN subscription_members m
                                 ON m.subscription_id = s.id JOIN subscription_periods p ON p.member_id = m.id
                                 WHERE p.id = ?""", (int(a["event_key"].split(":")[1]),)).fetchone())
        return (s["id"], s["title"]) if s else None
    return None


def _group_by_source(conn, items: list[tuple[dict, int]]) -> list[dict]:
    """Суммы по источникам начислений; сборы и подписки — отдельными строками по каждому сбору/подписке.
    items — пары (начисление, сумма). Строки по убыванию суммы."""
    groups: dict[tuple, dict] = {}
    for a, amount in items:
        src = _source_of(conn, a)
        entity = _accrual_entity(conn, a) if a["kind"] in ("collection", "subscription") else None
        if entity:
            key = (a["kind"], entity[0])
            row = groups.setdefault(key, {"source_id": src["id"] if src else None, "kind": a["kind"],
                                          "title": entity[1], f"{a['kind']}_id": entity[0], "amount": 0})
        elif src:
            key = ("source", src["id"])
            row = groups.setdefault(key, {"source_id": src["id"], "kind": src["kind"], "title": src["title"],
                                          "amount": 0})
        else:
            key = ("kind", a["kind"])
            row = groups.setdefault(key, {"source_id": None, "kind": a["kind"],
                                          "title": KIND_TITLES.get(a["kind"], a["kind"]), "amount": 0})
        row["amount"] += amount
    return sorted(groups.values(), key=lambda r: (-r["amount"], r["title"]))


def _shares(rows: list[dict], total: int) -> None:
    """Целые проценты от total; при нуле — null. Остаток деления — крупнейшей строке (сумма ровно 100)."""
    if not total:
        for r in rows:
            r["share"] = None
        return
    for r in rows:
        r["share"] = r["amount"] * 100 // total
    if rows:
        rows[0]["share"] += 100 - sum(r["share"] for r in rows)


def analytics(conn, date_from: date, date_to: date) -> dict:
    """Аналитика фонда за период (включительно, московские даты) — один ответ со всеми блоками для графиков.
    Истина — журнал fund_ops.created_at; expense_date расхода справочная и на ряды не влияет. Части взносов
    (fund_payment_parts) дают поступления по источникам; последующие изменения начислений их не переписывают."""
    s = settings(conn)
    if not s["finance_enabled"] or not s["finance_mod_analytics"]:
        return {"enabled": False}
    if date_to < date_from or (date_to - date_from).days > 3652:
        raise ServiceError("Период: дата конца не раньше начала, разрыв не больше 10 лет", 422, "bad_range")
    days = (date_to - date_from).days + 1
    step = "day" if days <= 92 else "week" if days <= 1096 else "month"
    steps = _analytics_steps(date_from, date_to, step)
    starts = [x["from"] for x in steps]
    ops = _ops_between(conn, date_from.isoformat(), date_to.isoformat())
    buckets: list[list[dict]] = [[] for _ in steps]
    for o in ops:
        buckets[bisect_right(starts, o["created_at"][:10]) - 1].append(o)

    opening = _bal_before(conn, date_from.isoformat())
    closing = _bal_before(conn, (date_to + timedelta(days=1)).isoformat())
    current = balances(conn)

    inflow_ops = [o for o in ops if o["kind"] == "inflow"]
    inflow_total = sum(o["delta"] for o in inflow_ops)
    parts = [_row(r) for r in conn.execute(
        """SELECT pp.amount AS part_amount, a.* FROM fund_payment_parts pp JOIN fund_payments p ON p.id = pp.payment_id
           JOIN fund_accruals a ON a.id = pp.accrual_id
           WHERE substr(p.created_at,1,10) >= ? AND substr(p.created_at,1,10) <= ? ORDER BY pp.id""",
        (date_from.isoformat(), date_to.isoformat()))]
    by_source = _group_by_source(conn, [(p, p["part_amount"]) for p in parts])
    _shares(by_source, inflow_total)
    inflow_cat = {c: sum(o["delta"] for o in inflow_ops if o["category"] == c) for c in CATEGORIES}
    inflow_series = [{"from": x["from"], "to": x["to"],
                      "amount": sum(o["delta"] for o in b if o["kind"] == "inflow")} for x, b in zip(steps, buckets)]

    expense_ops = [o for o in ops if o["kind"] == "expense"]
    refund_ops = [o for o in ops if o["kind"] == "refund"]
    exp_total = -sum(o["delta"] for o in expense_ops)
    refunds = sum(o["delta"] for o in refund_ops)
    planned = int(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM fund_expenses WHERE status IN ('draft','planned') "
                               "AND expense_date <= ?", (date_to.isoformat(),)).fetchone()[0])
    exp_cat = [{"category": c, "title": CATEGORY_TITLES[c],
                "amount": -sum(o["delta"] for o in expense_ops if o["category"] == c)}
               for c in CATEGORIES if any(o["category"] == c for o in expense_ops)]
    sub_rows: dict[tuple, int] = {}
    for o in expense_ops:
        e = _row(conn.execute("SELECT e.category, sc.title FROM fund_expenses e LEFT JOIN fund_subcategories sc "
                              "ON sc.id = e.subcategory_id WHERE e.id = ?", (o["expense_id"],)).fetchone())
        key = (e["category"], e["title"] or "Прочее") if e else (o["category"], "Прочее")
        sub_rows[key] = sub_rows.get(key, 0) - o["delta"]
    by_subcategory = [{"category": c, "subcategory": t, "amount": a}
                      for (c, t), a in sorted(sub_rows.items(), key=lambda kv: -kv[1])[:15]]
    expense_series = [{"from": x["from"], "to": x["to"],
                       "amount": -sum(o["delta"] for o in b if o["kind"] == "expense")} for x, b in zip(steps, buckets)]

    running = {c: opening[c] for c in CATEGORIES}
    dynamics = []
    for x, b in zip(steps, buckets):
        for o in b:
            running[o["category"]] += o["delta"]
        dynamics.append({"from": x["from"], "to": x["to"], **running, "total": sum(running.values())})

    if inflow_total:
        team_pct = inflow_cat["team"] * 100 // inflow_total
        reserve_pct = inflow_cat["reserve"] * 100 // inflow_total
        actual = {"ops": 100 - team_pct - reserve_pct, "team": team_pct, "reserve": reserve_pct}
    else:
        actual = {"ops": None, "team": None, "reserve": None}

    now_day = date.fromisoformat(now_iso()[:10])
    hist = _ops_between(conn, (now_day - timedelta(days=365)).isoformat(), now_day.isoformat())
    hist_exp = [o for o in hist if o["kind"] == "expense"]
    hist_net = -sum(o["delta"] for o in hist_exp) - sum(o["delta"] for o in hist if o["kind"] == "refund")
    months = {o["created_at"][:7] for o in hist_exp}
    if not months or (now_day - date.fromisoformat(min(o["created_at"][:10] for o in hist_exp))).days < 30:
        avg_monthly = None  # данных меньше месяца — среднее не выдумываем
    else:
        avg_monthly = hist_net // len(months)
    target = s["finance_reserve_target"]
    reserve = {"target": target, "balance": current["reserve"],
               "progress": current["reserve"] * 100 // target if target else None,
               "avg_monthly_expense": avg_monthly}

    subscriptions = [{"id": r["subscription_id"], "title": r["title"], "amount": r["amount"]}
                     for r in by_source if r["kind"] == "subscription"]
    collections = [{"id": r["collection_id"], "title": r["title"], "amount": r["amount"]}
                   for r in by_source if r["kind"] == "collection"]

    marks = ",".join("?" * len(TASK_OPEN))
    tasks_left = int(conn.execute(f"SELECT COALESCE(SUM(amount - paid), 0) FROM fund_tasks WHERE status IN ({marks})",
                                  TASK_OPEN).fetchone()[0])
    queued_rows = [_row(r) for r in conn.execute("SELECT * FROM fund_accruals WHERE status = 'queued'")]
    queued_left = sum(a["amount"] - a["paid"] for a in queued_rows)
    open_accruals = [_row(r) for r in conn.execute(
        f"SELECT a.* FROM fund_accruals a JOIN fund_tasks t ON t.id = a.task_id "
        f"WHERE a.status = 'in_task' AND t.status IN ({marks})", TASK_OPEN)]
    expected_items = [(a, a["amount"] - a["paid"]) for a in queued_rows + open_accruals if a["amount"] > a["paid"]]
    expected_by_source = _group_by_source(conn, expected_items)
    from . import fund_collections, fund_subscriptions
    expected = {"tasks": tasks_left, "queued": queued_left, "total": tasks_left + queued_left,
                "by_source": [{"kind": r["kind"], "title": r["title"], "amount": r["amount"]}
                              for r in expected_by_source],
                "not_yet_withheld": {"collections": fund_collections.expected_total(conn),
                                     "subscriptions": fund_subscriptions.expected_total(conn)}}

    prev_to = date_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=days - 1)
    prev_ops = _ops_between(conn, prev_from.isoformat(), prev_to.isoformat())
    previous = {"inflow": sum(o["delta"] for o in prev_ops if o["kind"] == "inflow"),
                "expenses": -sum(o["delta"] for o in prev_ops if o["kind"] == "expense"),
                "refunds": sum(o["delta"] for o in prev_ops if o["kind"] == "refund")}

    last_recon = _row(conn.execute("SELECT * FROM fund_reconciliations ORDER BY id DESC LIMIT 1").fetchone())
    recon_count = int(conn.execute(
        "SELECT COUNT(*) FROM fund_reconciliations WHERE substr(created_at,1,10) >= ? AND substr(created_at,1,10) <= ?",
        (date_from.isoformat(), date_to.isoformat())).fetchone()[0])

    return {"enabled": True,
            "range": {"from": date_from.isoformat(), "to": date_to.isoformat(), "days": days, "step": step},
            "balances": {"opening": opening, "closing": closing, "current": current},
            "inflow": {"total": inflow_total,
                       "count": len({o["payment_id"] for o in inflow_ops if o["payment_id"]}),
                       "by_source": by_source, "by_category": inflow_cat, "series": inflow_series},
            "expenses": {"total": exp_total, "count": len(expense_ops), "refunds": refunds,
                         "net": exp_total - refunds, "planned": planned, "by_category": exp_cat,
                         "by_subcategory": by_subcategory, "series": expense_series},
            "dynamics": dynamics,
            "split": {"current": _split(conn), "actual": actual},
            "reserve": reserve, "subscriptions": subscriptions, "collections": collections,
            "expected": expected, "previous": previous,
            "reconciliation": {"last": last_recon, "count": recon_count,
                               "diff": last_recon["difference"] if last_recon else None},
            "corrections": sum(o["delta"] for o in ops if o["kind"] == "correction")}


def summary(conn) -> dict:
    s = settings(conn)
    bal = balances(conn)
    queued = conn.execute("SELECT COALESCE(SUM(amount - paid), 0) FROM fund_accruals WHERE status = 'queued'").fetchone()[0]
    marks = ",".join("?" * len(TASK_OPEN))
    tasks_sum = conn.execute(f"SELECT COALESCE(SUM(amount - paid), 0) FROM fund_tasks WHERE status IN ({marks})",
                             TASK_OPEN).fetchone()[0]
    tasks_count = conn.execute(f"SELECT COUNT(*) FROM fund_tasks WHERE status IN ({marks})", TASK_OPEN).fetchone()[0]
    month = now_iso()[:7]
    year = now_iso()[:4]
    month_in = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM fund_ops WHERE kind = 'inflow' AND substr(created_at,1,7) = ?",
                            (month,)).fetchone()[0]
    month_out = conn.execute("SELECT COALESCE(-SUM(delta), 0) FROM fund_ops WHERE kind = 'expense' AND substr(created_at,1,7) = ?",
                             (month,)).fetchone()[0]
    month_refunds = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM fund_ops WHERE kind = 'refund' AND substr(created_at,1,7) = ?",
                                 (month,)).fetchone()[0]
    year_in = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM fund_ops WHERE kind = 'inflow' AND substr(created_at,1,4) = ?",
                           (year,)).fetchone()[0]
    names = _names(conn)
    recent = [_op_view(conn, _row(r), names) for r in conn.execute("SELECT * FROM fund_ops ORDER BY id DESC LIMIT 10")]
    open_tasks = [_task_item(conn, _row(r)) for r in conn.execute(
        f"SELECT * FROM fund_tasks WHERE status IN ({marks}) ORDER BY id LIMIT 5", TASK_OPEN)]
    return {"enabled": s["finance_enabled"], "modules": {m: s[m] for m in MODULES}, "split": _split(conn),
            "reserve_target": s["finance_reserve_target"], "big_expense": s["finance_big_expense"],
            "balances": bal, "expected": {"queued": int(queued), "tasks": int(tasks_sum), "count": tasks_count},
            "reserve_progress": bal["reserve"] * 100 // s["finance_reserve_target"] if s["finance_reserve_target"] else 0,
            "month": {"in": int(month_in), "out": int(month_out), "refunds": int(month_refunds),
                      "in_year": int(year_in)},
            "last_reconciliation": _row(conn.execute("SELECT * FROM fund_reconciliations ORDER BY id DESC LIMIT 1").fetchone()),
            "recent_ops": recent, "open_tasks": open_tasks}
