"""Admin-editable settings for scheduled messages, stored in the app_settings table."""

import re
import sqlite3

from . import pricing
from .db import transaction
from .services import ServiceError

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

# 18.12: список строк в настройке (направления опыта работы): 1–30 непустых строк до 40 символов, без повторов
LIST_MAX_ITEMS = 30
LIST_MAX_LEN = 40


def clean_list(value) -> list[str]:
    """A list-of-strings setting: each line is trimmed and squashed, empty lines are dropped, repeats (case
    insensitive) are refused — two directions with one name would be indistinguishable in the questionnaire."""
    if not isinstance(value, list):
        raise ServiceError("Ожидается список строк", 422, "bad_setting")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ServiceError("Ожидается список строк", 422, "bad_setting")
        text = " ".join(item.split())
        if not text:
            continue
        if len(text) > LIST_MAX_LEN:
            raise ServiceError(f"Каждая строка — не длиннее {LIST_MAX_LEN} символов", 422, "bad_setting")
        if text.casefold() in (t.casefold() for t in out):
            raise ServiceError("Повторяющаяся строка — уберите одну из них", 422, "bad_setting")
        out.append(text)
    if not 1 <= len(out) <= LIST_MAX_ITEMS:
        raise ServiceError(f"От 1 до {LIST_MAX_ITEMS} строк", 422, "bad_setting")
    return out

# 19.11: how often the grouped staff notifications («Сводка») may flush
DIGEST_EVERY = (15, 30, 60, 120, 180, 360, 720, 1440)

