"""01.12 LADDER (docs/tz-ladder.md §15): achievements. The owner builds the catalog (condition, rarity, reward,
secret flag); the system detects a met condition and proposes a claim; a trainer/admin confirms it — only then
the employee gets the achievement (and its LP reward, a manual ledger operation). Each achievement is one-time;
earned ones are kept forever even if conditions change or the status is lost. Secret achievements hide their
title/condition/progress until earned.
"""

import hashlib
import json
import sqlite3
from datetime import date

from . import ladder, lp, media, permissions as perms, services as svc
from .db import transaction
from .services import ServiceError, _check_key, _fresh_actor, _seen, log_event
from .timeutil import now_iso, today_local

RARITY = ("common", "uncommon", "rare", "epic", "legendary")
RARITY_RANK = {r: i for i, r in enumerate(RARITY)}
# подписи как во фронтенде (ladder/achievements.tsx) — в уведомлениях редкость только по-русски
RARITY_RU = {"common": "Обычное", "uncommon": "Необычное", "rare": "Редкое",
             "epic": "Эпическое", "legendary": "Легендарное"}
HELP_CATEGORIES = ("Помощь коллеге", "Помощь команде в сложной ситуации")
# the condition catalog the owner picks from ([ТП] — an extensible technical set, not new business rules)
CONDITIONS = {
    "lp_earned": "Заработано LP за всё время",
    "lp_balance": "Текущий баланс LP",
    "week_volume": "Рекорд недельного объёма",
    "status_reached": "Достигнут статус",
    "weeks_at_status": "Недель подряд на статусе",
    "mentoring": "Завершённых стажировок как наставник",
    "help_count": "Начислений за помощь команде/коллегам",
    "quality_streak": "Недель подряд с качеством не хуже порога",
    "manual": "Только ручная выдача",
}
REASON_MAX = 500


def _owner(conn, actor):
    actor = _fresh_actor(conn, actor)
    if not perms.can(actor, "achievements"):
        raise ServiceError("Каталог достижений меняет только владелец", 403, "owner_only")
    return actor


def _obj(v):
    """JSON-поле из строки БД или уже разобранный объект (ответы API отдают объект)."""
    return v if isinstance(v, (dict, list)) else json.loads(v)


def _icon_url(ach_id: int, icon_image: str | None) -> str | None:
    """25.12 (ТЗ «Пешеходы» №4): версия от file_id в URL — замена картинки меняет адрес, и браузер/WebView
    не показывает старую картинку из кэша (паттерн картинки шапки). Без версии URL совпадал в пределах
    10-минутного окна подписи, и Cache-Control отдавал старые байты."""
    if not icon_image:
        return None
    return media.photo_url(ach_id, kind="achievement") + "&v=" + hashlib.sha256(icon_image.encode()).hexdigest()[:8]


def _art(row: dict) -> dict:
    """10.12: подписанный URL своей картинки достижения; без картинки — None (фронт покажет значок)."""
    row["icon_url"] = _icon_url(row["id"], row.get("icon_image"))
    return row


def list_achievements(conn: sqlite3.Connection, include_archived: bool = False) -> list[dict]:
    sql = "SELECT * FROM ladder_achievements"
    if not include_archived:
        sql += " WHERE deleted_at IS NULL"
    sql += " ORDER BY id"
    out = []
    for r in conn.execute(sql):
        row = dict(r)
        row["condition_params"] = _obj(row["condition_params"])
        row["reward"] = _obj(row["reward"])
        out.append(_art(row))
    return out


def _ach(conn: sqlite3.Connection, ach_id: int) -> dict:
    row = conn.execute("SELECT * FROM ladder_achievements WHERE id = ?", (ach_id,)).fetchone()
    if row is None:
        raise ServiceError("Достижение не найдено", 404, "not_found")
    row = dict(row)
    row["condition_params"] = _obj(row["condition_params"])
    row["reward"] = _obj(row["reward"])
    return _art(row)


