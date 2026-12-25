"""Telegram notifications. Messages are built from the DB at send time, so totals are current."""

import asyncio
import json
import logging
import re
import sqlite3
from datetime import date, datetime, timedelta
from html import escape
from math import ceil
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramNetworkError, TelegramRetryAfter, TelegramServerError
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputMediaVideo,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    WebAppInfo,
)

from . import app_settings, day_actual, finance, media
from . import permissions as perms
from . import services as svc
from .config import settings
from .timeutil import ddmm, ddmm_wd, msk_datetime, now_local

log = logging.getLogger(__name__)

PENALTY_PRESETS = (500, 1000, 2000)


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def employees(n: int) -> str:
    return f"{n} {plural(n, 'сотрудник', 'сотрудника', 'сотрудников')}"


def person_tag(user: dict) -> str:
    """#Иван_Петров — lets the archive be filtered by person."""
    return "#" + re.sub(r"[^0-9A-Za-zА-Яа-яЁё]+", "_", svc.full_name(user)).strip("_")


def mention(telegram_id: int, name: str) -> str:
    """The only place a tg://user link is built (ТЗ 28.10 §17). Telegram makes it clickable only when the person's
    privacy settings allow it — so callers always show the ID (or @username) next to it, never «нажмите на имя»."""
    return f'<a href="tg://user?id={int(telegram_id)}">{escape(name)}</a>'


def person_link(user: dict, name: str | None = None) -> str:
    """ТЗ 28.10 §17: one way to show a person in bot messages, by the Telegram ID (never the database id).
    With a username — a t.me link, which every client opens; without — a mention plus the ID to copy."""
    name = name or svc.full_name(user) or "Без имени"
    if user.get("username"):
        return f'<a href="https://t.me/{escape(user["username"])}">{escape(name)}</a> (@{escape(user["username"])})'
    return f'{mention(user["telegram_id"], name)} (без username, ID <code>{int(user["telegram_id"])}</code>)'


def who(user: dict) -> str:
    return person_link(user)


def app_link(**params) -> str:
    """The Mini App address opening a given place: app_link(open="events", entry=4) → …/?open=events&entry=4."""
    parts = urlsplit(settings.webapp_url)
    query = parse_qsl(parts.query) + [(k, str(v)) for k, v in params.items()]
    return urlunsplit(parts._replace(query=urlencode(query)))


BLOCKED_TEXT = "⛔ Доступ к боту заблокирован. Обратитесь к администратору."
ADMIN_SIGNATURE = "📣 <b>Сообщение от администратора</b>"


# ТЗ 28.10 §13: a person is named by their real role — a trainer is never «администратор»
ROLE_OF = {perms.OWNER: "владельца", perms.ADMIN: "администратора", perms.TRAINER: "тренера",
           perms.INSTRUCTOR: "инструктора", perms.EMPLOYEE: "сотрудника"}
ROLE_BY = {perms.OWNER: "владельцем", perms.ADMIN: "администратором", perms.TRAINER: "тренером",
           perms.INSTRUCTOR: "инструктором", perms.EMPLOYEE: "сотрудником"}
# the Mini App tab with the staff tools is named after the role (ТЗ 28.10 §8, В25)
STAFF_TAB = {perms.OWNER: "Админ", perms.ADMIN: "Админ", perms.TRAINER: "Тренер", perms.INSTRUCTOR: "Инструктор"}


def role_title(user: dict | None) -> str:
    return perms.ROLE_TITLES[perms.role_of(user)] if user else "Руководитель"


def broadcast_signature(author: dict | None, signed: bool) -> str | None:
    """ТЗ 28.10 §13: the header comes from the author's real role, not from a switch in the app. Owners and admins
    may send without it; a trainer or an instructor always signs with their name and a link to their profile.
    An employee writing to everyone (the personal grant, 18.11) signs the same way — never as the administration."""
    role = perms.role_of(author) if author else perms.ADMIN
    if role in (perms.TRAINER, perms.INSTRUCTOR, perms.EMPLOYEE):
        title = {perms.TRAINER: "тренера", perms.INSTRUCTOR: "инструктора", perms.EMPLOYEE: "сотрудника"}[role]
        return f"📣 <b>Сообщение от {title}</b>\n👤 {person_link(author)}"
    return ADMIN_SIGNATURE if signed else None


def plain(html: str | None) -> str | None:
    """Telegram HTML as plain text, for showing a header inside the app."""
    from html import unescape

    return unescape(re.sub(r"<[^>]+>", "", html)) if html else None


def broadcast_signature_of(row: dict) -> str | None:
    """The header a sent broadcast carried (broadcasts before 28.10 kept only the «signed» flag)."""
    return row.get("signature") or (ADMIN_SIGNATURE if row.get("signed") else None)


def prize_line(item: dict) -> str:
    """«Подарок — Наушники» / just one of them."""
    return " — ".join(x for x in (item.get("prize_type"), item.get("prize")) if x)


CHANGE_LABELS = {"starts_at": "Старт", "ends_at": "Финиш", "date_from": "Начало", "date_to": "Конец",
                 "target": "Цель", "max_winners": "Победителей", "max_attempts": "Попыток",
                 "prize": "Приз", "prize_type": "Тип приза"}


def _shown(field: str, value) -> str:
    if value is None or value == "":
        return "—"
    if field in ("starts_at", "ends_at"):
        return f"{value[8:10]}.{value[5:7]} {value[11:16]}"
    if field in ("date_from", "date_to"):
        return f"{value[8:10]}.{value[5:7]}"
    if field == "target":
        return f"{value} шт."
    return str(value)


def change_lines(old: dict | None, new: dict, fields: list[str]) -> list[str]:
    """ТЗ №20: what exactly changed, «Финиш: 20.10 18:00 → 21.10 18:00»."""
    return [f"• {CHANGE_LABELS.get(f, f)}: {escape(_shown(f, (old or {}).get(f)))} → <b>{escape(_shown(f, new.get(f)))}</b>"
            for f in fields]


def handle(user: dict) -> str:
    """Short form where the full name is printed next to it: @username, else the name as a mention."""
    if user.get("username"):
        return f"@{escape(user['username'])}"
    return mention(user["telegram_id"], svc.full_name(user))


def _day(shift: dict) -> date:
    return date.fromisoformat(shift["shift_date"])


def _totals(conn, day: date) -> str:
    count, volume = svc.day_totals(conn, day)
    return f"{employees(count)}, {volume} шт."


# ---------------------------------------------------------------- message builders


def registration_text(user: dict, invite: dict | None = None) -> str:
    username = f"@{escape(user['username'])}" if user["username"] else "нет"
    via = ""
    if invite is not None:  # ТЗ 27.10 §6: came with an owner's invitation
        via = "\nПо приглашению владельца" + (f" «{escape(invite['label'])}»" if invite["label"] else "")
    return (
        "📝 <b>Новая заявка на регистрацию</b>" + via + "\n"
        f"ФИО: {escape(svc.full_name(user))}\n"
        f"Username: {username}\n"
        f"Telegram ID: <code>{user['telegram_id']}</code>\n"
        f"Профиль: {person_link(user)}\n"
        f"Подана: {user['created_at'][:16].replace('T', ' ')}"
    )


def registration_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"reg:ok:{user_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reg:no:{user_id}"),
    ]])


def _point(shift: dict) -> str:
    """19.11: a shift may be booked without a point («Запретить самостоятельно выбирать точку» — the manager
    assigns it later) — said so instead of an empty «Точка:»."""
    return escape(shift["location"]) if shift.get("location") else "не назначена"


def shift_created_text(conn, user: dict, shift: dict) -> str:
    return (
        "🆕 <b>Новая запись в график</b>\n"
        f"{who(user)}\n"
        f"Дата: {ddmm_wd(_day(shift))}\n"
        f"Время: {shift['start_time']}–{shift['end_time']}\n"
        f"Объём: {shift['volume']} шт.\n"
        f"Точка: {_point(shift)}\n"
        f"Итого на день: {_totals(conn, _day(shift))}"
    )


def urgent_text(user: dict, shift: dict) -> str:
    return (
        f"⚡ <b>Срочно!</b> {handle(user)} просит выйти СЕГОДНЯ:\n"
        f"ФИО: {escape(svc.full_name(user))}\n"
        f"Время: {shift['start_time']}–{shift['end_time']}\n"
        f"Объём: {shift['volume']} шт.\n"
        f"Точка: {_point(shift)}"
    )


def urgent_keyboard(shift_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Разрешить", callback_data=f"urg:ok:{shift_id}"),
        InlineKeyboardButton(text="⛔ Запретить", callback_data=f"urg:no:{shift_id}"),
    ]])


def limit_keyboard(request_id: int) -> InlineKeyboardMarkup:
    """01.12: the team-limit exception card — owners/admins decide right in the bot."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Разрешить выход", callback_data=f"lim:ok:{request_id}"),
        InlineKeyboardButton(text="⛔ Отклонить", callback_data=f"lim:no:{request_id}"),
    ]])


def ladder_keyboard(rec_id: int) -> InlineKeyboardMarkup:
    """01.12 LADDER: owners/admins confirm a status recommendation right in the bot."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"ladder:ok:{rec_id}"),
        InlineKeyboardButton(text="⛔ Отклонить", callback_data=f"ladder:no:{rec_id}"),
    ]])


def achievement_keyboard(claim_id: int) -> InlineKeyboardMarkup:
    """01.12 LADDER: a trainer/admin confirms an achievement claim in the bot."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🏅 Выдать", callback_data=f"ach:ok:{claim_id}"),
        InlineKeyboardButton(text="⛔ Отклонить", callback_data=f"ach:no:{claim_id}"),
    ]])


def cancelled_text(conn, user: dict, shift: dict) -> str:
    return (
        "❌ <b>Отмена смены — взял(а) выходной</b>\n"
        f"{who(user)}\n"
        f"Дата: {ddmm_wd(_day(shift))}\n"
        f"Было: {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт., {escape(shift['location'] or '')}\n"
        f"Осталось на день: {_totals(conn, _day(shift))}"
    )


def restored_text(conn, user: dict, shift: dict) -> str:
    return (
        "♻️ <b>Восстановление</b>\n"
        f"{who(user)} вернулся в график на {ddmm_wd(_day(shift))}\n"
        f"Время: {shift['start_time']}–{shift['end_time']}\n"
        f"Новый объём: {shift['volume']} шт.\n"
        f"Точка: {_point(shift)}\n"
        f"Итого на день: {_totals(conn, _day(shift))}"
    )


def final_cancel_text(conn, user: dict, shift: dict) -> str:
    return (
        "🔒 <b>ФИНАЛЬНАЯ ОТМЕНА!</b>\n"
        f"{who(user)}\n"
        f"Дата: {ddmm_wd(_day(shift))}\n"
        f"Было: {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт.\n"
        f"Осталось на день: {_totals(conn, _day(shift))}\n\n"
        f"Укажите сумму штрафа для сотрудника {escape(svc.full_name(user))}:"
    )


def penalty_keyboard(shift_id: int) -> InlineKeyboardMarkup:
    presets = [InlineKeyboardButton(text=f"{a} ₽", callback_data=f"pen:{shift_id}:{a}") for a in PENALTY_PRESETS]
    return InlineKeyboardMarkup(inline_keyboard=[
        presets,
        [InlineKeyboardButton(text="Своя сумма…", callback_data=f"pen:{shift_id}:custom")],
    ])


def edited_text(user: dict, shift: dict, old: dict) -> str:
    return (
        f"✏️ {handle(user)} изменил смену на {ddmm_wd(_day(shift))}:\n"
        f"Было: {old['start_time']}–{old['end_time']}, {old['volume']} шт., {_point(old)}\n"
        f"Стало: {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт., {_point(shift)}"
    )


def schedule_line(event: str, user: dict, shift: dict, old: dict | None = None) -> str:
    """One compact line about a schedule change — for the grouped digest (19.11): the full versions above
    are four lines each, ten of them would bury the chat."""
    day = ddmm_wd(_day(shift))
    # 19.11: a shift may be booked without a point («Запретить самостоятельно выбирать точку»)
    place = f"«{escape(shift['location'])}»" if shift.get("location") else "точка не назначена"
    if event == "SHIFT_CREATED":
        return f"🆕 {who(user)} встал(а) в график {day}: {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт., {place}"
    if event == "SHIFT_CANCELLED":
        return f"❌ {who(user)} взял(а) выходной {day} (было {shift['start_time']}–{shift['end_time']}, {place})"
    if event == "SHIFT_RESTORED":
        return f"♻️ {who(user)} вернулся в график {day}: {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт., {place}"
    if event == "SHIFT_EDITED_BY_USER" and old:
        return (f"✏️ {handle(user)} изменил смену {day}: было {old['start_time']}–{old['end_time']}, {old['volume']} шт. — "
                f"стало {shift['start_time']}–{shift['end_time']}, {shift['volume']} шт.")
    return ""


def admin_edited_text(admin: dict, user: dict, shift: dict, reason: str) -> str:
    if shift.get("status") == "removed":
        what = "удалил запись"
    else:
        what = f"изменил смену ({svc_status_ru(shift['status'])})"
    return (
        f"⚙️ {role_title(admin)} {handle(admin)} {what} сотрудника {who(user)} на {ddmm_wd(_day(shift))}\n"
        f"Причина: {escape(reason)}"
    )


STATUS_RU = {
    "active": "выходит",
    "restored": "выходит (восстановлена)",
    "cancelled": "отменена",
    "finally_cancelled": "окончательная отмена",
    "awaiting_approval": "ожидает решения",
    "rejected_by_admin": "не подтверждена",
    "pre_declared_off": "не выходит",
    "removed": "удалена",
}


def svc_status_ru(status: str) -> str:
    return STATUS_RU.get(status, status)


def _open_admin() -> InlineKeyboardMarkup | None:
    if not settings.webapp_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚖️ Открыть «Дисциплину»", web_app=WebAppInfo(url=settings.webapp_url))
    ]])


def _open_app() -> InlineKeyboardMarkup | None:
    if not settings.webapp_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📱 Открыть приложение", web_app=WebAppInfo(url=settings.webapp_url))
    ]])


def _open_schedule() -> InlineKeyboardMarkup | None:
    if not settings.webapp_url.startswith("https://"):
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🗓 Отметить график", web_app=WebAppInfo(url=settings.webapp_url))
    ]])


def name_handle(user: dict) -> str:
    """Иван Петров (@ivan_p) — for the archive templates of ТЗ 12.4."""
    return person_link(user)


def stamp() -> str:
    now = now_local()
    zone = "МСК" if settings.timezone == "Europe/Moscow" else now.strftime("%Z")
    return f"{now:%d.%m.%Y %H:%M} {zone}"


def files_word(n: int) -> str:
    return f"{n} {plural(n, 'файл', 'файла', 'файлов')}"


def violation_text(v: dict, user: dict, tx: dict | None, resolver: dict | None = None) -> str:
    """The employee's message (ТЗ 12.4 Б): fine or waived."""
    from . import violations

    files = violations.media_ids(v)
    req, act = v["required_days"], v["actual_days"]
    unmarked = v.get("kind") == "unmarked"
    stats = (f"📊 <b>Причина:</b> {escape(violations.what(v))}" if unmarked else
             f"📊 <b>Статистика:</b>\n• Требование: {req} {violations.days_word(req)}\n"
             f"• Факт: {act} {violations.days_word(act)}")
    head = (f"👤 Сотрудник: {escape(svc.full_name(user))}\n📅 Период: {violations.period(v)}\n\n")
    role = perms.role_of(resolver) if resolver else perms.ADMIN
    comment = f"📝 Комментарий {ROLE_OF[role]}: «{escape(v['resolution_comment'])}»" if v["resolution_comment"] else ""
    if v["status"] == "penalized":
        missed = max(0, req - act)
        return ("⚠️ <b>НАРУШЕНИЕ ГРАФИКА | ШТРАФ НАЗНАЧЕН</b>\n\n" + head + stats +
                ("\n\n" if unmarked else f"\n• Пропущено: {missed} {violations.days_word(missed)}\n\n") +
                f"💰 Штраф: <b>{finance.units_text(tx) or 'назначен'}</b>\n{comment}\n"
                f"📎 Доказательства: {files_word(len(files)) + ' — ниже' if files else 'нет'}\n\n"
                "ℹ️ Ваш текущий баланс обновлён. Пожалуйста, ознакомьтесь с правилами выхода на работу.")
    return (f"✅ <b>НАРУШЕНИЕ ГРАФИКА | СНЯТО {ROLE_BY[role].upper()}</b>\n\n" + head + stats +
            f"\n\n💬 Решение: штраф не начислен.\n" + (f"{comment}\n" if comment else "") +
            f"📎 Документы: {files_word(len(files)) + ' — ниже' if files else 'нет'}\n\n"
            "ℹ️ Спасибо за своевременное информирование. Соблюдайте график в будущем.")


def violation_archive_text(v: dict, user: dict, resolver: dict, tx: dict | None, approver: dict | None = None) -> str:
    """The audit copy for the archive group (ТЗ 12.4 В)."""
    from . import violations

    files = violations.media_ids(v)
    # 18.12: the account of the one who decided may be deleted — the copy keeps the decision without the name
    role = perms.ROLE_TITLES[perms.role_of(resolver)] if resolver else perms.ROLE_TITLES[perms.ADMIN]
    decided = name_handle(resolver) if resolver else "—"
    reason = violations.what(v)
    media_line = f"📎 Медиа: {files_word(len(files)) + ' — ниже' if files else 'нет'}"
    if v["status"] == "penalized":
        approved = f"\n✅ Одобрил: {name_handle(approver)}" if approver else ""
        return (f"❌ <b>ШТРАФ ЗА ПРОПУСК ГРАФИКА</b>\n👤 Кто: {name_handle(user)}\n"
                f"👮‍♂️ Назначил: {role} {decided}{approved}\n💰 Сумма: -{finance.staff_text(tx)}\n"
                f"📝 Причина: {escape(reason)}. {escape(v['resolution_comment'] or '')}\n"
                f"{media_line}\n⏱ Время: {stamp()}")
    return (f"☑️ <b>НАРУШЕНИЕ ПОГАШЕНО (БЕЗ ШТРАФА)</b>\n👤 Кто: {name_handle(user)}\n"
            f"👮‍♂️ Решил: {role} {decided}\n📊 Нарушение: {escape(reason)}\n"
            f"💬 Основание: {escape(v['resolution_comment'] or 'без указания причины')}\n{media_line}\n⏱ Время: {stamp()}")


# ---------------------------------------------------------------- sender


def review_keyboard(shift_id: int, can_fine: bool = True) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="✅ Принять", callback_data=f"rv:a:{shift_id}"),
             InlineKeyboardButton(text="🔄 На исправление", callback_data=f"rv:r:{shift_id}")]]
    if can_fine:
        rows.append([InlineKeyboardButton(text=f"⚠️ {a} ед.", callback_data=f"rv:f:{shift_id}:{a}") for a in finance.UNIT_PRESETS])
        rows.append([InlineKeyboardButton(text="⚠️ Штраф — своё число единиц", callback_data=f"rv:f:{shift_id}:c")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ack_keyboard(broadcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Я ознакомился", callback_data=f"ack:{broadcast_id}")]])


def broadcast_keyboard(broadcast_id: int, ack: bool, reply: bool) -> InlineKeyboardMarkup | None:
    """«✅ Я ознакомился» and/or «✍️ Ответить» under a broadcast (none — no buttons)."""
    row = []
    if ack:
        row.append(InlineKeyboardButton(text="✅ Я ознакомился", callback_data=f"ack:{broadcast_id}"))
    if reply:
        row.append(InlineKeyboardButton(text="✍️ Ответить", callback_data=f"brr:{broadcast_id}"))
    return InlineKeyboardMarkup(inline_keyboard=[row]) if row else None


def poll_body(question: str, description: str | None, signature: str | None) -> str:
    """11.12: the poll message — the question (plain, escaped), the optional description and the role signature."""
    from . import events, richtext

    q = richtext.plain_to_html(" ".join((question or "").split()))
    desc_html, _ = events.clean_description(description)
    body = q + (f"\n\n{desc_html}" if desc_html else "")
    return f"{signature}\n\n{body}" if signature else body


def poll_keyboard(poll_id: int, results: bool = False) -> InlineKeyboardMarkup | None:
    """The single Mini App button under a poll: «Пройти опрос» (or «Результаты» once closed). id 0 — the test send."""
    if not settings.webapp_url.startswith("https://"):
        return None
    text = "📊 Результаты опроса" if results else "📊 Пройти опрос"
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=text, web_app=WebAppInfo(url=app_link(open="poll", id=poll_id)))
    ]])


def reply_text(broadcast: dict, user: dict, text: str | None, network: str | None) -> str:
    """What the author gets: whose reply, to which broadcast, a link to the person's Telegram."""
    quote = (broadcast.get("text") or "").replace("\n", " ").strip()
    quote = quote[:80] + ("…" if len(quote) > 80 else "")
    sent = broadcast["created_at"]
    contact = ", ".join(x for x in (f"@{user['username']}" if user.get("username") else None,
                                    f"ID {user['telegram_id']}", f"сеть «{network}»" if network else None) if x)
    head = (f"💬 <b>Ответ на рассылку</b> от {sent[8:10]}.{sent[5:7]} {sent[11:16]}\n<i>«{escape(quote)}»</i>\n\n"
            f"👤 {mention(user['telegram_id'], svc.full_name(user))} ({escape(contact)})")
    return head + (f"\n\n{escape(text)}" if text else "")


def fine_decision_keyboard(tx_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Одобрить", callback_data=f"fx:a:{tx_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"fx:r:{tx_id}"),
    ]])