# key -> (default, kind); kind is "bool", "time", "weekday" (0 = Monday), "minutes" (0–240), "days" (0–7),
# "lead" (minutes before a deadline, 0–720) or "choice:<option>|<option>"
SCHEMA: dict[str, tuple[str, str]] = {
    "eve_reminder_enabled": ("1", "bool"),
    "eve_reminder_time": ("20:00", "time"),
    "auto_raspred_enabled": ("1", "bool"),
    "auto_raspred_time": ("21:00", "time"),
    "week_reminder_enabled": ("1", "bool"),
    "week_reminder_weekday": ("3", "weekday"),
    "week_reminder_time": ("12:00", "time"),
    "fact_request_enabled": ("1", "bool"),
    "fact_request_delay": ("15", "minutes"),
    # ТЗ 3.3: a reminder before the report deadline, and admins learn who hasn't reported yet
    "report_reminder_enabled": ("1", "bool"),
    "report_reminder_lead": ("120", "lead"),
    "report_digest_enabled": ("1", "bool"),
    "report_digest_time": ("22:00", "time"),
    "report_digest_to": ("admins", "choice:owners|admins|staff"),
    # ТЗ 3.5: owners are reminded to enter the day's global actual (evening for today, morning for yesterday)
    "global_actual_evening_enabled": ("1", "bool"),
    "global_actual_evening_time": ("21:30", "time"),
    "global_actual_morning_enabled": ("1", "bool"),
    "global_actual_morning_time": ("09:30", "time"),
    # ТЗ 11.1: piece rates and «налог на лень» (pricing.py reads them), trainer commission per team piece
    "rate_base": ("120", "rub"),
    "rate_lazy": ("100", "rub"),
    "lazy_threshold": ("20", "count"),
    # 10.12 (правило владельца v2): допуск недобора выдачи команды, % — день копится, если выдали не меньше
    # (100 − допуск)% запрошенного командой; 5% — «погрешность учёта», не лазейка
    "lazy_day_tolerance": ("5", "percent"),
    "trainer_commission": ("10", "rub"),
    # ТЗ 27.10 §24–25: instructors' common rate per piece of their people; a piece costs at most piece_cap in all
    "instructor_commission": ("10", "rub"),
    "piece_cap": ("150", "rub"),
    # customer round B: what the business gets per piece — the owner's earnings in the payout summary
    "revenue_per_piece": ("0", "rub"),
    # ТЗ 12.4: every Monday the past week is checked against the norm of work days (0 — no norm)
    "weekly_attendance_quota": ("3", "days"),
    "attendance_check_enabled": ("1", "bool"),
    "attendance_check_time": ("10:30", "time"),
    # the customer's module 1: mark tomorrow by the deadline; a reminder before it, a violation after it
    "daily_mark_enabled": ("1", "bool"),
    "daily_mark_reminder_time": ("20:00", "time"),
    "daily_mark_deadline": ("22:00", "time"),
    "unmarked_fine_units": ("3", "count"),  # ТЗ 27.10 §17: the fine for an unmarked day, in the person's pieces
    # the customer's module 3: unpaid internship units, then work units for the referrer's second bonus
    "internship_units": ("20", "count"),
    "second_stage_units": ("50", "count"),
    # ТЗ 28.10 §5: at this many cancellations of a candidate's training staff get a warning (never an automatic refusal)
    "training_cancel_limit": ("3", "count"),
    # 18.12 (ТЗ онбординга §7): направления опыта работы «с людьми» в анкете кандидата — список редактируется
    # в «Настройки → Обучение и группы», логика анкеты от него не зависит; в ответах хранятся названия
    "experience_directions": ('["Промоутер","Продажи","Обзвон по телефону"]', "str_list"),
    # 18.12 (ТЗ онбординга §9): контроль срока ответа кандидата — через столько часов без ответа на просьбу
    # актуализировать анкету уходит напоминание и через столько она считается просроченной; ничего не удаляется
    # и не решается само
    "reply_reminder_hours": ("24", "reply_hours"),
    "reply_overdue_hours": ("48", "reply_hours"),
    # ТЗ 27.10 §8: referral links and their QR codes change this often; the old one stops working
    "link_ttl_minutes": ("60", "ttl"),
    # ТЗ 27.10 §26–27: «Основная команда» from this many confirmed work days; personal invitations; a daily check
    "main_team_days": ("3", "count"),
    "groups_auto_invite": ("1", "bool"),
    "groups_check_time": ("10:15", "time"),
    # ТЗ 27.10 §42: rubles per accepted «Яндекс Алиса» execution (owners only; a payout keeps the rate it used)
    "alice_rate": ("100", "rub"),
    # ТЗ «Яндекс Плюс»: its own rate per accepted «Яндекс Плюс» execution (owners only), set apart from «Алиса»
    "plus_rate": ("100", "rub"),
    "training_reminder_eve_time": ("20:00", "time"),
    "training_reminder_morning_time": ("08:00", "time"),
    # ТЗ №9: employees see who else works that day (off — only how many)
    "show_colleague_names": ("1", "bool"),
    # 08.12: two more independent visibility toggles for the schedule — colleagues' shift times and points
    "hide_colleague_times": ("0", "bool"),
    "hide_colleague_locations": ("0", "bool"),
    # ТЗ №22: finished goals and events leave the feed for «Архив» after this many days (0 — at once)
    "feed_hide_after_days": ("7", "count"),
    # 19.11: «Запретить самостоятельно выбирать точку» — plain employees book the day without a point;
    # the manager puts them on a point in «Распределение». Managers and the admin screens are not bound
    "shift_point_locked": ("0", "bool"),
    # 11.12: «Автоматическая оценка точек» — on: the system rates each weekday of a point by the last 90 days
    # (point_stats.py); off: the manager's own ratings show. They are kept either way
    "points_auto_rating": ("0", "bool"),
    # 19.11: service notices to managers («встал в график», «взял выходной»…) may be grouped into one digest
    # per chat instead of pinging every time; «без звука» sends them silently; «тихие часы» hold the digest
    # overnight and it comes when they end
    "staff_digest_enabled": ("0", "bool"),
    "staff_digest_every_min": ("60", "digest_every"),
    "staff_digest_silent": ("0", "bool"),
    "staff_digest_quiet": ("1", "bool"),
    "staff_digest_quiet_from": ("22:00", "time"),
    "staff_digest_quiet_to": ("09:00", "time"),
    "weekly_report_enabled": ("1", "bool"),
    "weekly_report_time": ("10:00", "time"),
    "backup_enabled": ("1", "bool"),
    "backup_time": ("04:00", "time"),
    # 01.12: team daily volume limits in «График» — the whole team's day ceiling, per-weekday overrides
    # (null = the common limit), and whether employees see the remaining numbers (staff always do)
    "team_limits_enabled": ("0", "bool"),
    "team_daily_limit": ("500", "team_limit"),
    "team_limit_days": ("null", "json"),
    "team_limits_show_remaining": ("1", "bool"),
    # 09.12: the owner's New Year theme — festive palette, garland and heroes in every section (off by default)
    "festive_theme": ("0", "bool"),
    # 19.12: snow over the app screens — its own switch, independent of the New Year theme (off by default)
    "snow_enabled": ("0", "bool"),
    # 01.12 LADDER (docs/tz-ladder.md): the career system, two independent leaderboard protections, group tags
    "ladder_enabled": ("0", "bool"),
    "ladder_hide_names": ("0", "bool"),
    "ladder_block_profiles": ("0", "bool"),
    "ladder_group_tags": ("0", "bool"),
    # 16.12 (ТЗ заказчика): с какого статуса открывается заявка на инструкторство (справка «Карьеры» и кнопка)
    "ladder_instructor_from": ("CHAMP", "choice:BROKE|GRINDER|CHAMP|HUSTLER|PRIME"),
    # 09.12: аналитика — административная погрешность (часы) вычитается из времени сдачи отчёта при расчёте ед/час;
    # 0 — погрешность выключена (ничего не вычитается)
    "analytics_tolerance_hours": ("0", "hours"),
    # 11.12 (ТЗ финансовой системы): «Финансы владельца» — главный переключатель и восемь модулей, всё выключено
    # по умолчанию. Видит и меняет только владелец и только через /api/admin/finance/settings (fund.py);
    # общий /api/admin/settings эти ключи не принимает и не-владельцу не показывает
    "finance_enabled": ("0", "bool"),
    "finance_mod_calc": ("0", "bool"),
    "finance_mod_payouts": ("0", "bool"),
    "finance_mod_subscriptions": ("0", "bool"),
    "finance_mod_referrals": ("0", "bool"),
    "finance_mod_fines": ("0", "bool"),
    "finance_mod_collections": ("0", "bool"),
    "finance_mod_notify": ("0", "bool"),
    "finance_mod_analytics": ("0", "bool"),
    "finance_reserve_target": ("0", "fund_rub"),
    "finance_big_expense": ("0", "fund_rub"),
    # 11.12 (этап 2): режимы автоматических начислений фонда — база налога на лень и момент реферального начисления
    "finance_lazy_mode": ("withheld", "choice:withheld|full"),
    "finance_referral_mode": ("each", "choice:each|after_both"),
}