def create_achievement(conn: sqlite3.Connection, actor: dict, data: dict, key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return None, False
        actor = _owner(conn, actor)
        title = " ".join((data.get("title") or "").split())[:80]
        ctype = data.get("condition_type")
        rarity = data.get("rarity")
        if not title or ctype not in CONDITIONS or rarity not in RARITY:
            raise ServiceError("Нужны название, тип условия и редкость", 422, "bad_achievement")
        cur = conn.execute(
            """INSERT INTO ladder_achievements (title, description, rarity, icon, secret, condition_type,
                                                condition_params, reward, icon_image, enabled, version, created_by, created_at, "unique")
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?)""",
            (title, (data.get("description") or "")[:500], rarity, (data.get("icon") or "star")[:40],
             1 if data.get("secret") else 0, ctype, json.dumps(data.get("condition_params") or {}, ensure_ascii=False),
             json.dumps(data.get("reward") or {}, ensure_ascii=False),
             # file_id Telegram бывает длиннее 200 символов — обрезка ломала ссылку на картинку
             str(data["icon_image"])[:512] if data.get("icon_image") else None, actor["telegram_id"], now_iso(),
             1 if data.get("unique") else 0))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_CREATED", key=key,
                  new={"achievement": cur.lastrowid, "title": title})
    return _ach(conn, cur.lastrowid), True