def no_show_keyboard(shift_id: int, can_fine: bool = True) -> InlineKeyboardMarkup:
    rows = []
    if can_fine:
        rows.append([InlineKeyboardButton(text=f"💸 {a} ед.", callback_data=f"ns:f:{shift_id}:{a}") for a in finance.UNIT_PRESETS])
        rows.append([InlineKeyboardButton(text="💸 Своё число единиц", callback_data=f"ns:f:{shift_id}:c")])
    rows.append([InlineKeyboardButton(text="🤝 Без штрафа", callback_data=f"ns:x:{shift_id}")])
    if settings.webapp_url.startswith("https://"):
        rows.append([InlineKeyboardButton(text="✍️ Внести результат в приложении", web_app=WebAppInfo(url=settings.webapp_url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def report_keyboard(shift: dict) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📸 Сдать отчёт", callback_data=f"rep:{shift['id']}")]]
    if settings.webapp_url.startswith("https://"):
        rows.append([InlineKeyboardButton(text="Открыть в приложении", web_app=WebAppInfo(url=settings.webapp_url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def shift_place(shift: dict) -> str:
    return f"{ddmm_wd(_day(shift))} {shift['start_time']}–{shift['end_time']}, «{escape(shift['location'] or '')}»"


def _shortfall_line(shift: dict) -> str:
    short = svc.shortfall(shift)
    return f"План {shift['volume']}, факт {shift['fact_volume']} шт. — {svc.shortfall_percent(shift)}% (−{short} шт.)"


class Notifier:
    def __init__(self, bot: Bot | None, conn: sqlite3.Connection):
        self.bot = bot
        self.conn = conn
        self._tasks: set[asyncio.Task] = set()
        self._photo_cache: dict[str, tuple[bytes, str]] = {}

    def spawn(self, coro) -> None:
        """Fire-and-forget: API responses never wait on Telegram. A crash inside goes to the log at once
        (until 09.12 it was lost: the task was only dropped from the set)."""

        def _done(task: asyncio.Task) -> None:
            self._tasks.discard(task)
            if not task.cancelled() and task.exception() is not None:
                log.error("фоновая задача не выполнена", exc_info=task.exception())

        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(_done)

    @staticmethod
    async def _retry(call, attempts: int = 3):
        """Retry flood limits and network/server hiccups (ТЗ 12.3); other API errors fail fast."""
        for attempt in range(1, attempts + 1):
            try:
                return await call()
            except TelegramRetryAfter as exc:
                if attempt == attempts:
                    raise
                await asyncio.sleep(min(exc.retry_after, 30))
            except (TelegramNetworkError, TelegramServerError):
                if attempt == attempts:
                    raise
                await asyncio.sleep(attempt)

    def muted(self, chat_id: int | str) -> bool:
        """ТЗ 28.10 §16: a blocked person gets no work messages, reminders or broadcasts — whatever sends them.
        Only the message about the block itself goes through (force=True). Groups and owners are never muted."""
        try:
            chat = int(chat_id)
        except (TypeError, ValueError):
            return False
        if chat <= 0 or chat in settings.admin_ids:
            return False
        row = self.conn.execute("SELECT account_state FROM users WHERE telegram_id = ?", (chat,)).fetchone()
        return row is not None and row[0] == "blocked"

    async def send(
        self, chat_id: int, text: str, markup: InlineKeyboardMarkup | ReplyKeyboardMarkup | ReplyKeyboardRemove | None = None,
        force: bool = False, silent: bool = False,
    ) -> bool:
        if not force and self.muted(chat_id):
            log.info("[muted → %s] blocked person", chat_id)
            return False
        if self.bot is None:
            log.info("[notify → %s] %s", chat_id, text)
            return False
        # the silent flag is passed only when set: keep the plain call for the usual path
        quiet = {"disable_notification": True} if silent else {}
        try:
            await self._retry(lambda: self.bot.send_message(chat_id, text, reply_markup=markup, parse_mode="HTML",
                                                            disable_web_page_preview=True, **quiet))
            return True
        except TelegramAPIError as exc:
            # user blocked the bot, chat not found, etc. — keep going for the other recipients
            log.warning("send to %s failed: %s", chat_id, exc)
            return False
        except Exception:  # network errors must not kill the caller
            log.exception("send to %s failed", chat_id)
            return False

    async def send_document(self, chat_id: int, data: bytes, filename: str, caption: str | None = None) -> bool:
        if self.muted(chat_id):
            return False
        if self.bot is None:
            log.info("[document → %s] %s (%d bytes)", chat_id, filename, len(data))
            return False
        try:
            await self._retry(lambda: self.bot.send_document(chat_id, BufferedInputFile(data, filename), caption=caption,
                                                             parse_mode="HTML"))
            return True
        except TelegramAPIError as exc:
            log.warning("document to %s failed: %s", chat_id, exc)
            return False
        except Exception:
            log.exception("document to %s failed", chat_id)
            return False

    async def fund_notice(self, text: str, links: list[tuple[str, str]] | None = None) -> int:
        """«Финансы владельца» (этап 2): одно сообщение сверки владельцам — новые задачи, проверка, очередь.
        links — пары (надпись кнопки, ссылка app_link); у каждой кнопки своё место в приложении."""
        markup = None
        if links:
            markup = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))] for label, url in links])
        sent = 0
        for chat_id in svc.owner_telegram_ids():
            sent += await self.send(chat_id, text, markup)
        return sent

    # ---------------------------------------------------------------- сборы (фонд, этап 3)

    @staticmethod
    def _collection_keyboard(c: dict) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть сбор", web_app=WebAppInfo(url=app_link(open="collections", entry=c["id"])))]])

    async def collection_invite(self, c: dict, user: dict, rules: list[str]) -> bool:
        text = f"🤝 Приглашение в сбор «{escape(c['title'])}»\n\n" + "\n".join(escape(r) for r in rules)
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_decided(self, c: dict, user: dict, approved: bool, amount: int) -> bool:
        if approved:
            text = (f"✅ Заявка одобрена: сбор «{escape(c['title'])}». "
                    f"Взнос {amount} ₽ удержится из ближайшей выплаты.")
        else:
            text = f"❌ Заявка отклонена: сбор «{escape(c['title'])}»."
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_removed(self, c: dict, user: dict, reason: str, refunded: int) -> bool:
        text = (f"Вы исключены из сбора «{escape(c['title'])}». Причина: {escape(reason)}. " +
                ("Уже удержанное вернётся в следующей выплате." if refunded else "Уже удержанное не возвращается."))
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_annulled(self, c: dict, user: dict, will_refund: bool) -> bool:
        text = (f"Сбор «{escape(c['title'])}» отменён. Обязательство снято; уже удержанное " +
                ("вернётся в следующей выплате." if will_refund else "не возвращается."))
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_closed(self, c: dict, user: dict, left: int) -> bool:
        text = f"Сбор «{escape(c['title'])}» закрыт. Остаток взноса {left} ₽ удержится из ближайшей выплаты."
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_left(self, c: dict, user: dict, refunded: int) -> bool:
        text = (f"Вы вышли из сбора «{escape(c['title'])}». " +
                (f"Уже удержанное ({refunded} ₽) вернётся в следующей выплате." if refunded
                 else "Уже удержанное не возвращается."))
        return await self.send(user["telegram_id"], text, self._collection_keyboard(c))

    async def collection_owner_notice(self, text: str, c: dict) -> int:
        """Владельцам о сборах (заявка, новый участник, закрытие по сроку) — только при finance_mod_notify."""
        sent = 0
        for chat_id in svc.owner_telegram_ids():
            sent += await self.send(chat_id, escape(text), self._collection_keyboard(c))
        return sent

    # ---------------------------------------------------------------- подписки (фонд, этап 4)

    @staticmethod
    def _subscription_keyboard(s: dict) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть подписку",
                                 web_app=WebAppInfo(url=app_link(open="subscriptions", entry=s["id"])))]])

    async def subscription_invite(self, s: dict, user: dict, rules: list[str]) -> bool:
        text = f"🔔 Приглашение в подписку «{escape(s['title'])}»\n\n" + "\n".join(escape(r) for r in rules)
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_subscribed(self, s: dict, user: dict, p: dict, window_until: str | None) -> bool:
        text = (f"✅ Подписка «{escape(s['title'])}» оформлена: {p['price']} ₽ за период "
                f"{p['starts_at'][8:10]}.{p['starts_at'][5:7]} – {p['ends_at'][8:10]}.{p['ends_at'][5:7]}. ")
        text += ("Оплата удержится из ближайшей выплаты." if p["pay_method"] == "payout"
                 else f"Оплатите самостоятельно: {escape(s['payment_note'] or '')}.")
        if window_until:
            text += f"\nУслуга работает до {window_until[11:16]} {window_until[8:10]}.{window_until[5:7]} — подтвердите оплату."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_paid(self, s: dict, user: dict, p: dict, by: str) -> bool:
        text = (f"💵 Оплата подписки «{escape(s['title'])}» получена: {p['price']} ₽ " +
                ("удержаны выплатой." if by == "payout" else "подтверждена владельцем."))
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_activated(self, s: dict, user: dict, p: dict) -> bool:
        text = f"🔑 Услуга по подписке «{escape(s['title'])}» активирована — период №{p['n']} работает."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_shortfall(self, s: dict, user: dict, p: dict, taken: int, until) -> bool:
        text = (f"⚠️ Выплата не покрыла оплату подписки «{escape(s['title'])}»: удержано {taken} ₽ из {p['price']} ₽. "
                f"Остаток удержится следующей выплатой. Если оплаты не будет до {until:%d.%m}, "
                f"услуга приостановится.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_unpaid(self, s: dict, user: dict, p: dict) -> bool:
        text = f"⏸ Услуга по подписке «{escape(s['title'])}» приостановлена до оплаты (период №{p['n']})."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_renewed(self, s: dict, user: dict, p: dict) -> bool:
        text = (f"🔄 Подписка «{escape(s['title'])}» продлена до {p['ends_at'][8:10]}.{p['ends_at'][5:7]}, "
                f"{p['price']} ₽ " + ("удержится из ближайшей выплаты." if p["pay_method"] == "payout"
                                      else "оплатите самостоятельно."))
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_completed(self, s: dict, user: dict, p: dict) -> bool:
        text = f"Период подписки «{escape(s['title'])}» закончился, продления нет."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_price_changed(self, s: dict, user: dict, old: int, new: int) -> bool:
        text = (f"Цена подписки «{escape(s['title'])}» изменилась: было {old} ₽, станет {new} ₽. "
                f"Автопродления не было — подключитесь заново, если согласны.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_cancelled(self, s: dict, user: dict, p: dict, refunded: int, reason: str | None) -> bool:
        text = f"Период подписки «{escape(s['title'])}» отменён."
        if reason:
            text += f" Причина: {escape(reason)}."
        text += (f" Возвращено {refunded} ₽ — вернутся в следующей выплате." if refunded
                 else " Оплаченное не возвращается.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_paused_auto(self, s: dict, user: dict) -> bool:
        text = f"Подписка «{escape(s['title'])}» приостановлена: вы не работаете. Вернётесь к работе — возобновится."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_resumed(self, s: dict, user: dict) -> bool:
        text = f"Подписка «{escape(s['title'])}» снова работает — вы вернулись к работе."
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_owner_notice(self, text: str, s: dict) -> int:
        sent = 0
        for chat_id in svc.owner_telegram_ids():
            sent += await self.send(chat_id, escape(text), self._subscription_keyboard(s))
        return sent

    # --------------------------------------------------------------- магазин (25.12, ТЗ «Пешеходы» №11)

    async def shop_accrued(self, user: dict, units: int, date_from: str, date_to: str) -> bool:
        f, t = date_from[8:10] + "." + date_from[5:7], date_to[8:10] + "." + date_to[5:7]
        return await self.send(user["telegram_id"],
                               f"🎁 Начислены рабочие единицы: +{units} ед. за период {f} – {t}. "
                               f"Тратить — в «Магазине» приложения.",
                               InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                                   text="Открыть магазин", web_app=WebAppInfo(url=app_link(open="shop")))]]))

    async def shop_corrected(self, user: dict, units: int, note: str | None) -> bool:
        sign = "+" if units >= 0 else "−"
        text = (f"⚖️ Баланс единиц скорректирован: {sign}{abs(units)} ед."
                + (f". Причина: {escape(note)}." if note else "."))
        return await self.send(user["telegram_id"], text,
                               InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                                   text="Открыть магазин", web_app=WebAppInfo(url=app_link(open="shop")))]]))

    async def shop_purchased(self, s: dict, user: dict, p: dict, units: int) -> bool:
        text = (f"🛒 Покупка «{escape(s['title'])}»: списано {units} ед., период "
                f"{p['starts_at'][8:10]}.{p['starts_at'][5:7]} – {p['ends_at'][8:10]}.{p['ends_at'][5:7]}. "
                + ("Услуга работает." if p["status"] == "active" else "Ждёт выдачи — сообщим, когда подключат."))
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def shop_renewed(self, s: dict, user: dict, p: dict, units: int) -> bool:
        text = (f"🔄 «{escape(s['title'])}» продлена за {units} ед. — период до "
                f"{p['ends_at'][8:10]}.{p['ends_at'][5:7]}.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def shop_renew_shortfall(self, s: dict, user: dict, need: int, have: int) -> bool:
        text = (f"⏸ «{escape(s['title'])}» не продлена: нужно {need} ед., на балансе {have} ед. "
                f"Услуга закончилась. Начислят единицы — купите заново.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def shop_renew_price_changed(self, s: dict, user: dict, old_units: int, new_units: int) -> bool:
        text = (f"Цена «{escape(s['title'])}» в единицах выросла: было {old_units} ед., стало {new_units} ед. "
                f"Автопродления не было — купите заново в магазине, если согласны.")
        return await self.send(user["telegram_id"], text, self._subscription_keyboard(s))

    async def subscription_delivery_notice(self, s: dict, user: dict, p: dict, chat_id: int) -> bool:
        text = (f"🔑 {escape(svc.full_name(user))} ждёт выдачу услуги «{escape(s['title'])}» "
                f"(период {p['starts_at'][8:10]}.{p['starts_at'][5:7]} – {p['ends_at'][8:10]}.{p['ends_at'][5:7]}).")
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Открыть очередь выдачи",
                                 web_app=WebAppInfo(url=app_link(open="subscription-delivery", entry=p["id"])))]])
        return await self.send(chat_id, text, markup)

    @staticmethod
    def broadcast_body(html: str, signature: str | None) -> str:
        return f"{signature}\n\n{html}" if signature else html

    async def _deliver(self, chat_id: int, body: str, media: str | None, markup, kind: str = "photo") -> int | None:
        """Send one broadcast message (with a photo or a video); returns the message id of the part carrying
        the buttons."""
        if self.muted(chat_id):
            return None
        if self.bot is None:
            log.info("[broadcast → %s] %s", chat_id, body[:80])
            return None
        try:
            if media and not media.startswith("local:"):
                send = self.bot.send_video if kind == "video" else self.bot.send_photo
                if len(body) <= 1000:
                    msg = await self._retry(lambda: send(chat_id, media, caption=body, parse_mode="HTML", reply_markup=markup))
                    return msg.message_id
                await self._retry(lambda: send(chat_id, media))
            msg = await self._retry(lambda: self.bot.send_message(chat_id, body, parse_mode="HTML", reply_markup=markup,
                                                                  disable_web_page_preview=True))
            return msg.message_id
        except Exception as exc:
            log.warning("broadcast to %s failed: %s", chat_id, exc)
            return None

    async def broadcast(self, broadcast_id: int, recipients: list[dict], html: str, signature: str | None = None,
                        media: str | None = None, require_ack: bool = False, media_kind: str = "photo",
                        allow_reply: bool = False, ack_deadline_min: int | None = None,
                        ack_fine_units: int | None = None) -> int:
        """html must already be sanitized (richtext.sanitize). Every delivery is recorded for read receipts.
        With ack_deadline_min (19.11) the message tells the deadline and the fine; the absolute deadline is
        fixed here, when the sending finishes, and the scheduler fines the unread ones when it passes."""
        body = self.broadcast_body(html, signature)
        deadline = now_local() + timedelta(minutes=ack_deadline_min) if ack_deadline_min else None
        if deadline is not None:
            fine = f", иначе штраф ({ack_fine_units} ед.)" if ack_fine_units else ""
            body += f"\n\n⏳ Отметиться кнопкой до {deadline.strftime('%d.%m %H:%M')} МСК{fine}"
        markup = broadcast_keyboard(broadcast_id, require_ack, allow_reply)
        delivered = await self._send_broadcast(broadcast_id, recipients, body, media, markup, media_kind)
        if deadline is not None:
            self.conn.execute("UPDATE broadcasts SET ack_deadline_at = ? WHERE id = ?",
                              (deadline.isoformat(timespec="seconds"), broadcast_id))
        return delivered

    async def _send_broadcast(self, broadcast_id: int, recipients: list[dict], body: str, media: str | None,
                              markup, media_kind: str = "photo") -> int:
        """The per-recipient delivery loop shared by broadcasts and polls: record every delivery (UPSERT),
        keep the delivered counter, stay under Telegram's rate limit."""
        delivered = 0
        for i, user in enumerate(recipients):
            message_id = await self._deliver(user["telegram_id"], body, media, markup, media_kind)
            ok = message_id is not None
            delivered += ok
            self.conn.execute(
                """INSERT INTO broadcast_deliveries (broadcast_id, user_id, message_id, delivered, sent_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(broadcast_id, user_id) DO UPDATE SET
                       message_id = excluded.message_id, delivered = 1, sent_at = excluded.sent_at
                   WHERE excluded.delivered = 1""",
                (broadcast_id, user["id"], message_id, int(ok), svc.now_iso()))
            if i % 10 == 9:
                self.conn.execute("UPDATE broadcasts SET delivered = ? WHERE id = ?", (delivered, broadcast_id))
            await asyncio.sleep(0.05)  # stay well under Telegram's ~30 msg/s limit
        self.conn.execute("UPDATE broadcasts SET delivered = ? WHERE id = ?", (delivered, broadcast_id))
        return delivered

    async def poll(self, poll: dict, broadcast: dict, recipients: list[dict]) -> int:
        """11.12: deliver a poll — the question, description and attachment with one «Пройти опрос» button.
        Delivery is recorded exactly like a broadcast (receipts, history, retry all reuse it)."""
        from . import richtext

        body = self.broadcast_body(
            richtext.plain_to_html(poll["question"])
            + (f"\n\n{poll['description_html']}" if poll["description_html"] else ""),
            broadcast["signature"])
        if poll["deadline_at"]:
            d = poll["deadline_at"]
            body += f"\n\n⏳ Опрос открыт до {d[8:10]}.{d[5:7]} {d[11:16]} МСК"
        return await self._send_broadcast(broadcast["id"], recipients, body, broadcast["media_file_id"],
                                          poll_keyboard(poll["id"]), broadcast["media_kind"])

    async def poll_results(self, poll: dict, notices: list[dict] | None = None) -> None:
        """11.12: the poll has closed — the results go to the author (a summary) and to every delivered
        participant (a short note), each with the «Результаты» button. Names only when show_names; ✓ on the
        correct options of a quiz. One pass (results_sent was set in the closing transaction).
        notices — награды/штрафы викторины (settle_rewards): персональное сообщение каждому."""
        from . import polls as polls_mod

        b = self.conn.execute("SELECT * FROM broadcasts WHERE id = ?", (poll["broadcast_id"],)).fetchone()
        if b is None:
            return
        res = polls_mod.results(self.conn, poll, with_names=bool(poll["show_names"]))
        lines = [f"📊 <b>Опрос «{escape(poll['question'])}» завершён.</b>",
                 f"Проголосовали {res['total_voters']} из {b['recipients']}."]
        for o in res["options"]:
            mark = " ✓" if poll["quiz"] and o["correct"] else ""
            names = (" — " + ", ".join(escape(n) for n in o["voters"])) if poll["show_names"] and o["voters"] else ""
            lines.append(f"• {escape(o['text'])}: <b>{o['votes']}</b>{mark}{names}")
        summary = "\n".join(lines)
        markup = poll_keyboard(poll["id"], results=True)
        await self.send(poll["created_by"], summary, markup)
        for d in svc.broadcast_deliveries(self.conn, poll["broadcast_id"]):
            if d["telegram_id"] == poll["created_by"] or not d["delivered"]:
                continue
            await self.send(d["telegram_id"], summary, markup)
            await asyncio.sleep(0.05)
        for n in notices or []:
            u = svc.get_user(self.conn, n["user_id"])
            if u is None:
                continue
            q = escape(poll["question"])
            if n["kind"] == "prize":
                text = f"🎁 Правильный ответ в опросе «{q}»! Ваш приз: {escape(n['text'] or '')}"
            elif n["kind"] == "bonus":
                text = f"🎁 За правильный ответ в опросе «{q}» начислен бонус {n['amount']} ₽."
            elif n["kind"] == "deduction":
                text = f"⚠️ За неправильный ответ в опросе «{q}» вычет {n['amount']} ₽."
            elif n["kind"] == "lp_award":
                text = f"✨ За правильный ответ в опросе «{q}» начислено +{n['amount']} LP."
            else:
                text = f"⚠️ За неправильный ответ в опросе «{q}» списано −{n['amount']} LP."
            await self.send(u["telegram_id"], text, poll_keyboard(poll["id"], results=True))
            await asyncio.sleep(0.05)

    async def assign_broadcast(self, broadcast_id: int, recipients: list[dict], bodies: dict[int, str],
                               signature: str | None) -> int:
        """19.11: «Отправить график» — every person gets their own rendering (their point, their colleagues),
        unlike `broadcast` which sends one text to everyone. Delivered the same way, receipts included."""
        delivered = 0
        for i, user in enumerate(recipients):
            message_id = await self._deliver(user["telegram_id"],
                                             self.broadcast_body(bodies.get(user["id"], ""), signature), None, None)
            ok = message_id is not None
            delivered += ok
            self.conn.execute(
                """INSERT INTO broadcast_deliveries (broadcast_id, user_id, message_id, delivered, sent_at)
                   VALUES (?, ?, ?, ?, ?) ON CONFLICT(broadcast_id, user_id) DO NOTHING""",
                (broadcast_id, user["id"], message_id, int(ok), svc.now_iso()))
            if i % 10 == 9:
                self.conn.execute("UPDATE broadcasts SET delivered = ? WHERE id = ?", (delivered, broadcast_id))
            await asyncio.sleep(0.05)  # stay well under Telegram's ~30 msg/s limit
        self.conn.execute("UPDATE broadcasts SET delivered = ? WHERE id = ?", (delivered, broadcast_id))
        return delivered

    async def broadcast_remind(self, broadcast_id: int, user_ids: list[int] | None = None) -> int:
        """«Напомнить» / «Напомнить всем»: the message again, with the button, to those who haven't confirmed."""
        b = self.conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if b is None:
            return 0
        rows = [r for r in svc.broadcast_deliveries(self.conn, broadcast_id)
                if r["read_at"] is None and (user_ids is None or r["user_id"] in user_ids)]
        body = ("⏰ <b>Напоминание:</b> подтвердите, что ознакомились с сообщением.\n\n"
                + self.broadcast_body(b["html"] or escape(b["text"]), broadcast_signature_of(dict(b))))
        if b["ack_deadline_at"] and b["ack_deadline_at"] > svc.now_iso():  # the deadline hasn't passed yet
            fine = f", иначе штраф ({b['ack_fine_units']} ед.)" if b["ack_fine_units"] else ""
            body += f"\n\n⏳ Отметиться кнопкой до {b['ack_deadline_at'][8:10]}.{b['ack_deadline_at'][5:7]} " \
                    f"{b['ack_deadline_at'][11:16]} МСК{fine}"
        sent = 0
        for r in rows:
            message_id = await self._deliver(r["telegram_id"], body, b["media_file_id"],
                                             broadcast_keyboard(broadcast_id, True, bool(b["allow_reply"])), b["media_kind"])
            # 10.12: only a reminder that reached the person is counted — before, an undelivered one showed in the
            # receipts as «напоминали» too
            if message_id is not None:
                sent += 1
                self.conn.execute("UPDATE broadcast_deliveries SET reminded_at = ?, reminders = reminders + 1 WHERE id = ?",
                                  (svc.now_iso(), r["id"]))
            await asyncio.sleep(0.05)
        return sent

    async def broadcast_retry(self, broadcast_id: int) -> int:
        """08.12: повтор исходного сообщения только недоставленным (delivered=0) — доставленные дубль не получают."""
        b = self.conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if b is None:
            return 0
        rows = [r for r in svc.broadcast_deliveries(self.conn, broadcast_id) if not r["delivered"]]
        body = self.broadcast_body(b["html"] or escape(b["text"]), broadcast_signature_of(dict(b)))
        sent = 0
        for r in rows:
            message_id = await self._deliver(r["telegram_id"], body, b["media_file_id"],
                                             broadcast_keyboard(broadcast_id, bool(b["require_ack"]), bool(b["allow_reply"])),
                                             b["media_kind"])
            if message_id is not None:
                sent += 1
                self.conn.execute("UPDATE broadcast_deliveries SET delivered = 1, message_id = ?, sent_at = ? WHERE id = ?",
                                  (message_id, svc.now_iso(), r["id"]))
            await asyncio.sleep(0.05)
        self.conn.execute(
            """UPDATE broadcasts SET delivered =
               (SELECT COUNT(*) FROM broadcast_deliveries WHERE broadcast_id = ? AND delivered = 1) WHERE id = ?""",
            (broadcast_id, broadcast_id))
        return sent

    async def _edit_message(self, chat_id: int, message_id: int, body: str, media: str | None,
                            media_kind: str, markup) -> bool:
        """Правка одного отправленного сообщения. Медиа — edit_message_media (заменяет вложение или добавляет
        его к текстовому сообщению), запасной — edit_message_caption. Без медиа — edit_message_text; убрать
        фото из фото-сообщения правкой нельзя (Telegram) — такой случай вернёт False. Ошибки не роняют запрос."""
        try:
            if media and not media.startswith("local:"):
                caption = body[:1024] if body else None
                inp = (InputMediaVideo(media=media, caption=caption, parse_mode="HTML") if media_kind == "video"
                       else InputMediaPhoto(media=media, caption=caption, parse_mode="HTML"))
                try:
                    await self._retry(lambda: self.bot.edit_message_media(
                        chat_id=chat_id, message_id=message_id, media=inp, reply_markup=markup))
                    return True
                except Exception:
                    try:
                        await self._retry(lambda: self.bot.edit_message_caption(
                            chat_id=chat_id, message_id=message_id, caption=body[:1024], parse_mode="HTML", reply_markup=markup))
                        return True
                    except Exception:
                        return False
            await self._retry(lambda: self.bot.edit_message_text(
                text=body, chat_id=chat_id, message_id=message_id, parse_mode="HTML", reply_markup=markup,
                disable_web_page_preview=True))
            return True
        except Exception as exc:
            log.warning("edit message %s/%s failed: %s", chat_id, message_id, exc)
            return False

    async def edit_broadcast(self, broadcast_id: int, body: str, media: str | None = None,
                             media_kind: str = "photo", markup=None) -> dict:
        """11.12 (просьба заказчика): правка уже отправленного сообщения у всех получателей — бот редактирует,
        а не шлёт заново. У правки своих сообщений лимита по времени нет. Возвращает {edited, failed}."""
        if self.bot is None:
            log.info("[edit broadcast %s] %s", broadcast_id, body[:80])
            return {"edited": 0, "failed": 0}
        rows = [r for r in svc.broadcast_deliveries(self.conn, broadcast_id) if r["delivered"] and r["message_id"]]
        edited = failed = 0
        for r in rows:
            ok = await self._edit_message(r["telegram_id"], r["message_id"], body, media, media_kind, markup)
            edited += ok
            failed += (not ok)
            await asyncio.sleep(0.05)
        return {"edited": edited, "failed": failed}

    async def delete_broadcast(self, broadcast_id: int) -> dict:
        """11.12: удаление отправленного сообщения из чатов всех получателей. Окно Telegram — 48 ч от sent_at;
        после — пропускаем (expired). Ошибки не роняют. Возвращает {deleted, failed, expired}."""
        if self.bot is None:
            log.info("[delete broadcast %s]", broadcast_id)
            return {"deleted": 0, "failed": 0, "expired": 0}
        now = now_local()
        deleted = failed = expired = 0
        for r in svc.broadcast_deliveries(self.conn, broadcast_id):
            if not r["delivered"] or not r["message_id"]:
                continue
            if r["sent_at"] and datetime.fromisoformat(r["sent_at"]) + timedelta(hours=48) < now:
                expired += 1
                continue
            try:
                await self._retry(lambda: self.bot.delete_message(chat_id=r["telegram_id"], message_id=r["message_id"]))
                deleted += 1
                self.conn.execute("UPDATE broadcast_deliveries SET delivered = 0, message_id = NULL WHERE id = ?", (r["id"],))
            except Exception as exc:
                log.warning("delete message %s/%s failed: %s", r["telegram_id"], r["message_id"], exc)
                failed += 1
            await asyncio.sleep(0.05)
        self.conn.execute(
            """UPDATE broadcasts SET delivered =
               (SELECT COUNT(*) FROM broadcast_deliveries WHERE broadcast_id = ? AND delivered = 1) WHERE id = ?""",
            (broadcast_id, broadcast_id))
        return {"deleted": deleted, "failed": failed, "expired": expired}

    async def poll_remind(self, poll: dict, broadcast: dict, user_ids: list[int] | None = None) -> int:
        """11.12: напоминание о голосовании тем, кто ещё не проголосовал (адресно или всем)."""
        from . import polls as polls_mod
        from . import richtext

        non = {n["user_id"] for n in polls_mod.non_voters(self.conn, poll)}
        rows = [r for r in svc.broadcast_deliveries(self.conn, broadcast["id"])
                if r["user_id"] in non and (user_ids is None or r["user_id"] in user_ids)]
        body = "⏰ <b>Напоминание:</b> вы ещё не проголосовали.\n\n" + self.broadcast_body(
            richtext.plain_to_html(poll["question"])
            + (f"\n\n{poll['description_html']}" if poll["description_html"] else ""), broadcast["signature"])
        if poll["deadline_at"]:
            d = poll["deadline_at"]
            body += f"\n\n⏳ Опрос открыт до {d[8:10]}.{d[5:7]} {d[11:16]} МСК"
        sent = 0
        for r in rows:
            mid = await self._deliver(r["telegram_id"], body, broadcast["media_file_id"],
                                      poll_keyboard(poll["id"]), broadcast["media_kind"])
            if mid is not None:
                sent += 1
                self.conn.execute("UPDATE broadcast_deliveries SET reminded_at = ?, reminders = reminders + 1 WHERE id = ?",
                                  (svc.now_iso(), r["id"]))
            await asyncio.sleep(0.05)
        return sent

    async def send_photo(self, chat_id: int | str, photo: str, caption: str, markup=None) -> bool:
        if self.muted(chat_id):
            return False
        if self.bot is None:
            log.info("[photo → %s] %s", chat_id, caption)
            return False
        try:
            await self._retry(lambda: self.bot.send_photo(chat_id, photo, caption=caption[:1024], parse_mode="HTML",
                                                          reply_markup=markup))
            return True
        except Exception as exc:
            log.warning("photo to %s failed: %s", chat_id, exc)
            return False

    async def store_photo(self, chat_id: int, data: bytes, ext: str, caption: str) -> str:
        """Keep an uploaded screenshot in Telegram (ТЗ 1.2): send it to the person's own chat as a receipt
        and return the file_id. Without a bot (local dev) the file is saved to MEDIA_DIR."""
        if self.bot is None:
            return media.save_local(data, ext)
        if ext in ("png", "webp"):
            # 10.12: Telegram пережимает send_photo в JPEG и убивает альфу (белый фон у PNG);
            # документ сохраняет исходные байты — картинка достижения/шапки остаётся PNG
            msg = await self._retry(lambda: self.bot.send_document(
                chat_id, BufferedInputFile(data, f"image.{ext}"), caption=caption[:1024], parse_mode="HTML"))
            return msg.document.file_id
        try:
            msg = await self._retry(lambda: self.bot.send_photo(
                chat_id, BufferedInputFile(data, f"report.{ext}"), caption=caption[:1024], parse_mode="HTML"))
        except Exception as exc:
            log.warning("photo upload for %s failed: %s", chat_id, exc)
            raise svc.ServiceError("Не удалось загрузить скриншот. Напишите боту /start и попробуйте снова",
                                   502, "upload_failed") from exc
        return msg.photo[-1].file_id

    async def store_video(self, chat_id: int, data: bytes, ext: str, caption: str) -> str:
        """A video for a broadcast: uploaded once to the author's own chat, then sent to everyone by file_id."""
        if self.bot is None:
            return media.save_local(data, ext)
        try:
            msg = await self._retry(lambda: self.bot.send_video(
                chat_id, BufferedInputFile(data, f"video.{ext}"), caption=caption[:1024], parse_mode="HTML",
                supports_streaming=True))
        except Exception as exc:
            log.warning("video upload for %s failed: %s", chat_id, exc)
            raise svc.ServiceError("Не удалось загрузить видео. Напишите боту /start и попробуйте снова",
                                   502, "upload_failed") from exc
        if msg.video is None:
            raise svc.ServiceError("Telegram не принял файл как видео — нужен MP4 или MOV", 415, "bad_video")
        try:
            media.keep_video(msg.video.file_id, data, ext)
        except OSError as exc:  # the broadcast still goes out; only the preview in the app is lost
            log.warning("keeping a video copy failed: %s", exc)
        return msg.video.file_id

    async def broadcast_reply(self, broadcast: dict, user: dict, reply: dict) -> bool:
        """Hand a reply to the broadcast's author: the text with who sent it, then their photos and videos."""
        from . import networks

        network = (networks.get(self.conn, user["network_id"]) or {}).get("name") if user.get("network_id") else None
        text = reply_text(broadcast, user, reply["text"], network)
        author = broadcast["author_id"]
        items = reply["media"]
        if self.bot is None:
            log.info("[reply → %s] %s (+%d media)", author, text[:80], len(items))
            return False
        try:
            if not items:
                await self._retry(lambda: self.bot.send_message(author, text, parse_mode="HTML", disable_web_page_preview=True))
            elif len(items) == 1 and len(text) <= 1000:
                send = self.bot.send_video if items[0]["kind"] == "video" else self.bot.send_photo
                await self._retry(lambda: send(author, items[0]["file_id"], caption=text, parse_mode="HTML"))
            else:
                caption = text if len(text) <= 1000 else None
                album = [(InputMediaVideo if m["kind"] == "video" else InputMediaPhoto)(
                    media=m["file_id"], caption=caption if i == 0 else None, parse_mode="HTML" if i == 0 and caption else None)
                    for i, m in enumerate(items)]
                if caption is None:
                    await self._retry(lambda: self.bot.send_message(author, text, parse_mode="HTML", disable_web_page_preview=True))
                await self._retry(lambda: self.bot.send_media_group(author, album))
            return True
        except Exception as exc:
            log.warning("reply to the broadcast author %s failed: %s", author, exc)
            return False

    async def fetch_photo(self, file_id: str) -> tuple[bytes, str] | None:
        """Bytes for the signed preview link; a small in-memory cache saves repeated downloads."""
        if file_id.startswith("local:"):
            path = media.local_path(file_id)
            if path is None:
                return None
            return path.read_bytes(), media.TYPES.get(path.suffix.lstrip("."), "image/jpeg")
        if file_id in self._photo_cache:
            return self._photo_cache[file_id]
        if self.bot is None:
            return None
        try:
            file = await self._retry(lambda: self.bot.get_file(file_id))
            buf = await self.bot.download_file(file.file_path)
            data = buf.read()
        except Exception as exc:
            log.warning("photo download failed: %s", exc)
            return None
        item = (data, media.TYPES.get(media.sniff(data) or "jpg", "image/jpeg"))
        if len(self._photo_cache) >= 60:
            self._photo_cache.pop(next(iter(self._photo_cache)))
        self._photo_cache[file_id] = item
        return item

    async def fetch_video(self, file_id: str):
        """A sent video for the Mini App: the kept copy, else downloaded once from Telegram (up to 20 MB)."""
        path = media.kept_video(file_id)
        if path is not None or self.bot is None:
            return path
        try:
            file = await self._retry(lambda: self.bot.get_file(file_id))
            buf = await self.bot.download_file(file.file_path)
            data = buf.read()
        except Exception as exc:  # over 20 MB, or gone
            log.warning("video download failed: %s", exc)
            return None
        try:
            media.keep_video(file_id, data, media.sniff_video(data) or "mp4")
        except OSError as exc:
            log.warning("keeping a video copy failed: %s", exc)
            return None
        return media.kept_video(file_id)

    async def fetch_avatar(self, telegram_id: int) -> tuple[bytes, str] | None:
        """A person's current Telegram profile photo (the onboarding card), None if hidden or absent."""
        if self.bot is None:
            return None
        try:
            photos = await self._retry(lambda: self.bot.get_user_profile_photos(telegram_id, limit=1))
        except Exception as exc:
            log.warning("profile photo of %s: %s", telegram_id, exc)
            return None
        if not photos.photos:
            return None
        return await self.fetch_photo(photos.photos[0][-1].file_id)

    # ------------------------------------------------------------ recruiting (the customer's module 3)

    def _application_who(self, app: dict) -> str:
        from . import recruiting

        user = svc.get_user(self.conn, app["user_id"])
        ref = svc.get_user(self.conn, app["referrer_id"]) if app["referrer_id"] else None
        sent = msk_datetime(app.get("created_at"))
        experience = recruiting.experience_text(app)  # 18.12: «Предыдущий опыт работы» — when it is filled
        return (f"👤 {person_link(user, svc.fio_text(app['full_name']))}, {app['age']} лет, м. {escape(app['metro'])}\n"
                f"Дней в неделю: от {app['min_days']}, обучение: {recruiting.days_text(app)}, общение: {app['communication']}/10"
                + (f"\nОпыт работы: {escape(experience)}" if experience else "")
                + (f"\nПригласил(а): {escape(svc.full_name(ref))}" if ref else "")
                # 19.11: the questionnaire's priority mark — «в первую очередь на обучение»
                + ("\n⭐ <b>Приоритетная анкета</b> — назначить обучение в первую очередь" if app.get("priority") else "")
                + (f"\nАнкета отправлена: {sent}" if sent else ""))

    async def application_submitted(self, app: dict) -> None:
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="🧑‍🎓 Открыть «Онбординг»", web_app=WebAppInfo(url=settings.webapp_url))]]) \
            if settings.webapp_url.startswith("https://") else None
        user = svc.get_user(self.conn, app["user_id"])
        # the candidate hears back in the chat; when the bot can't write, the staff know to reach out themselves
        reached = await self.send(user["telegram_id"], "📝 Анкета получена! Бот напишет сюда, когда назначат обучение. "
                                                       "Не выключайте уведомления от бота.")
        warn = "" if reached or self.bot is None else ("\n⚠️ Бот не может написать кандидату: он не открыл чат с ботом. "
                                                       "Свяжитесь с ним в Telegram сами.")
        await self.to_admins(f"📝 <b>Новая анкета кандидата</b>\n{self._application_who(app)}{warn}", markup)

    def _training_text(self, app: dict) -> str:
        from datetime import date as _date

        trainer = svc.get_user(self.conn, app["trainer_id"])
        day = _date.fromisoformat(app["training_date"])
        return (f"📅 <b>Ваше обучение запланировано!</b>\n🗓 Дата: {ddmm_wd(day)}\n⏰ Время: {app['training_time']}\n"
                f"📍 Место: {escape(app['training_location'])}\n👨‍🏫 Ваш тренер: {person_link(trainer)}\n\n"
                "‼️ <b>ВАЖНО:</b> в случае неявки без предупреждения тренера дальнейшее сотрудничество может быть прекращено.\n"
                "✅ Пожалуйста, нажмите кнопку ниже, чтобы подтвердить запись.")

    def _candidate_buttons(self, app: dict) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[
            # the version: a button from an earlier date (or an attempt cancelled since) can't confirm the new one
            [InlineKeyboardButton(text="✅ Подтвердить запись", callback_data=f"trc:{app['id']}:{app.get('version', 1)}")],
            [InlineKeyboardButton(text="🔁 Прошу перенести", callback_data=f"trr:{app['id']}")]])

    def trainer_message_text(self, trainer: dict) -> str:
        """ТЗ 28.10 §2: «🎉 Хорошие новости!… Свяжитесь с <ФИО тренера>» — the editable text, the name opens the profile."""
        from . import templates

        return templates.render(self.conn, "candidate_trainer", ФИО_тренера=person_link(trainer))

    async def trainer_message(self, app: dict) -> bool:
        """The candidate learns who the trainer is; the 48 hours start (the caller records the send)."""
        user = svc.get_user(self.conn, app["user_id"])
        trainer = svc.get_user(self.conn, app["trainer_id"])
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Я связался с тренером", callback_data=f"tcw:{app['id']}")],
            [InlineKeyboardButton(text="🙈 Не могу написать первым", callback_data=f"tcc:{app['id']}")]])
        return await self.send(user["telegram_id"], self.trainer_message_text(trainer), markup)

    async def trainer_assigned(self, app: dict, previous_id: int | None, send_candidate: bool) -> bool:
        """§2–§3: the new trainer gets the candidate, the previous one learns they were handed over, the candidate
        gets «свяжитесь с тренером» (if the admin sent it) or a short note about the new trainer."""
        trainer = svc.get_user(self.conn, app["trainer_id"])
        await self.send(trainer["telegram_id"],
                        f"🧑‍🎓 <b>Вам назначен кандидат на обучение</b>\n{self._application_who(app)}\n"
                        "Согласуйте с ним дату обучения. Кандидат и запросы — в приложении, раздел «Обучение».", _open_app())
        if previous_id and previous_id != trainer["id"]:
            prev = svc.get_user(self.conn, previous_id)
            if prev:
                await self.send(prev["telegram_id"], f"ℹ️ Кандидат {escape(svc.fio_text(app['full_name']))} передан другому тренеру — "
                                                     f"{escape(svc.full_name(trainer))}. Из вашего списка он убран.")
        if send_candidate:
            return await self.trainer_message(app)
        if previous_id and previous_id != trainer["id"]:
            user = svc.get_user(self.conn, app["user_id"])
            return await self.send(user["telegram_id"], f"ℹ️ У вас новый тренер: {person_link(trainer)}.")
        return False

    async def training_assigned(self, app: dict, previous_id: int | None = None) -> None:
        """§4: the date, time and place are set or changed — the candidate and the trainer confirm (В9)."""
        user = svc.get_user(self.conn, app["user_id"])
        await self.send(user["telegram_id"], self._training_text(app), self._candidate_buttons(app))
        await self._trainer_assigned(app, previous_id)

    async def training_selected(self, app: dict, previous_id: int | None = None, by_answer: bool = False) -> None:
        """18.12 (ТЗ онбординга §5, the owner's decision of 18.12 — question 2): the final choice of the wave took the
        candidate. The trainer confirms as always; the candidate — with the button, unless their «Я могу» already was
        the confirmation (the invitation named the time and the place) — then the message only says they are taken."""
        from datetime import date as _date

        user = svc.get_user(self.conn, app["user_id"])
        trainer = svc.get_user(self.conn, app["trainer_id"])
        details = (f"🗓 Дата: {ddmm_wd(_date.fromisoformat(app['training_date']))}\n⏰ Время: {app['training_time']}\n"
                   f"📍 Место: {escape(app['training_location'])}\n👨‍🏫 Ваш тренер: {person_link(trainer)}")
        if by_answer:
            await self.send(user["telegram_id"],
                            f"✅ <b>Вы прошли на обучение — запись подтверждена вашим ответом «Я могу».</b>\n{details}\n\n"
                            "Ждём вас. Если планы изменятся, нажмите «Я не могу» в приглашении — администратор увидит.")
        else:
            await self.send(user["telegram_id"],
                            f"📅 <b>Вас выбрали на обучение — подтвердите запись.</b>\n{details}\n\n"
                            "‼️ <b>ВАЖНО:</b> в случае неявки без предупреждения тренера дальнейшее сотрудничество может быть "
                            "прекращено.\n✅ Пожалуйста, нажмите кнопку ниже, чтобы подтвердить запись.", self._candidate_buttons(app))
        await self._trainer_assigned(app, previous_id)

    async def _trainer_assigned(self, app: dict, previous_id: int | None) -> None:
        """The trainer learns the date, time and place and confirms them (В9); the replaced one — that the candidate
        was handed over."""
        trainer = svc.get_user(self.conn, app["trainer_id"])
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="✅ Подтверждаю", callback_data=f"ttc:{app['id']}:{app['version']}")]])
        await self.send(trainer["telegram_id"], f"📅 <b>Обучение кандидата назначено</b>\n"
                                                f"{app['training_date'][8:10]}.{app['training_date'][5:7]} в {app['training_time']}, "
                                                f"{escape(app['training_location'])}\n{self._application_who(app)}\n"
                                                "Подтвердите, что дата, время и место согласованы.", markup)
        if previous_id and previous_id != trainer["id"]:
            prev = svc.get_user(self.conn, previous_id)
            if prev:
                await self.send(prev["telegram_id"], f"ℹ️ Кандидат {escape(svc.fio_text(app['full_name']))} передан другому тренеру — "
                                                     f"{escape(svc.full_name(trainer))}.")

    async def training_confirmed(self, app: dict) -> None:
        user = svc.get_user(self.conn, app["user_id"])
        await self.send(user["telegram_id"], "✅ Вы успешно записаны. Ждём вас!")
        trainer = svc.get_user(self.conn, app["trainer_id"])
        text = (f"✅ Кандидат {escape(svc.fio_text(app['full_name']))} подтвердил запись на обучение "
                f"{app['training_date'][8:10]}.{app['training_date'][5:7]} в {app['training_time']}, {escape(app['training_location'])}.")
        await self.send(trainer["telegram_id"], text)

    async def training_reminder(self, app: dict, kind: str) -> None:
        user = svc.get_user(self.conn, app["user_id"])
        head = "⏰ <b>Напоминание: завтра обучение</b>" if kind == "eve" else "⏰ <b>Сегодня ваше обучение</b>"
        markup = None if app["training_confirmed_at"] else self._candidate_buttons(app)
        await self.send(user["telegram_id"], head + "\n\n" + self._training_text(app).split("\n\n")[0].split("\n", 1)[1], markup)

    # 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire — «Обновить анкету» opens the Mini App
    # on the questionnaire with the saved values, «Отказаться» closes the onboarding by the candidate's own will
    def _refresh_keyboard(self, app: dict) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Обновить анкету", web_app=WebAppInfo(url=app_link(open="application")))],
            [InlineKeyboardButton(text="Отказаться от обучения", callback_data=f"rfd:{app['id']}")]])

    async def refresh_request(self, app: dict) -> bool:
        from . import templates

        user = svc.get_user(self.conn, app["user_id"])
        return await self.send(user["telegram_id"],
                               templates.render(self.conn, "refresh_request", имя=escape(user["first_name"])),
                               self._refresh_keyboard(app))

    async def refresh_reminder(self, app: dict) -> bool:
        from . import templates

        user = svc.get_user(self.conn, app["user_id"])
        return await self.send(user["telegram_id"],
                               templates.render(self.conn, "refresh_reminder", имя=escape(user["first_name"])),
                               self._refresh_keyboard(app))

    # 18.12 (ТЗ онбординга §5): the invitation to a training date — «Я могу» / «Я не могу» under the text. The answer
    # may be changed until the final choice, so the buttons stay after it
    def _invite_keyboard(self, invitation_id: int) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="Я могу", callback_data=f"wvc:{invitation_id}"),
            InlineKeyboardButton(text="Я не могу", callback_data=f"wvn:{invitation_id}")]])

    async def _invite(self, key: str, invitation: dict) -> bool:
        from . import templates, waves

        user = svc.get_user(self.conn, invitation["user_id"])
        if user is None:
            return False
        return await self.send(user["telegram_id"],
                               templates.render(self.conn, key, **waves.values(
                                   invitation["training_date"], invitation["training_time"],
                                   invitation["training_location"], escape(user["first_name"]))),
                               self._invite_keyboard(invitation["id"]))

    async def training_invite(self, invitation: dict) -> bool:
        return await self._invite("training_invite", invitation)

    async def training_invite_reminder(self, invitation: dict) -> bool:
        return await self._invite("training_invite_reminder", invitation)

    async def training_not_selected(self, invitation: dict) -> bool:
        """18.12 (ТЗ онбординга §5, the owner's decision of 18.12 — question 6): the one who agreed but did not get
        a seat on the date — a short editable message; the person stays a candidate."""
        from . import templates, waves

        user = svc.get_user(self.conn, invitation["user_id"])
        if user is None:
            return False
        return await self.send(user["telegram_id"], templates.render(
            self.conn, "training_not_selected", имя=escape(user["first_name"]),
            дата=waves.day_text(invitation["training_date"]), день_недели=waves.weekday_text(invitation["training_date"])))

    async def candidate_declined(self, app: dict) -> None:
        """The onboarding staff learn at once: the person refused themselves; «Вернуть в резерв» brings them back."""
        user = svc.get_user(self.conn, app["user_id"])
        await self.to_onboarding(f"🚪 Кандидат {person_link(user, svc.fio_text(app['full_name']))} отказался от онбординга сам — "
                                 "аккаунт не блокировался; вернуть можно в «Отклонённых».", category="onboarding")

    async def training_cancelled(self, app: dict) -> None:
        """ТЗ 30.10 §5: the attempt is cancelled — the candidate, the trainer and the owners learn who, with which
        trainer and why; the candidate is back in «Ожидают рассмотрения». At the limit the admins decide (no
        automatic refusal)."""
        from . import training

        user = svc.get_user(self.conn, app["user_id"])
        day = app.get("cancelled_date")
        when = f" {day[8:10]}.{day[5:7]}" + (f" в {app['cancelled_time']}" if app.get("cancelled_time") else "") if day else ""
        no_show = app.get("cancel_kind") == "no_show"
        reason = escape(app.get("cancel_reason") or "—")
        trainer = svc.get_user(self.conn, app["cancelled_trainer_id"]) if app.get("cancelled_trainer_id") else None
        n, top = len(training.cancellations(self.conn, app["id"])), training.limit(self.conn)
        what = "Вы не пришли на обучение — оно отменено" if no_show else f"Обучение{when} отменено"
        await self.send(user["telegram_id"], f"ℹ️ {what}.\nПричина: {reason}\n"
                                             "Мы рассмотрим вашу анкету заново и напишем, когда назначим обучение.")
        head = "Неявка кандидата — обучение отменено" if no_show else f"Обучение{when} отменено"
        lines = (f"Кандидат: {person_link(user, svc.fio_text(app['full_name']))}\n"
                 f"Тренер: {person_link(trainer) if trainer else '—'}\nПричина: {reason}\n"
                 f"Отмены обучения: {n}/{top}")
        if trainer:
            await self.send(trainer["telegram_id"], f"ℹ️ <b>{head}</b>\n{lines}\n"
                                                    "Кандидат убран из вашего «Обучения» и вернулся в «Ожидают рассмотрения».")
        for chat in svc.owner_telegram_ids():
            if trainer is None or chat != trainer["telegram_id"]:
                await self.send(chat, f"🚫 <b>{head}</b>\n{lines}\nКандидат вернулся в «Онбординг» → «Ожидают рассмотрения» — "
                                      "его можно назначить тому же или другому тренеру.", _open_app())
        if n >= top > 0:
            await self.to_admins(f"⚠️ <b>Отмены обучения: {n}/{top}</b> — {escape(svc.fio_text(app['full_name']))}.\n"
                                 "Решите в «Онбординге»: назначить обучение снова или отказать. Автоматического отказа нет.",
                                 _open_app())

    async def training_set_by_trainer(self, app: dict, old: dict) -> None:
        """ТЗ 30.10 §2: the trainer set or changed the date — the candidate confirms it, the owners see who set what
        (with the previous date on a change), the trainer gets a confirmation. Sent only after the save."""
        from datetime import date as _date

        user = svc.get_user(self.conn, app["user_id"])
        trainer = svc.get_user(self.conn, app["trainer_id"])

        def when(day: str | None, at: str | None, place: str | None = None) -> str:
            if not day:
                return "—"
            return f"{ddmm_wd(_date.fromisoformat(day))} в {at or '—'}" + (f", {escape(place)}" if place else "")

        new = when(app["training_date"], app["training_time"], app["training_location"])
        changed = bool(old.get("training_date"))
        was = when(old.get("training_date"), old.get("training_time"), old.get("training_location"))
        head = (f"🔁 <b>Обучение перенесено</b>\nБыло: {was}\nСтало: {new}\n\n" if changed else "")
        await self.send(user["telegram_id"], head + self._training_text(app), self._candidate_buttons(app))
        who_line = (f"Кандидат: {person_link(user, svc.fio_text(app['full_name']))}\nТренер: {person_link(trainer)}")
        text = (f"🔁 <b>Тренер изменил дату обучения</b>\n{who_line}\nБыло: {was}\nСтало: <b>{new}</b>" if changed else
                f"📅 <b>Тренер назначил дату обучения</b>\n{who_line}\nКогда: <b>{new}</b>")
        for chat in svc.owner_telegram_ids():
            if chat != trainer["telegram_id"]:
                await self.send(chat, text + "\nКандидат получил уведомление и подтвердит запись.", _open_app())
        await self.send(trainer["telegram_id"],
                        f"✅ {'Дата обучения изменена' if changed else 'Дата обучения назначена'}: {new}\n"
                        f"Кандидат {escape(svc.fio_text(app['full_name']))} получил уведомление"
                        + (f" (было: {was})" if changed else "") + ". Ждём его подтверждения.")

    async def access_restored(self, telegram_id: int) -> bool:
        """ТЗ 30.10 §3: an owner let the person in from «Попытки доступа» — the usual questionnaire button."""
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="📝 Заполнить анкету", web_app=WebAppInfo(url=settings.webapp_url))]]) \
            if settings.webapp_url.startswith("https://") else None
        return await self.send(telegram_id, "👋 Вам открыли доступ к регистрации. Чтобы присоединиться к команде, "
                                            "заполните короткую анкету — кнопка ниже (или нажмите /start).", markup)

    async def referrer_help(self, app: dict) -> bool:
        """§2: the inviter is asked to help the candidate reach the trainer."""
        from . import templates

        ref = svc.get_user(self.conn, app["referrer_id"]) if app["referrer_id"] else None
        trainer = svc.get_user(self.conn, app["trainer_id"]) if app["trainer_id"] else None
        if ref is None or trainer is None:
            return False
        cand = svc.get_user(self.conn, app["user_id"])
        text = templates.render(self.conn, "referrer_help", имя_пригласившего=escape(ref["first_name"]),
                                ФИО_кандидата=person_link(cand, svc.fio_text(app["full_name"])), ФИО_тренера=person_link(trainer))
        return await self.send(ref["telegram_id"], text)

    async def candidate_answered(self, app: dict) -> None:
        """«Я связался» / «Не могу написать первым» — to the trainer and the admins."""
        user = svc.get_user(self.conn, app["user_id"])
        trainer = svc.get_user(self.conn, app["trainer_id"])
        link = person_link(user, svc.fio_text(app["full_name"]))
        text = (f"✍️ Кандидат {link} сообщил, что связался с тренером {escape(svc.full_name(trainer))}."
                if app["contact_answer"] == "wrote" else
                f"⚠️ Кандидат {link} не может написать первым — напишите ему сами. Тренер: {person_link(trainer)}")
        await self.send(trainer["telegram_id"], text)
        await self.to_admins(text, exclude=trainer["telegram_id"])

    # ------------------------------------------------------------ «Ожидает согласования» (ТЗ 28.10 §3–§4)

    def _request_text(self, req: dict) -> str:
        from . import training

        app = training.get(self.conn, req["application_id"])
        who = svc.get_user(self.conn, app["user_id"])
        initiator = svc.get_user_by_tg(self.conn, req["initiator_tg"]["telegram_id"]) if req.get("initiator_tg") else None
        role = "тренер" if req["initiator_role"] == "trainer" else "кандидат"
        trainer = svc.get_user(self.conn, app["trainer_id"]) if app["trainer_id"] else None
        lines = [f"⏳ <b>Запрос: {escape(req['title'])}</b>",
                 f"От: {person_link(initiator) if initiator else '—'} ({role})",
                 f"Кандидат: {person_link(who, svc.fio_text(app['full_name']))}",
                 f"Тренер: {escape(svc.full_name(trainer)) if trainer else '—'}"]
        if req["kind"] == "change":
            old, new = req["old"], req["payload"]

            def line(label, a, b):
                return f"{label}: {escape(str(a or '—'))} → <b>{escape(str(b))}</b>" if b else None
            lines += [x for x in (line("Дата", old.get("training_date"), new.get("date")),
                                  line("Время", old.get("training_time"), new.get("time")),
                                  line("Место", old.get("training_location"), new.get("location"))) if x]
            if req.get("new_trainer"):
                lines.append(f"Новый тренер: <b>{escape(req['new_trainer'])}</b>")
            if new.get("note"):
                lines.append(f"Пожелание: {escape(new['note'])}")
        if req.get("reason"):
            lines.append(f"Причина: {escape(req['reason'])}")
        lines.append("До решения действуют прежние параметры.")
        return "\n".join(lines)

    async def training_request_created(self, req: dict) -> None:
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Одобрить", callback_data=f"trq:a:{req['id']}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"trq:r:{req['id']}")]])
        if req["kind"] == "change" and req["initiator_role"] == "candidate":  # the new date is the admin's to set
            rows = [[InlineKeyboardButton(text="❌ Отклонить", callback_data=f"trq:r:{req['id']}")]]
            if settings.webapp_url.startswith("https://"):
                rows.insert(0, [InlineKeyboardButton(text="📅 Назначить в приложении", web_app=WebAppInfo(url=settings.webapp_url))])
            markup = InlineKeyboardMarkup(inline_keyboard=rows)
        text = self._request_text(req)
        # 18.11: personal onboarding grants decide too; 18.12 — also the right «Подтверждение обучения и выхода»
        for chat in svc.training_confirm_telegram_ids(self.conn):
            if self.bot is None:
                log.info("[request → %s] %s", chat, text[:80])
                continue
            try:
                msg = await self._retry(lambda: self.bot.send_message(chat, text, parse_mode="HTML", reply_markup=markup,
                                                                      disable_web_page_preview=True))
                self.conn.execute("INSERT INTO request_messages (request_id, chat_id, message_id) VALUES (?, ?, ?)",
                                  (req["id"], chat, msg.message_id))
            except Exception as exc:
                log.warning("request card to %s failed: %s", chat, exc)

    async def training_autostart(self, trainer: dict, app: dict) -> None:
        """25.12 (ТЗ «Пешеходы» №17): the trainer started the training of their candidate by the personal right
        «Начинать обучение без согласования». An informational notice (no decision to make) to those who would
        otherwise have received the request; the candidate is told by `internship_started` as usual."""
        cand = svc.get_user(self.conn, app["user_id"])
        text = ("🎓 <b>Обучение начато без согласования</b>\n"
                f"Кандидат: {person_link(cand, svc.fio_text(app['full_name']))}\n"
                f"Тренер: {person_link(trainer)} — по личному праву «Начинать обучение без согласования». "
                "Кандидату открыто приложение, стажировка идёт; решение от вас не требуется.")
        chats = [c for c in svc.training_confirm_telegram_ids(self.conn) if c != trainer["telegram_id"]]
        await self.staff_notice(chats, text, "onboarding")

    async def training_request_decided(self, req: dict, actor: dict, effect: dict | None) -> None:
        """Everyone learns the decision; the cards with buttons at every admin become «Решено: кем» (§4, В10)."""
        from . import training

        verdict = "✅ Одобрено" if req["status"] == "approved" else "❌ Отклонено"
        line = f"\n\n<b>{verdict}</b> — {escape(svc.full_name(actor))}" + (
            f"\nПричина: {escape(req['decision_reason'])}" if req.get("decision_reason") else "")
        for chat, message_id in self.conn.execute("SELECT chat_id, message_id FROM request_messages WHERE request_id = ?",
                                                  (req["id"],)).fetchall():
            if self.bot is None:
                break
            try:
                await self.bot.edit_message_text(self._request_text(req) + line, chat_id=chat, message_id=message_id,
                                                 parse_mode="HTML", disable_web_page_preview=True)
            except Exception:
                log.debug("could not mark the request card", exc_info=True)
        app = training.get(self.conn, req["application_id"])
        initiator = svc.get_user_by_tg(self.conn, req["initiator_tg"]["telegram_id"]) if req.get("initiator_tg") else None
        if initiator:
            text = f"{verdict}: «{escape(req['title'])}» — {escape(svc.fio_text(app['full_name']))}" if req["initiator_role"] == "trainer" \
                else f"{verdict}: ваш запрос на перенос обучения."
            if req.get("decision_reason"):
                text += f"\nПричина: {escape(req['decision_reason'])}"
            await self.send(initiator["telegram_id"], text)
        if not effect:
            return
        kind, app = effect["kind"], effect["app"]
        if kind == "change":
            await self.training_assigned(app, effect.get("previous_trainer"))
        elif kind == "cancel":
            await self.training_cancelled(app)
        elif kind == "refuse":
            await self.application_rejected(app)
        elif kind in ("internship", "start"):
            await self.internship_started(app)

    async def invite_pre_if_agreed(self, app: dict) -> str | None:
        """§6: once the candidate (and the trainer) confirmed the training — the personal invitation to «Предзакреп».
        Not earlier, not twice, not to someone already inside."""
        from . import groups, templates, training

        app = training.get(self.conn, app["id"])
        if not training.agreed(app) or app["pre_invited_at"]:
            return None
        user = svc.get_user(self.conn, app["user_id"])
        result = await groups.invite_person(self.conn, self.bot, self, user, "pre", templates.render(self.conn, "pre_invite"), None)
        if result in ("sent", "member"):
            training.mark(self.conn, app["id"], "pre_invited_at")
        return result

    async def team_accepted(self, app: dict, actor: dict) -> str:
        """§6 «Принять в команду»: congratulations and the personal button into the main group (unless inside)."""
        from . import groups, templates, training

        user = svc.get_user(self.conn, app["user_id"])
        text = templates.render(self.conn, "team_welcome", имя=escape(user["first_name"]))
        result = await groups.invite_person(self.conn, self.bot, self, user, "main", text, actor)
        if result in ("member", "no_group"):  # nothing to join — the congratulations still go
            await self.send(user["telegram_id"], text.split("\n")[0])
        if result in ("sent", "member"):
            training.mark(self.conn, app["id"], "team_invited_at")
        return result

    # ------------------------------------------------------------ profiles and payment details (ТЗ 28.10 §7)

    async def profile_requested(self, req: dict) -> None:
        from . import digest

        if req["kind"] == "contacts":  # 10.12: call contacts — the trainer and the instructor of the person decide too
            await self.contacts_requested(req)
            return
        what = "профиля" if req["kind"] == "profile" else "реквизитов для выплат"
        user = svc.get_user(self.conn, req["user_id"])
        name, place = who(user), "«Команда» → «Изменения профилей»"
        # 30.11: personal grants decide too — payment details: money, profile data: profiles
        if req["kind"] == "payment":
            chats = sorted(set(svc.owner_telegram_ids()) | svc.granted_telegram_ids(self.conn, "money"))
        else:
            chats = sorted(set(svc.admin_telegram_ids(self.conn)) | svc.granted_telegram_ids(self.conn, "profiles"))
        if digest.on(self.conn):  # the digest carries the line without the button (19.11)
            await self.staff_notice(chats, f"📝 {name}: заявка на изменение {what} — {place}", "staff")
            return
        await self.staff_notice(chats, f"📝 <b>Заявка на изменение {what}</b>\n{name}\n"
                                       f"Проверьте и одобрите или отклоните с причиной — {place}.", "staff", _open_app())

    async def contacts_requested(self, req: dict) -> None:
        """10.12: the person asks to add or change the numbers for calls — the reviewer is asked to call the
        number, make sure it is that person and confirm («Команда» → «Изменения профилей»)."""
        from . import digest, networks

        user = svc.get_user(self.conn, req["user_id"])
        leads = [l["telegram_id"] for l in (networks.trainer_of(self.conn, user), networks.instructor_of(self.conn, user))
                 if l and l["telegram_id"] != user["telegram_id"]]
        chats = sorted(set(svc.admin_telegram_ids(self.conn)) | svc.granted_telegram_ids(self.conn, "contacts") | set(leads))
        name = who(user)
        first = escape(req["data"]["contacts"][0]["pretty"])
        if digest.on(self.conn):
            await self.staff_notice(chats, f"📞 {name}: заявка на контакты для связи ({first}) — «Команда» → «Изменения профилей»", "staff")
            return
        await self.staff_notice(chats, f"📞 <b>Заявка на контакты для связи</b>\n{name}\n{first} — позвоните, убедитесь, что "
                                       f"это нужный человек, и подтвердите («Команда» → «Изменения профилей»).", "staff", _open_app())

    async def ocr_paused(self, view: dict) -> None:
        """18.12 (просьба владельца): распознавание фото ушло на перерыв — наш счётчик исчерпан, либо OpenCode сам
        отказал (его замок длится часами и неизвестно насколько; планировщик узнаёт, когда он кончился, — ocr_resumed).
        Владельцу сразу."""
        if view.get("refused"):
            text = ("⏸ <b>Распознавание фото — перерыв</b>\nOpenCode исчерпал лимит бесплатных моделей — замок длится "
                    f"часами. Бот проверит сам (первая проверка — не раньше {view['until_hm']}) и сообщит, когда "
                    "лимит отпустит. ")
        else:
            text = (f"⏸ <b>Распознавание фото — перерыв до {view['until_hm']}</b>\n"
                    "Лимит распознаваний на это время исчерпан. ")
        await self.staff_notice(sorted(set(svc.owner_telegram_ids())),
                                text + "«Заполнить по фото» и «Заполнить по скриншоту» снова заработают после "
                                "перерыва; суммы можно вписать вручную.",
                                "staff", _open_app())

    async def ocr_resumed(self, view: dict, lock: bool = False) -> None:
        """18.12 (просьба владельца: «чтоб при КД уведомляло в боте»): перерыв в распознавании кончился — перерыв
        своего счётчика по часам, замок OpenCode (`lock`) — когда планировщик спросил модель и она ответила.
        Владельцу сразу, с кнопкой открытия приложения."""
        if lock:
            text = "▶️ <b>Распознавание фото — снова работает</b>\nOpenCode отпустил лимит бесплатных моделей."
        else:
            text = "▶️ <b>Распознавание фото — перерыв кончился</b>"
        left = view.get("left")
        if left:
            text += (f"\nДо перерыва осталось ещё {left} "
                     f"{plural(left, 'распознавание', 'распознавания', 'распознаваний')}.")
        await self.staff_notice(sorted(set(svc.owner_telegram_ids())),
                                text + " «Заполнить по фото» и «Заполнить по скриншоту» снова работают.",
                                "staff", _open_app())

    async def instructor_requested(self, req: dict) -> None:
        """16.12 (ТЗ заказчика): заявка на инструкторство — карточка с решением владельцу, сразу (не в сводку)."""
        name = escape(req["name"] or "Сотрудник")
        await self.staff_notice(sorted(set(svc.owner_telegram_ids())),
                                f"🎓 <b>Заявка на инструкторство</b>\n{name} (статус {req['ladder_status']})\n"
                                "Примите или отклоните с причиной — «Люди» → «Заявки на инструкторство».",
                                "staff", _open_app())

    async def instructor_decided(self, req: dict) -> None:
        user = svc.get_user(self.conn, req["user_id"])
        if not user:
            return
        if req["status"] == "accepted":
            text = ("🎓 Ваша заявка на инструкторство одобрена — владелец назначил вам роль инструктора. "
                    "Ваших людей закрепляют в «Команде».")
        else:
            text = "🎓 Заявка на инструкторство отклонена"
            if req["reason"]:
                text += f": {escape(req['reason'])}"
            text += ". Подать заявку снова можно позже."
        await self.send(user["telegram_id"], text, _open_app())

    async def contact_removed(self, user: dict, contact: dict) -> None:
        """«Обзвон», «Неверный номер»: the number is taken off — the person is asked for a working one."""
        await self.send(user["telegram_id"],
                        f"📞 Номер {escape(contact['pretty'])} отмечен как неверный и снят с вашего профиля.\n"
                        "Укажите номер, по которому вам можно дозвониться: «Профиль» → «Контакты для связи».", _open_app())

    async def call_scheduled(self, shift: dict, actor: dict, created: bool) -> None:
        """«Обзвон» → «В график»: the person learns that the shift agreed by phone is in the schedule."""
        user = svc.get_user(self.conn, shift["user_id"])
        plan = escape(svc.shift_plan_text(shift))
        who_by = f"{role_title(actor)} {escape(svc.given_name(actor))}"
        if created:
            text = f"📅 {ddmm_wd(_day(shift))}: вы в графике — {plan}.\nДоговорились по телефону с {who_by}. Подробности — в приложении."
            line = "В график из «Обзвона»"
        else:
            text = f"📅 {ddmm_wd(_day(shift))}: смену перенесли — теперь {plan}.\nДоговорились по телефону с {who_by}."
            line = "Смена перенесена из «Обзвона»"
        await self.send(user["telegram_id"], text, _open_schedule())
        await self.archive(["график"], f"📅 {who(user)}: {ddmm_wd(_day(shift))} — {plan}\n{line}: {who(actor)}", user)

    async def profile_decided(self, req: dict) -> None:
        if req["kind"] == "contacts":
            if req["status"] == "approved":
                text = "📞 Контакты для связи: номера подтверждены — теперь по ним звонят руководители."
            else:
                text = (f"📞 Контакты для связи: заявка отклонена.\nПричина: {escape(req['reason'] or '')}\n"
                        "Укажите верный номер в разделе «Профиль» → «Контакты для связи» и отправьте снова.")
        else:
            what = "Профиль" if req["kind"] == "profile" else "Реквизиты для выплат"
            if req["status"] == "approved":
                text = f"✅ {what}: изменения одобрены."
            else:
                text = (f"❌ {what}: изменения отклонены.\nПричина: {escape(req['reason'] or '')}\n"
                        "Исправьте данные в разделе «Профиль» и отправьте повторно.")
        await self.send(req["telegram_id"], text, _open_app())

    async def profile_reminder(self, people: list[dict]) -> int:
        from . import templates

        text = templates.render(self.conn, "profile_reminder")
        sent = 0
        for u in people:
            sent += await self.send(u["telegram_id"], text, _open_app())
            await asyncio.sleep(0.05)
        return sent

    async def contacts_reminder(self, person: dict) -> bool:
        """«Попросить номер» from «Обзвона» (10.12): to someone the caller has no number for — about the number
        alone, not the whole profile. Returns whether the message left."""
        from . import templates

        return await self.send(person["telegram_id"],
                               templates.render(self.conn, "contacts_reminder", имя=escape(person["first_name"])), _open_app())

    async def contact_replacement_requested(self, person: dict, reason: str | None) -> bool:
        """25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» — the manager asks for a working number; the
        button opens the app right on the contacts form."""
        text = ("📞 <b>Руководитель просит заменить номер телефона</b>\n"
                + (f"{escape(reason)}\n" if reason else "Номер не отвечает или оказался неверным.\n")
                + "Укажите актуальный номер в приложении: «Профиль» → «Контакты для связи».")
        if settings.webapp_url.startswith("https://"):
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📞 Указать новый номер",
                                     web_app=WebAppInfo(url=app_link(open="contacts")))
            ]])
        else:
            markup = None
        return await self.send(person["telegram_id"], text, markup)

    async def username_reminder(self, person: dict) -> bool:
        """25.12 (ТЗ «Пешеходы» №6): «Напомнить про username» из «Команды» — how to set it and why it helps."""
        await self.send(person["telegram_id"],
                        "👤 Пожалуйста, установите имя пользователя в Telegram: «Настройки» → «Имя пользователя».\n"
                        "С ним руководитель и бот смогут открывать ваш профиль одной ссылкой — без поиска по ID.",
                        _open_app())

    async def finish_requested(self, app: dict) -> None:
        from . import digest

        name = escape(svc.fio_text(app["full_name"]))
        if digest.on(self.conn):
            await self.to_onboarding(f"🎯 {name}: тренер отметил стажировку завершённой — "
                                     "ждёт проверки («Онбординг» → «Принять в команду»)", category="onboarding",
                                     confirmers=True)
            return
        await self.to_onboarding(f"🎯 <b>{name}</b>: тренер отметил, что стажировка завершена. "
                                 "Ожидает проверки администратора — «Онбординг» → «Принять в команду».",
                                 _open_admin(), category="onboarding", confirmers=True)

    async def group_invite_button(self, user: dict, kind: str, inv: dict, text: str) -> bool:
        """§6: a personal invitation with a button (the link only sends a join request — the bot approves it for
        this person alone)."""
        from . import groups

        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=f"Вступить в группу «{groups.KINDS[kind]}»", url=inv["link"])]])
        ok = await self.send(user["telegram_id"], text, markup)
        await self.archive(["группа"], f"👥 {who(user)}: приглашение в «{groups.KINDS[kind]}»"
                                       + ("" if ok else " — бот не смог написать человеку"), user)
        return ok

    async def application_rejected(self, app: dict) -> None:
        user = svc.get_user(self.conn, app["user_id"])
        text = "К сожалению, мы вынуждены отказать вам в сотрудничестве."
        if app["reject_reason"]:
            text += f"\nПричина: {escape(app['reject_reason'])}"
        await self.send(user["telegram_id"], text, force=True)  # the account is blocked by now (§6)
        trainer = svc.get_user(self.conn, app["trainer_id"]) if app.get("trainer_id") else None
        if trainer:
            await self.send(trainer["telegram_id"], f"ℹ️ Кандидату {escape(svc.fio_text(app['full_name']))} отказано — он убран из вашего списка.")

    async def application_returned(self, app: dict) -> None:
        user = svc.get_user(self.conn, app["user_id"])
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="📝 Заполнить анкету", web_app=WebAppInfo(url=settings.webapp_url))]]) \
            if settings.webapp_url.startswith("https://") else None
        await self.send(user["telegram_id"], "Ваш отказ был пересмотрен. Пожалуйста, заполните анкету заново.", markup)

    async def application_contact(self, app: dict) -> None:
        user = svc.get_user(self.conn, app["user_id"])
        markup = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✍️ Я написал менеджеру", callback_data=f"ctw:{app['id']}")],
            [InlineKeyboardButton(text="🙈 Не могу написать первым", callback_data=f"ctc:{app['id']}")]])
        await self.send(user["telegram_id"], "🎉 <b>Хорошие новости!</b> Мы готовы вас рассмотреть. Давайте обсудим детали "
                                             f"обучения. Свяжитесь с нашим представителем: @{escape(app['contact_manager'])}",
                        markup)

    async def contact_answered(self, app: dict) -> None:
        name = escape(svc.fio_text(app["full_name"]))
        user = svc.get_user(self.conn, app["user_id"])
        link = person_link(user, svc.fio_text(app["full_name"]))
        text = (f"✍️ Кандидат {link} сообщил, что связался с вами (@{escape(app['contact_manager'])})."
                if app["contact_answer"] == "wrote" else
                f"⚠️ Кандидат {link} просит написать ему сам. Причина: ограничения аккаунта или стеснение. "
                f"Менеджер: @{escape(app['contact_manager'])}")
        manager = self.conn.execute("SELECT telegram_id FROM users WHERE lower(username) = lower(?)",
                                    (app["contact_manager"],)).fetchone()
        if manager:
            await self.send(manager[0], text)
        await self.to_admins(text, exclude=manager[0] if manager else None)

    async def internship_started(self, app: dict) -> None:
        from . import recruiting

        user = svc.get_user(self.conn, app["user_id"])
        units = recruiting.progress(self.conn, app, user)["target"]
        await self.send(user["telegram_id"],
                        f"🎓 <b>Добро пожаловать на стажировку!</b>\nЦель стажировки: {units} единиц. "
                        "В зачёт идут единицы, которые тебе оплатили выплатой, — как только наберёшь цель, "
                        "стажировка закроется сама. Всё сверх цели оплачивается как обычно.\n"
                        "Записывайтесь в график и сдавайте отчёты в приложении, "
                        "как все сотрудники — прогресс виден на главном экране.", _open_schedule())

    async def stage_reached(self, app: dict) -> None:
        from . import digest

        what = "набрал(а) стажировку" if app["stage"] == 1 else "отработал(а) второй этап"
        name, units = escape(svc.fio_text(app["full_name"])), f"{app['units']} из {app['target']} шт."
        if digest.on(self.conn):
            await self.to_admins(f"🎯 {name} {what}: {units} — подтвердите в «Онбординг»", category="onboarding")
            return
        await self.to_admins(f"🎯 <b>{name}</b> {what}: {units} Проверьте и подтвердите в «Онбординг».",
                             _open_admin(), category="onboarding")

    async def stage_confirmed(self, app: dict, stage: int, tx: dict | None, reached: int | None = None) -> None:
        """`reached` — what the person had when staff checked; a different `counted` is explained to them."""
        user = svc.get_user(self.conn, app["user_id"])
        counted = app[f"stage{stage}_counted"]
        fixed = f"\nАдминистратор скорректировал результат: {reached} → {counted} шт." \
            if reached is not None and reached != counted else ""
        if stage == 1:
            await self.send(user["telegram_id"], f"✅ Стажировка засчитана: {counted} шт. Теперь вы в команде — "
                                                 f"дальше смены оплачиваются как обычно.{fixed}")
        elif fixed:
            await self.send(user["telegram_id"], f"✅ Второй этап засчитан: {counted} шт.{fixed}")
        if app["referrer_id"]:
            ref = svc.get_user(self.conn, app["referrer_id"])
            step = "прошёл стажировку" if stage == 1 else "отработал второй этап"
            text = f"🤝 Ваш приглашённый {escape(svc.fio_text(app['full_name']))} {step}: засчитано {counted} шт."
            if tx:
                text += f"\n💰 Бонус {tx['amount']} ₽ начислен."
            await self.send(ref["telegram_id"], text)

    async def archive(self, tags: list[str], text: str, person: dict | None = None, photo: str | None = None) -> bool:
        """Copy an important action to the private archive group with hashtags for search.
        Never raises: the business action already happened; a failed copy is logged in archive_log."""
        head = " ".join(f"#{t}" for t in tags)
        if person:
            head += f" {person_tag(person)}"
        body = f"{head}\n{text}"
        cur = self.conn.execute(
            "INSERT INTO archive_log (tags, text, created_at) VALUES (?, ?, ?)", (",".join(tags), body, svc.now_iso())
        )
        chat = app_settings.get_raw(self.conn, "archive_chat_id")
        if not chat:
            self.conn.execute("UPDATE archive_log SET error = 'archive group is not set' WHERE id = ?", (cur.lastrowid,))
            return False
        ok = await (self.send_photo(int(chat), photo, body) if photo else self.send(int(chat), body))
        self.conn.execute("UPDATE archive_log SET sent = ?, error = ? WHERE id = ?",
                          (int(ok), None if ok else "send failed", cur.lastrowid))
        return ok

    async def staff_notice(self, chats: list[int], text: str, category: str,
                           markup: InlineKeyboardMarkup | None = None) -> None:
        """A service notice to managers (informational — cards with decision buttons never come here):
        when «Группировать в сводку» is on it is queued for the digest (19.11), otherwise it goes right
        away — without sound if «Без звука» is set."""
        from . import digest

        chats = list(dict.fromkeys(chats))
        if markup is None and digest.on(self.conn):
            for chat in chats:
                digest.queue(self.conn, chat, category, text)
            return
        quiet = markup is None and digest.silent(self.conn)
        for chat in chats:
            if quiet:
                await self.send(chat, text, markup, silent=True)
            else:
                await self.send(chat, text, markup)

    async def to_admins(self, text: str, markup: InlineKeyboardMarkup | None = None, exclude: int | None = None,
                        category: str | None = None):
        """With `category` (informational notices only) the digest settings are honoured (19.11)."""
        chats = [c for c in svc.admin_telegram_ids(self.conn) if c != exclude]
        if category:
            await self.staff_notice(chats, text, category, markup)
            return
        for chat in chats:
            await self.send(chat, text, markup)

    async def to_onboarding(self, text: str, markup: InlineKeyboardMarkup | None = None, exclude: int | None = None,
                            category: str | None = None, confirmers: bool = False):
        """Owners, admins and the personal onboarding grants (18.11) — they decide questionnaires and training.
        18.12: with `confirmers` — also the holders of «Подтверждение обучения и выхода»: the cards they decide."""
        ids = svc.training_confirm_telegram_ids(self.conn) if confirmers else svc.onboarding_telegram_ids(self.conn)
        chats = [c for c in ids if c != exclude]
        if category:
            await self.staff_notice(chats, text, category, markup)
            return
        for chat in chats:
            await self.send(chat, text, markup)

    async def to_managers(self, user: dict, text: str, markup: InlineKeyboardMarkup | None = None,
                          exclude: int | None = None, trainer_buttons: bool = True, category: str | None = None) -> None:
        """Owners, admins, the trainer of the person's network (ТЗ модуль 8) and their instructor (ТЗ 27.10 §23).
        Informational notices (`category`, never with buttons) honour the digest settings (19.11)."""
        from . import networks

        admins = svc.admin_telegram_ids(self.conn)
        leads = [l["telegram_id"] for l in (networks.trainer_of(self.conn, user), networks.instructor_of(self.conn, user))
                 if l and l["telegram_id"] != exclude and l["telegram_id"] not in admins]
        if category and markup is None:
            await self.staff_notice([c for c in admins if c != exclude] + leads, text, category)
            return
        for chat in admins:
            if chat != exclude:
                await self.send(chat, text, markup)
        for chat in leads:
            await self.send(chat, text, markup if trainer_buttons else None)

    async def shift_event(self, event: str, shift_id: int, old: dict | None = None) -> None:
        from . import digest

        shift = svc.get_shift(self.conn, shift_id)
        if shift is None:
            return
        user = svc.get_user(self.conn, shift["user_id"])
        # 19.11: informational schedule changes honour the digest settings (a compact line in the digest, the
        # full card as before otherwise); the urgent request and the final cancellation carry decision buttons
        # — they always go straight away
        if event == "SHIFT_CREATED":
            await self.to_managers(user, digest.text(self.conn, shift_created_text(self.conn, user, shift),
                                                     schedule_line(event, user, shift)), category="schedule")
        elif event == "SHIFT_URGENT_REQUESTED":
            await self.to_managers(user, urgent_text(user, shift), urgent_keyboard(shift_id))
        elif event == "SHIFT_CANCELLED":
            await self.to_managers(user, digest.text(self.conn, cancelled_text(self.conn, user, shift),
                                                     schedule_line(event, user, shift)), category="schedule")
        elif event == "SHIFT_RESTORED":
            await self.to_managers(user, digest.text(self.conn, restored_text(self.conn, user, shift),
                                                     schedule_line(event, user, shift)), category="schedule")
        elif event == "SHIFT_FINAL_CANCELLED":
            # trainers can't fine directly: no penalty buttons for them
            await self.to_managers(user, final_cancel_text(self.conn, user, shift), penalty_keyboard(shift_id),
                                   trainer_buttons=False)
        elif event == "SHIFT_EDITED_BY_USER" and old:
            await self.to_managers(user, digest.text(self.conn, edited_text(user, shift, old),
                                                     schedule_line(event, user, shift, old)), category="schedule")

    async def admin_edit(self, admin: dict, shift: dict, reason: str) -> None:
        from . import digest

        user = svc.get_user(self.conn, shift["user_id"])
        what = "удалил запись" if shift.get("status") == "removed" else f"изменил смену ({svc_status_ru(shift['status'])})"
        compact = f"⚙️ {role_title(admin)} {handle(admin)} {what}: {who(user)}, {ddmm_wd(_day(shift))} — {escape(reason)}"
        await self.to_managers(user, digest.text(self.conn, admin_edited_text(admin, user, shift, reason), compact),
                               exclude=admin["telegram_id"], category="schedule")

    async def network_changed(self, user: dict, network_name: str | None, actor: dict, trainer: bool = False) -> None:
        if trainer:
            tab = STAFF_TAB.get(perms.role_of(user), "Тренер")
            text = f"🧭 Вы назначены тренером сети «{escape(network_name or '')}». В приложении во вкладке «{tab}» — ваша команда."
        elif network_name:
            text = f"🧭 Вы в сети «{escape(network_name)}»."
        else:
            text = "🧭 Вы больше не состоите в сети."
        await self.send(user["telegram_id"], text)
        await self.archive(["сеть"], f"🧭 {who(user)}: {'тренер сети' if trainer else 'сеть'} "
                           f"«{escape(network_name or '—')}»\nИзменил: {who(actor)}", user)

    async def profile_card(self, chat_id: int, person: dict) -> dict:
        """ТЗ 28.10 §17: a person without a username. The bot sends the viewer a card with a «Открыть профиль»
        button; Telegram refuses that button when the person's privacy settings hide the profile — then the card
        says so honestly and gives the ID. Returns {"sent": bool, "opens": bool | None}."""
        from aiogram.exceptions import TelegramBadRequest

        name = svc.short_name(person) or "Без имени"
        tg_id = int(person["telegram_id"])
        head = (f"👤 <b>{escape(name)}</b>\n"
                + (f"@{escape(person['username'])}\n" if person.get("username") else "Username нет\n")
                + f"Telegram ID: <code>{tg_id}</code> (нажмите, чтобы скопировать)")
        if self.bot is None:
            return {"sent": False, "opens": None}
        button = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👤 Открыть профиль",
                                                                             url=f"tg://user?id={tg_id}")]])
        try:
            await self._retry(lambda: self.bot.send_message(chat_id, head + "\n\nОткройте профиль кнопкой ниже.",
                                                            parse_mode="HTML", reply_markup=button))
            return {"sent": True, "opens": True}
        except TelegramBadRequest as exc:  # BUTTON_USER_PRIVACY_RESTRICTED / the bot never met the person
            log.info("profile button for %s refused: %s", tg_id, exc)
        except Exception as exc:
            log.warning("profile card to %s failed: %s", chat_id, exc)
            return {"sent": False, "opens": None}
        sent = await self.send(chat_id, head + "\n\n🔒 Telegram не даёт открыть этот профиль: его скрыли настройки "
                                               "приватности или человек ещё не писал боту. Связаться можно, если он "
                                               "напишет первым, или найдите его по ID.")
        return {"sent": sent, "opens": False}

    async def product_access(self, user: dict, product: str, allow: bool, actor: dict) -> None:
        from . import products

        title = products.PRODUCTS[product]
        await self.send(user["telegram_id"], f"🧰 Вам открыт доступ к «{title}» — раздел «Работа» в приложении."
                        if allow else f"🧰 Доступ к «{title}» закрыт. История выполнений и выплат сохранена.")
        await self.archive(["доступ"], f"🧰 {who(user)}: «{title}» — {'доступ выдан' if allow else 'доступ закрыт'}"
                                       f"\nИзменил: {who(actor)}", user)

    async def alice_qr_changed(self, user: dict, on: bool, product: str = "alice") -> None:
        from . import alice

        of = alice.KINDS[product]["of"]
        await self.send(user["telegram_id"], f"🔳 Вам назначен QR-код для {of} — можно начинать выполнения."
                        if on else f"🔳 QR-код для {of} с вас снят. Новый назначит администратор.")

    async def alice_decided(self, task: dict) -> None:
        """§21: «Алиса #152 — Принято» — the product, the number and the status, and where to look («Яндекс Плюс» —
        its own name)."""
        from . import alice

        user = svc.get_user(self.conn, task["user_id"])
        subject, end = alice.your(task)
        place = "Алиса" if (task.get("product") or "alice") == "alice" else "Яндекс Плюс"
        where = f"\nСтатус — в приложении: «Работа» → «{place}»."
        if task["status"] == "accepted":
            text = (f"✅ {subject} — принят{end}, ожидает оплаты. "
                    "Оплата — после подтверждения Яндекса." + where)
        else:
            reason = f"\nПричина: {escape(task['reject_reason'])}" if task["reject_reason"] else ""
            text = f"❌ {subject} — отклонен{end} администратором и не оплачивается.{reason}" + where
        await self.send(user["telegram_id"], text, _open_app())

    async def alice_paid(self, batch: dict) -> None:
        from . import alice

        product = batch.get("product") or "alice"
        name, place = ("«Алиса»", "«Алиса»") if product == "alice" else ("«Яндекс Плюс»", "«Яндекс Плюс»")
        for it in batch["items"]:
            user = svc.get_user(self.conn, it["user_id"])
            ids = [r[0] for r in self.conn.execute("SELECT id FROM alice_tasks WHERE payout_id = ? AND user_id = ? ORDER BY id",
                                                   (batch["id"], it["user_id"]))]
            numbers = ", ".join(alice.number(i) for i in ids[:30]) + ("…" if len(ids) > 30 else "")
            await self.send(user["telegram_id"], f"💰 {name} — оплачено: {numbers} ({it['personal_volume']} шт.), {it['total']} ₽."
                                                 f"\nСтатус — в приложении: «Работа» → {place}.")
        await self.archive(["выплата", "алиса" if product == "alice" else "плюс"],
                           f"💰 Выплата «{escape(batch['title'])}» по {'«Алисе»' if product == 'alice' else '«Яндекс Плюсу»'}: "
                           f"{len(batch['items'])} чел., {batch['total']} ₽")

    async def alice_deleted(self, task: dict, actor: dict) -> None:
        """§23: the executor is told; a part that didn't work (archive, the group) is reported to the admins."""
        from . import alice

        user = svc.get_user(self.conn, task["user_id"])
        why = f"\nПричина: {escape(task['delete_reason'])}" if task["delete_reason"] else ""
        subject, end = alice.your(task)
        await self.send(user["telegram_id"], f"🗑 {subject} удален{end} администратором.{why}")
        problems = []
        if task["archive_state"] != "done":
            problems.append("фото не попали в «Архив» (подключён ли архивный чат?)")
        if task["unpublish_state"] == "failed":
            problems.append("публикация не удалена из темы (нужно право бота «Удаление сообщений»)")
        if problems:
            await self.send(actor["telegram_id"], f"⚠️ {alice.title_of(task)} — удалено, но: " + "; ".join(problems)
                            + ". Нажмите «Удалить» ещё раз — бот повторит только то, что не получилось.")

    async def payout_changed(self, before: dict, batch: dict, actor: dict) -> None:
        old = {i["user_id"]: i["total"] for i in before["items"]}
        lines = [f"✏️ <b>ВЫПЛАТА ИЗМЕНЕНА: {escape(batch['title'])}</b> (№{batch['id']}, версия {batch['version']})",
                 f"Итого: {before['total']} → {batch['total']} ₽", f"Изменил: {who(actor)}"]
        for it in batch["items"]:
            if old.get(it["user_id"]) != it["total"]:
                lines.append(f"• {escape(it['name'])}: {old.get(it['user_id'], 0)} → {it['total']} ₽")
                user = svc.get_user(self.conn, it["user_id"])
                await self.send(user["telegram_id"], f"✏️ Выплата «{escape(batch['title'])}» пересчитана: {it['total']} ₽.")
        for uid in set(old) - {i["user_id"] for i in batch["items"]}:
            user = svc.get_user(self.conn, uid)
            lines.append(f"• {escape(svc.full_name(user))}: {old[uid]} → убран из выплаты")
            await self.send(user["telegram_id"], f"✏️ Вы убраны из выплаты «{escape(batch['title'])}».")
        await self.archive(["выплата", "изменение"], "\n".join(lines)[:3900])

    async def payout_annulled(self, batch: dict, actor: dict, made: list[dict]) -> None:
        """§25: «Аннулирована» — the archive keeps who, when and why; people learn it (and of an overpayment)."""
        lines = [f"⛔ <b>ВЫПЛАТА АННУЛИРОВАНА: {escape(batch['title'])}</b> (№{batch['id']})",
                 f"Сумма была: {batch['total']} ₽", f"Причина: {escape(batch['annul_reason'] or '')}",
                 f"Аннулировал: {who(actor)}",
                 "Деньги уже были переведены — каждому начислен вычет «Переплата»." if batch.get("money_sent")
                 else "Деньги не переводились."]
        await self.archive(["выплата", "аннулирование"], "\n".join(lines))
        for it in batch["items"]:
            user = svc.get_user(self.conn, it["user_id"])
            await self.send(user["telegram_id"], f"⛔ Выплата «{escape(batch['title'])}» аннулирована."
                                                 + (" Начислен вычет «Переплата» — он будет удержан из следующей выплаты."
                                                    if batch.get("money_sent") and it["total"] > 0 else ""))
        for tx in made:
            await self.tx_created(tx, actor)

    async def group_invited(self, user: dict, kind: str, inv: dict) -> bool:
        """ТЗ 27.10 §27: the personal link goes to the person; the archive keeps the fact (not the link)."""
        from . import groups

        ok = await self.send(user["telegram_id"], groups.invite_text(kind, inv))
        await self.archive(["группа"], f"👥 {who(user)}: приглашение в «{groups.KINDS[kind]}»"
                                       + ("" if ok else " — бот не смог написать человеку"), user)
        return ok

    async def instructor_changed(self, user: dict, actor: dict) -> None:
        """ТЗ 27.10 §22: the person, their new instructor and the archive learn about the assignment."""
        from . import networks

        lead = networks.instructor_of(self.conn, user)
        if lead:
            await self.send(user["telegram_id"], f"🧭 Ваш инструктор — {who(lead)}.")
            await self.send(lead["telegram_id"], f"🧭 За вами закреплён сотрудник {who(user)}.")
        else:
            await self.send(user["telegram_id"], "🧭 Вы работаете напрямую с тренером сети.")
        await self.archive(["сеть"], f"🧭 {who(user)}: инструктор — {who(lead) if lead else 'нет (напрямую тренеру)'}"
                                     f"\nИзменил: {who(actor)}", user)

    async def day_marked_by_manager(self, shift: dict, actor: dict) -> None:
        """«День»: the person learns that their manager marked the day for them."""
        user = svc.get_user(self.conn, shift["user_id"])
        what = ("выходной" if shift["status"] == "pre_declared_off"
                else f"смена {escape(svc.shift_plan_text(shift))}")  # 19.11: the time may still be «уточняется»
        await self.send(user["telegram_id"], f"📅 {role_title(actor)} {escape(svc.full_name(actor))} отметил(а) вам "
                                             f"{ddmm_wd(_day(shift))}: {what}. Подробности — в приложении.", _open_schedule())
        await self.archive(["график"], f"📅 {who(user)}: {ddmm_wd(_day(shift))} — {what}\nОтметил: {who(actor)}", user)

    async def admin_contacted(self, shift: dict, text: str) -> None:
        """«Связаться с администратором» after the deadline: who, which shift and why, with a link to answer."""
        from . import digest

        user = svc.get_user(self.conn, shift["user_id"])
        if shift["status"] in svc.DAY_OFF:
            plan = "выходной"
        else:
            plan = escape(svc.shift_plan_text(shift))  # 19.11: the time may still be «уточняется»
        full = (f"📨 <b>Сотрудник просит изменить смену</b>\n{who(user)}\n"
                f"Смена {ddmm_wd(_day(shift))}: {plan}\n💬 {escape(text)}\n"
                "Смена не изменена — если согласны, поправьте её в приложении, раздел «День».")
        compact = f"📨 {who(user)} просит изменить смену {ddmm_wd(_day(shift))}: {plan} — «{escape(text)}»"
        await self.to_managers(user, digest.text(self.conn, full, compact), category="schedule")

    async def urgent_expired(self, shift: dict) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        await self.send(user["telegram_id"], f"⌛ Срочная заявка на {ddmm(_day(shift))} закрыта: день прошёл, решения не было.")

    async def urgent_decided(self, shift: dict, approved: bool) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        if approved:
            text = f"✅ Ваша срочная заявка на сегодня ({ddmm(_day(shift))}) одобрена! Ждём вас в {shift['start_time']}."
        else:
            text = f"❌ Ваша срочная заявка на сегодня ({ddmm(_day(shift))}) отклонена."
        await self.send(user["telegram_id"], text)

    # ---------------------------------------------------------------- 01.12: team-limit exceptions

    async def limit_request_new(self, request: dict) -> None:
        from . import limits

        user = svc.get_user(self.conn, request["user_id"])
        day = date.fromisoformat(request["shift_date"])
        limit = limits.limit_for(self.conn, day) or 0
        reserved = limits.reserved_on(self.conn, day)
        text = (
            "🔓 <b>Новый запрос на дополнительный выход</b>\n"
            f"{who(user)}\n"
            f"Дата: {ddmm_wd(day)}\n"
            f"Желаемый объём: {request['volume']} шт.\n"
            + (f"📍 Точка: {escape(request['point'])}\n" if request.get("point") else "")
            + f"Лимит команды на день: {limit} шт.\n"
            f"Уже запрошено: {reserved} шт.\n"
            f"Доступно: {max(0, limit - reserved)} шт.\n"
            + (f"💬 {escape(request['comment'])}\n" if request.get("comment") else "")
            + "Статус: ожидает рассмотрения."
        )
        # 19.12 (просьба владельца): запрос уходит не только владельцу/админу, но и руководителю сети
        # сотрудника — тренеру и инструктору (to_managers), с кнопками решения; каждый решает по своим людям.
        # 25.12 (ТЗ «Пешеходы» №12): держатели личного права «График смен» тоже получают заявку — они
        # решают её по всей команде, как владельцы (limits.decide это пускает). Кто уже получил как
        # владелец/админ/руководитель сети, повторно не получает.
        from . import networks as _networks

        leads = {l["telegram_id"] for l in (_networks.trainer_of(self.conn, user), _networks.instructor_of(self.conn, user))
                 if l}
        holders = sorted(svc.granted_telegram_ids(self.conn, "schedule")
                         - set(svc.admin_telegram_ids(self.conn)) - leads)
        await self.to_managers(user, text, limit_keyboard(request["id"]))
        for chat in holders:
            await self.send(chat, text, limit_keyboard(request["id"]))

    async def limit_request_decided(self, request: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, request["user_id"])
        day = date.fromisoformat(request["shift_date"])
        if request["status"] == "approved":
            text = (f"✅ <b>Ваш запрос одобрен!</b>\nАдминистратор разрешил вам дополнительный выход на {ddmm_wd(day)}.\n"
                    "Теперь вы можете записаться на этот день. Разрешение одноразовое и действует до конца даты.")
            markup = None
            if settings.webapp_url.startswith("https://"):
                markup = InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="📅 Перейти в график",
                                         web_app=WebAppInfo(url=app_link(open="schedule", date=request["shift_date"])))
                ]])
        else:
            text = f"❌ <b>Запрос отклонён.</b>\nАдминистратор не одобрил дополнительный выход на {ddmm_wd(day)}."
            if request.get("decision_reason"):
                text += f"\nПричина: {escape(request['decision_reason'])}"
            markup = None
        await self.send(user["telegram_id"], text, markup)

    # ---------------------------------------------------------------- 01.12 LADDER

    async def ladder_recommendation_new(self, rec: dict) -> None:
        from . import ladder

        user = svc.get_user(self.conn, rec["user_id"])
        weeks = json.loads(rec["weeks"])
        lines = []
        for w in weeks:
            ws = date.fromisoformat(w["week_start"])
            pct = f"{w['pct']:.0f}%" if w.get("pct") is not None else "—"
            lines.append(f"• {ddmm(ws)}–{ddmm(ws + timedelta(days=6))}: {w['done']} шт., отклонения {pct}")
        verb = "Повышение" if rec["kind"] == "promote" else "Понижение"
        text = (
            f"🪜 <b>LADDER: {verb.lower()} на подтверждение</b>\n"
            f"{who(user)}\n"
            f"{user['ladder_status']} → <b>{rec['target_status']}</b>\n"
            f"Баланс LP: {user['lp_total']}\n"
            + "\n".join(lines)
            + "\nПроверьте результаты, качество и LP и примите решение."
        )
        await self.to_admins(text, ladder_keyboard(rec["id"]))

    async def ladder_status_changed(self, user: dict, history: dict) -> None:
        from . import ladder

        old, new = history["old_status"], history["new_status"]
        if ladder.rank(new) > ladder.rank(old):
            text = (f"🎉 <b>Повышение! Ваш новый статус — {new}.</b>\n"
                    f"{old} → {new}. Защищённые LP: {ladder.PROTECTED[new]}, баланс сохранён.")
            if history.get("reason"):
                text += f"\nОснование: {escape(history['reason'])}"
        else:
            text = f"🔻 <b>Статус изменён: {old} → {new}.</b>"
            if history.get("reason"):
                text += f"\nПричина: {escape(history['reason'])}"
            basis = json.loads(history["basis"]) if history.get("basis") else None
            if basis and basis.get("weeks"):
                text += "\nПроверяемый период:"
                for w in basis["weeks"]:
                    ws = date.fromisoformat(w["week_start"])
                    pct = f"{w['pct']:.0f}%" if w.get("pct") is not None else "—"
                    text += f"\n• {ddmm(ws)}–{ddmm(ws + timedelta(days=6))}: {w['done']} шт., отклонения {pct}"
                unmet = []
                if any((w.get("pct") or 0) > ladder.QUALITY_MAX for w in basis["weeks"]):
                    unmet.append("качество выше 30%")
                if any(w["done"] < ladder.MIN_ACTIVITY[old] for w in basis["weeks"]):
                    unmet.append(f"объём ниже минимальной активности {old} ({ladder.MIN_ACTIVITY[old]})")
                if basis.get("lp", 0) < ladder.MIN_TOTAL[old]:
                    unmet.append(f"баланс LP ниже {ladder.MIN_TOTAL[old]}")
                if unmet:
                    text += "\nНе выполнено: " + "; ".join(unmet) + "."
        await self.send(user["telegram_id"], text)

    async def lp_operation(self, tx: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, tx["user_id"])
        sign = "+" if tx["delta"] > 0 else "−"
        verb = "начислено" if tx["delta"] > 0 else "списано"
        text = (
            f"🪙 <b>LP {verb}: {sign}{abs(tx['delta'])}</b>\n"
            f"Категория: {escape(tx['category'])}\n"
            f"Причина: {escape(tx['reason'] or '')}\n"
            f"Автор: {escape(svc.full_name(actor))}\n"
            f"Баланс: {tx['balance_after']} LP"
        )
        await self.send(user["telegram_id"], text)

    async def lp_annulled(self, tx: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, tx["user_id"])
        text = (
            f"↩️ <b>LP-операция аннулирована</b>\n"
            f"{escape(tx['category'])}: {'+' if tx['delta'] > 0 else '−'}{abs(tx['delta'])} LP отменена.\n"
            f"Автор решения: {escape(svc.full_name(actor))}"
        )
        if tx.get("annul_reason"):
            text += f"\nПричина: {escape(tx['annul_reason'])}"
        await self.send(user["telegram_id"], text)

    async def ladder_sync_tags(self, user: dict) -> None:
        from . import groups

        await groups.sync_tags(self.conn, self.bot, self, user)

    async def achievement_claim_new(self, claim: dict) -> None:
        from .achievements import RARITY_RU

        user, ach = claim["user"], claim["achievement"]
        text = (
            f"🏅 <b>Достижение на выдачу</b>\n"
            f"{who(user)}\n"
            f"<b>{escape(ach['title'])}</b> ({RARITY_RU.get(ach['rarity'], ach['rarity'])})\n"
            f"{escape(ach['description'] or '')}\n"
            "Условие выполнено — проверьте и подтвердите выдачу."
        )
        await self.to_managers(user, text, achievement_keyboard(claim["claim"]))

    async def achievement_confirmed(self, user: dict, ach: dict, reason: str | None) -> None:
        from .achievements import RARITY_RU

        text = (
            f"🏅 <b>Новое достижение!</b>\n"
            f"<b>{escape(ach['title'])}</b>\n"
            f"{escape(ach['description'] or '')}\n"
            f"Редкость: {RARITY_RU.get(ach['rarity'], ach['rarity'])}"
        )
        if reason:
            text += f"\nОснование: {escape(reason)}"
        await self.send(user["telegram_id"], text)

    async def achievement_revoked(self, user: dict, ach: dict, deducted_lp: int) -> None:
        text = (
            f"↩️ <b>Достижение отозвано</b>\n"
            f"<b>{escape(ach['title'])}</b>\n"
            f"Выдача отменена руководителем — достижение больше не учитывается в карьере и рейтинге."
        )
        if deducted_lp:
            text += f"\nНаграда −{deducted_lp} LP списана из бонусных."
        await self.send(user["telegram_id"], text)

    async def penalty_assigned(self, shift: dict, actor_name: str | None = None) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        await self.send(
            user["telegram_id"],
            f"💸 Вам начислен штраф {shift['penalty_amount']} ₽ за окончательную отмену смены {ddmm(_day(shift))}.",
        )
        await self.archive(
            ["штраф", "отмена"],
            f"💸 Штраф {shift['penalty_amount']} ₽ — {who(user)}\nОкончательная отмена смены {ddmm_wd(_day(shift))}"
            + (f"\nНазначил: {escape(actor_name)}" if actor_name else ""),
            user,
        )

    async def access_changed(self, user: dict, previous_status: str, open_app: InlineKeyboardMarkup | None,
                             actor: dict | None = None) -> None:
        verdict = "✅ Заявка принята" if user["status"] == "approved" else "❌ Заявка отклонена"
        await self.archive(["доступ"], f"{verdict} — {who(user)}" + (f"\nРешил: {who(actor)}" if actor else ""), user)
        if user["status"] == "approved":
            if svc.claim_welcome(self.conn, user["id"]):
                from .bot import WELCOME  # bot imports notify; import lazily

                await self.send(user["telegram_id"], WELCOME, open_app)
            else:
                await self.send(user["telegram_id"], "Доступ снова открыт.", open_app)
        elif previous_status == "pending":
            await self.send(user["telegram_id"], "В доступе отказано.")
        else:
            await self.send(user["telegram_id"], "Доступ к графику закрыт администратором.", ReplyKeyboardRemove())

    async def role_changed(self, user: dict, actor: dict | None = None, previous: str | None = None) -> None:
        title = perms.ROLE_TITLES[perms.role_of(user)]
        if previous:
            await self.archive(
                ["роль"],
                f"👤 {who(user)}: {perms.ROLE_TITLES.get(previous, previous)} → {title}"
                + (f"\nИзменил: {who(actor)}" if actor else ""),
                user,
            )
        if user["role"] == "admin":
            from .bot import admin_reply_keyboard

            await self.send(
                user["telegram_id"],
                "Вам выданы права администратора. В приложении появилась вкладка «Админ», "
                "сюда будут приходить заявки и уведомления.",
                admin_reply_keyboard(),
            )
        elif user["role"] == "trainer":
            await self.send(
                user["telegram_id"],
                "Вы назначены тренером. В приложении появилась вкладка «Тренер» — там ваша команда, "
                "её смены и отчёты.",
                ReplyKeyboardRemove(),
            )
        elif user["role"] == "instructor":
            await self.send(
                user["telegram_id"],
                "Вы назначены инструктором. В приложении появилась вкладка «Инструктор» — там закреплённые за вами "
                "сотрудники, их смены и отчёты.",
                ReplyKeyboardRemove(),
            )
        else:
            await self.send(user["telegram_id"], "Расширенные права сняты, вы снова сотрудник.", ReplyKeyboardRemove())

    async def account_state_changed(self, user: dict, actor: dict, previous: str) -> None:
        state, reason = user["account_state"], user["state_reason"]
        why = f"\nПричина: {escape(reason)}" if reason else ""
        if state == "paused":
            tags, line = ["пауза"], "⏸ На паузе"
            personal = "⏸ Ваш аккаунт поставлен на паузу: новые смены пока недоступны." + why
        elif state == "blocked":
            tags, line = ["блок"], "⛔ Заблокирован"
            personal = BLOCKED_TEXT + why
        else:
            tags = ["блок"] if previous == "blocked" else ["пауза"]
            line = "✅ Разблокирован" if previous == "blocked" else "▶️ Пауза снята"
            personal = "✅ Доступ восстановлен. Можно снова записываться на смены."
        await self.send(user["telegram_id"], personal,
                        ReplyKeyboardRemove() if state == "blocked" else None, force=True)
        await self.archive(tags, f"{line} — {who(user)}{why}\nИзменил: {who(actor)}", user)

    # ------------------------------------------------------------ reports (ТЗ 3.2–3.4)

    async def _photo_or_text(self, chat_id: int | str, photo: str | None, text: str, markup=None) -> bool:
        if photo and not photo.startswith("local:"):
            return await self.send_photo(chat_id, photo, text, markup)
        return await self.send(int(chat_id), text, markup)

    async def _archive_report(self, tags: list[str], text: str, user: dict, report: dict | None) -> None:
        photo = report["photo_file_id"] if report and report["photo_file_id"] and not report["photo_file_id"].startswith("local:") else None
        await self.archive(tags, text, user, photo)

    async def report_submitted(self, shift: dict, report: dict) -> None:
        from . import reports

        user = svc.get_user(self.conn, shift["user_id"])
        plan_fact = f"План {shift['volume']}, факт {report['fact_volume']} шт."
        if report["status"] == "auto_approved":
            await self.send(user["telegram_id"], f"✅ Отчёт принят: {shift_place(shift)}\n{plan_fact}")
            await self._archive_report(["отчёт", "принят"], f"✅ ОТЧЁТ ПРИНЯТ (план выполнен) — {who(user)}\n"
                                       f"{shift_place(shift)}\n{plan_fact}", user, report)
            return
        if report["status"] == "approved_team":
            await self.team_approved(shift, report)
            return
        await self.send(
            user["telegram_id"],
            f"📝 Отчёт отправлен на проверку: {shift_place(shift)}\n{_shortfall_line(shift)}\n"
            "Пока его не проверили, можно заменить его в приложении.",
        )
        attempt = f" (попытка {report['attempt']})" if report["attempt"] > 1 else ""
        caption = f"📝 <b>Отчёт на проверку</b>{attempt}\n{who(user)}\n{shift_place(shift)}\n{_shortfall_line(shift)}"
        block = day_actual.shortfall_fine_block(self.conn, shift)
        if block:
            caption += f"\n\nℹ️ {block}."
        for chat in reports.reviewers(self.conn, user):
            reviewer = svc.get_user_by_tg(self.conn, chat)
            fine = chat in settings.admin_ids or reviewer is not None and (
                perms.can(reviewer, "fine_direct", user) or perms.can(reviewer, "fine_request", user))
            await self._photo_or_text(chat, report["photo_file_id"], caption,
                                      review_keyboard(shift["id"], fine and not block))

    async def report_reviewed(self, shift: dict, report: dict, actor: dict) -> None:
        from . import reports

        user = svc.get_user(self.conn, shift["user_id"])
        place = shift_place(shift)
        note = f"\nКомментарий: {escape(shift['report_note'])}" if shift["report_note"] else ""
        plan_fact = f"План {shift['volume']}, факт {report['fact_volume']} шт."
        if report["status"] == "approved":
            await self.send(user["telegram_id"], f"✅ Отчёт принят: {place}\n{plan_fact}{note}")
            tags, line = ["отчёт", "принят"], "✅ ОТЧЁТ ПРИНЯТ"
        elif report["status"] == "rejected_retry":
            await self.send(user["telegram_id"], f"🔄 Отчёт вернули на исправление: {place}{note}\n\n"
                            "Сдайте отчёт заново — в приложении или кнопкой ниже.", report_keyboard(shift))
            tags, line = ["отчёт", "исправление"], "🔄 ТРЕБУЕТСЯ ИСПРАВЛЕНИЕ"
        else:
            fines = finance.linked(self.conn, shift["id"], ("report",))
            pending = next((t for t in fines if t["status"] == "pending_admin_approval"), None)
            if pending:
                await self.send(user["telegram_id"], f"❌ Отчёт отклонён: {place}{note}")
                tags, line = ["отчёт", "штраф", "согласование"], f"❌ ОТЧЁТ ОТКЛОНЁН | ШТРАФ {finance.staff_text(pending)} НА СОГЛАСОВАНИИ"
                await self.fine_requested(pending, actor)
            else:
                fine = next((t for t in fines if t["status"] == "active"), None)
                units = finance.units_text(fine)
                await self.send(user["telegram_id"], f"❌ Отчёт отклонён{', штраф ' + units if units else ''}: {place}{note}")
                tags, line = ["отчёт", "штраф"], f"❌ ОТЧЁТ ОТКЛОНЁН | ШТРАФ {finance.staff_text(fine) if fine else report['penalty_amount']}"
        await self._archive_report(tags, f"{line} — {who(user)}\n{place}\n{plan_fact}{note}\nПроверил: {who(actor)}",
                                   user, report)
        others = [c for c in reports.reviewers(self.conn, user) if c != actor["telegram_id"]]
        if others:  # 19.11: the other reviewers learn the verdict with the digest settings
            await self.staff_notice(others, f"{line}: {who(user)}, {ddmm(_day(shift))} — {who(actor)}", "reports")

    async def no_show(self, shift: dict) -> None:
        from . import reports

        user = svc.get_user(self.conn, shift["user_id"])
        place = shift_place(shift)
        await self.send(user["telegram_id"],
                        f"🚫 Отчёт по смене {place} не сдан вовремя — смена отмечена как неявка. "
                        "Решение примет администратор.")
        await self.archive(["неявка"], f"🚫 НЕЯВКА — {who(user)}\n{place}, план {shift['volume']} шт.", user)
        for chat in reports.reviewers(self.conn, user):
            reviewer = svc.get_user_by_tg(self.conn, chat)
            fine = chat in settings.admin_ids or reviewer is not None and (
                perms.can(reviewer, "fine_direct", user) or perms.can(reviewer, "fine_request", user))
            await self.send(chat, f"🚫 <b>Неявка</b>: нет отчёта\n{who(user)}\n{place}, план {shift['volume']} шт.\n\n"
                            "Назначьте штраф, отпустите без штрафа или внесите результат за сотрудника.",
                            no_show_keyboard(shift["id"], fine))

    async def no_show_resolved(self, shift: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        place = shift_place(shift)
        note = f"\nПричина: {escape(shift['report_note'])}" if shift["report_note"] else ""
        pending = next((t for t in finance.linked(self.conn, shift["id"], ("no_show",))
                        if t["status"] == "pending_admin_approval"), None)
        if pending:
            tags, line = ["неявка", "штраф", "согласование"], f"💸 НЕЯВКА | ШТРАФ {finance.staff_text(pending)} НА СОГЛАСОВАНИИ"
            await self.fine_requested(pending, actor)
        elif shift["shortfall_status"] == "fined":
            fine = next((t for t in finance.linked(self.conn, shift["id"], ("no_show",)) if t["status"] == "active"), None)
            units = finance.units_text(fine)
            await self.send(user["telegram_id"], f"💸 Штраф{' ' + units if units else ''} за неявку: {place}{note}")
            tags, line = ["неявка", "штраф"], f"💸 НЕЯВКА | ШТРАФ {finance.staff_text(fine) if fine else shift['shortfall_penalty']}"
        else:
            await self.send(user["telegram_id"], f"🤝 Неявка {place} закрыта без штрафа.{note}")
            tags, line = ["неявка"], "🤝 НЕЯВКА БЕЗ ШТРАФА"
        await self.archive(tags, f"{line} — {who(user)}\n{place}{note}\nРешил: {who(actor)}", user)

    async def manual_result(self, shift: dict, report: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        place = shift_place(shift)
        note = f"\nКомментарий: {escape(shift['report_note'])}" if shift["report_note"] else ""
        text = f"План {shift['volume']}, факт {report['fact_volume']} шт."
        await self.send(user["telegram_id"], f"✍️ {role_title(actor)} внёс(ла) результат: {place}\n{text}{note}")
        await self._archive_report(["отчёт", "ручной"], f"✍️ РЕЗУЛЬТАТ ВНЕСЁН ВРУЧНУЮ — {who(user)}\n{place}\n{text}{note}\n"
                                   f"Внёс: {who(actor)}", user, report)

    # ------------------------------------------------------------ money (ТЗ модуль 4)

    async def fine_requested(self, tx: dict, trainer: dict) -> None:
        """A trainer's fine: owners decide, the balance doesn't change until then (ТЗ 5.3)."""
        user = svc.get_user(self.conn, tx["user_id"])
        text = (f"🧾 <b>Заявка на штраф</b> от тренера {who(trainer)}\n{who(user)}: <b>{finance.staff_text(tx)}</b>\n"
                f"Причина: {escape(tx['reason'])}")
        # owners, admins and personal approve_fines grants decide (30.11)
        for chat in sorted(set(svc.admin_telegram_ids(self.conn)) | svc.granted_telegram_ids(self.conn, "approve_fines")):
            await self._photo_or_text(chat, tx["media_file_id"], text, fine_decision_keyboard(tx["id"]))

    async def tx_created(self, tx: dict, actor: dict) -> None:
        user = svc.get_user(self.conn, tx["user_id"])
        amount, reason = tx["amount"], escape(tx["reason"])
        if tx["status"] == "pending_admin_approval":
            await self.archive(["штраф", "согласование"], f"🧾 ЗАЯВКА НА ШТРАФ {finance.staff_text(tx)} — {who(user)}\n"
                               f"Причина: {reason}\nТренер: {who(actor)}", user, tx["media_file_id"])
            await self.fine_requested(tx, actor)
            return
        if tx["type"] == "fine":
            name = "«Яндекс Плюс»" if tx.get("product") == "plus" else "«Алису»"
            what = ("" if not tx.get("product") else
                    f" за {name}{' #' + str(tx['alice_task_id']) if tx.get('alice_task_id') else ''}")
            await self.send(user["telegram_id"], f"💸 Вам назначен штраф{what}: {finance.units_text(tx)}.\nПричина: {reason}")
            tags = (["штраф", "плюс" if tx.get("product") == "plus" else "алиса"] if tx.get("product") else ["штраф"])
            line = f"💸 ШТРАФ{what.upper()} {finance.staff_text(tx)}"
        elif tx["type"] == "bonus":
            await self.send(user["telegram_id"], f"🎁 Вам начислен бонус {amount} ₽.\nЗа что: {reason}")
            tags, line = ["бонус"], f"🎁 БОНУС {amount} ₽"
        else:
            await self.send(user["telegram_id"], f"➖ Вычет {amount} ₽ из выплаты.\nПричина: {reason}")
            tags, line = ["вычет"], f"➖ ВЫЧЕТ {amount} ₽"
        role = perms.ROLE_TITLES[perms.role_of(actor)].lower()
        await self.archive(tags, f"{line} — {who(user)}\nПричина: {reason}\nНачислил: {who(actor)} ({role})",
                           user, tx["media_file_id"])

    async def tx_decided(self, tx: dict, actor: dict) -> None:
        from . import violations

        user = svc.get_user(self.conn, tx["user_id"])
        v = violations.by_tx(self.conn, tx["id"]) if tx["source"] == "attendance" else None
        if v and tx["status"] == "active":
            # 18.12: the requester's account may have been deleted while the fine waited for the owner
            trainer = svc.get_user(self.conn, v["resolution_admin_id"]) if v["resolution_admin_id"] else None
            await self._violation_out(v, tx, trainer, approver=actor)
            if trainer:
                await self.send(trainer["telegram_id"], f"Заявка на штраф {finance.staff_text(tx)} за пропуск графика "
                                f"({who(user)}): одобрена.")
            return
        trainer = svc.get_user_by_tg(self.conn, tx["created_by"])
        comment = f"\nКомментарий: {escape(tx['decision_comment'])}" if tx["decision_comment"] else ""
        if tx["status"] == "active":
            units = finance.units_text(tx)
            await self.send(user["telegram_id"], f"💸 Вам назначен штраф{': ' + units if units else ''}.\nПричина: {escape(tx['reason'])}")
            verdict, tags = "✅ ОДОБРЕН", ["штраф"]
        else:
            verdict, tags = "❌ ОТКЛОНЁН", ["штраф", "отклонён"]  # the employee is not told (ТЗ 5.3)
        if tx["source"] == "attendance" and tx["status"] == "rejected":
            comment += "\nНарушение графика снова ждёт решения в «Дисциплине»."
        if trainer:
            await self.send(trainer["telegram_id"], f"Заявка на штраф {finance.staff_text(tx)} ({who(user)}): "
                            f"{'одобрена' if tx['status'] == 'active' else 'отклонена'}.{comment}")
        await self.archive(tags, f"{verdict} ШТРАФ {finance.staff_text(tx)} — {who(user)}\nПричина: {escape(tx['reason'])}"
                           f"{comment}\nРешил: {who(actor)}", user)

    async def tx_forgiven(self, tx: dict, actor: dict, was: str, reason: str | None) -> None:
        user = svc.get_user(self.conn, tx["user_id"])
        amount = f" {finance.staff_text(tx)}" if tx["amount"] else ""
        units = finance.units_text(tx)
        why = f"\nПричина: {escape(reason)}" if reason else ""
        if was != "pending_admin_approval":  # a request nobody approved was never shown to the employee
            await self.send(user["telegram_id"], f"🤝 Штраф{' (' + units + ')' if units else ''} прощён.{why}")
        role = perms.ROLE_TITLES[perms.role_of(actor)].lower()
        await self.archive(["штраф", "прощён"], f"🤝 ШТРАФ{amount} ПРОЩЁН — {who(user)}\nБыло: {escape(tx['reason'])}"
                           f"{why}\nПростил: {who(actor)} ({role})", user)
        creator = svc.get_user_by_tg(self.conn, tx["created_by"]) if tx["created_by"] else None
        if creator and creator["telegram_id"] != actor["telegram_id"] and perms.is_staff(creator):
            await self.send(creator["telegram_id"], f"🤝 Ваш штраф{amount} ({who(user)}) простил {who(actor)}.{why}")

    async def tx_cancelled(self, tx: dict, actor: dict, was: str) -> None:
        user = svc.get_user(self.conn, tx["user_id"])
        title = finance.TYPE_TITLES[tx["type"]]
        amount = f" {finance.staff_text(tx)}" if tx["amount"] else ""
        mine = f" ({finance.units_text(tx)})" if tx["type"] == "fine" and tx.get("pieces") else "" if tx["type"] == "fine" else amount
        if was != "pending_admin_approval":
            await self.send(user["telegram_id"], f"↩️ {title}{mine} аннулирован.\nПричина: {escape(tx['decision_comment'] or '')}")
        await self.archive(["аннулирование", {"fine": "штраф", "bonus": "бонус"}.get(tx["type"], "вычет")],
                           f"↩️ АННУЛИРОВАН {title.upper()}{amount} — {who(user)}\nБыло: {escape(tx['reason'])}\n"
                           f"Причина: {escape(tx['decision_comment'] or '')}\nАннулировал: {who(actor)}", user)

    async def lazy_converted(self, user: dict, pool_units: int, fine_units: int) -> None:
        """25.12 (ТЗ «Пешеходы» №7): копилка налога на лень конвертирована в штрафные единицы — сотруднику
        только штуки, без рублей (как у других штрафов, ТЗ 27.10 §19)."""
        units = finance.units_text({"type": "fine", "pieces": fine_units})
        await self.send(user["telegram_id"],
                        f"🔁 Копилка налога на лень ({pool_units} шт.) конвертирована в штрафные единицы: {units}.\n"
                        "Эти единицы гасятся как обычный штраф.")
        await self.archive(["штраф", "конвертация"],
                           f"🔁 КОНВЕРТАЦИЯ КОПИЛКИ НАЛОГА НА ЛЕНЬ — {who(user)}\n"
                           f"Было в копилке: {pool_units} шт. → стало {finance.units_text({'type': 'fine', 'pieces': fine_units})}",
                           user)

    # ------------------------------------------------------------ schedule violations (ТЗ 12.4)

    async def send_album(self, chat_id: int, files: list[str]) -> int:
        """Proof photos after a message: one photo, or an album of up to 10. Local dev files are skipped."""
        real = [f for f in files if not f.startswith("local:")]
        if self.muted(chat_id):
            return 0
        if not real or self.bot is None:
            if files:
                log.info("[album → %s] %d file(s)", chat_id, len(files))
            return 0
        try:
            if len(real) == 1:
                await self._retry(lambda: self.bot.send_photo(chat_id, real[0]))
            else:
                await self._retry(lambda: self.bot.send_media_group(chat_id, [InputMediaPhoto(media=f) for f in real[:10]]))
            return len(real)
        except Exception as exc:
            log.warning("album to %s failed: %s", chat_id, exc)
            return 0

    async def mark_reminders(self, people: list[dict], day: date, deadline: str) -> int:
        """«Отметь график на завтра» to those with «Работаю» who have neither a shift nor a day off."""
        text = (f"🗓 <b>Отметь график на завтра</b> ({ddmm_wd(day)}) до {deadline}: выход или выходной.\n"
                "Если не отметить, будет нарушение графика.")
        sent = 0
        for u in people:
            sent += await self.send(u["telegram_id"], text, _open_schedule())
            await asyncio.sleep(0.05)
        return sent

    async def remind_unmarked(self, people: list[dict], day: date, deadline: dict) -> tuple[list[int], list[dict]]:
        """ТЗ «Яндекс Плюс» §12.3–12.4: a personal reminder from «Смены» → «День» to someone who has neither a shift nor
        a day off on `day`: the date and the deadline by the real rules. One failed delivery never stops the others.
        Returns (ids reached, [{user_id, name, error}])."""
        today = now_local().date()
        which = "на завтра" if day == today + timedelta(days=1) else "на сегодня" if day == today else "на этот день"
        if deadline["passed"]:
            when = ("Срок отметки уже прошёл — отметьтесь как можно скорее. Если не отметиться, может быть начислен "
                    "штраф согласно действующим правилам.")
        else:
            on = "сегодняшнего дня" if deadline["day"] == today.isoformat() else ddmm(date.fromisoformat(deadline["day"]))
            when = (f"Пожалуйста, сделайте это до {deadline['time']} {on}. Если вы не отметитесь в установленный срок, "
                    "может быть начислен штраф согласно действующим правилам.")
        text = (f"🗓 <b>Напоминаем:</b> необходимо указать рабочую смену или отметить выходной {which} ({ddmm_wd(day)}).\n\n"
                f"{when}\n\nОткройте раздел «График» и выберите рабочую смену или выходной.")
        reached, failed = [], []
        for u in people:
            try:
                ok = await self.send(u["telegram_id"], text, _open_schedule())
            except Exception as exc:  # noqa: BLE001 — one person's failure is reported, the rest still get it
                ok, error = False, str(exc)[:120]
            else:
                error = None if ok else "Telegram не доставил: человек не запускал бота или заблокировал его"
            if ok:
                reached.append(u["id"])
            else:
                failed.append({"user_id": u["id"], "name": svc.full_name(u), "error": error})
            await asyncio.sleep(0.03)
        return reached, failed

    async def violations_found(self, created: list[dict]) -> None:
        """Monday check: managers learn who fell below the norm; each decides in «Дисциплина»."""
        from . import networks, violations

        if not created:
            return
        v0 = created[0]
        users = {v["id"]: svc.get_user(self.conn, v["user_id"]) for v in created}

        unmarked = v0.get("kind") == "unmarked"

        def body(items: list[dict]) -> str:
            lines = [f"📋 <b>Нарушения графика</b> — {violations.period(v0)}",
                     (f"Не отметили график на этот день: {len(items)}. Нужно решение по каждому: штраф или простить."
                      if unmarked else
                      f"Не выполнили норму выходов: {len(items)}. Нужно решение по каждому: штраф или оправдание."), ""]
            lines += [f"• {escape(svc.full_name(users[v['id']]))}" + ("" if unmarked else f": {v['actual_days']} из {v['required_days']}")
                      for v in items]
            lines += ["", "Раздел «Дисциплина» в приложении."]
            return "\n".join(lines)[:3900]

        markup = _open_admin()
        await self.to_admins(body(created), markup)
        admins = set(svc.admin_telegram_ids(self.conn))
        by_trainer: dict[int, tuple[dict, list[dict]]] = {}
        for v in created:
            trainer = networks.trainer_of(self.conn, users[v["id"]])
            if trainer and trainer["telegram_id"] not in admins:
                by_trainer.setdefault(trainer["id"], (trainer, []))[1].append(v)
        for trainer, items in by_trainer.values():
            await self.send(trainer["telegram_id"], body(items), markup)

    async def _violation_out(self, v: dict, tx: dict | None, resolver: dict, approver: dict | None = None) -> None:
        """The employee's message and the archive copy, each followed by the proof photos."""
        from . import violations

        user = svc.get_user(self.conn, v["user_id"])
        files = violations.media_ids(v)
        if await self.send(user["telegram_id"], violation_text(v, user, tx, resolver)):
            await self.send_album(user["telegram_id"], files)
        tags = ["нарушение", "штраф" if v["status"] == "penalized" else "оправдание"]
        if await self.archive(tags, violation_archive_text(v, user, resolver, tx, approver), user):
            await self.send_album(int(app_settings.get_raw(self.conn, "archive_chat_id")), files)

    async def violation_resolved(self, v: dict, tx: dict | None, actor: dict) -> None:
        if v["status"] == "penalized" and tx and tx["status"] == "pending_admin_approval":
            # a trainer's fine: owners approve it first; the employee hears about it only then (ТЗ 5.3)
            user = svc.get_user(self.conn, v["user_id"])
            await self.archive(["нарушение", "штраф", "согласование"],
                               f"🧾 ЗАЯВКА НА ШТРАФ ЗА ПРОПУСК ГРАФИКА {finance.staff_text(tx)} — {name_handle(user)}\n"
                               f"Норма выходов: {v['actual_days']}/{v['required_days']}\n"
                               f"Причина: {escape(tx['reason'])}\nТренер: {name_handle(actor)}", user, tx["media_file_id"])
            await self.fine_requested(tx, actor)
            return
        await self._violation_out(v, tx, actor)

    async def fines_paid(self, user_id: int, rows: list[dict], actor: dict) -> None:
        user = svc.get_user(self.conn, user_id)
        total = sum(r["amount"] for r in rows)
        await self.send(user["telegram_id"], f"✅ Штрафы погашены: {len(rows)}. Долга по штрафам нет.")
        await self.archive(["погашение", "штраф"], f"✅ ПОГАШЕНО {total} ₽ ({len(rows)} шт.) — {who(user)}\n"
                           f"Погасил: {who(actor)}", user)

    # ------------------------------------------------------------ payouts (ТЗ модуль 10)

    async def payout_committed(self, batch: dict, actor: dict) -> None:
        from . import export, payouts

        period = f"{batch['period_from'][8:10]}.{batch['period_from'][5:7]}–{batch['period_to'][8:10]}.{batch['period_to'][5:7]}"
        lines = [f"💸 <b>ВЕДОМОСТЬ ЗАФИКСИРОВАНА: {escape(batch['title'])}</b>", f"Период {period}, итого {batch['total']} ₽",
                 f"Зафиксировал: {who(actor)}", "", "<b>📂 ДОКУМЕНТЫ ОСНОВАНИЯ:</b>",
                 f"1️⃣ Подтверждение перевода денег: {len(batch['proof_media'])} файл(ов)",
                 f"2️⃣ Документы по вычетам: {len(batch['deduction_media'])} файл(ов)", "", "<b>ДЕТАЛИЗАЦИЯ ПО СОТРУДНИКАМ:</b>"]
        for it in batch["items"]:
            parts = []
            if it.get("entered_units"):  # 18.11: «свои 10 шт.» / «свои 5 шт. + команда 150 шт.»
                mine = f"свои {it['entered_units']:g} шт."
                if it["team_volume"]:
                    mine += f" + команда {it['team_volume']:g} шт."
                parts.append(mine)
            parts.append(f"База {it['base']}")
            if it["bonuses"]:
                parts.append(f"Бонус +{it['bonuses']}")
            if it["fines"]:
                parts.append(f"Штраф -{it['fines']}")
            if it["deductions"]:
                parts.append(f"<b>Вычет -{it['deductions']}</b>")
            debt = f" (долг остаётся {it['carried_debt']} ₽)" if it["carried_debt"] else ""
            lines.append(f"• {escape(it['name'])}: {' | '.join(parts)} | <b>Итого {it['total']} ₽</b>{debt}")
        sm = batch.get("summary")
        if sm and sm.get("revenue_per_piece"):
            lines += ["", "<b>ВЛАДЕЛЕЦ:</b>",
                      f"Выручка: {sm['pieces']} шт. × {sm['revenue_per_piece']} ₽ = {sm['revenue']} ₽",
                      f"Выплачено людям: {sm['paid']} ₽ (за штуки {sm['pieces_pay']}, тренерские {sm['commission']}, "
                      f"бонусы {sm['bonuses']}, удержано {sm['withheld']})",
                      f"<b>Заработок владельца: {sm['owner']} ₽</b>"]
        await self.archive(["выплата"], "\n".join(lines)[:3900])
        chat = app_settings.get_raw(self.conn, "archive_chat_id")
        if chat:
            for i, fid in enumerate(batch["proof_media"]):
                await self._photo_or_text(int(chat), fid, f"#выплата 1️⃣ Подтверждение перевода — {escape(batch['title'])} ({i + 1})")
            for i, fid in enumerate(batch["deduction_media"]):
                await self._photo_or_text(int(chat), fid, f"#выплата #вычет 2️⃣ Документы по вычетам — {escape(batch['title'])} ({i + 1})")
        await self.send_document(actor["telegram_id"], export.payout_xlsx(batch), f"vyplata_{batch['id']}.xlsx",
                                 f"Реестр выплаты «{escape(batch['title'])}»")
        # 18.11: plain text, every field on its own line — a long tap copies just the phone or just the amount
        await self.send(actor["telegram_id"], escape(payouts.bank_text(batch)))
        # 12.12: подробный расчёт по каждому — только в архив (просьба владельца: в личку не слать)
        for chunk in payouts.payout_math(batch):
            await self.archive(["выплата", "расчёт"], chunk)
        # 12.12 (ТЗ владельца): персональный отчёт — редактируемый шаблон «payout_paid»; команда тренера и
        # инструктора собирается из строк этой же выплаты, поэтому отчёт один на всех
        report = payouts.PayoutReport(self.conn, batch["rates"], batch["items"])
        for it in batch["items"]:
            user = svc.get_user(self.conn, it["user_id"])
            # 12.12: стажёру уведомление о выплате не уходит — его штуки идут в зачёт стажировки
            if it["total"] > 0 and not it.get("internship_units"):
                await self.send(user["telegram_id"], report.text(it, period))

    # ------------------------------------------------------------ goals (ТЗ модуль 5)

    async def goal_created(self, goal: dict) -> int:
        from . import goals

        period = f"{goal['date_from'][8:10]}.{goal['date_from'][5:7]}–{goal['date_to'][8:10]}.{goal['date_to'][5:7]}"
        # ТЗ №18: the reports already approved inside the period count from the start
        pool = [u for u in svc.list_users(self.conn) if goals.eligible(self.conn, goal, u)]
        reports, pieces = goals.counted_so_far(self.conn, goal, [u["id"] for u in pool])
        creator = svc.get_user_by_tg(self.conn, goal["created_by"])
        kind = {"personal": "личная", "team": "командная", "network": "сетевая", "group": "для группы",
                "point": f"точки «{goal['location']}» на день"}[goal["kind"]]
        await self.archive(["цель"], (
            f"🎯 <b>ЦЕЛЬ СОЗДАНА: {escape(goal['title'])}</b>\nТип: {kind}, норма {goal['target']} шт., период {period}\n"
            f"Принятых отчётов за период уже: {reports} ({pieces} шт.) — учитываются автоматически"
            + (f"\nСоздал: {who(creator)}" if creator else "")))
        if goal["kind"] == "point":
            every = "каждый день" if goal["date_to"] == goals.FOREVER else period
            text = (f"🎯 <b>Цель точки «{escape(goal['location'])}»: {escape(goal['title'])}</b>\n"
                    f"Общая норма на день: {goal['target']} шт., {every}. Считается всё, что сделали на точке за день; "
                    f"день начинается в {goal['reset_time']}.")
        else:
            text = (f"🎯 <b>Новая цель: {escape(goal['title'])}</b>\n"
                    f"{'Норма' if goal['mode'] == 'each' or goal['kind'] == 'personal' else 'Общая норма'}: {goal['target']} шт., {period}")
        if goal["description"]:
            text += f"\n{escape(goal['description'])}"
        if goal["prize"] or goal["prize_type"]:
            text += f"\n🏆 Приз: {escape(prize_line(goal))}"
        if goal["kind"] == "personal":
            user = svc.get_user(self.conn, goal["user_id"])
            _, mine = goals.counted_so_far(self.conn, goal, [user["id"]])
            already = f"\nУже учтены ваши принятые отчёты с начала периода: {mine} шт." if mine else ""
            return await self._photo_or_text(user["telegram_id"], goal["prize_photo"],
                                             text + "\n\nПрогресс считается по принятым отчётам." + already)
        # «Участвую» — for team and network goals; a group and a point's people take part by themselves
        join = (InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🙋 Участвую", callback_data=f"goal:{goal['id']}")]])
                if goal["kind"] in ("team", "network") else None)
        sent = 0
        for user in svc.list_users(self.conn):
            # «Не работаю» — no announcements for active staff (ТЗ 28.10 §9, В27)
            if (user["account_state"] == "active" and user["work_status"] == "working"
                    and not user["hidden_at"] and goals.eligible(self.conn, goal, user)):
                sent += await self._photo_or_text(user["telegram_id"], goal["prize_photo"], text, join)
                await asyncio.sleep(0.05)
        return sent

    async def goals_completed(self, done: list) -> None:
        for goal, people in done:
            for p in people:
                await self.send(p["telegram_id"], (
                    f"✅ Цель точки «{escape(goal['location'])}» на сегодня выполнена: <b>{escape(goal['title'])}</b>! "
                    f"Вместе сделали {goal['target']} шт. и больше." if goal["kind"] == "point" else
                    f"✅ Цель выполнена: <b>{escape(goal['title'])}</b>! Норма {goal['target']} шт."))
            creator = svc.get_user_by_tg(self.conn, goal["created_by"])
            if creator:
                names = ", ".join(escape(svc.full_name(p)) for p in people)
                await self.send(creator["telegram_id"], f"🎯 Цель «{escape(goal['title'])}» выполнена: {names}")

    async def goal_updated(self, update) -> int:
        """ТЗ №20: a critical change, the editor chose «уведомить» — every participant learns what changed."""
        from . import goals

        goal = update.goal
        text = (f"⚠️ <b>Важное обновление по цели «{escape(goal['title'])}»</b>: изменены условия или сроки. "
                f"Проверьте детали.\n" + "\n".join(change_lines(update.old, goal, update.critical)))
        sent = 0
        for p in goals.participants(self.conn, goal["id"]):
            sent += await self.send(p["telegram_id"], text, self._event_markup())
            await asyncio.sleep(0.05)
        return sent

    async def goal_revoked(self, goal: dict, people: list[dict]) -> None:
        from . import goals

        for p in people:
            _, mine = goals.counted_so_far(self.conn, goal, [p["user_id"]])
            total = goals.view(self.conn, goal)["total"] if goal["mode"] == "shared" else mine
            await self.send(p["telegram_id"],
                            f"📈 Норму цели «{escape(goal['title'])}» подняли до {goal['target']} шт. "
                            f"Отметка «выполнено» снята — до цели осталось {max(0, goal['target'] - total)} шт.")

    async def goal_annulled(self, goal: dict, user_id: int, actor: dict) -> None:
        user = svc.get_user(self.conn, user_id)
        reason = self.conn.execute("SELECT annul_reason FROM goal_participants WHERE goal_id = ? AND user_id = ?",
                                   (goal["id"], user_id)).fetchone()[0]
        await self.send(user["telegram_id"], f"🚫 Ваш результат в цели «{escape(goal['title'])}» аннулирован.\n"
                                             f"Причина: {escape(reason or '')}")
        await self.archive(["цель", "аннулирование"], (
            f"🚫 <b>РЕЗУЛЬТАТ В ЦЕЛИ АННУЛИРОВАН</b>\nЦель: {escape(goal['title'])}\nСотрудник: {who(user)}\n"
            f"Причина: {escape(reason or '')}\nРешение: {who(actor)}"))

    # ------------------------------------------------------------ live events (ТЗ модуль 7)

    def _event_markup(self) -> InlineKeyboardMarkup | None:
        if not settings.webapp_url.startswith("https://"):
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏁 Открыть событие",
                                                                           web_app=WebAppInfo(url=settings.webapp_url))]])

    def _event_open_markup(self, event: dict, text: str = "🏁 Открыть событие") -> InlineKeyboardMarkup | None:
        """10.12: the button opens this very event in the app (`?open=event&id=…`) — the wheel of fortune is watched
        here, all screens at once."""
        if not settings.webapp_url.startswith("https://"):
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=text, web_app=WebAppInfo(url=app_link(open="event", id=event["id"])))]])

    async def _event_note(self, event: dict, people: list[dict], text: str,
                          button: str = "🏁 Открыть событие") -> int:
        """A message about the event to the given people, each once, with the button opening it."""
        sent = 0
        markup = self._event_open_markup(event, button)
        for user in dict.fromkeys(u["telegram_id"] for u in people):
            sent += await self.send(user, text, markup)
            await asyncio.sleep(0.05)
        return sent

    async def event_created(self, event: dict) -> int:
        from . import events

        text = (f"🏁 <b>Событие: {escape(event['title'])}</b>\n{escape(events.rule(event))}\n"
                f"👑 {escape(events.how_to_win(event))}\n"
                f"⏱ {_shown('starts_at', event['starts_at'])} – {_shown('ends_at', event['ends_at'])}")
        if event["prize"] or event["prize_type"]:
            text += f"\n🏆 Приз: {escape(prize_line(event))}"
        if event.get("audience"):
            text += "\n👥 Событие для выбранного круга — вы в числе участников"
        text += "\nУчастие начинается само со стартом события — результаты отправляйте в приложении."
        if event["description_html"] or event["description"]:
            text += "\n\n" + (event["description_html"] or escape(event["description"]))
        sent = 0
        for user in svc.list_users(self.conn):
            if user["work_status"] == "working" and events.eligible(event, user, self.conn):
                # the prize photo or video carries the text (or goes first when the text is too long for a caption)
                sent += await self._deliver(user["telegram_id"], text, event["prize_photo"], self._event_open_markup(event),
                                            event["prize_media_kind"]) is not None
                await asyncio.sleep(0.05)
        return sent

    async def event_entry(self, entry: dict) -> None:
        from . import events, reports

        event = events.get(self.conn, entry["event_id"])
        user = svc.get_user(self.conn, entry["user_id"])
        caption = self._entry_caption(event, user, entry)
        if settings.webapp_url.startswith("https://"):
            # 30.10: the decision is taken in the Mini App (Админ → События), not in a dialog with the bot
            caption += "\nПодтвердить или отклонить — в приложении."
            markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="🏁 Проверить в приложении", web_app=WebAppInfo(url=app_link(open="events", entry=entry["id"])))]])
        else:  # no HTTPS Mini App (local run): the old buttons in the chat
            markup = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"ev:ok:{entry['id']}"),
                InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ev:no:{entry['id']}")]])
        photo = entry["photo_file_id"] if entry["photo_file_id"] and not entry["photo_file_id"].startswith("local:") else None
        for chat in reports.reviewers(self.conn, user):
            message_id = await self._deliver(chat, caption, photo, markup)
            if message_id is not None:  # remembered, so every reviewer's card shows the decision later
                self.conn.execute("INSERT INTO event_entry_messages (entry_id, chat_id, message_id, photo) VALUES (?, ?, ?, ?)",
                                  (entry["id"], chat, message_id, int(photo is not None)))

    @staticmethod
    def _entry_caption(event: dict, user: dict, entry: dict) -> str:
        return (f"🏁 <b>Заявка в событии «{escape(event['title'])}»</b>\n{who(user)}: <b>{entry['value']} шт.</b>"
                f" (попытка {entry['attempt']})")

    async def _mark_entry_cards(self, entry: dict, event: dict, actor: dict) -> None:
        """Every reviewer's card of this entry becomes «✅ Подтверждено — кто» without the button (no «Уже решено» surprises)."""
        from . import events

        if self.bot is None:
            return
        user = svc.get_user(self.conn, entry["user_id"])
        text = (self._entry_caption(event, user, entry)
                + f"\n\n<b>{events.decision(entry)}</b> — {escape(svc.full_name(actor))}")
        if entry["status"] == "rejected" and entry["reason"]:
            text += f"\nПричина: {escape(entry['reason'])}"
        rows = self.conn.execute("SELECT chat_id, message_id, photo FROM event_entry_messages WHERE entry_id = ?",
                                 (entry["id"],)).fetchall()
        for chat, message_id, photo in rows:
            try:
                if photo:
                    await self._retry(lambda: self.bot.edit_message_caption(
                        chat_id=chat, message_id=message_id, caption=text[:1024], parse_mode="HTML", reply_markup=None))
                else:
                    await self._retry(lambda: self.bot.edit_message_text(
                        text, chat_id=chat, message_id=message_id, parse_mode="HTML", reply_markup=None,
                        disable_web_page_preview=True))
            except Exception:
                log.debug("could not mark the event entry card", exc_info=True)

    async def event_reviewed(self, result, actor: dict) -> None:
        from . import events

        entry, event = result.entry, result.event
        await self._mark_entry_cards(entry, event, actor)
        user = svc.get_user(self.conn, entry["user_id"])
        if entry["status"] == "confirmed":
            # 10.12: in the wheel of fortune a confirmed result means a place in the wheel
            text = (f"🎡 Вы в колесе удачи события «{escape(event['title'])}»! Дождитесь розыгрыша."
                    if event["mode"] == "raffle"
                    else f"👑 Вы среди победителей события «{escape(event['title'])}»!" if event["mode"] == "first_to_reach"
                    else f"✅ Засчитано {entry['value']} шт. в событии «{escape(event['title'])}».")
        else:
            left = events.view(self.conn, event, user)["my"]["attempts_left"]
            text = (f"❌ Заявка в событии «{escape(event['title'])}» отклонена.\nПричина: {escape(entry['reason'] or '')}\n"
                    + (f"Осталось попыток: {left}. Исправьте и отправьте снова." if left else "Попытки закончились."))
        await self.send(user["telegram_id"], text, self._event_open_markup(event))
        if result.finished:
            await self.event_finished(event)

    def _event_people(self, event: dict) -> list[int]:
        """Everyone who may take part, plus those already on the board — each once."""
        from . import events

        on_board = {r["user_id"] for r in events.leaderboard(self.conn, event)}
        chats = [u["telegram_id"] for u in svc.list_users(self.conn) if u["id"] in on_board or events.eligible(event, u, self.conn)]
        return list(dict.fromkeys(chats))

    async def event_updated(self, update) -> int:
        """ТЗ №20: a critical change confirmed with «уведомить»."""
        event = update.event
        head = (f"🔄 <b>Событие «{escape(event['title'])}» перезапущено</b>" if update.restarted
                else f"⚠️ <b>Важное обновление по событию «{escape(event['title'])}»</b>: изменены условия или сроки. "
                     f"Проверьте детали.")
        text = head + "\n" + "\n".join(change_lines(update.old, event, update.critical))
        sent = 0
        for chat in self._event_people(event):
            sent += await self.send(chat, text, self._event_open_markup(event))
            await asyncio.sleep(0.05)
        return sent

    async def entry_annulled(self, result, actor: dict) -> None:
        entry, event = result.entry, result.event
        user = svc.get_user(self.conn, entry["user_id"])
        text = (f"↩️ Ваш результат в событии «{escape(event['title'])}» ({entry['value']} шт.) отменён.\n"
                f"Причина: {escape(entry['reason'] or '')}")
        if event["status"] == "active":
            text += "\nПопытка не сгорела — можно отправить заявку снова."
        await self.send(user["telegram_id"], text, self._event_open_markup(event))
        await self.archive(["событие", "аннулирование"], (
            f"↩️ <b>РЕЗУЛЬТАТ В СОБЫТИИ ОТМЕНЁН</b>\nСобытие: {escape(event['title'])}\nСотрудник: {who(user)}, "
            f"{entry['value']} шт.\nПричина: {escape(entry['reason'] or '')}\nРешение: {who(actor)}"))

    async def event_finished(self, event: dict) -> None:
        from . import events

        board = events.leaderboard(self.conn, event)
        winners = [r for r in board if r["winner"]]
        lines = [f"🏁 <b>Событие «{escape(event['title'])}» завершено</b>"]
        markup = None
        if event["mode"] == "raffle":
            # 10.12: the wheel's winner isn't known yet — it is drawn after the entries close, people are called up
            wheel = events.wheel_ids(self.conn, event)
            lines.append(f"Приём заявок закрыт. В колесе удачи: {employees(len(wheel))} — о розыгрыше пришлём сообщение отдельно."
                         if wheel else "Приём заявок закрыт. До порога никто не дошёл — розыгрыша не будет.")
            markup = self._event_open_markup(event)
        elif winners:
            lines.append("👑 Победители: " + ", ".join(f"{escape(r['name'])} ({r['confirmed']} шт.)" for r in winners))
        else:
            lines.append("Победителей нет.")
        if event["prize"] or event["prize_type"]:
            lines.append(f"🏆 Приз: {escape(prize_line(event))}")
        text = "\n".join(lines)
        on_board = {r["user_id"] for r in board}
        chats = [u["telegram_id"] for u in svc.list_users(self.conn) if u["id"] in on_board or events.eligible(event, u, self.conn)]
        chats.append(event["created_by"])
        for chat in dict.fromkeys(chats):  # each person once, even the creator who is also a participant
            await self.send(chat, text, markup)
            await asyncio.sleep(0.05)

    # ------------------------------------------------------------ events: reminders and the wheel (10.12)

    async def event_start_soon(self, event: dict) -> int:
        """«Сегодня в 14:00 стартует…» — half an hour before the start, to everyone who takes part."""
        from . import events

        text = (f"🏁 <b>Сегодня в {event['starts_at'][11:16]} стартует «{escape(event['title'])}»</b>\n"
                f"{escape(events.rule(event))}")
        if event["prize"] or event["prize_type"]:
            text += f"\n🏆 Приз: {escape(prize_line(event))}"
        return await self._event_note(event, events.joiners(self.conn, event), text)

    async def event_ends_soon(self, event: dict, people: list[dict], now: datetime | None = None) -> int:
        """«Осталось 15 минут» — to the participants who have no result yet (somebody who joined late gets the
        true number of minutes that are left)."""
        from . import events

        now = now or now_local()
        left = max(1, ceil((events._dt(event["ends_at"]) - now).total_seconds() / 60))
        text = (f"⏱ <b>Осталось {left}\u00a0{events._plural(left, 'минута', 'минуты', 'минут')}</b> — "
                f"в событии «{escape(event['title'])}» у вас ещё нет результата.\n{escape(events.how_to_win(event))}")
        return await self._event_note(event, people, text, "🏁 Отправить результат")

    async def event_raffle_invite(self, event: dict, people: list[dict]) -> int:
        """«Позвать на розыгрыш»: the people in the wheel are called to the app — the wheel turns on every screen
        at once, and a latecomer sees the turn too."""
        text = (f"🎡 <b>Розыгрыш прямо сейчас</b>\nСобытие «{escape(event['title'])}»: вы в колесе удачи.\n"
                "Заходите — колесо крутится в приложении у всех одновременно.")
        return await self._event_note(event, people, text, "🎡 Смотреть розыгрыш")

    async def event_raffle_won(self, event: dict, spin: dict, wait: float = 0) -> None:
        """The wheel has chosen: the winner is told personally, a line goes to the archive group. `wait` — how many
        seconds the wheel is still turning on the screens: nobody learns of the win before it stops."""
        if wait > 0:
            await asyncio.sleep(min(wait, 30))
        user = svc.get_user(self.conn, spin["winner_id"])
        if user is None:
            return
        text = (f"🎉 <b>Колесо удачи выбрало вас!</b>\nСобытие «{escape(event['title'])}» — вы победитель розыгрыша.")
        if event["prize"] or event["prize_type"]:
            text += f"\n🏆 Приз: {escape(prize_line(event))}"
        await self.send(user["telegram_id"], text, self._event_open_markup(event))
        await self.archive(["событие", "розыгрыш"], (
            f"🎡 <b>КОЛЕСО УДАЧИ</b>\nСобытие: {escape(event['title'])}\nПобедитель: {who(user)}\n"
            f"Прокрут №{spin['spin']}" + ("" if spin["spun_by"] else " — по таймеру")))

    # ------------------------------------------------------------ duels (10.12)

    def _duel_terms(self, duel: dict) -> str:
        """The conditions every message about a duel carries: the rule, how to win, the time, the stake."""
        from . import duels

        return (f"{escape(duels.rule(self.conn, duel))}\n⚔️ {escape(duels.how_to_win(self.conn, duel))}\n"
                f"⏱ {_shown('starts_at', duel['starts_at'])} – {_shown('ends_at', duel['ends_at'])}\n"
                f"🎯 Ставка: {escape(duels.stake_line(duel))}")

    def _duel_markup(self, duel: dict, text: str = "⚔️ Открыть дуэль") -> InlineKeyboardMarkup | None:
        """The button opens this very duel in the app (`?open=duel&id=…`): the answer and the result are given here."""
        if not settings.webapp_url.startswith("https://"):
            return None
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=text, web_app=WebAppInfo(url=app_link(open="duel", id=duel["id"])))]])

    def _duel_people(self, duel: dict) -> list[dict]:
        """Both rivals and the arranger — each once."""
        from . import duels

        people = [svc.get_user(self.conn, i) for i in (duel["user_a"], duel["user_b"])]
        people.append(svc.get_user_by_tg(self.conn, duel["created_by"]))
        out, seen = [], set()
        for user in people:
            if user is not None and user["telegram_id"] not in seen:
                seen.add(user["telegram_id"])
                out.append(user)
        return out

    async def duel_created(self, duel: dict) -> int:
        """The challenge to both rivals: against whom, the terms, the stake — and until when to answer."""
        from . import duels

        sent = 0
        for user_id in (duel["user_a"], duel["user_b"]):
            user = svc.get_user(self.conn, user_id)
            other = svc.get_user(self.conn, duels.rival_of(duel, user_id))
            if user is None or other is None:
                continue
            text = (f"⚔️ <b>Вас вызывают на дуэль «{escape(duel['title'])}»</b>\n"
                    f"Против: {escape(svc.short_name(other))}\n{self._duel_terms(duel)}\n"
                    f"Ответьте до {_shown('starts_at', duel['accept_until'])} — без ответа дуэль не состоится.")
            if duel["description_html"] or duel["description"]:
                text += "\n\n" + (duel["description_html"] or escape(duel["description"]))
            sent += await self._deliver(user["telegram_id"], text, duel["photo_file_id"],
                                        self._duel_markup(duel, "⚔️ Ответить на вызов")) is not None
            await asyncio.sleep(0.05)
        return sent

    async def duel_answered(self, duel: dict, user: dict, refused: bool) -> None:
        """The arranger learns of the answer; a refusal is told to the other rival too — the duel is off. When
        both have said yes, both are told the duel is on."""
        from . import duels

        title, name = escape(duel["title"]), escape(svc.full_name(user))
        other = svc.get_user(self.conn, duels.rival_of(duel, user["id"]))
        maker = svc.get_user_by_tg(self.conn, duel["created_by"])
        if refused:
            text = f"❌ Дуэль «{title}» не состоится: {name} — отказ."
            for chat in dict.fromkeys(u["telegram_id"] for u in (maker, other) if u is not None):
                await self.send(chat, text)
            return
        if maker is not None and maker["telegram_id"] != user["telegram_id"]:
            left = f" Ждём ответа: {escape(svc.full_name(other))}." if duel["status"] != "active" and other else ""
            await self.send(maker["telegram_id"], f"✅ Дуэль «{title}»: {name} — согласие.{left}")
        if duel["status"] == "active":
            await self.duel_started(duel)

    async def duel_started(self, duel: dict) -> int:
        """Both said yes: the duel is on — from now, or from the start time."""
        from . import duels

        runs = duels._dt(duel["starts_at"]) <= now_local()
        text = (f"⚔️ <b>Дуэль «{escape(duel['title'])}» действует</b> — вы оба согласны.\n"
                + ("Она уже идёт." if runs else f"Начало: {_shown('starts_at', duel['starts_at'])}.")
                + f"\n{self._duel_terms(duel)}")
        if duel["source"] == duels.ENTRIES:
            text += "\nРезультат сдавайте здесь, в приложении."
        markup = self._duel_markup(duel, "⚔️ Сдать результат" if duel["source"] == duels.ENTRIES else "⚔️ Открыть дуэль")
        sent = 0
        for user_id in (duel["user_a"], duel["user_b"]):
            user = svc.get_user(self.conn, user_id)
            if user is not None:
                sent += await self.send(user["telegram_id"], text, markup)
                await asyncio.sleep(0.05)
        return sent

    async def duel_entry(self, entry: dict) -> None:
        """A result waits for the arranger's check: the screenshot and the button opening «Админ → Дуэли»."""
        from . import duels

        duel, user = duels.get(self.conn, entry["duel_id"]), svc.get_user(self.conn, entry["user_id"])
        maker = svc.get_user_by_tg(self.conn, duel["created_by"]) if duel else None
        if duel is None or user is None or maker is None:
            return
        text = (f"⚔️ <b>Заявка в дуэли «{escape(duel['title'])}»</b>\n{who(user)}: <b>{entry['value']} шт.</b>"
                "\nПодтвердить или отклонить — в приложении.")
        markup = None
        if settings.webapp_url.startswith("https://"):  # 30.10, as with events: the decision is taken in the app
            markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="⚔️ Проверить в приложении", web_app=WebAppInfo(url=app_link(open="duels", id=duel["id"])))]])

        await self._photo_or_text(maker["telegram_id"], entry["photo_file_id"], text, markup)

    async def duel_entry_reviewed(self, result, actor: dict) -> None:
        """The rival learns the decision on their result; a turned down one may be sent again while the duel runs."""
        entry, duel = result.entry, result.duel
        user = svc.get_user(self.conn, entry["user_id"])
        if user is None:
            return
        if entry["status"] == "confirmed":
            text = f"✅ Засчитано {entry['value']} шт. в дуэли «{escape(duel['title'])}»."
        else:
            text = (f"❌ Заявка в дуэли «{escape(duel['title'])}» отклонена.\nПричина: {escape(entry['reason'] or '')}"
                    + ("\nОтправьте результат снова." if duel["status"] == "active" else ""))
        await self.send(user["telegram_id"], text, self._duel_markup(duel))

    async def duel_finished(self, duel: dict, moved: list[dict] | None = None) -> None:
        """The result — to both rivals and the arranger. `moved` — the stake's transactions made just now: they go
        through the usual money notices (to the people, to the archive, a trainer's fine — for approval)."""
        from . import duels

        winner = svc.get_user(self.conn, duel["winner_id"]) if duel["winner_id"] else None
        verdict = (f"👑 Победитель: {escape(svc.full_name(winner))}" if winner is not None
                   else "Ничья — ставка не применяется." if duel["result"] == "draw"
                   else "До цели никто не дошёл — победителя нет.")
        outcome = duels.stake_outcome(self.conn, duel)
        text = f"⚔️ <b>Дуэль «{escape(duel['title'])}» завершена</b>\n{verdict}"
        if outcome:
            text += f"\n🎯 {escape(outcome[0].upper() + outcome[1:])}"
        markup = self._duel_markup(duel)
        for user in self._duel_people(duel):
            await self.send(user["telegram_id"], text, markup)
            await asyncio.sleep(0.05)
        a, b = svc.get_user(self.conn, duel["user_a"]), svc.get_user(self.conn, duel["user_b"])
        await self.archive(["дуэль"], (
            f"⚔️ <b>ДУЭЛЬ «{escape(duel['title'])}» ЗАВЕРШЕНА</b>\n"
            + (f"Победитель: {who(winner)}" if winner is not None else verdict)
            + f"\nСоперники: {who(a) if a else '—'} и {who(b) if b else '—'}"
            + (f"\nСтавка: {escape(outcome)}" if outcome else "")))
        maker = svc.get_user_by_tg(self.conn, duel["created_by"])
        for tx in moved or []:
            await self.tx_created(tx, maker or {"telegram_id": duel["created_by"], "first_name": "", "last_name": ""})

    async def duel_closed(self, duel: dict, what: str, actor: dict | None = None) -> None:
        """A duel that didn't take place: no answer came in time (expired), or it was cancelled — by the arranger,
        or together with its event."""
        title = escape(duel["title"])
        if what == "expired":
            text = f"⌛ Дуэль «{title}» не состоялась — ответа не было до {_shown('starts_at', duel['accept_until'])}."
        else:
            text = f"❌ Дуэль «{title}» отменена."
            if duel["reason"] and not duel["reason"].startswith("Отменил: "):
                text += f"\nПричина: {escape(duel['reason'])}"
        for user in self._duel_people(duel):
            if actor is None or user["telegram_id"] != actor["telegram_id"]:  # who cancelled it knows
                await self.send(user["telegram_id"], text)

    # ------------------------------------------------------------ the day's global actual (ТЗ 3.5)

    async def team_approved(self, shift: dict, report: dict | None = None) -> None:
        user = svc.get_user(self.conn, shift["user_id"])
        await self.send(user["telegram_id"],
                        f"✅ Ваш отчет принят автоматически. Общая цель команды выполнена!\n{shift_place(shift)}")
        await self._archive_report(
            ["отчёт", "общий_факт"],
            f"🟢 АВТОМАТИЧЕСКОЕ ОДОБРЕНИЕ: {who(user)}. Причина: Общий план выполнен\n{shift_place(shift)}\n"
            f"План {shift['volume']}, факт {shift['fact_volume']} шт.", user, report)

    async def global_actual_set(self, day: date, result, actor: dict) -> None:
        from . import digest

        row = result.row
        verdict = "✅ команда выполнила план" if row["met"] else "⚠️ план не выполнен — недоборы на ручной проверке"
        was = f" (было {result.old_value})" if result.old_value is not None else ""
        auto = f"\nПринято автоматически: {len(result.approved)}" if result.approved else ""
        text = (f"📊 Общий факт за {ddmm_wd(day)}: <b>{row['actual']}</b>{was} из плана {row['plan']} шт.\n{verdict}{auto}")
        await self.archive(["общий_факт"], f"{text}\nВвёл: {who(actor)}")
        chats = [c for c in svc.owner_telegram_ids() if c != actor["telegram_id"]]
        await self.staff_notice(chats, digest.text(self.conn, f"{text}\nВвёл: {who(actor)}",
                                                   f"📊 Общий факт за {ddmm_wd(day)}: <b>{row['actual']}</b>{was} из плана "
                                                   f"{row['plan']} шт. — {verdict} (ввёл {who(actor)})"), "fact")
        for shift in result.approved:
            await self.team_approved(shift, reports_latest(self.conn, shift["id"]))

    async def fines_annulled(self, shifts: list[dict], actor: dict) -> None:
        for s in shifts:
            user = svc.get_user(self.conn, s["user_id"])
            amount = s.get("annulled_amount")
            await self.send(user["telegram_id"],
                            f"↩️ Штраф за смену {shift_place(s)} аннулирован: команда справилась с общим планом.")
            await self.archive(["аннулирование", "штраф"],
                               f"↩️ ШТРАФ АННУЛИРОВАН {amount} ₽ — {who(user)}\n{shift_place(s)}\n"
                               f"Причина: команда справилась\nАннулировал: {who(actor)}", user)

    async def global_actual_reminder(self, day: date, morning: bool) -> int:
        plan = day_actual.day_plan(self.conn, day)
        if not plan or day_actual.get(self.conn, day):
            return 0
        when = "вчера" if morning else "сегодня"
        markup = None
        if settings.webapp_url.startswith("https://"):
            markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text="Ввести общий факт", web_app=WebAppInfo(url=settings.webapp_url))]])
        sent = 0
        for chat in svc.owner_telegram_ids():
            sent += await self.send(chat, f"📊 Не введён общий факт за {when}, {ddmm_wd(day)}. План команды {plan} шт.\n"
                                          "Пока его нет, отчёты с недобором ждут, а штрафовать за недобор нельзя.", markup)
        return sent

    async def report_reminder(self, shift: dict, deadline_text: str) -> bool:
        user = svc.get_user(self.conn, shift["user_id"])
        return await self.send(
            user["telegram_id"],
            f"⚠️ Вы не сдали отчёт за смену {shift_place(shift)}.\n"
            f"Напоминаем: за отсутствие отчёта может быть начислен штраф. У вас есть время до {deadline_text}, "
            "чтобы исправить ситуацию.",
            report_keyboard(shift),
        )


def reports_latest(conn, shift_id: int) -> dict | None:
    from . import reports

    return reports.latest(conn, shift_id)