def _parse(kind: str, raw: str):
    if kind == "bool":
        return raw == "1"
    if kind in ("weekday", "minutes", "lead", "rub", "count", "days", "ttl", "digest_every", "team_limit", "percent",
                "fund_rub", "reply_hours"):
        return int(raw)
    if kind == "hours":
        return float(raw)
    if kind == "str_list":
        import json

        return json.loads(raw)
    if kind == "json":
        import json

        return json.loads(raw)
    return raw


def get_all(conn: sqlite3.Connection) -> dict:
    stored = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM app_settings")}
    return {k: _parse(kind, stored.get(k, default)) for k, (default, kind) in SCHEMA.items()}


def update(conn: sqlite3.Connection, changes: dict) -> dict:
    rows = []
    for key, value in changes.items():
        if key not in SCHEMA:
            raise ServiceError(f"Неизвестная настройка: {key}", 422, "bad_setting")
        kind = SCHEMA[key][1]
        if kind == "bool":
            if not isinstance(value, bool):
                raise ServiceError("Ожидается да/нет", 422, "bad_setting")
            raw = "1" if value else "0"
        elif kind == "time":
            if not isinstance(value, str) or not TIME_RE.match(value):
                raise ServiceError("Время в формате ЧЧ:ММ", 422, "bad_setting")
            raw = value
        elif kind == "weekday":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 6:
                raise ServiceError("День недели от 0 (пн) до 6 (вс)", 422, "bad_setting")
            raw = str(value)
        elif kind == "days":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 7:
                raise ServiceError("Дней в неделю — от 0 до 7", 422, "bad_setting")
            raw = str(value)
        elif kind in ("rub", "count", "percent", "fund_rub"):
            top = 10_000_000 if kind == "fund_rub" else 100_000 if kind == "rub" else 100 if kind == "percent" else 1_000
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= top:
                raise ServiceError(f"Число от 0 до {top}", 422, "bad_setting")
            raw = str(value)
        elif kind == "reply_hours":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 336:
                raise ServiceError("Срок ответа — целое число часов от 1 до 336 (две недели)", 422, "bad_setting")
            raw = str(value)
        elif kind == "ttl":
            if isinstance(value, bool) or not isinstance(value, int) or not 5 <= value <= 10_080:
                raise ServiceError("Срок ссылки — от 5 минут до 7 дней", 422, "bad_setting")
            raw = str(value)
        elif kind == "digest_every":
            if isinstance(value, bool) or not isinstance(value, int) or value not in DIGEST_EVERY:
                raise ServiceError("Выберите период из списка", 422, "bad_setting")
            raw = str(value)
        elif kind == "team_limit":
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100_000:
                raise ServiceError("Лимит — число от 1 до 100000", 422, "bad_setting")
            raw = str(value)
        elif kind == "hours":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 48:
                raise ServiceError("Погрешность — число часов от 0 до 48", 422, "bad_setting")
            raw = str(value)
        elif kind == "json":
            import json

            if value is not None and (
                not isinstance(value, list) or len(value) != 7
                or any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 100_000)
                       for v in value)
            ):
                raise ServiceError("Лимиты по дням: 7 значений (пн–вс), каждое — число или пусто", 422, "bad_setting")
            raw = json.dumps(value)
        elif kind == "str_list":
            import json

            lines = clean_list(value)
            raw = json.dumps(lines, ensure_ascii=False)
        elif kind.startswith("choice:"):
            if value not in kind[7:].split("|"):
                raise ServiceError("Недопустимое значение", 422, "bad_setting")
            raw = value
        else:
            top = 720 if kind == "lead" else 240
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= top:
                raise ServiceError(f"Минуты от 0 до {top}", 422, "bad_setting")
            raw = str(value)
        rows.append((key, raw))
    # 18.12: the overdue mark always comes later than the reminder
    changed = dict(rows)
    if "reply_reminder_hours" in changed or "reply_overdue_hours" in changed:
        current = get_all(conn)
        reminder = int(changed.get("reply_reminder_hours", current["reply_reminder_hours"]))
        overdue = int(changed.get("reply_overdue_hours", current["reply_overdue_hours"]))
        if overdue <= reminder:
            raise ServiceError("Просрочка наступает позже напоминания — проверьте сроки ответа кандидата", 422, "bad_setting")
    with transaction(conn):
        conn.executemany(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", rows
        )
    values = get_all(conn)
    _apply(values)
    return values