def update_achievement(conn: sqlite3.Connection, actor: dict, ach_id: int, data: dict, key: str) -> tuple[dict, bool]:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return _ach(conn, ach_id), False
        actor = _owner(conn, actor)
        ach = _ach(conn, ach_id)
        # partial-обновление (тумблер enabled шлёт только его): None из pydantic — не значение, иначе
        # condition_type=None ронял проверку, а enabled=None молча выключал достижение при любой правке
        data = {k: v for k, v in data.items() if v is not None}
        ctype = data.get("condition_type", ach["condition_type"])
        params = data.get("condition_params", _obj(ach["condition_params"]))
        if ctype not in CONDITIONS:
            raise ServiceError("Неизвестный тип условия", 422, "bad_achievement")
        rarity = data.get("rarity", ach["rarity"])
        if rarity not in RARITY:
            raise ServiceError("Неизвестная редкость", 422, "bad_achievement")
        changed_conditions = ctype != ach["condition_type"] or params != _obj(ach["condition_params"])
        version = ach["version"]
        if changed_conditions:
            version += 1
            conn.execute(
                "INSERT INTO ladder_achievement_versions (achievement_id, version, snapshot, changed_by, changed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (ach_id, ach["version"], json.dumps({"condition_type": ach["condition_type"],
                 "condition_params": _obj(ach["condition_params"]), "reward": _obj(ach["reward"])},
                 ensure_ascii=False), actor["telegram_id"], now_iso()))
        icon_image = data.get("icon_image", ach["icon_image"])
        new_reward = data.get("reward", _obj(ach["reward"]))
        old_lp = int(_obj(ach["reward"]).get("lp") or 0)
        new_lp = int(new_reward.get("lp") or 0)
        conn.execute(
            """UPDATE ladder_achievements SET title = ?, description = ?, rarity = ?, icon = ?, secret = ?,
                   condition_type = ?, condition_params = ?, reward = ?, icon_image = ?, enabled = ?, version = ?, updated_at = ?, "unique" = ?
               WHERE id = ?""",
            (" ".join((data.get("title") or ach["title"]).split())[:80],
             (data.get("description", ach["description"]) or "")[:500], rarity,
             (data.get("icon") or ach["icon"])[:40], 1 if data.get("secret", ach["secret"]) else 0,
             ctype, json.dumps(params, ensure_ascii=False),
             json.dumps(new_reward, ensure_ascii=False),
             (str(icon_image)[:512] or None) if icon_image else None,
             1 if data.get("enabled", ach["enabled"]) else 0, version, now_iso(),
             1 if data.get("unique", ach["unique"]) else 0, ach_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_CHANGED", key=key,
                  new={"achievement": ach_id, "version": version})
        if old_lp != new_lp:
            _reconcile_reward(conn, actor, ach_id, ach["title"], new_lp, key)
    return _ach(conn, ach_id), True


def _reconcile_reward(conn, actor, ach_id: int, title: str, new_lp: int, key: str):
    """11.12 (просьба заказчика): награда у уже выданных равна текущей в каталоге — сверка в обе стороны.
    Уменьшили/убрали → вычесть разницу (только бонусные, защищённые не трогаются); увеличили → доначислить.
    Внутри транзакции апдейта; без уведомлений (ручной режим молчит)."""
    for claim in conn.execute(
            "SELECT id, user_id, reward_lp FROM ladder_achievement_claims WHERE achievement_id = ? AND status = 'confirmed'",
            (ach_id,)).fetchall():
        target = svc.get_user(conn, claim["user_id"])
        if target is None:
            continue
        granted = claim["reward_lp"]
        diff = new_lp - granted
        if diff > 0:
            tx = lp._apply_op(conn, actor, target, "award", None, "Достижение", diff,
                              f"Награда достижения «{title}» увеличена", None, f"{key}:reward:{claim['id']}")
            conn.execute("UPDATE ladder_achievement_claims SET reward_lp = ?, reward_lp_tx_id = ? WHERE id = ?",
                         (new_lp, tx["id"], claim["id"]))
        elif diff < 0:
            bonus = ladder.bonus_of(target)
            if bonus > 0:
                deduct = min(-diff, bonus)
                lp._apply_op(conn, actor, target, "deduct", None, "Изменение награды", deduct,
                             f"Награда достижения «{title}» уменьшена", None, f"{key}:reward:{claim['id']}")
                conn.execute("UPDATE ladder_achievement_claims SET reward_lp = ? WHERE id = ?",
                             (granted - deduct, claim["id"]))


def delete_achievement(conn: sqlite3.Connection, actor: dict, ach_id: int, key: str) -> bool:
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            return False
        actor = _owner(conn, actor)
        _ach(conn, ach_id)
        conn.execute("UPDATE ladder_achievements SET deleted_at = ? WHERE id = ?", (now_iso(), ach_id))
        log_event(conn, user_id=actor["id"], actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_ARCHIVED", key=key,
                  new={"achievement": ach_id})
    return True


# ---------------------------------------------------------------- progress and detection

def progress(conn: sqlite3.Connection, user: dict, ach: dict) -> dict:
    p = _obj(ach["condition_params"])
    t = ach["condition_type"]
    if t == "lp_earned":
        cur = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM lp_transactions WHERE user_id = ? AND status = 'active' AND delta > 0",
                           (user["id"],)).fetchone()[0]
        target = int(p.get("amount", 0))
    elif t == "lp_balance":
        cur, target = user["lp_total"], int(p.get("amount", 0))
    elif t == "week_volume":
        cur = conn.execute("SELECT COALESCE(MAX(COALESCE(src_published, done)), 0) FROM ladder_weeks WHERE user_id = ?", (user["id"],)).fetchone()[0]
        target = int(p.get("volume", 0))
    elif t == "status_reached":
        target = ladder.rank(p.get("status", "BROKE"))
        ever = [ladder.rank(user["ladder_status"])] + [ladder.rank(r["new_status"]) for r in conn.execute(
            "SELECT new_status FROM ladder_status_history WHERE user_id = ?", (user["id"],))]
        cur = max(ever)
    elif t == "weeks_at_status":
        target = int(p.get("weeks", 0))
        x = p.get("status", "BROKE")
        if user["ladder_status"] != x:
            cur = 0
        else:
            row = conn.execute("SELECT changed_at FROM ladder_status_history WHERE user_id = ? AND new_status = ? "
                               "ORDER BY id DESC LIMIT 1", (user["id"], x)).fetchone()
            since = date.fromisoformat((row["changed_at"] if row else user["created_at"])[:10])
            cur = max(0, (today_local() - since).days // 7)
    elif t == "mentoring":
        cur = conn.execute("SELECT COUNT(*) FROM applications WHERE trainer_id = ? AND status = 'done'",
                           (user["id"],)).fetchone()[0]
        target = int(p.get("count", 0))
    elif t == "help_count":
        marks = ",".join("?" * len(HELP_CATEGORIES))
        cur = conn.execute(f"SELECT COUNT(*) FROM lp_transactions WHERE user_id = ? AND kind = 'award' AND status = 'active' "
                           f"AND category IN ({marks})", (user["id"], *HELP_CATEGORIES)).fetchone()[0]
        target = int(p.get("count", 0))
    elif t == "quality_streak":
        target = int(p.get("weeks", 0))
        max_pct = float(p.get("max_pct", ladder.QUALITY_MAX))
        cur = 0
        for w in ladder.evaluated_weeks(conn, user["id"], 52):
            if w["pct"] is not None and w["pct"] <= max_pct:
                cur += 1
            else:
                break
    else:  # manual
        cur, target = 0, 1
    return {"current": cur, "target": target, "met": t != "manual" and cur >= target}


def _has_claim(conn, user_id, ach_id, status):
    return conn.execute("SELECT 1 FROM ladder_achievement_claims WHERE user_id = ? AND achievement_id = ? AND status = ?",
                        (user_id, ach_id, status)).fetchone() is not None


def detect(conn: sqlite3.Connection) -> list[dict]:
    """The tick: a met condition with no confirmed/pending/rejected claim becomes a pending claim (once).
    A rejection is a final decision — it is NOT re-proposed (otherwise a met condition, e.g. a status kept
    in history from testing, would spam the admin every tick). A revoked claim can be detected again."""
    created = []
    with transaction(conn):
        achs = [a for a in list_achievements(conn) if a["enabled"] and a["condition_type"] != "manual"]
        if not achs:
            return []
        for user in svc.list_users(conn):
            if user["account_state"] == "blocked":
                continue
            for ach in achs:
                if (_has_claim(conn, user["id"], ach["id"], "confirmed")
                        or _has_claim(conn, user["id"], ach["id"], "pending")
                        or _has_claim(conn, user["id"], ach["id"], "rejected")):
                    continue
                prog = progress(conn, user, ach)
                if prog["met"]:
                    cur = conn.execute(
                        "INSERT INTO ladder_achievement_claims (achievement_id, user_id, status, progress, detected_at) "
                        "VALUES (?, ?, 'pending', ?, ?)", (ach["id"], user["id"], json.dumps(prog), now_iso()))
                    log_event(conn, user_id=user["id"], actor_id=0, event_type="ACHIEVEMENT_DETECTED", key=svc.new_key(),
                              new={"claim": cur.lastrowid, "achievement": ach["id"]})
                    created.append({"claim": cur.lastrowid, "achievement": ach, "user": user})
    return created


def list_claims(conn: sqlite3.Connection, actor: dict, status: str | None = None) -> list[dict]:
    scope = None if perms.sees_everyone(actor) or perms.has_grant(actor, "achievement_confirm") else \
        {u["id"] for u in svc.list_users(conn) if u["id"] == actor["id"] or perms.manages(actor, u)}
    sql = ("SELECT c.*, a.title, a.rarity, a.icon, a.icon_image, a.secret, a.reward, u.first_name, u.last_name "
           "FROM ladder_achievement_claims c JOIN ladder_achievements a ON a.id = c.achievement_id "
           "JOIN users u ON u.id = c.user_id")
    params = []
    if status:
        sql += " WHERE c.status = ?"
        params.append(status)
    sql += " ORDER BY c.id DESC LIMIT 500"
    out = []
    for r in conn.execute(sql, params):
        if scope is not None and r["user_id"] not in scope:
            continue
        out.append({"id": r["id"], "achievement_id": r["achievement_id"], "user_id": r["user_id"],
                    "name": svc.full_name(dict(r)), "title": r["title"], "rarity": r["rarity"], "icon": r["icon"],
                    "icon_url": _icon_url(r["achievement_id"], r["icon_image"]),
                    "status": r["status"], "progress": json.loads(r["progress"]), "detected_at": r["detected_at"],
                    "decided_at": r["decided_at"], "decision_reason": r["decision_reason"]})
    return out


def create_manual_claim(conn: sqlite3.Connection, actor: dict, ach_id: int, user_id: int, reason: str,
                        key: str) -> tuple[dict, bool]:
    _check_key(key)
    reason = " ".join((reason or "").split())[:REASON_MAX]
    with transaction(conn):
        if _seen(conn, key):
            return None, False
        actor = _fresh_actor(conn, actor)
        target = svc.get_user(conn, user_id)
        # 10.12: в пикере и на сервере — только действующие сотрудники (без онбординга, скрытых, заблокированных)
        if target is None or target["status"] != "approved" or target["hidden_at"] or target["account_state"] == "blocked":
            raise ServiceError("Выдать можно только действующему сотруднику", 422, "not_active")
        if not perms.can(actor, "achievement_confirm", target):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        ach = _ach(conn, ach_id)
        if ach["condition_type"] != "manual":
            raise ServiceError("Это достижение выдаётся только по условию", 422, "not_manual")
        if _has_claim(conn, user_id, ach_id, "confirmed") or _has_claim(conn, user_id, ach_id, "pending"):
            raise ServiceError("Уже выдано или на рассмотрении", 409, "already_exists")
        cur = conn.execute(
            "INSERT INTO ladder_achievement_claims (achievement_id, user_id, status, progress, detected_at, decision_reason) "
            "VALUES (?, ?, 'pending', '{}', ?, ?)", (ach_id, user_id, now_iso(), reason))
        log_event(conn, user_id=user_id, actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_MANUAL_CLAIM", key=key,
                  new={"claim": cur.lastrowid, "achievement": ach_id})
    return {"id": cur.lastrowid}, True


def decide_claim(conn: sqlite3.Connection, actor: dict, claim_id: int, approve: bool, reason: str | None,
                 key: str) -> tuple[dict, dict | None, bool]:
    _check_key(key)
    reason = " ".join((reason or "").split())[:REASON_MAX] or None
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone()
            return (dict(row) if row else None), None, False
        actor = _fresh_actor(conn, actor)
        claim = conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone()
        if claim is None:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        claim = dict(claim)
        target = svc.get_user(conn, claim["user_id"])
        if not perms.can(actor, "achievement_confirm", target):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        if claim["status"] != "pending":
            return claim, None, False
        ach = _ach(conn, claim["achievement_id"])
        reward_tx = None
        if approve:
            if ach["condition_type"] != "manual" and not progress(conn, target, ach)["met"]:
                raise ServiceError("Условие больше не выполняется", 409, "condition_not_met")
            conn.execute("UPDATE ladder_achievement_claims SET status = 'confirmed', decided_by = ?, decided_at = ?, "
                         "decision_reason = ? WHERE id = ? AND status = 'pending'",
                         (actor["telegram_id"], now_iso(), reason, claim_id))
            reward = _obj(ach["reward"])
            if reward.get("lp"):
                reward_tx = lp._apply_op(conn, actor, target, "award", None, "Достижение", int(reward["lp"]),
                                         ach["title"], None, f"{key}:reward")
                conn.execute("UPDATE ladder_achievement_claims SET reward_lp_tx_id = ?, reward_lp = ? WHERE id = ?",
                             (reward_tx["id"], int(reward["lp"]), claim_id))
        else:
            conn.execute("UPDATE ladder_achievement_claims SET status = 'rejected', decided_by = ?, decided_at = ?, "
                         "decision_reason = ? WHERE id = ? AND status = 'pending'",
                         (actor["telegram_id"], now_iso(), reason, claim_id))
        log_event(conn, user_id=target["id"], actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_DECIDED", key=key,
                  new={"claim": claim_id, "approve": approve, "achievement": ach["id"]})
        claim = dict(conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone())
    return claim, ({"achievement": ach, "reward_tx": reward_tx} if approve else None), True


def top5(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT a.id, a.title, a.rarity, a.icon, a.icon_image FROM ladder_achievement_claims c
           JOIN ladder_achievements a ON a.id = c.achievement_id
           WHERE c.user_id = ? AND c.status = 'confirmed' AND a.deleted_at IS NULL""", (user_id,)).fetchall()
    rows = sorted(rows, key=lambda r: (-RARITY_RANK[r["rarity"]], r["id"]))[:5]
    return [_art({"id": r["id"], "title": r["title"], "rarity": r["rarity"], "icon": r["icon"],
                  "icon_image": r["icon_image"]}) for r in rows]


def user_achievements(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """10.12: подтверждённые достижения человека для шторки из рейтинга — крупно, с картинками и датой.
    11.12 (просьба заказчика): сортировка по редкости по убыванию — легендарные сверху, ниже эпические,
    редкие, необычные, обычные; внутри одной редкости — сначала недавно полученные."""
    rows = conn.execute(
        """SELECT a.id, a.title, a.description, a.rarity, a.icon, a.icon_image, c.decided_at
           FROM ladder_achievement_claims c JOIN ladder_achievements a ON a.id = c.achievement_id
           WHERE c.user_id = ? AND c.status = 'confirmed' AND a.deleted_at IS NULL""", (user_id,)).fetchall()
    rows = sorted(rows, key=lambda r: (RARITY_RANK[r["rarity"]], r["decided_at"] or "", r["id"]), reverse=True)
    return [_art({"id": r["id"], "title": r["title"], "description": r["description"], "rarity": r["rarity"],
                  "icon": r["icon"], "icon_image": r["icon_image"], "earned_at": r["decided_at"] or ""}) for r in rows]


def revoke_claim(conn: sqlite3.Connection, actor: dict, claim_id: int, key: str) -> tuple[dict, bool]:
    """10.12: отзыв ошибочной выдачи — достижение уходит из карьеры и рейтинга, награда LP списывается
    из бонусных (защищённые не трогаются). Повторное выполнение условия снова предложит выдачу."""
    _check_key(key)
    with transaction(conn):
        if _seen(conn, key):
            row = conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone()
            return (dict(row) if row else None), False, None
        actor = _fresh_actor(conn, actor)
        claim = conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone()
        if claim is None:
            raise ServiceError("Заявка не найдена", 404, "not_found")
        claim = dict(claim)
        if claim["status"] != "confirmed":
            raise ServiceError("Отозвать можно только выданное достижение", 409, "not_confirmed")
        target = svc.get_user(conn, claim["user_id"])
        if not perms.can(actor, "achievement_confirm", target):
            raise ServiceError("Недостаточно прав", 403, "forbidden")
        ach = _ach(conn, claim["achievement_id"])
        conn.execute("UPDATE ladder_achievement_claims SET status = 'revoked', decided_by = ?, decided_at = ?, "
                     "decision_reason = ?, reward_lp = 0 WHERE id = ? AND status = 'confirmed'",
                     (actor["telegram_id"], now_iso(), "Отозвано руководителем", claim_id))
        granted = claim["reward_lp"]
        deducted = 0
        bonus = ladder.bonus_of(target)
        if granted > 0 and bonus > 0:
            deducted = min(granted, bonus)  # _apply_op списывает не больше бонусных
            lp._apply_op(conn, actor, target, "deduct", None, "Отзыв достижения", granted,
                         f"Отзыв достижения «{ach['title']}»", None, f"{key}:revoke")
        log_event(conn, user_id=target["id"], actor_id=actor["telegram_id"], event_type="ACHIEVEMENT_REVOKED", key=key,
                  new={"claim": claim_id, "achievement": ach["id"]})
        claim = dict(conn.execute("SELECT * FROM ladder_achievement_claims WHERE id = ?", (claim_id,)).fetchone())
    return claim, True, {"achievement": ach, "deducted_lp": deducted}


def my_achievements(conn: sqlite3.Connection, user: dict) -> dict:
    confirmed = {r["achievement_id"]: r for r in conn.execute(
        "SELECT * FROM ladder_achievement_claims WHERE user_id = ? AND status = 'confirmed'", (user["id"],))}
    catalog = []
    for ach in list_achievements(conn):
        if not ach["enabled"]:
            continue
        got = ach["id"] in confirmed
        if ach["unique"] and not got:
            continue  # 11.12: уникальное не показывается вовсе до получения (даже заглушки нет)
        if ach["secret"] and not got:
            catalog.append({"id": ach["id"], "secret": True, "unique": bool(ach["unique"]),
                            "rarity": ach["rarity"], "confirmed": False})
            continue
        catalog.append({"id": ach["id"], "title": ach["title"], "description": ach["description"],
                        "rarity": ach["rarity"], "icon": ach["icon"], "icon_image": ach["icon_image"],
                        "icon_url": ach["icon_url"], "secret": bool(ach["secret"]), "unique": bool(ach["unique"]),
                        "condition_type": ach["condition_type"], "condition_label": CONDITIONS[ach["condition_type"]],
                        "reward": _obj(ach["reward"]), "progress": progress(conn, user, ach), "confirmed": got,
                        "confirmed_at": confirmed[ach["id"]]["decided_at"] if got else None})
    # 11.12: видимые сначала (по возрастанию редкости), секретные-заглушки — в самом низу
    catalog.sort(key=lambda a: (1 if (a.get("secret") and not a["confirmed"]) else 0,
                                RARITY_RANK[a["rarity"]], a["id"]))
    ever = [ladder.rank(user["ladder_status"])] + [ladder.rank(r["new_status"]) for r in conn.execute(
        "SELECT new_status FROM ladder_status_history WHERE user_id = ?", (user["id"],))]
    record = conn.execute("SELECT COALESCE(MAX(COALESCE(src_published, done)), 0) FROM ladder_weeks WHERE user_id = ?", (user["id"],)).fetchone()[0]
    earned = conn.execute("SELECT COALESCE(SUM(delta), 0) FROM lp_transactions WHERE user_id = ? AND status = 'active' AND delta > 0",
                          (user["id"],)).fetchone()[0]
    return {"catalog": catalog,
            "records": {"highest_status": ladder.STATUSES[max(ever)], "week_volume": record, "lp_earned": earned}}