def _apply(values: dict) -> None:
    """Rules other modules read without a database at hand: the rates and the schedule deadline."""
    from . import services

    pricing.apply(values)
    services.SCHEDULE["deadline"] = values["daily_mark_deadline"]


def load_pricing(conn: sqlite3.Connection) -> None:
    _apply(get_all(conn))


# internal values that are not edited from the settings screen (e.g. the archive group set by /archive_here)
def get_raw(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (f"raw:{key}",)).fetchone()
    return row[0] if row else None


def set_raw(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    with transaction(conn):
        if value is None:
            conn.execute("DELETE FROM app_settings WHERE key = ?", (f"raw:{key}",))
        else:
            conn.execute(
                "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (f"raw:{key}", value),
            )


# ---------------------------------------------------------------- ТЗ 28.10 §10: one button to another bot / Mini App

LINK_RE = re.compile(r"^https://t\.me/[A-Za-z0-9_]{4,32}(/[A-Za-z0-9_]{1,64})?/?(\?[A-Za-z0-9_=&%-]{0,200})?$")


def global_link(conn: sqlite3.Connection) -> dict | None:
    import json

    raw = get_raw(conn, "global_link")
    return json.loads(raw) if raw else None


def set_global_link(conn: sqlite3.Connection, title: str | None, url: str | None, active: bool) -> dict:
    """Created or changed by owners and admins; t.me links only — they open inside Telegram (В28)."""
    import json

    title = " ".join((title or "").split())[:40]
    url = (url or "").strip()
    if not title:
        raise ServiceError("Напишите название кнопки", 422, "title_required")
    if not LINK_RE.match(url):
        raise ServiceError("Ссылка — на бота или Mini App в Telegram: https://t.me/имя_бота", 422, "bad_link")
    value = {"title": title, "url": url, "active": bool(active)}
    set_raw(conn, "global_link", json.dumps(value, ensure_ascii=False))
    return value


def delete_global_link(conn: sqlite3.Connection) -> None:
    set_raw(conn, "global_link", None)


# ---------------------------------------------------------------- ТЗ 29.10 §7: the label above the role in the app header

HEADER_DEFAULT = "выход"  # the design's wordmark — what the header always showed
HEADER_MAX = 32


def header_title(conn: sqlite3.Connection) -> dict:
    """{"text", "visible", "default"}: the wordmark above the role; nothing stored — the original «выход», shown."""
    import json

    raw = get_raw(conn, "header_title")
    value = json.loads(raw) if raw else {}
    text = value.get("text") or HEADER_DEFAULT
    return {"text": text, "visible": bool(value.get("visible", True)), "default": text == HEADER_DEFAULT}


def set_header_title(conn: sqlite3.Connection, text: str | None, visible: bool) -> dict:
    """Owners and admins (settings): any short text — a job, an organisation, a project — or hidden altogether."""
    import json

    text = " ".join((text or "").split())
    if visible and not text:
        raise ServiceError("Напишите надпись или скройте её", 422, "title_required")
    if len(text) > HEADER_MAX:
        raise ServiceError(f"Надпись — не длиннее {HEADER_MAX} символов", 422, "too_long")
    set_raw(conn, "header_title", json.dumps({"text": text or HEADER_DEFAULT, "visible": bool(visible)}, ensure_ascii=False))
    return header_title(conn)


def reset_header_title(conn: sqlite3.Connection) -> dict:
    set_raw(conn, "header_title", None)
    return header_title(conn)
