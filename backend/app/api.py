import base64
import binascii
import hashlib
import html
import json
import logging
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictInt

from . import app_settings, export, media, pricing
from . import permissions as perms
from . import broadcasts, calllist, contacts, day_actual, events, finance, fund, fund_collections, fund_subscriptions, goals, groups, invites, lifecycle, networks, payouts, rates
from . import achievements, analytics, assign, duels, ladder, limits, lp, polls, rating, recruiting, shop, workchecks
from . import history as candidate_history  # «history» inside the factory is the route of the employee's own history
from . import alice, manuals, notify, ocr, pending, point_stats, products, profiles, reports, templates, training, violations, waves
from . import services as svc
from .auth import InitDataError, validate_init_data
from .config import settings
from .notify import Notifier
from .bot import open_app_keyboard
from .notify import broadcast_keyboard as notify_keyboard
from .timeutil import now_iso, now_local, today_local
from .db import transaction

log = logging.getLogger(__name__)


def products_on() -> None:
    """18.11: «Алиса»/«Яндекс Плюс» are switched off (products.PRODUCTS_ENABLED) — the routes that don't take the
    product through alice.check() refuse here too. Turning the flag back on re-opens everything."""
    if not products.PRODUCTS_ENABLED:
        raise svc.ServiceError("Раздел «Алиса»/«Яндекс Плюс» временно отключён", 409, "products_disabled")


class ShiftPayload(BaseModel):
    start_time: str
    end_time: str
    volume: int
    # 19.11: None/"" — a shift without a point (the setting «Запретить самостоятельно выбирать точку»;
    # the manager assigns it in «Распределение по точкам»)
    location: str | None = None
    idempotency_key: str


class CreateShift(ShiftPayload):
    shift_date: str


class KeyOnly(BaseModel):
    idempotency_key: str


# 25.12 (ТЗ «Пешеходы» №10): подтверждение черновика замера (user_id/units/kind — исправить сомнительное)
class WorkCheckConfirm(BaseModel):
    user_id: int | None = None
    units: int | None = None
    kind: str | None = None
    note: str | None = None
    idempotency_key: str


# правка записанного замера — новой строкой (supersedes_id), старая остаётся в истории
class WorkCheckCorrect(BaseModel):
    units: int
    kind: str | None = None
    note: str | None = None
    idempotency_key: str


class RefreshBody(BaseModel):
    """18.12: «Разослать просьбу обновить» — without ids to everyone who can still be asked, with ids — to the chosen."""
    ids: list[int] | None = Field(default=None, max_length=300)
    idempotency_key: str


class ArchiveBody(BaseModel):
    """25.12 (ТЗ «Пешеходы» №3): «В архив» вместо удаления — the reason is required (В2)."""
    reason: str = Field(min_length=1, max_length=500)
    idempotency_key: str


class LimitRequestBody(BaseModel):
    date: str
    volume: int
    comment: str | None = None
    # 25.12 (ТЗ «Пешеходы» №12): точка обязательна, когда включена настройка limit_request_point
    point: str | None = None
    idempotency_key: str


class LimitDecideBody(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class LadderDecideBody(BaseModel):
    approve: bool
    target_status: str | None = None
    reason: str | None = None
    idempotency_key: str


class LadderExceptionBody(BaseModel):
    week_start: str
    kind: str = "excused"
    reason: str
    idempotency_key: str


class LadderManualStatusBody(BaseModel):
    status: str
    reason: str | None = None
    idempotency_key: str


class LadderManualLpBody(BaseModel):
    total: int
    reason: str | None = None
    idempotency_key: str


class LpOpBody(BaseModel):
    kind: str
    template_id: int | None = None
    category: str | None = None
    amount: int
    reason: str
    comment: str | None = None
    recommended: int | None = None
    idempotency_key: str


class LpAnnulBody(BaseModel):
    reason: str | None = None
    idempotency_key: str


class LpTemplateBody(BaseModel):
    kind: str | None = None
    title: str | None = None
    min: int | None = None
    max: int | None = None
    free_form: bool | None = None
    recommended: bool | None = None
    enabled: bool | None = None
    idempotency_key: str


class LadderHideBody(BaseModel):
    on: bool
    idempotency_key: str


class CareerPhoto(BaseModel):
    data: str
    mime: str = "image/jpeg"


class CareerOcrBody(BaseModel):
    photos: list[CareerPhoto]
    network_id: int | None = None


class WeekSourceRow(BaseModel):
    user_id: int
    published: int
    quality_dev: float | None = None


class WeekSourceBody(BaseModel):
    week_start: str
    rows: list[WeekSourceRow]
    idempotency_key: str


class AchievementBody(BaseModel):
    title: str | None = None
    description: str | None = None
    rarity: str | None = None
    icon: str | None = None
    icon_image: str | None = None
    secret: bool | None = None
    unique: bool | None = None
    condition_type: str | None = None
    condition_params: dict | None = None
    reward: dict | None = None
    enabled: bool | None = None
    idempotency_key: str


class AchievementDecideBody(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class ManualClaimBody(BaseModel):
    achievement_id: int
    user_id: int
    reason: str
    idempotency_key: str


class InviteBody(BaseModel):
    label: str | None = None
    ttl_minutes: int = 60
    max_uses: int | None = 1
    idempotency_key: str


class ContactAdminBody(BaseModel):
    text: str
    idempotency_key: str


class DateKey(BaseModel):
    shift_date: str
    idempotency_key: str


class TemplateReasonBody(BaseModel):
    """A reason template (ТЗ 28.10 §2). Its own name: «ReasonBody» below (annulling an event entry) used to shadow it,
    so every add / edit / delete of a template was refused with 422."""
    kind: str | None = None
    text: str | None = None
    delete: bool = False
    idempotency_key: str


class TextBody(BaseModel):
    text: str | None = None  # None — back to the default
    idempotency_key: str


class GroupMode(BaseModel):
    user_id: int
    mode: str | None = None
    idempotency_key: str


class NotNewbie(BaseModel):
    user_id: int
    value: bool
    idempotency_key: str


class GlobalLink(BaseModel):
    title: str | None = None
    url: str | None = None
    active: bool = True


class HeaderTitle(BaseModel):
    text: str | None = None
    visible: bool = True


class ManualBody(BaseModel):
    title: str | None = None
    idempotency_key: str


class ManualSection(BaseModel):
    id: int | None = None
    title: str = ""
    html: str = ""


class ManualDocument(BaseModel):
    html: str
    idempotency_key: str


class ManualSections(BaseModel):
    sections: list[ManualSection]
    note: str | None = None
    idempotency_key: str


class ManualAccess(BaseModel):
    manual_id: int | None = None
    allow: bool
    idempotency_key: str


class DayMark(BaseModel):
    user_id: int
    kind: str  # off | shift
    start_time: str | None = None
    end_time: str | None = None
    volume: int | None = None
    location: str | None = None
    idempotency_key: str


class WorkStatus(BaseModel):
    work_status: str
    idempotency_key: str


class AdminEdit(BaseModel):
    idempotency_key: str
    reason: str
    start_time: str | None = None
    end_time: str | None = None
    volume: int | None = None
    location: str | None = None
    action: str | None = None
    penalty_amount: int | None = None


class RoleBody(BaseModel):
    role: str
    idempotency_key: str


class GrantsBody(BaseModel):
    """30.11: the personal permissions from «Команда» — a partial capability → bool map, only what is sent changes."""
    grants: dict[str, bool]
    idempotency_key: str


class AccessBody(BaseModel):
    allow: bool
    idempotency_key: str


class StateBody(BaseModel):
    state: str
    reason: str | None = None
    idempotency_key: str


class ProfileBody(BaseModel):
    phone: str
    bank: str
    recipient: str
    bank_name: str | None = None
    idempotency_key: str


class PersonBody(BaseModel):
    last_name: str | None = None
    first_name: str | None = None
    middle_name: str | None = None
    age: int | None = None
    metro: str | None = None
    min_days: int | None = None
    work_days: list[int] = []
    idempotency_key: str


class ProfileDecision(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class InstructorDecision(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class ContactItem(BaseModel):
    phone: str
    label: str | None = None  # «Запасной», «Секретарь» — a note for the caller (optional)


class ContactsBody(BaseModel):
    contacts: list[ContactItem]  # the first is the main one — rung first
    idempotency_key: str


class ContactRequestBody(BaseModel):
    """25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» из карточки человека."""
    reason: str | None = None
    idempotency_key: str


class CallDay(BaseModel):
    day: str
    contact_id: int | None = None  # the number rung
    idempotency_key: str


class CallResult(CallDay):
    result: str  # calllist.RESULTS
    note: str | None = None


class CallSchedule(BaseModel):
    day: str
    start_time: str
    end_time: str
    volume: int
    location: str | None = None  # not chosen yet — the manager assigns the point later («Распределение по точкам»)
    idempotency_key: str


class PayoutRates(BaseModel):
    rate_base: int | None = None
    rate_lazy: int | None = None
    lazy_threshold: int | None = None
    trainer_commission: int | None = None
    instructor_commission: int | None = None
    piece_cap: int | None = None


class PayoutPreview(BaseModel):
    date_from: str
    date_to: str
    network_id: int | None = None
    rates: PayoutRates = PayoutRates()
    # 18.11: the manual wizard — the entered amounts (user_id → ₽) and the checkbox-included people.
    # manual=False (the API before 18.11): the auto count from the shifts.
    manual: bool = False
    amounts: dict[str, int] = {}
    included: list[int] = []
    # 30.11: also list the blocked so their open debts can be settled by a payout (off by default)
    show_blocked: bool = False


class PayoutChoice(BaseModel):
    user_id: int
    include: bool = True
    base_override: int | None = None
    amount: int | None = None


class PayoutCommit(PayoutPreview):
    title: str
    choices: list[PayoutChoice]
    proof: list[str] = []
    deduction_proof: list[str] = []
    idempotency_key: str
    # 08.12: уведомление о выплате после фиксации (оба по умолчанию включены)
    notify: bool = True
    notify_all: bool = True
    # 25.12 (ТЗ «Пешеходы» №15): user_id → total of the last confirmed preview; a drift → 409 calc_changed
    expected: dict[str, int] | None = None


class PayoutDraftPut(BaseModel):
    # 25.12 (ТЗ «Пешеходы» №15): autosave of the wizard; revision 0 — create, then the server's number
    revision: int
    state: dict


class PayoutMark(BaseModel):
    # 25.12 (ТЗ «Пешеходы» №15): ручная отметка «Выплачено»; amount None — вся оставшаяся сумма строки
    item_id: int
    amount: int | None = None
    comment: str | None = None
    idempotency_key: str


class PayoutUnmark(BaseModel):
    item_id: int
    mark_id: int | None = None  # None — все живые отметки строки
    comment: str | None = None
    idempotency_key: str


class EventBody(BaseModel):
    title: str
    mode: str
    starts_at: str
    ends_at: str
    description: str | None = None
    prize: str | None = None
    target: int | None = None
    max_winners: int = 1
    max_attempts: int = 3
    network_id: int | None = None
    prize_type: str | None = None
    prize_photo: str | None = None
    prize_media_kind: str | None = None
    product: str | None = None          # ТЗ 27.10 §29: only those with access to the product take part
    idempotency_key: str
    audience: list[int] | None = None   # 10.12: for chosen people only (None — everyone it is open to)
    raffle_auto_min: int | None = None  # 10.12: «Колесо удачи» spins itself so many minutes after the call


class EventPatch(BaseModel):
    """ТЗ №20: only the fields sent are changed; `version` — what the editor saw (optimistic locking)."""
    version: int
    notify: bool = False
    title: str | None = None
    description: str | None = None
    starts_at: str | None = None
    ends_at: str | None = None
    target: int | None = None
    max_winners: int | None = None
    max_attempts: int | None = None
    prize: str | None = None
    prize_type: str | None = None
    prize_photo: str | None = None
    prize_media_kind: str | None = None
    raffle_auto_min: int | None = None
    idempotency_key: str


class GoalPatch(BaseModel):
    version: int
    notify: bool = False
    reset_time: str | None = None
    location: str | None = None
    forever: bool | None = None
    title: str | None = None
    description: str | None = None
    target: int | None = None
    date_from: str | None = None
    date_to: str | None = None
    prize: str | None = None
    prize_type: str | None = None
    prize_photo: str | None = None
    idempotency_key: str


class Visibility(BaseModel):
    hidden: bool
    idempotency_key: str


class ReasonBody(BaseModel):
    reason: str
    idempotency_key: str


class GoalAnnul(BaseModel):
    user_id: int
    reason: str
    idempotency_key: str


class EntryReview(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class RaffleSpin(BaseModel):
    """10.12: one turn of the wheel; the former winners are left out unless the manager unticks it."""
    exclude_previous: bool = True
    idempotency_key: str


class RaffleBonus(BaseModel):
    amount: int
    idempotency_key: str


class DuelBody(BaseModel):
    """10.12: a challenge to two people — where the result comes from, the format and the stake."""
    title: str
    user_a: int
    user_b: int
    source: str = "entries"         # entries | report | event
    format: str = "most"            # first | most (an event duel is always «who makes more»)
    stake_type: str = "none"        # none | fine | transfer | prize
    stake_amount: int | None = None  # units of a fine or rubles of a transfer
    stake_text: str | None = None   # the manager's own prize
    description: str | None = None
    photo_file_id: str | None = None
    starts_at: str | None = None    # entries: both; report: only the finish; event: taken from the event
    ends_at: str | None = None
    target: int | None = None       # the goal of a race
    event_id: int | None = None
    report_date: str | None = None  # the shift day of a report duel
    idempotency_key: str


class DuelCancel(BaseModel):
    reason: str | None = None
    idempotency_key: str


class GoalBody(BaseModel):
    title: str
    kind: str
    target: int
    date_from: str
    date_to: str
    description: str | None = None
    user_id: int | None = None
    network_id: int | None = None
    mode: str = "shared"
    prize: str | None = None
    prize_type: str | None = None
    prize_photo: str | None = None
    user_ids: list[int] | None = None   # a group goal: the people ticked
    location: str | None = None         # a point goal
    reset_time: str | None = None
    forever: bool = False               # a point goal «каждый день, бессрочно»
    product: str | None = None          # ТЗ 27.10 §29: «alice» — counts accepted executions
    grant_access: bool = False          # give the product's access to the people who lack it
    idempotency_key: str


class NetworkBody(BaseModel):
    name: str
    idempotency_key: str


class LadderStep(BaseModel):
    model_config = {"populate_by_name": True}
    from_: int = Field(alias="from")
    rate: int


class NetworkPatch(BaseModel):
    name: str | None = None
    trainer_id: int | None = None
    clear_trainer: bool = False
    archive: bool = False
    # owner: the trainer's ladder (customer round B)
    ladder: list[LadderStep] | None = None
    ladder_period: str | None = None
    ladder_counts_trainer: bool | None = None
    # ТЗ 27.10 §25: the instructors' ladder of this network
    instructor_ladder: list[LadderStep] | None = None
    instructor_ladder_period: str | None = None
    idempotency_key: str


class UserRates(BaseModel):
    personal_rate: int | None = None
    clear_personal_rate: bool = False
    lazy_exempt: bool | None = None
    # 19.11: «без штрафов» — the automatic fines don't apply to this person (manual ones still do)
    fines_exempt: bool | None = None
    # trainers and instructors: an individual rate per piece of their people (ТЗ 27.10 §24)
    personal_commission: int | None = None
    clear_personal_commission: bool = False
    idempotency_key: str


class AliceDecide(BaseModel):
    approve: bool
    reason: str | None = None
    idempotency_key: str


class AliceQrPatch(BaseModel):
    number: str | None = None
    archive: bool = False
    idempotency_key: str


class AliceAssign(BaseModel):
    user_id: int
    on: bool = True
    idempotency_key: str


class AliceQueries(BaseModel):
    text: str
    idempotency_key: str


class PayoutEdit(BaseModel):
    choices: list[PayoutChoice] = []
    confirmed: dict[int, int] = {}
    note: str | None = None
    idempotency_key: str


class PayoutAnnul(BaseModel):
    reason: str | None = None
    money_sent: bool = False
    idempotency_key: str


class AliceDelete(BaseModel):
    reason: str | None = None
    idempotency_key: str


class AlicePayout(BaseModel):
    date_from: str
    date_to: str
    confirmed: dict[int, int] = {}
    title: str | None = None
    proof_media: list[str] = []
    idempotency_key: str | None = None
    product: str = "alice"      # ТЗ «Яндекс Плюс»: «plus» — the same payout by Yandex's report for its QR codes


class ProductAccess(BaseModel):
    product: str
    allow: bool
    idempotency_key: str


class ProfileLink(BaseModel):
    telegram_id: int


class GroupAction(BaseModel):
    user_id: int
    kind: str


class InstructorBody(BaseModel):
    instructor_id: int | None = None
    idempotency_key: str


class PieceDeduction(BaseModel):
    user_id: int
    day: str
    pieces: int
    reason: str
    media_file_id: str | None = None
    idempotency_key: str


class MemberNetwork(BaseModel):
    network_id: int | None = None
    idempotency_key: str


class TxBody(BaseModel):
    user_id: int
    type: str
    amount: int | None = None  # bonuses and deductions, rubles
    units: int | None = None  # fines, fine units (ТЗ 27.10 §19)
    reason: str
    event_date: str | None = None
    media_file_id: str | None = None
    product: str | None = None  # ТЗ 28.10 §24: «alice»
    alice_task_id: int | None = None
    customer_amount: StrictInt | None = None  # 11.12 (фонд): «из них штраф заказчика», только у штрафа
    idempotency_key: str


class TxDecision(BaseModel):
    approve: bool
    comment: str | None = None
    idempotency_key: str


class TxCancel(BaseModel):
    reason: str
    idempotency_key: str


class TxForgive(BaseModel):
    reason: str | None = None
    idempotency_key: str


class TxAmount(BaseModel):
    amount: int
    idempotency_key: str


class PayAll(BaseModel):
    user_id: int
    idempotency_key: str


class ActualBody(BaseModel):
    actual: int
    idempotency_key: str


class AnnulBody(BaseModel):
    shift_ids: list[int] | None = None  # None = every shortfall fine of the day
    idempotency_key: str


class DayActualSinceBody(BaseModel):
    since: str | None = None  # None = today; «Не требовать факт раньше даты…» (18.12, аудит)
    idempotency_key: str


class NormBody(BaseModel):
    norm: int | None = None  # None = the common norm
    idempotency_key: str


class DayRemind(BaseModel):
    """ТЗ «Яндекс Плюс» §12: «Напомнить» (user_ids) or «Напомнить всем» (all) about marking the day."""
    user_ids: list[int] = []
    all: bool = False
    idempotency_key: str


REMIND_GAP_MIN = 5  # a person reminded about the same day minutes ago is not messaged again


class UnmarkedFine(BaseModel):
    user_id: int
    units: int
    comment: str
    media_files: list[str] = []
    idempotency_key: str


class ViolationFine(BaseModel):
    units: int
    comment: str
    media_files: list[str] = []
    idempotency_key: str


class ViolationWaive(BaseModel):
    comment: str
    media_files: list[str] = []
    idempotency_key: str


class ReviewBody(BaseModel):
    action: str  # approve | return | fine  (no-show: fine | excuse)
    units: int | None = None  # a fine in fine units
    comment: str | None = None
    idempotency_key: str


class ReviewFineBody(BaseModel):
    """09.12: штраф при проверке без закрытия отчёта."""
    units: int
    comment: str | None = None
    idempotency_key: str


class QualityBody(BaseModel):
    """09.12: качество вручную за календарную неделю (аналитика)."""
    user_id: int
    week_start: str
    pct: int
    comment: str | None = None
    idempotency_key: str


class AnalyticsExportBody(BaseModel):
    """09.12: «Экспорт анализа» в Excel (сфера актёра или один человек, опционально сравнение)."""
    date_from: str
    date_to: str
    show_blocked: bool = False
    user_id: int | None = None
    compare_from: str | None = None
    compare_to: str | None = None


class PeriodIssuedBody(BaseModel):
    """10.12: «Запрошено/Выдано/Недобор» — вручную введённая выдача за период (аналитика)."""
    date_from: str
    date_to: str
    issued: int
    idempotency_key: str


class NotifyBody(BaseModel):
    enabled: bool


class BonusTier(BaseModel):
    """19.11: a step of the point's allowance — «от N оплаченных штук → R ₽ за день»."""
    from_: int = Field(alias="from")
    amount: int


class PointBonus(BaseModel):
    """19.11: the point's allowance — steps (up to 5) and the weekdays (0 = Monday) it acts on."""
    tiers: list[BonusTier]
    days: list[int]


class PointBody(BaseModel):
    name: str
    capacity: int | None = None
    bonus: PointBonus | None = None
    # 11.12: the manager's weekday ratings and the weekday limits — {weekday (0 = Monday): value}
    rating: dict[str, str | None] | None = None
    capacity_days: dict[str, int | None] | None = None


class AssignBody(BaseModel):
    """19.11: «Назначить» — a person on a point for a day."""
    user_id: int
    date: str
    location: str | None = None
    idempotency_key: str


class AssignNoticeBody(BaseModel):
    """19.11: «Отправить график» за дату — the template text, the mode and the signature."""
    date: str
    html: str
    mode: str = "all"
    signed: bool = True
    idempotency_key: str
    # 01.12: «тестовая рассылка» — send the notice only to these people
    user_ids: list[int] | None = None


class PointPatch(BaseModel):
    name: str | None = None
    capacity: int | None = None
    clear_capacity: bool = False
    active: bool | None = None
    # 19.11: the allowance; an empty step list clears it
    bonus: PointBonus | None = None
    # 11.12: the weekday ratings and limits; null clears a weekday, an empty map — all of them
    rating: dict[str, str | None] | None = None
    capacity_days: dict[str, int | None] | None = None


class PollOptionDraft(BaseModel):
    text: str
    correct: bool = False


class PollDraft(BaseModel):
    question: str
    description: str | None = None
    options: list[PollOptionDraft]
    multiple: bool = False
    show_names: bool = False
    allow_suggest: bool = False
    allow_change: bool = False
    random_order: bool = False
    quiz: bool = False
    deadline_min: int | None = None
    deadline_value: int | None = None
    deadline_unit: str | None = None
    reward_type: str = "none"
    reward_amount: int | None = None
    reward_text: str | None = None
    penalty_type: str = "none"
    penalty_amount: int | None = None
    idempotency_key: str


class PollUpdate(BaseModel):
    """11.12: правка опроса. version — оптимистичная блокировка; передаются только меняемые поля."""
    version: int
    question: str | None = None
    description: str | None = None
    options: list[PollOptionDraft] | None = None
    multiple: bool | None = None
    show_names: bool | None = None
    allow_suggest: bool | None = None
    allow_change: bool | None = None
    random_order: bool | None = None
    quiz: bool | None = None
    deadline_min: int | None = None
    deadline_value: int | None = None
    deadline_unit: str | None = None
    reward_type: str | None = None
    reward_amount: int | None = None
    reward_text: str | None = None
    penalty_type: str | None = None
    penalty_amount: int | None = None
    idempotency_key: str

    def changes(self) -> dict:
        data = self.model_dump()
        out = {k: data[k] for k in self.model_fields_set if k not in ("version", "idempotency_key")}
        if "options" in out and out["options"] is not None:
            out["options"] = [o.model_dump() if hasattr(o, "model_dump") else o for o in out["options"]]
        if any(k in self.model_fields_set for k in ("deadline_min", "deadline_value", "deadline_unit")):
            for k in ("deadline_min", "deadline_value", "deadline_unit"):
                out.setdefault(k, None)
        return out


class PollVisibility(BaseModel):
    hidden: bool
    idempotency_key: str


class BroadcastEdit(BaseModel):
    html: str
    media_file_id: str | None = None
    media_kind: str = "photo"
    idempotency_key: str


class BroadcastBody(BaseModel):
    audiences: list[str] = []
    html: str
    signed: bool = True
    network_id: int | None = None
    user_ids: list[int] | None = None
    require_ack: bool = False
    media_file_id: str | None = None
    # ТЗ: «отправить только тем, кто не отметил график на завтра»
    only_unmarked_tomorrow: bool = False
    media_kind: str = "photo"
    allow_reply: bool = False
    # 19.11: the time one has to press «✅ Я ознакомился» and the fine in units for missing it (None — no deadline)
    ack_deadline_min: int | None = None
    ack_fine_units: int | None = None
    # 11.12: «Опрос» — when present the broadcast is a poll (ack/reply are ignored, voting tracks participation)
    poll: PollDraft | None = None


class PollVote(BaseModel):
    option_ids: list[int]
    idempotency_key: str


class PollSuggest(BaseModel):
    text: str
    idempotency_key: str


class BroadcastTest(BaseModel):
    html: str
    signed: bool = True
    require_ack: bool = False
    media_file_id: str | None = None
    media_kind: str = "photo"
    allow_reply: bool = False
    # 11.12: poll preview — the test message carries the question and the «Пройти опрос» button (id 0)
    poll_question: str | None = None
    poll_description: str | None = None


class ApplicationBody(BaseModel):
    """The questionnaire (the customer's module 3)."""
    full_name: str
    age: int
    metro: str
    min_days: int
    training_days: list[int]
    communication: int
    truthful: bool = False
    consent: bool = False
    # the last toggle: «приоритетная анкета» — the candidate confirms they will respond promptly
    priority: bool = False
    # 18.12 (ТЗ онбординга §7): «Предыдущий опыт работы» — none / no_people / people / both; the sphere and the
    # directions follow the answer, the duration is optional. Absent — a client from before the update: stored empty
    exp_kind: str | None = None
    exp_sphere: str | None = None
    exp_people: list[str] | None = None
    exp_duration: str | None = None


class ApplicationUpdate(BaseModel):
    """18.12: the candidate rewrites their questionnaire (the same application). The block of experience is
    required here — checked by recruiting.update."""
    full_name: str
    age: int
    metro: str
    min_days: int
    training_days: list[int]
    communication: int
    truthful: bool = False
    consent: bool = False
    exp_kind: str | None = None
    exp_sphere: str | None = None
    exp_people: list[str] | None = None
    exp_duration: str | None = None
    application_id: int | None = None


class TrainingBody(BaseModel):
    date: str
    time: str
    location: str
    trainer_id: int | None = None
    idempotency_key: str
    # 18.12 (ТЗ онбординга §4): «Всё равно назначить» — the trainer is past the recommended load on the date
    force: bool = False


class TrainingDayTrainer(BaseModel):
    """18.12: one trainer marked ready for the date, with the recommended number of candidates (1 by default)."""
    id: int
    recommended: int = Field(default=1, ge=1, le=20)


class TrainingDayBody(BaseModel):
    """18.12: «Обучающие на дату» — the whole ready list of the date; who is not named is no longer ready."""
    date: str
    trainers: list[TrainingDayTrainer] = Field(default_factory=list, max_length=200)
    idempotency_key: str


class WaveTrainer(BaseModel):
    """18.12 (ТЗ онбординга §5): a trainer of the wave with the recommended number of candidates (1 by default)."""
    id: int
    recommended: int = Field(default=1, ge=1, le=20)


class WaveBody(BaseModel):
    """18.12: a new wave of invitations — the date (the time and the place are optional), the candidates, the trainers."""
    date: str
    time: str | None = None
    location: str | None = None
    candidates: list[int] = Field(min_length=1, max_length=300)
    trainers: list[WaveTrainer] = Field(default_factory=list, max_length=200)
    idempotency_key: str


class WavePick(BaseModel):
    """18.12 (ТЗ онбординга §5): one candidate of the final choice — with the trainer who takes them."""
    application_id: int
    trainer_id: int


class WaveSelectBody(BaseModel):
    """18.12 (ТЗ онбординга §5): «Сформировать список» — the time and the place of the training (the candidates must
    know where to come; they may differ from what the invitation named) and the chosen with their trainers."""
    time: str | None = None
    location: str | None = None
    chosen: list[WavePick] = Field(min_length=1, max_length=300)
    # «Всё равно сформировать» — a trainer is past the recommended seats on the date
    force: bool = False
    idempotency_key: str


class TrainerBody(BaseModel):
    trainer_id: int
    send: bool = True  # §2: «свяжитесь с тренером» goes only after the admin saw it and pressed «Отправить»
    idempotency_key: str


class CancelBody(BaseModel):
    reason: str | None = None
    kind: str = "cancel"  # cancel | no_show
    idempotency_key: str


class PriorityBody(BaseModel):
    """The staff switch of the training priority on any questionnaire."""
    on: bool
    idempotency_key: str


class TrainerScheduleBody(BaseModel):
    """ТЗ 30.10 §2: the trainer sets the date and time (the place — from the same picker as an admin's)."""
    date: str
    time: str
    location: str
    idempotency_key: str
    force: bool = False  # 18.12 (ТЗ онбординга §4): past the recommended load on the date — «Всё равно назначить»


class ReasonKeyBody(BaseModel):
    reason: str | None = None
    idempotency_key: str


class RestoreBody(BaseModel):
    """ТЗ 30.10 §3: «Разрешить доступ / Отправить в онбординг»."""
    telegram_id: int
    referrer_id: int | None = None  # whose invitation; none — the owner's own
    idempotency_key: str


class TrainingRequestBody(BaseModel):
    kind: str
    reason: str | None = None
    date: str | None = None
    time: str | None = None
    location: str | None = None
    trainer_id: int | None = None
    note: str | None = None
    idempotency_key: str


class DecideBody(BaseModel):
    approve: bool
    reason: str | None = None
    date: str | None = None
    time: str | None = None
    location: str | None = None
    trainer_id: int | None = None
    idempotency_key: str
    # 18.12 (ТЗ онбординга §4): the completion of a change request past the recommended load — «Всё равно назначить»
    force: bool = False


class AllowBody(BaseModel):
    allow: bool
    idempotency_key: str


class ResetBody(BaseModel):
    idempotency_key: str


class ResetUserBody(BaseModel):
    user_id: int
    idempotency_key: str


class LazyPreviewBody(BaseModel):
    """25.12 (ТЗ «Пешеходы» №7): расчёт конвертации копилки налога на лень — только предпросмотр."""
    user_id: int


class RejectBody(BaseModel):
    reason: str | None = None
    idempotency_key: str


class ContactBody(BaseModel):
    manager: str | None = None


class StageBody(BaseModel):
    stage: int
    counted: int
    bonus: int = 0
    idempotency_key: str
    # 18.12 (ТЗ онбординга §12): with «Принять в команду» — into the network and under an instructor (the right «Сети»)
    network_id: int | None = None
    instructor_id: int | None = None


class StartBody(KeyOnly):
    """18.12 (ТЗ онбординга §12): «Выдать доступ» may place the person at once (the right «Сети»)."""
    network_id: int | None = None
    instructor_id: int | None = None


class InternshipUnits(BaseModel):
    units: int
    idempotency_key: str


class TemplateBody(BaseModel):
    title: str
    html: str
    # 19.11: «assign» — the texts of «Отправить график»; they live in the same table, apart from the broadcast ones
    kind: str = "broadcast"


class RemindBody(BaseModel):
    user_ids: list[int] | None = None


class ExportBody(BaseModel):
    date_from: str
    date_to: str
    user_id: int | None = None


# ---------------------------------------------------------------- «Финансы владельца» (11.12, ТЗ финансовой системы)


class FundSplit(BaseModel):
    idempotency_key: str
    ops: StrictInt
    team: StrictInt
    reserve: StrictInt
    note: str | None = None


class FundSourceAdd(BaseModel):
    idempotency_key: str
    title: str


class FundSourcePatch(BaseModel):
    idempotency_key: str
    title: str | None = None
    percent: StrictInt | None = None
    fixed_amount: StrictInt | None = None


class FundAccrualAdd(BaseModel):
    idempotency_key: str
    source_id: int
    amount: StrictInt
    comment: str | None = None
    place: str = "queue"


class FundTaskCreate(BaseModel):
    idempotency_key: str
    accrual_ids: list[int] | None = None
    comment: str | None = None


class FundPay(BaseModel):
    idempotency_key: str
    amount: StrictInt
    comment: str | None = None


class FundReason(BaseModel):
    idempotency_key: str
    reason: str | None = None  # обязательность проверяет fund.py — код reason_required в обоих случаях


class FundMerge(BaseModel):
    idempotency_key: str
    task_ids: list[int]


class FundAdjust(BaseModel):
    idempotency_key: str
    amount: StrictInt
    reason: str | None = None


class FundCorrect(BaseModel):
    idempotency_key: str
    delta: StrictInt
    comment: str | None = None  # обязательность проверяет fund.py — код comment_required в обоих случаях


class FundExpenseAdd(BaseModel):
    idempotency_key: str
    title: str
    category: str
    subcategory_id: int | None = None
    description: str | None = None
    comment: str | None = None
    amount: StrictInt
    expense_date: str
    status: str = "draft"
    media: list[str] = []


class FundExpensePatch(BaseModel):
    idempotency_key: str
    title: str | None = None
    category: str | None = None
    subcategory_id: int | None = None
    description: str | None = None
    comment: str | None = None
    amount: StrictInt | None = None
    expense_date: str | None = None
    media: list[str] | None = None
    hidden: bool | None = None
    status: str | None = None


class FundRefund(BaseModel):
    idempotency_key: str
    amount: StrictInt
    comment: str | None = None


class FundHide(BaseModel):
    idempotency_key: str
    hidden: bool


class FundSubcategoryAdd(BaseModel):
    idempotency_key: str
    category: str
    title: str


class FundSubcategoryPatch(BaseModel):
    idempotency_key: str
    title: str


class FundReconcile(BaseModel):
    idempotency_key: str
    entered_amount: StrictInt
    comment: str | None = None


class FundExport(BaseModel):
    idempotency_key: str
    kind: str
    date_from: str | None = Field(default=None, alias="from")
    date_to: str | None = Field(default=None, alias="to")

    model_config = {"populate_by_name": True}


class CollectionCreate(BaseModel):
    title: str
    mode: str
    kind: str
    description: str | None = None
    cover_file_id: str | None = None
    cover_kind: str | None = None
    links: list[dict] | None = None
    network_id: int | None = None
    audience: list[int] | None = None
    organizer_id: int | None = None
    goal: StrictInt | None = None
    amount: StrictInt | None = None
    recommended: bool = False
    allow_more: bool = False
    min_amount: StrictInt | None = None
    max_amount: StrictInt | None = None
    limit: StrictInt | None = None
    approval: bool = False
    anonymous: bool = False
    show_participants: bool = True
    deadline_at: str | None = None
    free_cancel_until: str | None = None
    late_cancel: bool = False
    late_refund: bool = False
    cancel_refund: bool = True
    category: str | None = None
    idempotency_key: str


class CollectionPatch(BaseModel):
    title: str | None = None
    mode: str | None = None
    kind: str | None = None
    description: str | None = None
    cover_file_id: str | None = None
    cover_kind: str | None = None
    links: list[dict] | None = None
    network_id: int | None = None
    audience: list[int] | None = None
    organizer_id: int | None = None
    goal: StrictInt | None = None
    amount: StrictInt | None = None
    recommended: bool | None = None
    allow_more: bool | None = None
    min_amount: StrictInt | None = None
    max_amount: StrictInt | None = None
    limit: StrictInt | None = None
    approval: bool | None = None
    anonymous: bool | None = None
    show_participants: bool | None = None
    deadline_at: str | None = None
    free_cancel_until: str | None = None
    late_cancel: bool | None = None
    late_refund: bool | None = None
    cancel_refund: bool | None = None
    category: str | None = None
    idempotency_key: str


class CollectionInvite(BaseModel):
    user_id: int
    amount: StrictInt | None = None
    idempotency_key: str


class CollectionDecide(BaseModel):
    reason: str | None = None
    idempotency_key: str


class CollectionRemove(BaseModel):
    reason: str
    refund: bool = True
    idempotency_key: str


class CollectionClose(BaseModel):
    comment: str | None = None
    idempotency_key: str


class CollectionJoin(BaseModel):
    amount: StrictInt | None = None
    version: int
    idempotency_key: str


class SubscriptionCreate(BaseModel):
    title: str
    price: StrictInt
    period_days: StrictInt
    description: str | None = None
    cover_file_id: str | None = None
    cover_kind: str | None = None
    currency: str = "RUB"
    limit: StrictInt | None = None
    self_subscribe: bool = True
    auto_renew: bool = True
    pay_payout: bool = True
    pay_manual: bool = False
    payment_note: str | None = None
    grace_minutes: StrictInt | None = 60
    grace_days: StrictInt = 3
    refund_days: StrictInt = 0
    refund_mode: str = "full"
    delivery: str = "auto"
    product: str | None = None
    fund_percent: StrictInt | None = None
    network_id: int | None = None
    audience: list[int] | None = None
    price_kind: str = "rub"        # 25.12 (ТЗ «Пешеходы» №11): rub | units | dynamic
    price_units: StrictInt | None = None
    market_price: StrictInt | None = None
    shop: bool = False
    idempotency_key: str


class SubscriptionPatch(BaseModel):
    title: str | None = None
    price: StrictInt | None = None
    period_days: StrictInt | None = None
    description: str | None = None
    cover_file_id: str | None = None
    cover_kind: str | None = None
    currency: str | None = None
    limit: StrictInt | None = None
    self_subscribe: bool | None = None
    auto_renew: bool | None = None
    pay_payout: bool | None = None
    pay_manual: bool | None = None
    payment_note: str | None = None
    grace_minutes: StrictInt | None = None
    grace_days: StrictInt | None = None
    refund_days: StrictInt | None = None
    refund_mode: str | None = None
    delivery: str | None = None
    product: str | None = None
    fund_percent: StrictInt | None = None
    network_id: int | None = None
    audience: list[int] | None = None
    price_kind: str | None = None  # 25.12 (ТЗ «Пешеходы» №11)
    price_units: StrictInt | None = None
    market_price: StrictInt | None = None
    shop: bool | None = None
    idempotency_key: str


class SubscriptionInvite(BaseModel):
    user_id: int
    idempotency_key: str


class SubscriptionDisconnect(BaseModel):
    reason: str
    refund: bool = True
    idempotency_key: str


class SubscriptionRefund(BaseModel):
    amount: StrictInt
    reason: str
    idempotency_key: str


class SubscriptionSubscribe(BaseModel):
    pay_method: str | None = None
    version: int
    idempotency_key: str


class SubscriptionAccept(BaseModel):
    pay_method: str | None = None
    idempotency_key: str


class SubscriptionAutoRenew(BaseModel):
    on: bool
    idempotency_key: str


class SubscriptionPause(BaseModel):
    reason: str | None = None
    idempotency_key: str


# 25.12 (ТЗ «Пешеходы» №11): внутренний магазин — начисление единиц и корректировки
class ShopAccrualItem(BaseModel):
    user_id: int
    units: StrictInt


class ShopAccrual(BaseModel):
    date_from: str
    date_to: str
    items: list[ShopAccrualItem]
    proof_media: list[str] | None = None
    note: str | None = None
    idempotency_key: str


class ShopCorrect(BaseModel):
    units: StrictInt
    note: str | None = None
    idempotency_key: str


class AdminDelete(BaseModel):
    idempotency_key: str
    reason: str


def _payload(body: ShiftPayload) -> dict:
    return {"start_time": body.start_time, "end_time": body.end_time, "volume": body.volume,
            "location": body.location or ""}


def public_user(user: dict) -> dict:
    return {
        "id": user["id"],
        "telegram_id": user["telegram_id"],
        "first_name": user["first_name"],
        "last_name": user["last_name"],
        # 19.11: «Фамилия Имя О.» — the admin display style, composed on the server
        "name": svc.full_name(user),
        # 08.12: «Имя Ф.» — the employee-facing display (both composed on the server, never on the client)
        "short_name": svc.short_name(user),
        "username": user["username"],
        "status": user["status"],
        "role": perms.role_of(user),
        "work_status": user["work_status"],
        "account_state": user["account_state"],
        "state_reason": user["state_reason"],
        # 01.12: a hidden member (blocked or not) — «Команда» tucks the card under «Скрытые»
        "hidden": bool(user.get("hidden_at")),
        "schedule_exempt": bool(user.get("schedule_exempt")),
        "assign_exempt": bool(user.get("assign_exempt")),
        "rating_exempt": bool(user.get("rating_exempt")),
        "analytics_exempt": bool(user.get("analytics_exempt")),
        "payout_exempt": bool(user.get("payout_exempt")),
        "limits_history": bool(user.get("limits_history")),
        "network_id": user["network_id"],
        "instructor_id": user.get("instructor_id"),  # ТЗ 27.10 §22: None — directly under the trainer
        "is_owner": svc.is_owner(user),
        "notify_reminders": bool(user.get("notify_reminders", 1)),
        # «не работает 12 дн.»: seen by the person and by admins and trainers
        "work_status_at": user.get("work_status_at"),
        "status_days": svc.status_days(user),
        "min_weekly_shifts": user.get("min_weekly_shifts"),
        "created_at": user["created_at"],
        # 18.11: the personal toggles from «Команда» (the app opens the admin tab for a grant holder)
        "grants": svc.grants_of(user),
        # 19.11: «без штрафов» — the automatic fines don't apply to this person
        "fines_exempt": bool(user.get("fines_exempt")),
        # 01.12 LADDER: the career status and the LP balance (the protected/bonus split is computed client-side)
        "ladder_status": user.get("ladder_status", "BROKE"),
        "lp_total": user.get("lp_total", 0),
    }


def money_fields(user: dict) -> dict:
    """A person's rates — shown to owners only (customer round B)."""
    return {"personal_rate": user.get("personal_rate"), "lazy_exempt": bool(user.get("lazy_exempt")),
            "personal_commission": user.get("personal_commission")}


# All handlers and dependencies are `async def` on purpose: they then run on the event loop,
# so the synchronous service calls never overlap (plain `def` would go to a thread pool).
def create_app(conn: sqlite3.Connection, notifier: Notifier, bot_username: str | None = None) -> FastAPI:
    app = FastAPI(title="Schedule Mini App API", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.bot_username = bot_username
    app_settings.load_pricing(conn)  # rates from settings (ТЗ 11.1)

    @app.exception_handler(svc.ServiceError)
    async def service_error(_: Request, exc: svc.ServiceError):
        return JSONResponse({"detail": exc.message, "code": exc.code, **exc.data}, status_code=exc.status)

    def ocr_pause_notice(exc: svc.ServiceError | None) -> None:
        """18.12: the recognition limit is reached (OpenCode refused — `exc` — or our counter ran out after a
        successful photo): the owners learn it at once, once per pause."""
        if exc is not None and exc.code != "ocr_limit":
            return
        view = ocr.pause_notice(conn)
        if view:
            notifier.spawn(notifier.ocr_paused(view))

    async def tg_user(x_telegram_init_data: str = Header(default="")) -> dict:
        try:
            return validate_init_data(x_telegram_init_data, settings.bot_token, settings.init_data_max_age)
        except InitDataError as exc:
            if exc.reason == "init data expired":
                # 09.12: the Mini App was opened more than a day ago — the client asks to reopen it
                raise svc.ServiceError("Приложение открыто слишком давно — обновите его", 401, "init_data_expired") from exc
            raise svc.ServiceError("Откройте приложение из Telegram", 401, "unauthorized") from exc

    async def current_user(tg: dict = Depends(tg_user)) -> dict:
        user = svc.ensure_admin(conn, tg["id"], tg.get("first_name", ""), tg.get("last_name", ""), tg.get("username"))
        if user is None:
            raise svc.ServiceError("Вы не зарегистрированы", 403, "not_registered")
        user = svc.touch_username(conn, user, tg.get("username"))
        if user["status"] != "approved":
            raise svc.ServiceError("Нет доступа", 403, user["status"])
        if user["account_state"] == "blocked":
            raise svc.ServiceError("Аккаунт заблокирован", 403, "blocked")
        return user

    def staff(capability: str | None = None):
        """Dependency: the admin panel, optionally a specific capability (see permissions.CAN)."""
        async def dependency(user: dict = Depends(current_user)) -> dict:
            if not perms.is_staff(user) or (capability and not perms.can(user, capability)):
                raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
            return user
        return dependency

    admin_user = staff()

    def require(actor: dict, capability: str, user_id: int | None) -> dict:
        """The actor holds the capability for this particular employee (trainers: own network only)."""
        target = svc.get_user(conn, user_id) if user_id is not None else None
        if user_id is not None and target is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        if not perms.can(actor, capability, target):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        return target

    def shift_user(shift_id: int) -> int:
        shift = svc.get_shift(conn, shift_id)
        if shift is None:
            raise svc.ServiceError("Смена не найдена", 404, "not_found")
        return shift["user_id"]

    def visible(actor: dict, users: list[dict], capability=None) -> list[dict]:
        """Owners and admins see everyone, trainers their network (and themselves). A personal grant of the
        capability (30.11) opens everyone too; the people pickers pass GRANTABLE — any grant opens them."""
        caps = () if capability is None else ((capability,) if isinstance(capability, str) else tuple(capability))
        if perms.sees_everyone(actor) or any(perms.has_grant(actor, c) for c in caps):
            return users
        return [u for u in users if u["id"] == actor["id"] or perms.manages(actor, u)]

    def visible_ids(actor: dict, capability=None) -> set[int] | None:
        if perms.sees_everyone(actor):
            return None
        return {u["id"] for u in visible(actor, svc.list_users(conn), capability)}

    async def read_photo(request: Request, required: bool) -> tuple[bytes, str] | None:
        """Raw image body (the Mini App sends a compressed JPEG); jpg/png/webp up to 10 MB."""
        data = await request.body()
        if not data:
            if required:
                raise svc.ServiceError("Прикрепите скриншот результата", 422, "photo_required")
            return None
        if len(data) > media.MAX_PHOTO:
            raise svc.ServiceError("Файл больше 10 МБ", 413, "too_large")
        ext = media.sniff(data)
        if ext is None:
            raise svc.ServiceError("Нужна картинка: JPG, PNG или WebP", 415, "bad_image")
        return data, ext

    def shift_out(shift: dict | None) -> dict | None:
        return svc.serialize_shift(shift, today_local(), conn)

    def respond(result: svc.Result, old: dict | None = None) -> dict:
        if result.changed and result.event and result.shift:
            notifier.spawn(notifier.shift_event(result.event, result.shift["id"], old))
        return {"shift": svc.serialize_shift(result.shift, today_local()), "changed": result.changed}

    api = APIRouter(prefix="/api")

    # ------------------------------------------------------------ profile

    def start_param(request: Request) -> str | None:
        """startapp=… — Telegram signs it into initData together with the user."""
        return (parse_qs(request.headers.get("x-telegram-init-data", "")).get("start_param") or [None])[0]

    @api.get("/me")
    async def me(request: Request, tg: dict = Depends(tg_user)):
        user = svc.ensure_admin(conn, tg["id"], tg.get("first_name", ""), tg.get("last_name", ""), tg.get("username"))
        if user is None:
            # ТЗ 27.10 §5: a stranger without a live link sees nothing and is only logged
            param = start_param(request)
            link, st = invites.resolve(conn, param)
            stale = False
            if st == "active":
                invites.use(conn, tg["id"], link)
            elif st != "none":
                stale = True
                invites.log_attempt(conn, tg, "bad_link", param)
            entry = invites.entry(conn, tg["id"])
            if entry is None and not stale:
                invites.log_attempt(conn, tg, "app_no_link")
            return {"registered": False, "entry": entry, "stale_link": stale and entry is None,
                    "bot_username": app.state.bot_username,
                    # 18.12: the list the questionnaire's «Предыдущий опыт работы» offers
                    "experience_directions": recruiting.directions(conn)}
        application = recruiting.current(conn, user["id"])
        if user["status"] != "approved":
            # a candidate: the questionnaire (none yet / returned to the reserve) or where it stands
            return {"registered": True, "user": public_user(user), "bot_username": app.state.bot_username,
                    "header": header(), "experience_directions": recruiting.directions(conn),
                    "application": {"status": application["status"],
                                    "priority": bool(application["priority"]), "training": {
                                        # 18.12 (ТЗ онбординга §5): the confirmed record is named so on the card
                                        k: application[k] for k in ("training_date", "training_time", "training_location",
                                                                    "training_confirmed_at")},
                                    # 18.12: the questionnaire's values — «Обновить анкету» opens with them; the
                                    # candidate may rewrite it while the application is new or scheduled
                                    "form": recruiting.form_of(application), "editable": application["status"] in recruiting.OPEN,
                                    "id": application["id"],
                                    "updated_at": application.get("updated_at"),
                                    # rewritten by the candidate at least once (on the first send updated_at == created_at)
                                    "updated": bool(application.get("updated_at")
                                                    and application["updated_at"] > application["created_at"]),
                                    # 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire; who refused
                                    "refresh": recruiting.refresh_view(conn, application),
                                    "reject_side": application.get("reject_side")}
                    if application else None}
        return {
            "registered": True,
            # the customer's module 3: a trainee sees the internship's progress
            "internship": recruiting.progress(conn, application, user)
            if application and recruiting.is_trainee(user) else None,
            "user": public_user(user),
            "role_title": perms.ROLE_TITLES[perms.role_of(user)],
            "events": len(events.visible(conn, user)),
            # 10.12: the duels of this person — the «События» tab holds both
            "duels": len(duels.mine(conn, user)),
            # 11.12: the polls delivered to this person — the third half of the «События» tab
            "polls": len(polls.mine(conn, user)),
            "network": (networks.get(conn, user["network_id"]) or {}).get("name") if user["network_id"] else None,
            "capabilities": perms.capabilities(user),
            # ТЗ 27.10 §28: «Работа» shows only the products the person has access to
            "products": products.of_user(conn, user["id"]),
            # 18.11: «Алиса»/«Яндекс Плюс» are switched off — the app hides every product section when this is false
            "products_enabled": products.PRODUCTS_ENABLED,
            "ladder_enabled": ladder.enabled(conn),
            # 09.12/19.12: the owner's New Year theme (festive palette and garland) and the separate snow switch
            "festive_theme": app_settings.get_all(conn)["festive_theme"],
            "snow_enabled": app_settings.get_all(conn)["snow_enabled"],
            # 10.12: картинка шапки вместо надписи над ролью (настройка владельца)
            "header_image_url": header_url(),
            # ТЗ «Яндекс Плюс» §11: the products this person may tie goals and events to (the server checks it again)
            "manageable_products": products.manageable(conn, user),
            # ТЗ 28.10 §3, §8: «Обучение» — the trainer of a candidate or a grant by an admin
            "training": training.has_access(conn, user),
            # ТЗ 28.10 §12: «Методички» in «Обучение» while at least one is given (the tab shows for them too, В33)
            "manuals": len(manuals.available(conn, user)),
            # ТЗ 28.10 §10: the button to another bot — only when it's created, active and valid
            "global_link": (lambda g: {"title": g["title"], "url": g["url"]} if g and g.get("active") else None)(
                app_settings.global_link(conn)),
            # a trainee's shifts are training ones and not paid
            # a trainee's shifts are training ones and not paid; 19.11: «Запретить самостоятельно выбирать точку» —
            # plain employees book the day without a point (the shift form has no picker then)
            "pricing": {**pricing.pricing_info(rates.for_user(conn, user["id"])), "training": recruiting.is_trainee(user),
                        "point_locked": svc.point_locked_for(conn, user)},
            "bot_username": app.state.bot_username,
            # ТЗ 29.10 §7: the label above the role (null — hidden)
            "header": header(),
        }

    @api.post("/register")
    async def register(body: ApplicationBody, request: Request, tg: dict = Depends(tg_user)):
        """The questionnaire from the Mini App. A referral comes as start_param=ref_<code> in the signed initData."""
        user, application = recruiting.submit(conn, tg, body.model_dump(), start_param(request))
        notifier.spawn(notifier.application_submitted(application))
        return {"application": {"status": application["status"]}}

    @api.post("/me/application")
    async def update_application(body: ApplicationUpdate, tg: dict = Depends(tg_user)):
        """18.12 (ТЗ онбординга §8): the candidate rewrites the questionnaire — the same application, the block of
        experience is required; the status and the training assignment stay."""
        application = recruiting.update(conn, tg, body.model_dump(), body.application_id)
        return {"application": {"status": application["status"], "updated_at": application.get("updated_at"),
                                "form": recruiting.form_of(application)}}

    @api.get("/me/referrals")
    async def my_referrals(user: dict = Depends(current_user)):
        # ТЗ 27.10 §8–9: the link (and its QR) changes every `link_ttl_minutes`; the app shows the countdown
        link = invites.ref_view(conn, user, app.state.bot_username)
        return {"link": link["url"], "expires_at": link["expires_at"], "seconds_left": link["seconds_left"],
                "ttl_minutes": link["ttl_minutes"],
                "items": recruiting.referrals(conn, user),
                "targets": {k: app_settings.get_all(conn)[k] for k in ("internship_units", "second_stage_units")}}

    @api.get("/me/referrals/qr")
    async def my_referral_qr(user: dict = Depends(current_user)):
        link = invites.ref_view(conn, user, app.state.bot_username)
        if not link["url"]:
            raise svc.ServiceError("Бот ещё не подключён", 409, "no_bot")
        return {"svg": invites.qr_svg(link["url"]), "link": link["url"], "expires_at": link["expires_at"],
                "seconds_left": link["seconds_left"]}

    @api.post("/me/referrals/{app_id}/hide")
    async def my_referral_hide(app_id: int, body: PriorityBody, user: dict = Depends(current_user)):
        """19.11: the referrer hides their own referral from «Мои рефералы» («Скрыть», «Вернуть» from «Скрытые»)."""
        recruiting.set_ref_hidden(conn, user, app_id, body.on, body.idempotency_key)
        return {"ok": True}

    # ------------------------------------------------------------ access (ТЗ 27.10 §5–8)

    def invite_list() -> dict:
        links, names = invites.owner_invites(conn)
        return {"items": [invites.public(link, app.state.bot_username, names=names) for link in links],
                "ttl_minutes": app_settings.get_all(conn)["link_ttl_minutes"]}

    @api.get("/admin/invites")
    async def admin_invites(_: dict = Depends(staff("invites"))):
        return invite_list()

    @api.post("/admin/invites")
    async def admin_invite_create(body: InviteBody, admin: dict = Depends(staff("invites"))):
        link = invites.create_owner_invite(conn, admin, body.label, body.ttl_minutes, body.max_uses, body.idempotency_key)
        return {"invite": invites.public(link, app.state.bot_username), **invite_list()}

    @api.post("/admin/invites/{link_id}/revoke")
    async def admin_invite_revoke(link_id: int, body: KeyOnly, admin: dict = Depends(staff("invites"))):
        invites.revoke(conn, admin, link_id, body.idempotency_key)
        return invite_list()

    @api.get("/admin/invites/{link_id}/qr")
    async def admin_invite_qr(link_id: int, _: dict = Depends(staff("invites"))):
        link = invites.get(conn, link_id)
        if link is None or link["kind"] != "owner":
            raise svc.ServiceError("Ссылка не найдена", 404, "not_found")
        url = invites.url(app.state.bot_username, link)
        if not url:
            raise svc.ServiceError("Бот ещё не подключён", 409, "no_bot")
        return {"svg": invites.qr_svg(url), "link": url}

    @api.post("/admin/invites/rotate")
    async def admin_invites_rotate(body: KeyOnly, admin: dict = Depends(staff("invites"))):
        return {"rotated": invites.rotate_all(conn, admin, body.idempotency_key), **invite_list()}

    # ------------------------------------------------------------ Telegram profiles (ТЗ 27.10 §11)

    @api.post("/profile-link")
    async def profile_link(body: ProfileLink, user: dict = Depends(current_user)):
        """No username: the bot sends the viewer a card whose name opens the profile. Staff — people they manage
        (strangers from «Попытки доступа» for those who see that log); anyone — their referrer and their referrals."""
        target = svc.get_user_by_tg(conn, body.telegram_id)
        if target is not None:
            mine = target["id"] == user.get("referrer_id") or target.get("referrer_id") == user["id"]
            if not (mine or perms.sees_everyone(user) or perms.manages(user, target)):
                raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
            person = target
        else:
            if not perms.can(user, "access_log"):
                raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
            row = conn.execute("SELECT * FROM access_attempts WHERE telegram_id = ? ORDER BY last_at DESC LIMIT 1",
                               (body.telegram_id,)).fetchone()
            if row is None:
                raise svc.ServiceError("Человек не найден", 404, "not_found")
            person = dict(row)
        card = await notifier.profile_card(user["telegram_id"], person)
        return {**card, "bot_username": app.state.bot_username}

    # ------------------------------------------------------------ groups by work days (ТЗ 27.10 §26–27)

    async def groups_view() -> dict:
        data = groups.board(conn)
        rights = {}
        for kind, g in data["groups"].items():
            if g and notifier.bot is not None:
                rights[kind] = await groups.bot_rights(notifier.bot, g["chat_id"])
        return {**data, "rights": rights, "bot": notifier.bot is not None}

    @api.get("/admin/groups")
    async def admin_groups(_: dict = Depends(staff("groups"))):
        return await groups_view()

    @api.post("/admin/groups/check")
    async def admin_groups_check(_: dict = Depends(staff("groups"))):
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 409, "no_bot")
        checked = await groups.check(conn, notifier.bot)
        return {"checked": checked, **await groups_view()}

    @api.post("/admin/groups/invite")
    async def admin_groups_invite(body: GroupAction, admin: dict = Depends(staff("groups"))):
        if body.kind not in groups.KINDS:
            raise svc.ServiceError("Неизвестная группа", 422, "bad_group")
        user = require(admin, "groups", body.user_id)
        inv = await groups.invite(conn, notifier.bot, user, body.kind, admin)
        sent = await notifier.group_invited(user, body.kind, inv)
        if not sent:
            raise svc.ServiceError("Ссылка создана, но бот не смог написать человеку — пусть нажмёт /start в боте",
                                   409, "not_delivered")
        return await groups_view()

    @api.post("/admin/groups/mode")
    async def admin_groups_mode(body: GroupMode, admin: dict = Depends(staff("groups"))):
        require(admin, "groups", body.user_id)
        groups.set_mode(conn, admin, body.user_id, body.mode, body.idempotency_key)
        return await groups_view()

    @api.post("/admin/groups/not-newbie")
    async def admin_groups_not_newbie(body: NotNewbie, admin: dict = Depends(staff("groups"))):
        require(admin, "groups", body.user_id)
        groups.set_not_newbie(conn, admin, body.user_id, body.value, body.idempotency_key)
        return await groups_view()

    @api.post("/admin/groups/remove")
    async def admin_groups_remove(body: GroupAction, admin: dict = Depends(staff("groups"))):
        if body.kind not in groups.KINDS:
            raise svc.ServiceError("Неизвестная группа", 422, "bad_group")
        user = require(admin, "groups", body.user_id)
        await groups.remove(conn, notifier.bot, user, body.kind, admin)
        return await groups_view()

    # ------------------------------------------------------------ «Работа»: «Яндекс Алиса» (ТЗ 27.10 §28–44) and
    # «Яндекс Плюс» — one set of routes, the product in the path (/work/alice/…, /work/plus/…) or in ?product=

    def alice_me(user: dict, product: str = alice.PRODUCT) -> dict:
        task = alice.active(conn, user["id"], product)
        return {"product": product, "title": products.PRODUCTS[product],
                "task": alice.view(conn, task) if task else None,
                "has_qr": alice.assigned_qr(conn, user["id"], product) is not None,
                "stats": alice.my_stats(conn, user["id"], today_local(), product=product),
                "history": alice.history(conn, user["id"], product=product)}

    def alice_task(user: dict, task: dict) -> dict:
        return {"task": alice.view(conn, task), "stats": alice.my_stats(conn, user["id"], today_local(), product=task["product"])}

    @api.get("/work")
    async def work(user: dict = Depends(current_user)):
        mine = products.of_user(conn, user["id"])
        return {"items": [{"product": p, "title": products.PRODUCTS[p]} for p in mine]}

    @api.get("/work/{product}")
    async def work_alice(product: str, date_from: str | None = Query(None, alias="from"),
                         date_to: str | None = Query(None, alias="to"), user: dict = Depends(current_user)):
        alice.check(product)
        products.require(conn, user, product)
        out = alice_me(user, product)
        if date_from and date_to:
            out["stats"] = alice.my_stats(conn, user["id"], today_local(), svc.parse_date(date_from), svc.parse_date(date_to),
                                          product=product)
        return out

    @api.post("/work/{product}/start")
    async def work_alice_start(product: str, body: KeyOnly, user: dict = Depends(current_user)):
        return alice_task(user, alice.start(conn, user, body.idempotency_key, alice.check(product)))

    @api.post("/work/{product}/{task_id}/scanned")
    async def work_alice_scanned(product: str, task_id: int, user: dict = Depends(current_user)):
        return alice_task(user, alice.scanned(conn, user, task_id, alice.check(product)))

    @api.put("/work/{product}/{task_id}/photo/{stage}")
    async def work_alice_photo(product: str, task_id: int, stage: int, request: Request, user: dict = Depends(current_user)):
        alice.check(product)
        data, ext = await read_photo(request, required=True)
        return alice_task(user, alice.put_photo(conn, user, task_id, stage, data, ext, product))

    @api.delete("/work/{product}/{task_id}/photo/{stage}")
    async def work_alice_photo_delete(product: str, task_id: int, stage: int, user: dict = Depends(current_user)):
        return alice_task(user, alice.delete_photo(conn, user, task_id, stage, alice.check(product)))

    @api.post("/work/{product}/{task_id}/goto/{stage}")
    async def work_alice_goto(product: str, task_id: int, stage: int, user: dict = Depends(current_user)):
        """§19: back to an earlier stage (0 — the QR code); the photos stay."""
        return alice_task(user, alice.goto(conn, user, task_id, stage, alice.check(product)))

    @api.post("/work/{product}/{task_id}/next")
    async def work_alice_next(product: str, task_id: int, user: dict = Depends(current_user)):
        return alice_task(user, alice.fix_stage(conn, user, task_id, alice.check(product)))

    @api.post("/work/{product}/{task_id}/finish")
    async def work_alice_finish(product: str, task_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        task = alice.finish(conn, user, task_id, body.idempotency_key, alice.check(product))
        if task["status"] in ("sending", "send_failed"):
            task = await alice.deliver(conn, notifier.bot, task_id, notifier)
        return alice_task(user, task)

    @api.post("/work/{product}/{task_id}/retry")
    async def work_alice_retry(product: str, task_id: int, user: dict = Depends(current_user)):
        alice.owned(conn, user, task_id, alice.check(product))
        return alice_task(user, await alice.deliver(conn, notifier.bot, task_id, notifier))

    @api.post("/work/{product}/{task_id}/abandon")
    async def work_alice_abandon(product: str, task_id: int, user: dict = Depends(current_user)):
        alice.abandon(conn, user, task_id, alice.check(product))
        return alice_me(user, product)

    @api.get("/media/alice/{photo_id}")
    async def alice_photo(photo_id: int, exp: int, sig: str):
        if not media.verify(photo_id, exp, sig, kind="alice"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT * FROM alice_photos WHERE id = ?", (photo_id,)).fetchone()
        if row is None:
            raise svc.ServiceError("Фото не найдено", 404, "not_found")
        if row["temp_path"] and Path(row["temp_path"]).is_file():  # not sent yet: the file waiting on the server
            path = Path(row["temp_path"])
            return FileResponse(path, media_type=media.TYPES.get(path.suffix.lstrip("."), "image/jpeg"),
                                headers={"Cache-Control": "private, max-age=600"})
        return await media_response(row["file_id"], "photo")

    @api.get("/media/aliceqr/{qr_id}")
    async def alice_qr_image(qr_id: int, exp: int, sig: str):
        if not media.verify(qr_id, exp, sig, kind="aliceqr"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        qr = alice.get_qr(conn, qr_id)
        return await media_response(qr["image"] if qr else None, "photo")

    @api.get("/admin/team/{user_id}/products")
    async def admin_user_products(user_id: int, admin: dict = Depends(staff("products"))):
        products_on()
        require(admin, "products", user_id)
        return products.view(conn, user_id)

    @api.post("/admin/team/{user_id}/products")
    async def admin_user_products_set(user_id: int, body: ProductAccess, admin: dict = Depends(staff("products"))):
        products_on()
        user, changed = products.set_access(conn, admin, user_id, body.product, body.allow, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.product_access(user, body.product, body.allow, admin))
        return products.view(conn, user_id)

    def staff_task(task_id: int) -> dict:
        task = alice.get(conn, task_id)
        if task is None:
            raise svc.ServiceError("Задание не найдено", 404, "not_found")
        return task

    @api.get("/admin/alice")
    async def admin_alice(product: str = alice.PRODUCT, _: dict = Depends(staff("alice"))):
        alice.check(product)
        forum = alice.forum(conn, product)
        counts = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM alice_tasks WHERE product = ? GROUP BY status",
                                                   (product,))}
        people = [{"id": u["id"], "name": svc.full_name(u)} for u in svc.list_users(conn) if products.has(conn, u, product)]
        return {"product": product, "title": products.PRODUCTS[product], "command": alice.KINDS[product]["command"],
                "forum": forum, "counts": counts, "people": people, "rate": alice.rate_of(conn, product)}

    @api.get("/admin/alice/queue")
    async def admin_alice_queue(status: str | None = "moderation", user_id: int | None = None, qr_id: int | None = None,
                                date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
                                product: str = alice.PRODUCT, _: dict = Depends(staff("alice"))):
        if status == "all":  # «Все»: every status (the deleted ones stay under «Удалённые»)
            status = None
        if status and status not in alice.STATUS:
            raise svc.ServiceError("Неизвестный статус", 422, "bad_status")
        return {"items": alice.queue(conn, status or None, user_id, qr_id,
                                     svc.parse_date(date_from) if date_from else None,
                                     svc.parse_date(date_to) if date_to else None, product=alice.check(product))}

    @api.post("/admin/alice/{task_id}/decide")
    async def admin_alice_decide(task_id: int, body: AliceDecide, admin: dict = Depends(staff("alice"))):
        products_on()
        task, changed = alice.moderate(conn, admin, task_id, body.approve, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.alice_decided(task))
            notifier.spawn(alice.post_status(conn, notifier.bot, task_id))
        return {"task": alice.view(conn, task, staff=True)}

    @api.post("/admin/alice/{task_id}/retry")
    async def admin_alice_retry(task_id: int, body: KeyOnly, admin: dict = Depends(staff("alice"))):
        products_on()
        """В56: «Не отправлено» after all automatic attempts — an admin sends it again."""
        task = staff_task(task_id)
        if task["status"] not in ("sending", "send_failed"):
            raise svc.ServiceError("Это выполнение не ждёт отправки", 409, "bad_status")
        with transaction(conn):
            conn.execute("UPDATE alice_tasks SET send_attempts = 0 WHERE id = ?", (task_id,))
        task = await alice.deliver(conn, notifier.bot, task_id, notifier)
        return {"task": alice.view(conn, task, staff=True)}

    @api.get("/admin/alice/qr")
    async def admin_alice_qrs(archived: bool = False, product: str = alice.PRODUCT, _: dict = Depends(staff("alice"))):
        return {"items": alice.qr_list(conn, archived, alice.check(product))}

    @api.post("/admin/alice/qr")
    async def admin_alice_qr_create(request: Request, idempotency_key: str, number: str | None = None,
                                    product: str = alice.PRODUCT, admin: dict = Depends(staff("alice"))):
        alice.check(product)
        data, ext = await read_photo(request, required=True)
        # kept in Telegram like every other photo here: survives a rebuild and the loss of the server
        image = await notifier.store_photo(admin["telegram_id"], data, ext,
                                           f"🔳 QR-код {alice.KINDS[product]['of']} {number or ''}".strip())
        alice.create_qr(conn, admin, image, number, idempotency_key, product)
        return {"items": alice.qr_list(conn, product=product)}

    def qr_product(qr_id: int) -> str:
        qr = alice.get_qr(conn, qr_id)
        if qr is None:
            raise svc.ServiceError("QR-код не найден", 404, "not_found")
        return qr["product"]

    @api.put("/admin/alice/qr/{qr_id}/image")
    async def admin_alice_qr_image(qr_id: int, request: Request, idempotency_key: str, admin: dict = Depends(staff("alice"))):
        products_on()
        product = qr_product(qr_id)
        data, ext = await read_photo(request, required=True)
        image = await notifier.store_photo(admin["telegram_id"], data, ext, f"🔳 Новая картинка QR-кода {alice.KINDS[product]['of']}")
        alice.update_qr(conn, admin, qr_id, idempotency_key, image=image)
        return {"items": alice.qr_list(conn, product=product)}

    @api.patch("/admin/alice/qr/{qr_id}")
    async def admin_alice_qr_patch(qr_id: int, body: AliceQrPatch, admin: dict = Depends(staff("alice"))):
        products_on()
        product = qr_product(qr_id)
        alice.update_qr(conn, admin, qr_id, body.idempotency_key, number_=body.number, archive=body.archive)
        return {"items": alice.qr_list(conn, product=product)}

    @api.post("/admin/alice/qr/{qr_id}/assign")
    async def admin_alice_qr_assign(qr_id: int, body: AliceAssign, admin: dict = Depends(staff("alice"))):
        products_on()
        product = qr_product(qr_id)
        if alice.assign(conn, admin, qr_id, body.user_id, body.on, body.idempotency_key):
            notifier.spawn(notifier.alice_qr_changed(svc.get_user(conn, body.user_id), body.on, product))
        return {"items": alice.qr_list(conn, product=product)}

    @api.get("/admin/alice/qr/{qr_id}/history")
    async def admin_alice_qr_history(qr_id: int, _: dict = Depends(staff("alice"))):
        products_on()
        return {"items": alice.qr_history(conn, qr_id)}

    @api.get("/admin/alice/queries")
    async def admin_alice_queries(_: dict = Depends(staff("alice"))):
        products_on()
        return {"items": alice.queries(conn)}

    @api.put("/admin/alice/queries")
    async def admin_alice_queries_set(body: AliceQueries, admin: dict = Depends(staff("alice"))):
        products_on()
        return {"items": alice.set_queries(conn, admin, body.text, body.idempotency_key)}

    @api.get("/admin/alice/stats")
    async def admin_alice_stats(date_from: str = Query(alias="from"), date_to: str = Query(alias="to"),
                                product: str = alice.PRODUCT, _: dict = Depends(staff("alice"))):
        return alice.admin_stats(conn, svc.parse_date(date_from), svc.parse_date(date_to), alice.check(product))

    @api.post("/admin/alice/payout/preview")
    async def admin_alice_payout_preview(body: AlicePayout, _: dict = Depends(staff("money"))):
        return alice.reconcile(conn, svc.parse_date(body.date_from), svc.parse_date(body.date_to), body.confirmed,
                               product=alice.check(body.product))

    @api.post("/admin/alice/payout/commit")
    async def admin_alice_payout_commit(body: AlicePayout, owner: dict = Depends(staff("money"))):
        if not body.idempotency_key:
            raise svc.ServiceError("Нет ключа операции", 422, "key_required")
        batch_id, created = alice.commit_payout(conn, owner, body.title or "", svc.parse_date(body.date_from),
                                                svc.parse_date(body.date_to), body.confirmed, body.proof_media,
                                                body.idempotency_key, alice.check(body.product))
        batch = payouts.batch(conn, batch_id)
        if created:  # a repeated tap sends nothing again (§25)
            notifier.spawn(notifier.alice_paid(batch))
            for (tid,) in conn.execute("SELECT id FROM alice_tasks WHERE payout_id = ?", (batch_id,)).fetchall():
                notifier.spawn(alice.post_status(conn, notifier.bot, tid))  # §21: «💰 Оплачено» in the forum too
        return {"batch": batch, "bank_text": payouts.bank_text(batch)}

    @api.post("/admin/alice/{task_id}/delete")
    async def admin_alice_delete(task_id: int, body: AliceDelete, admin: dict = Depends(staff("alice"))):
        """§23: deleted softly; the photos go to «Архив», the publication leaves the employee's topic."""
        products_on()
        task, changed = alice.delete_task(conn, admin, task_id, body.reason, body.idempotency_key)
        task = await alice.archive_and_unpublish(conn, notifier.bot, task_id, admin)
        if changed:
            notifier.spawn(notifier.alice_deleted(task, admin))
        return {"task": alice.view(conn, task, staff=True)}

    @api.get("/admin/access-attempts")
    async def admin_access_attempts(user: dict = Depends(staff("access_log"))):
        # ТЗ 30.10 §3: an owner may let a person in on behalf of any active employee (the inviter)
        people = [{"id": u["id"], "name": svc.full_name(u), "username": u["username"]}
                  for u in svc.list_users(conn) if u["status"] == "approved" and u["account_state"] == "active"] \
            if perms.can(user, "invites") else []
        return {"items": invites.attempts(conn), "people": people, "me": user["id"]}

    @api.post("/admin/access-attempts/restore")
    async def admin_access_restore(body: RestoreBody, owner: dict = Depends(staff("invites"))):
        """ТЗ 30.10 §3: only an owner, after the confirmation in the app. The person gets the usual questionnaire."""
        result = invites.restore_access(conn, owner, body.telegram_id, body.referrer_id, body.idempotency_key)
        delivered = await notifier.access_restored(body.telegram_id)
        invites.restore_result(conn, body.telegram_id, delivered)
        return {"delivered": delivered, "link": invites.url(app.state.bot_username, result["link"]),
                "referrer": svc.full_name(result["referrer"]), "items": invites.attempts(conn)}

    @api.patch("/me/work-status")
    async def work_status(body: WorkStatus, user: dict = Depends(current_user)):
        return {"user": public_user(svc.set_work_status(conn, user, body.work_status, body.idempotency_key))}

    @api.patch("/me/notifications")
    async def my_notifications(body: NotifyBody, user: dict = Depends(current_user)):
        return {"user": public_user(svc.set_notify(conn, user, body.enabled))}

    @api.get("/points")
    async def points(_: dict = Depends(current_user)):
        # 19.11: every point carries its allowance (steps + weekdays) for the badges in the shift form
        return {"items": [svc.public_point(p) for p in svc.list_points(conn)]}

    @api.get("/me/penalties")
    async def my_penalties(user: dict = Depends(current_user)):
        return {"items": svc.user_penalties(conn, user["id"])}

    @api.get("/me/payment-profile")
    async def my_payment_profile(user: dict = Depends(current_user)):
        return profiles.payment_view(conn, user)

    @api.put("/me/payment-profile")
    async def save_payment_profile(body: ProfileBody, user: dict = Depends(current_user)):
        """ТЗ 28.10 §7: a change is a request; the old details are used until the owner approves (an owner saves at once)."""
        if perms.can(user, "money"):
            payouts.save_profile(conn, user, user["id"], body.phone, body.bank, body.recipient, body.idempotency_key,
                                 body.bank_name)
        else:
            req, created = profiles.submit_payment(conn, user, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)
            if created:
                notifier.spawn(notifier.profile_requested(profiles.public_request(conn, req, full=False)))
        return profiles.payment_view(conn, user)

    @api.get("/me/profile")
    async def my_profile(user: dict = Depends(current_user)):
        return profiles.view(conn, user)

    @api.post("/me/profile")
    async def submit_my_profile(body: PersonBody, user: dict = Depends(current_user)):
        req, created = profiles.submit(conn, user, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)
        if created:
            notifier.spawn(notifier.profile_requested(profiles.public_request(conn, req)))
        return profiles.view(conn, svc.get_user(conn, user["id"]))

    @api.get("/me/contacts")
    async def my_contacts(user: dict = Depends(current_user)):
        # 25.12 (№16): сотрудник открыл форму контактов (из уведомления или плашки) — активная заявка
        # на замену номера переходит «Отправлен» → «Ждёт номер»
        return contacts.view(conn, user, seen=True)

    @api.post("/me/contacts")
    async def submit_my_contacts(body: ContactsBody, user: dict = Depends(current_user)):
        """10.12: the numbers for calls are a request too — a superior calls, makes sure and confirms."""
        raw = {"contacts": [c.model_dump() for c in body.contacts]}
        req, created = contacts.submit(conn, user, raw, body.idempotency_key)
        if created:
            notifier.spawn(notifier.profile_requested(profiles.public_request(conn, req)))
        return contacts.view(conn, svc.get_user(conn, user["id"]))

    @api.get("/events")
    async def my_events(user: dict = Depends(current_user)):
        return {"items": [events.view(conn, e, user) for e in events.visible(conn, user)]}

    @api.get("/events/{event_id}")
    async def my_event(event_id: int, user: dict = Depends(current_user)):
        return {"event": events.view(conn, events.readable(conn, user, event_id), user)}

    @api.get("/archive")
    async def my_archive(user: dict = Depends(current_user)):
        """ТЗ №22: hidden and long finished goals and events, with their results."""
        return {"events": [events.view(conn, e, user) for e in events.archived(conn, user)],
                "goals": goals.archived(conn, user)}

    @api.get("/media/prize_{kind}/{item_id}")
    async def prize_photo(kind: str, item_id: int, exp: int, sig: str):
        if kind not in lifecycle.TABLES or not media.verify(item_id, exp, sig, kind=f"prize_{kind}"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = dict(conn.execute(f"SELECT * FROM {lifecycle.TABLES[kind]} WHERE id = ?", (item_id,)).fetchone() or {})
        return await media_response(row.get("prize_photo"), row.get("prize_media_kind"))

    @api.post("/events/{event_id}/entries")
    async def event_entry(event_id: int, request: Request, value: int = Query(...), idempotency_key: str = Query(...),
                          user: dict = Depends(current_user)):
        if svc._seen(conn, idempotency_key):
            return {"event": events.view(conn, events.get(conn, event_id), user), "changed": False}
        event = events.check_entry(conn, events.get(conn, event_id), user, now_local())
        if event["mode"] == "first_to_reach" and value < event["target"]:
            raise svc.ServiceError(f"Цель гонки — {event['target']} шт.", 409, "below_target")
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(user["telegram_id"], data, ext,
                                             f"🏁 Ваша заявка в событии «{event['title']}»: {value} шт.")
        entry, changed = events.submit(conn, user, event_id, value, file_id, idempotency_key)
        if changed:
            notifier.spawn(notifier.event_entry(entry))
        return {"event": events.view(conn, events.get(conn, event_id), user), "changed": changed}

    @api.get("/media/event/{entry_id}")
    async def event_photo(entry_id: int, exp: int, sig: str):
        if not media.verify(entry_id, exp, sig, kind="event"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        entry = events.get_entry(conn, entry_id)
        found = await notifier.fetch_photo(entry["photo_file_id"]) if entry else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    # 10.12: «Дуэль» — one against one by consent: the answer to the challenge, the result, the duel's picture

    @api.get("/duels")
    async def my_duels(user: dict = Depends(current_user)):
        return {"items": [duels.view(conn, d, user) for d in duels.mine(conn, user)]}

    @api.get("/duels/{duel_id}")
    async def my_duel(duel_id: int, user: dict = Depends(current_user)):
        return {"duel": duels.view(conn, duels.readable(conn, user, duel_id), user)}

    @api.post("/duels/{duel_id}/accept")
    async def accept_duel(duel_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        duel, changed = duels.accept(conn, user, duel_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.duel_answered(duel, svc.get_user(conn, user["id"]), refused=False))
        return {"duel": duels.view(conn, duel, user), "changed": changed}

    @api.post("/duels/{duel_id}/decline")
    async def decline_duel(duel_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        duel, changed = duels.decline(conn, user, duel_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.duel_answered(duel, svc.get_user(conn, user["id"]), refused=True))
        return {"duel": duels.view(conn, duel, user), "changed": changed}

    @api.post("/duels/{duel_id}/entries")
    async def duel_entry(duel_id: int, request: Request, value: int = Query(...), idempotency_key: str = Query(...),
                         user: dict = Depends(current_user)):
        if svc._seen(conn, idempotency_key):
            return {"duel": duels.view(conn, duels.readable(conn, user, duel_id), user), "changed": False}
        duel = duels.readable(conn, user, duel_id)
        duels.check_submit(conn, duel, user, now_local())  # before the upload: nothing goes to Telegram for nothing
        if duel["format"] == "first" and value < duel["target"]:
            raise svc.ServiceError(f"Цель дуэли — {duel['target']} шт.", 409, "below_target")
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(user["telegram_id"], data, ext,
                                             f"⚔️ Ваша заявка в дуэли «{duel['title']}»: {value} шт.")
        entry, changed = duels.submit(conn, user, duel_id, value, file_id, idempotency_key)
        if changed:
            notifier.spawn(notifier.duel_entry(entry))
        return {"duel": duels.view(conn, duels.get(conn, duel_id), user), "changed": changed}

    @api.get("/media/duel/{duel_id}")
    async def duel_photo(duel_id: int, exp: int, sig: str):
        if not media.verify(duel_id, exp, sig, kind="duel"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        duel = duels.get(conn, duel_id)
        found = await notifier.fetch_photo(duel["photo_file_id"]) if duel and duel["photo_file_id"] else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/media/duel_entry/{entry_id}")
    async def duel_entry_photo(entry_id: int, exp: int, sig: str):
        if not media.verify(entry_id, exp, sig, kind="duel_entry"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        entry = duels.get_entry(conn, entry_id)
        found = await notifier.fetch_photo(entry["photo_file_id"]) if entry else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/goals")
    async def my_goals(user: dict = Depends(current_user)):
        return {"items": goals.for_user(conn, user)}

    @api.post("/goals/{goal_id}/join")
    async def join_goal(goal_id: int, user: dict = Depends(current_user)):
        goals.join(conn, user, goal_id)
        return {"goal": goals.view(conn, goals.get(conn, goal_id), user)}

    @api.get("/me/finances")
    async def my_finances(user: dict = Depends(current_user)):
        # a trainer's fine is invisible to the employee until an owner approves it (ТЗ 5.3)
        items = finance.journal(conn, user_id=user["id"],
                                statuses=("draft", "active", "paid", "offset", "cancelled"), limit=200)
        # ТЗ 27.10 §19: fines in units, no rubles balance — the employee's own summary
        summary = {**finance.employee_summary(conn, user["id"]), **payouts.employee_view(conn, user["id"], today_local())}
        return {"summary": summary, "items": [finance.for_employee(t) for t in items]}

    @api.get("/me/payouts")
    async def my_payouts(user: dict = Depends(current_user)):
        """25.12 (ТЗ «Пешеходы» №13): история выплат сотрудника с разбивкой и суммы «заработано / выплачено /
        к выплате». Старые выплаты — строго по сохранённым значениям, ничего не пересчитывается (§23 п. 17)."""
        return payouts.employee_payouts(conn, user["id"])

    @api.get("/me/payouts/{item_id}")
    async def my_payout(item_id: int, user: dict = Depends(current_user)):
        """25.12 (№13): карточка выплаты с расчётом — та же разбивка плюс ставки и формула."""
        return payouts.employee_payout(conn, user["id"], item_id)

    # ------------------------------------------------------------ schedule

    @api.get("/schedule/week")
    async def week(offset: int = Query(0, ge=-52, le=svc.BOOKING_WEEKS_AHEAD), user: dict = Depends(current_user)):
        s = app_settings.get_all(conn)
        staff = perms.is_staff(user)
        return svc.week_view(conn, user, offset,
                             hide_names=not staff and not s["show_colleague_names"],
                             hide_times=not staff and s["hide_colleague_times"],
                             hide_locations=not staff and s["hide_colleague_locations"])

    @api.get("/history")
    async def history(weeks_back: int = Query(8, ge=1, le=52), user: dict = Depends(current_user)):
        return {"weeks": svc.history(conn, user, weeks_back)}

    @api.post("/shifts/create")
    async def create(body: CreateShift, user: dict = Depends(current_user)):
        day = svc.parse_date(body.shift_date)
        return respond(svc.create_shift(conn, user, day, _payload(body), body.idempotency_key))

    @api.patch("/shifts/{shift_id}")
    async def edit(shift_id: int, body: ShiftPayload, user: dict = Depends(current_user)):
        before = svc.get_shift(conn, shift_id)
        return respond(svc.edit_shift(conn, user, shift_id, _payload(body), body.idempotency_key), before)

    @api.post("/shifts/{shift_id}/contact-admin")
    async def contact_admin(shift_id: int, body: ContactAdminBody, user: dict = Depends(current_user)):
        """After the deadline: the person explains, the admins (and the network's trainer) decide."""
        shift = svc.contact_admin(conn, user, shift_id, body.text, body.idempotency_key)
        notifier.spawn(notifier.admin_contacted(shift, " ".join(body.text.split())[:svc.MAX_CONTACT]))
        return {"ok": True}

    @api.post("/shifts/{shift_id}/cancel")
    async def cancel(shift_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        return respond(svc.cancel_shift(conn, user, shift_id, body.idempotency_key))

    @api.post("/shifts/{shift_id}/restore")
    async def restore(shift_id: int, body: ShiftPayload, user: dict = Depends(current_user)):
        return respond(svc.restore_shift(conn, user, shift_id, _payload(body), body.idempotency_key))

    # ---------------------------------------------------------------- 01.12: team-limit exception requests

    @api.post("/limit-requests")
    async def limit_request(body: LimitRequestBody, user: dict = Depends(current_user)):
        row, changed = limits.create_request(conn, user, svc.parse_date(body.date), body.volume, body.comment,
                                             body.idempotency_key, point=body.point)
        if changed:
            notifier.spawn(notifier.limit_request_new(row))
        return {"request": limits.public_request(row), "changed": changed}

    @api.post("/limit-requests/{request_id}/cancel")
    async def limit_cancel(request_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        row, changed = limits.cancel_request(conn, user, request_id, body.idempotency_key)
        return {"request": limits.public_request(row), "changed": changed}

    @api.get("/limit-requests/mine")
    async def limit_mine(user: dict = Depends(current_user)):
        return {"items": [limits.public_request(r) for r in limits.list_requests(conn, user_id=user["id"])]}

    @api.get("/admin/limit-requests")
    async def limit_list(status: str | None = None, admin: dict = Depends(staff("schedule"))):
        # 19.12: владелец/админ видят все запросы; тренер/инструктор — только по своим людям (сеть)
        ids = None if perms.can(admin, "settings") else pending.scope(conn, admin, "schedule")
        items = []
        for r in limits.list_requests(conn, status=status, ids=ids):
            d = date.fromisoformat(r["shift_date"])
            limit = limits.limit_for(conn, d) or 0
            reserved = limits.reserved_on(conn, d)
            decider = svc.get_user_by_tg(conn, r["decided_by"]) if r["decided_by"] else None
            items.append({**limits.public_request(r), "name": svc.full_name(r), "username": r["username"],
                          "telegram_id": r["telegram_id"], "limit": limit, "reserved": reserved,
                          "available": max(0, limit - reserved),
                          "decided_by_name": svc.full_name(decider) if decider else None})
        return {"items": items}

    @api.post("/admin/limit-requests/{request_id}/decide")
    async def limit_decide(request_id: int, body: LimitDecideBody, admin: dict = Depends(staff("schedule"))):
        row, changed = limits.decide(conn, admin, request_id, body.approve, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.limit_request_decided(row, admin))
        return {"request": limits.public_request(row), "changed": changed}

    # ---------------------------------------------------------------- 01.12 LADDER (docs/tz-ladder.md)

    @api.get("/ladder/me")
    async def ladder_me(user: dict = Depends(current_user)):
        return ladder.me_view(conn, user)

    # 16.12 (ТЗ заказчика): заявка на инструкторство с порога статуса (ladder_instructor_from), решает владелец
    @api.post("/ladder/instructor-request")
    async def ladder_instructor_request(body: KeyOnly, user: dict = Depends(current_user)):
        req, changed = ladder.request_instructor(conn, user, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.instructor_requested(req))
        return {"request": req, "changed": changed}

    @api.post("/ladder/instructor-request/cancel")
    async def ladder_instructor_cancel(body: KeyOnly, user: dict = Depends(current_user)):
        req, changed = ladder.cancel_instructor(conn, user, body.idempotency_key)
        return {"request": req, "changed": changed}

    @api.get("/admin/instructor-requests")
    async def admin_instructor_requests(owner: dict = Depends(staff("roles"))):
        return {"items": ladder.instructor_list(conn, owner)}

    @api.post("/admin/instructor-requests/{request_id}/decide")
    async def admin_instructor_decide(request_id: int, body: InstructorDecision, owner: dict = Depends(staff("roles"))):
        req, changed = ladder.decide_instructor(conn, owner, request_id, body.approve, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.instructor_decided(req))
        return {"items": ladder.instructor_list(conn, owner)}

    @api.get("/ladder/me/history")
    async def ladder_my_history(period: str = "all", user: dict = Depends(current_user)):
        return lp.journal(conn, user, user["id"], period)

    @api.get("/ladder/me/status-history")
    async def ladder_my_status_history(user: dict = Depends(current_user)):
        return {"items": ladder.status_history(conn, user["id"], staff_view=False)}

    @api.get("/ladder/leaderboard")
    async def ladder_leaderboard(user: dict = Depends(current_user), network: bool = False):
        """10.12: `network=true` — «моя сеть»: the rating of the viewer's own network (their own row included)."""
        return ladder.leaderboard(conn, user, network)

    @api.get("/ladder/me/achievements")
    async def ladder_my_achievements(user: dict = Depends(current_user)):
        return achievements.my_achievements(conn, user)

    @api.get("/ladder/user/{user_id}/achievements")
    async def ladder_user_achievements(user_id: int, user: dict = Depends(current_user)):
        """10.12: достижения человека из строки рейтинга. Хотфикс 10.12 (заказчик): защита закрывает переход
        в Telegram-профиль, а не просмотр достижений — не-стафф видит чужие достижения и при защите;
        при hide_names имя анонимное, как в рейтинге (идентичность не раскрывается)."""
        s = app_settings.get_all(conn)
        target = svc.get_user(conn, user_id)
        if target is None or target["status"] != "approved" or target["account_state"] == "blocked" or target["hidden_at"]:
            raise svc.ServiceError("Сотрудник не найден", 404, "not_found")
        hide = not perms.is_staff(user) and s["ladder_hide_names"]
        name = f"Сотрудник №{target['ladder_anon_no']}" if hide else svc.short_name(target)
        return {"name": name, "items": achievements.user_achievements(conn, user_id)}

    @api.get("/admin/ladder")
    async def admin_ladder(admin: dict = Depends(staff("ladder"))):
        # 18.12: how many recognitions are left before the pause — «Заполнить по скриншоту» spends the same limit
        return {"items": [{**it, "user": public_user(it["user"])} for it in ladder.overview(conn, admin)],
                "ocr_budget": ocr.budget(conn) if ocr.configured() else None}

    @api.get("/admin/ladder/recommendations")
    async def admin_ladder_recs(status: str | None = None, admin: dict = Depends(staff("ladder"))):
        return {"items": ladder.list_recommendations(conn, status)}

    @api.post("/admin/ladder/recommendations/{rec_id}/decide")
    async def admin_ladder_decide(rec_id: int, body: LadderDecideBody, admin: dict = Depends(staff("ladder"))):
        rec, history, changed = ladder.decide_recommendation(conn, admin, rec_id, body.approve, body.target_status,
                                                             body.reason, body.idempotency_key)
        if changed and body.approve and history:
            user = svc.get_user(conn, rec["user_id"])
            notifier.spawn(notifier.ladder_status_changed(user, history))
            notifier.spawn(notifier.ladder_sync_tags(user))
        return {"recommendation": ladder.public_rec(rec, conn) if rec else None, "changed": changed}

    @api.post("/admin/ladder/{uid}/exception")
    async def admin_ladder_exception(uid: int, body: LadderExceptionBody, admin: dict = Depends(staff("ladder"))):
        row, changed = ladder.grant_exception(conn, admin, uid, svc.parse_date(body.week_start), body.kind,
                                              body.reason, body.idempotency_key)
        return {"exception": row, "changed": changed}

    @api.post("/admin/ladder/{uid}/status")
    async def admin_ladder_manual_status(uid: int, body: LadderManualStatusBody, admin: dict = Depends(staff("ladder"))):
        user, changed = ladder.manual_status(conn, admin, uid, body.status, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.ladder_sync_tags(user))
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/ladder/{uid}/lp")
    async def admin_ladder_manual_lp(uid: int, body: LadderManualLpBody, admin: dict = Depends(staff("ladder"))):
        user, changed = ladder.manual_lp(conn, admin, uid, body.total, body.reason, body.idempotency_key)
        return {"user": public_user(user), "lp": ladder.balance(user), "changed": changed}

    @api.post("/admin/ladder/{uid}/lp-op")
    async def admin_lp_op(uid: int, body: LpOpBody, admin: dict = Depends(current_user)):
        tx, changed = lp.op(conn, admin, uid, body.kind, body.template_id, body.category, body.amount, body.reason,
                            body.comment, body.idempotency_key, recommended=body.recommended)
        if changed:
            notifier.spawn(notifier.lp_operation(tx, admin))
        return {"tx": lp.public_tx(tx) if tx else None, "changed": changed}

    @api.post("/admin/lp/{tx_id}/annul")
    async def admin_lp_annul(tx_id: int, body: LpAnnulBody, admin: dict = Depends(current_user)):
        tx, changed = lp.annul(conn, admin, tx_id, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.lp_annulled(tx, admin))
        return {"tx": lp.public_tx(tx) if tx else None, "changed": changed}

    @api.get("/admin/lp")
    async def admin_lp_journal(user_id: int | None = None, period: str = "all", kind: str | None = None,
                               admin: dict = Depends(current_user)):
        return lp.journal(conn, admin, user_id, period, kind)

    @api.get("/admin/lp-recommendations")
    async def admin_lp_recs(user_id: int, week: str | None = None, admin: dict = Depends(staff("lp"))):
        return lp.recommendations(conn, user_id, svc.parse_date(week) if week else None)

    @api.get("/admin/lp-templates")
    async def admin_lp_templates(kind: str | None = None, admin: dict = Depends(staff("lp"))):
        return {"items": lp.list_templates(conn, kind, include_disabled=perms.is_owner(admin))}

    @api.post("/admin/lp-templates")
    async def admin_lp_template_create(body: LpTemplateBody, admin: dict = Depends(current_user)):
        tpl, changed = lp.create_template(conn, admin, body.model_dump(), body.idempotency_key)
        return {"template": tpl, "changed": changed}

    @api.patch("/admin/lp-templates/{tid}")
    async def admin_lp_template_update(tid: int, body: LpTemplateBody, admin: dict = Depends(current_user)):
        tpl, changed = lp.update_template(conn, admin, tid, body.model_dump(), body.idempotency_key)
        return {"template": tpl, "changed": changed}

    @api.delete("/admin/lp-templates/{tid}")
    async def admin_lp_template_delete(tid: int, idempotency_key: str = Query(...), admin: dict = Depends(current_user)):
        return {"changed": lp.delete_template(conn, admin, tid, idempotency_key)}

    @api.get("/admin/ladder/{uid}/status-history")
    async def admin_ladder_status_history(uid: int, admin: dict = Depends(staff("ladder"))):
        return {"items": ladder.status_history(conn, uid, staff_view=True)}

    @api.post("/admin/ladder/{uid}/hide-history/{hid}")
    async def admin_ladder_hide(uid: int, hid: int, body: LadderHideBody, admin: dict = Depends(staff("ladder"))):
        _, changed = ladder.hide_history(conn, admin, uid, hid, body.on, body.idempotency_key)
        return {"changed": changed}

    @api.post("/admin/ladder/{uid}/delete-history/{hid}")
    async def admin_ladder_delete_history(uid: int, hid: int, body: KeyOnly, admin: dict = Depends(staff("ladder"))):
        _, changed = ladder.delete_history(conn, admin, uid, hid, body.idempotency_key)
        return {"changed": changed}

    @api.post("/admin/ladder/ocr-photo")
    async def admin_ladder_ocr(body: CareerOcrBody, confirm: bool = False, admin: dict = Depends(staff("ladder"))):
        """10.12: 1–3 скриншота качества (Фамилия И., сделано, опубликовано, % качества) → строки,
        сопоставленные с командой. Ничего не сохраняется — владелец подтверждает запись в недели.
        Картинки — base64 в JSON (как фото отчётов), без multipart-зависимостей.
        18.12: каждый скриншот — распознавание из общего лимита; `confirm=1` — приложение спросило
        (409 ocr_confirm), когда остаются последние."""
        photos = []
        for p in body.photos:
            try:
                data = base64.b64decode(p.data, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise svc.ServiceError("Картинка повреждена", 422, "bad_image") from exc
            if not data or len(data) > media.MAX_PHOTO:
                raise svc.ServiceError("Скриншот пустой или больше 10 МБ", 413, "too_large")
            ext = media.sniff(data)
            if ext is None:
                raise svc.ServiceError("Нужна картинка: JPG, PNG или WebP", 415, "bad_image")
            photos.append((data, "image/jpeg" if ext == "jpg" else f"image/{ext}"))
        try:
            out = await ocr.parse_career_photos(conn, photos, body.network_id, admin["id"], confirm)
        except svc.ServiceError as exc:
            ocr_pause_notice(exc)
            raise
        ocr_pause_notice(None)
        return out

    @api.post("/admin/ladder/week-source")
    async def admin_ladder_week_source(body: WeekSourceBody, admin: dict = Depends(staff("ladder"))):
        """10.12: объём недели LADDER = опубликовано со скриншота, качество = 100 − качество со скриншота."""
        weeks, changed = ladder.set_week_source(conn, admin, svc.parse_date(body.week_start),
                                                [r.model_dump() for r in body.rows], body.idempotency_key)
        return {"weeks": weeks, "changed": changed}

    # ---------------------------------------------------- 25.12 (ТЗ «Пешеходы» №10): «Замеры» по скриншотам

    @api.post("/admin/work-checks")
    async def admin_workcheck_upload(request: Request, user_id: int | None = None, shift_id: int | None = None,
                                     measured_at: str | None = None, confirm: bool = False,
                                     admin: dict = Depends(staff("work_checks"))):
        """Промежуточный замер по скриншоту (тренер/инструктор — свои люди, право work_checks). Картинка —
        сырым телом, параметры в query (как у отчётов смен и OCR ведомости); распознанное кладётся в
        черновик (status draft) — запись происходит только после /confirm. Повтор того же файла по этой
        смене — 409 duplicate."""
        data, ext = await read_photo(request, required=True)
        if user_id is not None:
            require(admin, "work_checks", user_id)
        file_id = await notifier.store_photo(admin["telegram_id"], data, ext,
                                             f"📷 Замер от {now_local():%d.%m %H:%M}")
        return await workchecks.upload(conn, admin, data, media.TYPES[ext], file_id,
                                       user_id, shift_id, measured_at, confirm)

    @api.get("/admin/work-checks")
    async def admin_workchecks_day(day: str | None = None, user_id: int | None = None,
                                   admin: dict = Depends(staff("work_checks"))):
        """Замеры за день (по умолчанию сегодня) + статистика по людям и командный результат day_actuals;
        тренер/инструктор видят своих (allowed_ids)."""
        if user_id is not None:
            require(admin, "work_checks", user_id)
        return workchecks.day_list(conn, svc.parse_date(day) if day else today_local(),
                                   visible_ids(admin, "work_checks"), user_id)

    @api.get("/admin/work-checks/{user_id}/history")
    async def admin_workchecks_history(user_id: int, admin: dict = Depends(staff("work_checks"))):
        require(admin, "work_checks", user_id)
        return workchecks.history(conn, user_id)

    @api.post("/admin/work-checks/{check_id}/confirm")
    async def admin_workcheck_confirm(check_id: int, body: WorkCheckConfirm, admin: dict = Depends(staff("work_checks"))):
        out = workchecks.confirm(conn, admin, check_id, body.user_id, body.units, body.kind, body.note,
                                 body.idempotency_key)
        return out

    @api.post("/admin/work-checks/{check_id}/correct")
    async def admin_workcheck_correct(check_id: int, body: WorkCheckCorrect, admin: dict = Depends(staff("work_checks"))):
        return workchecks.correct(conn, admin, check_id, body.units, body.kind, body.note, body.idempotency_key)

    @api.post("/admin/work-checks/{check_id}/discard")
    async def admin_workcheck_discard(check_id: int, body: KeyOnly, admin: dict = Depends(staff("work_checks"))):
        return workchecks.discard(conn, admin, check_id, body.idempotency_key)

    @api.get("/media/workcheck/{check_id}")
    async def workcheck_photo(check_id: int, exp: int, sig: str):
        if not media.verify(check_id, exp, sig, "workcheck"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT photo_media_id FROM work_checks WHERE id = ?", (check_id,)).fetchone()
        found = await notifier.fetch_photo(row["photo_media_id"]) if row and row["photo_media_id"] else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        data, mime = found
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    # ---------------------------------------------------------------- 01.12 LADDER achievements (этап 4)

    @api.get("/admin/achievements")
    async def admin_achievements(admin: dict = Depends(staff("achievements"))):
        return {"items": achievements.list_achievements(conn, include_archived=True),
                "conditions": achievements.CONDITIONS, "rarities": achievements.RARITY}

    @api.post("/admin/achievements")
    async def admin_achievement_create(body: AchievementBody, admin: dict = Depends(staff("achievements"))):
        ach, changed = achievements.create_achievement(conn, admin, body.model_dump(), body.idempotency_key)
        return {"achievement": ach, "changed": changed}

    @api.patch("/admin/achievements/{ach_id}")
    async def admin_achievement_update(ach_id: int, body: AchievementBody, admin: dict = Depends(staff("achievements"))):
        ach, changed = achievements.update_achievement(conn, admin, ach_id, body.model_dump(), body.idempotency_key)
        return {"achievement": ach, "changed": changed}

    @api.delete("/admin/achievements/{ach_id}")
    async def admin_achievement_delete(ach_id: int, idempotency_key: str = Query(...), admin: dict = Depends(staff("achievements"))):
        return {"changed": achievements.delete_achievement(conn, admin, ach_id, idempotency_key)}

    @api.get("/admin/achievement-claims")
    async def admin_achievement_claims(status: str | None = None, admin: dict = Depends(staff("achievement_confirm"))):
        return {"items": achievements.list_claims(conn, admin, status)}

    @api.post("/admin/achievement-claims")
    async def admin_achievement_manual(body: ManualClaimBody, admin: dict = Depends(staff("achievement_confirm"))):
        claim, changed = achievements.create_manual_claim(conn, admin, body.achievement_id, body.user_id,
                                                          body.reason, body.idempotency_key)
        return {"claim": claim, "changed": changed}

    @api.post("/admin/achievement-claims/{claim_id}/decide")
    async def admin_achievement_decide(claim_id: int, body: AchievementDecideBody, admin: dict = Depends(staff("achievement_confirm"))):
        claim, info, changed = achievements.decide_claim(conn, admin, claim_id, body.approve, body.reason, body.idempotency_key)
        if changed and body.approve and info:
            notifier.spawn(notifier.achievement_confirmed(svc.get_user(conn, claim["user_id"]), info["achievement"], body.reason))
        return {"claim": claim, "changed": changed}

    @api.post("/admin/achievement-claims/{claim_id}/revoke")
    async def admin_achievement_revoke(claim_id: int, body: KeyOnly, admin: dict = Depends(staff("achievement_confirm"))):
        """10.12: отзыв ошибочной выдачи — достижение и награда LP уходят, условие можно выполнить снова."""
        claim, changed, info = achievements.revoke_claim(conn, admin, claim_id, body.idempotency_key)
        if changed and info:
            notifier.spawn(notifier.achievement_revoked(svc.get_user(conn, claim["user_id"]),
                                                        info["achievement"], info["deducted_lp"]))
        return {"claim": claim, "changed": changed}

    @api.post("/shifts/{shift_id}/report")
    async def submit_report(shift_id: int, request: Request, fact_volume: int = Query(...),
                            idempotency_key: str = Query(...), user: dict = Depends(current_user)):
        if svc._seen(conn, idempotency_key):  # a retry of a report that already went through: don't upload again
            return {"shift": shift_out(svc.get_shift(conn, shift_id)), "changed": False}
        shift = reports.check_submittable(svc.get_shift(conn, shift_id), user, now_local())
        reports._check_value(fact_volume)
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(
            user["telegram_id"], data, ext,
            f"📸 Ваш отчёт за {shift['shift_date'][8:10]}.{shift['shift_date'][5:7]}: {fact_volume} шт.",
        )
        result = reports.submit(conn, user, shift_id, fact_volume, file_id, "app", idempotency_key)
        if result.changed:
            notifier.spawn(notifier.report_submitted(result.shift, result.report))
        return {"shift": shift_out(result.shift), "changed": result.changed}

    @api.get("/media/report/{report_id}")
    async def report_photo(report_id: int, exp: int, sig: str):
        if not media.verify(report_id, exp, sig):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        report = reports.get_report(conn, report_id)
        found = await notifier.fetch_photo(report["photo_file_id"]) if report and report["photo_file_id"] else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        data, mime = found
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})

    @api.post("/shifts/pre-declare-off")
    async def pre_declare(body: DateKey, user: dict = Depends(current_user)):
        return respond(svc.pre_declare_off(conn, user, svc.parse_date(body.shift_date), body.idempotency_key))

    @api.post("/shifts/{shift_id}/clear-off")
    async def clear_off(shift_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        return respond(svc.clear_pre_declare_off(conn, user, shift_id, body.idempotency_key))

    # ------------------------------------------------------------ admin

    @api.get("/admin/users")
    async def admin_users(admin: dict = Depends(admin_user)):
        # 19.11: a hidden blocked member is out of every list — «Команда» keeps them under «Скрытые» only
        return {"items": [public_user(u) for u in visible(admin, svc.list_users(conn), perms.GRANTABLE)
                          if not u["hidden_at"]]}

    @api.get("/admin/team")
    async def admin_team(admin: dict = Depends(admin_user)):
        people = svc.team(conn)
        if not perms.can(admin, "candidates_view"):
            people = [u for u in people if u["status"] == "approved"]
        nets = networks.names(conn)
        money = perms.can(admin, "money")
        # 18.11: the owner watches each person's «налог на лень» pool next to bonuses, fines and deductions
        book = rates.Book.load(conn) if money else None
        today = now_local().date()
        # 10.12: the per-person lookups of «Команда» are read in one pass for the whole team
        shown = visible(admin, people, perms.GRANTABLE)
        states = profiles.states(conn, shown)
        with_questionnaire = svc.candidates(conn, [u["id"] for u in shown])
        access = training.access_of(conn, [u["id"] for u in shown])
        items = [{**public_user(u), "network": nets.get(u["network_id"]), **(money_fields(u) if money else {}),
                  **({"lazy_pool": payouts.lazy_pool(conn, u["id"], book.user_rates(u["id"])["lazy_threshold"], today)}
                     if money else {}),
                  "profile_state": states[u["id"]],
                  "candidate": u["status"] == "pending" and u["id"] in with_questionnaire,
                  "training": access[u["id"]]}
                 for u in shown]
        return {"items": items, "bot_username": app.state.bot_username}

    @api.post("/admin/team/{user_id}/role")
    async def admin_set_role(user_id: int, body: RoleBody, admin: dict = Depends(staff("roles"))):
        before = svc.get_user(conn, user_id)
        user, changed = svc.set_role(conn, admin, user_id, body.role, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.role_changed(user, admin, before["role"]))
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/access")
    async def admin_set_access(user_id: int, body: AccessBody, admin: dict = Depends(staff("registrations"))):
        before = svc.get_user(conn, user_id)
        user, changed = svc.set_access(conn, admin, user_id, body.allow, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.access_changed(user, before["status"], open_app_keyboard(), admin))
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/state")
    async def admin_set_state(user_id: int, body: StateBody, admin: dict = Depends(staff("pause"))):
        before = svc.get_user(conn, user_id)
        user, changed = svc.set_account_state(conn, admin, user_id, body.state, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.account_state_changed(user, admin, before["account_state"]))
            if user["account_state"] == "blocked":  # §16: out of the work groups, where Telegram says they are
                notifier.spawn(groups.kick_blocked(conn, notifier.bot, notifier, user, admin))
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/work-status")
    async def admin_set_work_status(user_id: int, body: WorkStatus, admin: dict = Depends(staff("work_status"))):
        """18.11: «Работаю» switches only whoever stands above the person — the instructor, the trainer, the admin."""
        user = svc.set_work_status(conn, admin, body.work_status, body.idempotency_key, user_id)
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/schedule-exempt")
    async def admin_set_schedule_exempt(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """01.12: «Не требовать график» — the marking system leaves the person alone; pending unmarked days waived."""
        user, cleared = svc.set_schedule_exempt(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user), "cleared": cleared}

    @api.post("/admin/team/{user_id}/assign-exempt")
    async def admin_set_assign_exempt(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """09.12: «Не показывать в распределении» — out of the assign list for everyone, self included."""
        user = svc.set_assign_exempt(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/rating-exempt")
    async def admin_set_rating_exempt(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """09.12: «Не учитывать в рейтинге» — out of the LADDER leaderboard and rank snapshots."""
        user = svc.set_rating_exempt(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/analytics-exempt")
    async def admin_set_analytics_exempt(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """10.12: «Не включать в аналитику» — человек вне списка людей, командных итогов и экспорта аналитики."""
        user = svc.set_analytics_exempt(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/payout-exempt")
    async def admin_set_payout_exempt(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """12.12: «Не учитывать в выплатах» — человек вообще не появляется в мастере выплат; долги и история остаются."""
        user = svc.set_payout_exempt(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/limits-history")
    async def admin_set_limits_history(user_id: int, body: PriorityBody, admin: dict = Depends(staff("work_status"))):
        """11.12: «Показывать объём прошлых дней» — the schedule shows this person the accepted fact against the
        day limit on past days («Сделано 430 из 400»). Display only; booking rules are untouched."""
        user = svc.set_limits_history(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user)}

    # ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №6): username tools

    @api.post("/admin/team/{user_id}/refresh-username")
    async def admin_refresh_username(user_id: int, body: KeyOnly, admin: dict = Depends(staff("profiles"))):
        """25.12 (ТЗ «Пешеходы» №6): «Обновить юзернейм» — Telegram переспрашивается здесь (get_chat):
        у кого давно не открывался Mini App, там хранится устаревшее значение. Право «Профили»."""
        from aiogram.exceptions import TelegramAPIError

        user = svc.get_user(conn, user_id)
        if user is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        try:
            chat = await notifier.bot.get_chat(user["telegram_id"])
            fetched = (chat.username or None) if chat else None
        except (TelegramAPIError, ValueError):
            raise svc.ServiceError(
                "Telegram не отдал данные: бот ещё не писал этому сотруднику — откройте профиль по ID",
                409, "no_chat")
        user, changed = svc.refresh_username(conn, admin, user_id, fetched, body.idempotency_key)
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/remind-username")
    async def admin_remind_username(user_id: int, body: KeyOnly, admin: dict = Depends(staff("profiles"))):
        """25.12 (ТЗ «Пешеходы» №6): «Напомнить про username» — как задать и зачем; журнал помечает попытку."""
        user = svc.remind_username(conn, admin, user_id, body.idempotency_key)
        notifier.spawn(notifier.username_reminder(user))
        return {"user": public_user(user)}

    @api.post("/admin/team/{user_id}/hide")
    async def admin_user_hide(user_id: int, body: PriorityBody, admin: dict = Depends(staff("block"))):
        """01.12: «Скрыт из команды» for any approved member — out of the counts, broadcasts and payouts,
        under «Скрытые»; access to the bot/app stays. An owner may be hidden only by an owner."""
        user, changed = svc.set_user_hidden(conn, admin, user_id, body.on, body.idempotency_key)
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/delete")
    async def admin_user_delete(user_id: int, body: KeyOnly, admin: dict = Depends(staff("delete_accounts"))):
        """01.12: full account deletion with all data — irreversible; a fresh link registers the person anew."""
        user = svc.get_user(conn, user_id)
        if user is not None and not perms.is_owner(user) and user["id"] != admin["id"]:
            try:  # out of the Telegram groups first (kick logs under the still-existing user)
                await groups.kick_blocked(conn, notifier.bot, notifier, user, admin)
            except Exception:
                log.exception("group kick before account deletion failed")
        deleted, changed = svc.delete_account(conn, admin, user_id, body.idempotency_key)
        return {"deleted": deleted, "changed": changed}

    @api.get("/admin/points")
    async def admin_points(_: dict = Depends(admin_user)):
        points = svc.list_points(conn, include_inactive=True)
        # 11.12: every point's age, the month's numbers, its place among the points and the weekday ratings
        auto, cards = point_stats.summary(conn, points)
        return {"items": [{**svc.public_point(p), **cards[p["id"]]} for p in points], "auto_rating": auto}

    @api.get("/admin/points/{point_id}/stats")
    async def admin_point_stats(point_id: int, period: str = "month", _: dict = Depends(staff("points"))):
        """11.12: the point's statistics — outings, confirmed reports, people, plan completion, every weekday,
        who works there most often, the place among the points; `period` — month | quarter | all."""
        point = next((p for p in svc.list_points(conn, include_inactive=True) if p["id"] == point_id), None)
        if point is None:
            raise svc.ServiceError("Точка не найдена", 404, "not_found")
        return point_stats.detail(conn, point, period)

    @api.post("/admin/points")
    async def admin_point_create(body: PointBody, admin: dict = Depends(staff("points"))):
        bonus = body.bonus.model_dump(by_alias=True) if body.bonus else None
        return {"point": svc.public_point(svc.create_point(conn, admin, body.name, body.capacity, bonus,
                                                           body.rating, body.capacity_days))}

    @api.patch("/admin/points/{point_id}")
    async def admin_point_update(point_id: int, body: PointPatch, admin: dict = Depends(staff("points"))):
        changes = body.model_dump(exclude_unset=True, exclude={"clear_capacity"})
        if body.clear_capacity:
            changes["capacity"] = None
        if body.bonus is not None:  # 19.11: the allowance — tiers keep their «from» key; null clears it
            changes["bonus"] = body.bonus.model_dump(by_alias=True)
        return {"point": svc.public_point(svc.update_point(conn, admin, point_id, changes))}

    # money settings: only owners see and change them (customer round B)
    OWNER_SETTINGS = set(pricing.DEFAULTS) | {"revenue_per_piece", "alice_rate", "plus_rate", "lazy_day_tolerance"}

    def settings_view(viewer: dict) -> dict:
        archive = app_settings.get_raw(conn, "archive_chat_id")
        values = app_settings.get_all(conn)
        if not perms.can(viewer, "money"):
            values = {k: v for k, v in values.items() if k not in OWNER_SETTINGS}
        # 11.12: ключи фонда не-владельцу не показываются вовсе — они живут только в разделе финансов
        if not perms.is_owner(viewer):
            values = {k: v for k, v in values.items() if not k.startswith("finance_")}
        return {
            "settings": values,
            "timezone": settings.timezone,
            "archive": {"connected": bool(archive), "title": app_settings.get_raw(conn, "archive_chat_title")},
        }

    @api.get("/admin/settings")
    async def admin_settings_get(admin: dict = Depends(staff("settings"))):
        return settings_view(admin)

    @api.patch("/admin/settings")
    async def admin_settings_set(body: dict, admin: dict = Depends(staff("settings"))):
        # 11.12: настройки фонда меняются только через эндпоинт фонда (и только владельцем)
        if any(k.startswith("finance_") for k in body):
            raise svc.ServiceError("Настройки фонда меняются в разделе «Финансы владельца»", 422,
                                   "finance_settings_elsewhere")
        # rates are money: only owners change them (admins keep the schedule settings)
        if any(k in OWNER_SETTINGS and body[k] != app_settings.get_all(conn).get(k) for k in body) \
                and not perms.can(admin, "money"):
            raise svc.ServiceError("Ставки меняет только владелец", 403, "owner_only")
        app_settings.update(conn, body)
        return settings_view(admin)

    @api.get("/admin/broadcasts")
    async def admin_broadcasts(admin: dict = Depends(staff("broadcast_network"))):
        nets = networks.names(conn)
        marked = svc.marked_on(conn, today_local() + timedelta(days=1))
        # 18.11: quick-tick «На смене сегодня» / «Выходят завтра» — an active shift on the day (raspred's rule)
        on_shift = {
            day: {r["user_id"] for r in conn.execute(
                f"SELECT user_id FROM shifts WHERE shift_date = ? AND status IN {svc.ACTIVE}", (day.isoformat(),))}
            for day in (today_local(), today_local() + timedelta(days=1))
        }
        everyone = perms.can(admin, "broadcast_all") or perms.has_grant(admin, "broadcast_network")
        # 18.11: whoever may write to everyone picks from the whole team; network names without the members tree
        pool = svc.list_users(conn) if everyone else visible(admin, svc.list_users(conn))
        people = [
            {"id": u["id"], "name": svc.full_name(u), "working": u["work_status"] == "working", "admin": u["role"] == "admin",
             "network_id": u["network_id"], "network": nets.get(u["network_id"]), "marked_tomorrow": u["id"] in marked,
             "shift_today": u["id"] in on_shift[today_local()], "shift_tomorrow": u["id"] in on_shift[today_local() + timedelta(days=1)]}
            for u in pool if u["account_state"] != "blocked" and not u["hidden_at"]
        ]
        role = perms.role_of(admin)
        return {
            "items": [{**b, "media_url": media.photo_url(b["id"], kind="broadcast") if b["media_file_id"] else None,
                       "signature_text": notify.plain(notify.broadcast_signature_of(b))}
                      for b in svc.list_broadcasts(conn, author_tg=None if everyone else admin["telegram_id"])],
            # ТЗ 28.10 §13: owners and admins choose whether to sign; trainers, instructors and grant holders sign by name
            "signer": {"optional": role in (perms.OWNER, perms.ADMIN),
                       "text": notify.plain(notify.broadcast_signature(admin, True))},
            "audiences": svc.AUDIENCE_LABELS,
            "people": people,
            "networks": [{"id": i, "name": n} for i, n in nets.items()] if everyone
                       else [{"id": n["id"], "name": n["name"]} for n in networks.listing(conn, admin)],
            "scope": "all" if everyone else "network",
        }

    @api.post("/admin/broadcasts")
    async def admin_broadcast(body: BroadcastBody, admin: dict = Depends(staff("broadcast_network"))):
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: рассылка недоступна", 503, "no_bot")
        if not (perms.can(admin, "broadcast_all") or perms.has_grant(admin, "broadcast_network")) \
                and body.network_id not in (None, admin["network_id"]):
            raise svc.ServiceError("Тренер пишет только своей сети", 403, "forbidden")
        signature = notify.broadcast_signature(admin, body.signed)  # the role decides, not the switch (§13)
        only_unmarked = today_local() + timedelta(days=1) if body.only_unmarked_tomorrow else None
        if body.poll is not None:
            p = body.poll
            poll, row, recipients, changed = polls.create(
                conn, admin, question=p.question, options=[o.model_dump() for o in p.options], key=p.idempotency_key,
                audiences=body.audiences, user_ids=body.user_ids, network_id=body.network_id, only_unmarked=only_unmarked,
                media_file_id=body.media_file_id, media_kind=body.media_kind, signed=body.signed, signature=signature,
                description=p.description, multiple=p.multiple, show_names=p.show_names, allow_suggest=p.allow_suggest,
                allow_change=p.allow_change, random_order=p.random_order, quiz=p.quiz, deadline_min=p.deadline_min,
                deadline_value=p.deadline_value, deadline_unit=p.deadline_unit, reward_type=p.reward_type,
                reward_amount=p.reward_amount, reward_text=p.reward_text, penalty_type=p.penalty_type,
                penalty_amount=p.penalty_amount)
            if changed:
                notifier.spawn(notifier.poll(poll, row, recipients))
            return {"broadcast": row, "poll": polls.view(conn, poll, admin)}
        row, recipients = svc.create_broadcast(conn, admin, body.audiences, body.html, body.signed, body.network_id,
                                               body.user_ids, body.require_ack, body.media_file_id, only_unmarked,
                                               body.media_kind, body.allow_reply, signature,
                                               body.ack_deadline_min, body.ack_fine_units)
        notifier.spawn(notifier.broadcast(row["id"], recipients, row["html"], row["signature"], row["media_file_id"],
                                          bool(row["require_ack"]), row["media_kind"], bool(row["allow_reply"]),
                                          row["ack_deadline_min"], row["ack_fine_units"]))
        return {"broadcast": row}

    @api.get("/admin/broadcasts/{broadcast_id}")
    async def admin_broadcast_receipts(broadcast_id: int, admin: dict = Depends(staff("broadcast_network"))):
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if row is None or (not perms.can(admin, "broadcast_all") and row["author_id"] != admin["telegram_id"]):
            raise svc.ServiceError("Рассылка не найдена", 404, "not_found")
        replies = broadcasts.replies_by_user(conn, broadcast_id)
        items = [{"user_id": d["user_id"], "name": d["name"], "username": d["username"], "telegram_id": d["telegram_id"],
                  "delivered": bool(d["delivered"]), "read_at": d["read_at"], "reminders": d["reminders"],
                  "reminded_at": d["reminded_at"], "fined_at": d["fined_at"], "replies": replies.get(d["user_id"], [])}
                 for d in svc.broadcast_deliveries(conn, broadcast_id)]
        poll = polls.get_by_broadcast(conn, broadcast_id)
        sent = [d["sent_at"] for d in svc.broadcast_deliveries(conn, broadcast_id) if d["delivered"] and d["sent_at"]]
        delete_until = (datetime.fromisoformat(min(sent)) + timedelta(hours=48)).isoformat(timespec="seconds") if sent else None
        window = {"delete_until": delete_until, "can_delete": bool(delete_until and delete_until > now_iso()),
                  "can_edit": True}
        return {"broadcast": dict(row), "items": items, "window": window,
                "poll": polls.view(conn, poll, admin) if poll else None}

    @api.get("/admin/broadcasts/{broadcast_id}/poll")
    async def admin_broadcast_poll(broadcast_id: int, admin: dict = Depends(staff("broadcast_network"))):
        """The author's full poll results: names and correct options always, suggested-by marks, voted/delivered."""
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        sent = [d["sent_at"] for d in svc.broadcast_deliveries(conn, broadcast_id) if d["delivered"] and d["sent_at"]]
        delete_until = (datetime.fromisoformat(min(sent)) + timedelta(hours=48)).isoformat(timespec="seconds") if sent else None
        window = {"delete_until": delete_until, "can_delete": bool(delete_until and delete_until > now_iso()), "can_edit": True}
        return {"poll": polls.view(conn, poll, admin), "window": window}

    @api.post("/admin/broadcasts/{broadcast_id}/poll/close")
    async def admin_broadcast_poll_close(broadcast_id: int, body: KeyOnly, admin: dict = Depends(staff("broadcast_network"))):
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        closed, changed = polls.close(conn, admin, poll["id"], body.idempotency_key)
        if changed:
            notices = polls.settle_rewards(conn, closed)
            notifier.spawn(notifier.poll_results(closed, notices))
        return {"poll": polls.view(conn, closed, admin), "changed": changed}

    @api.patch("/admin/broadcasts/{broadcast_id}/poll")
    async def admin_broadcast_poll_update(broadcast_id: int, body: PollUpdate, admin: dict = Depends(staff("broadcast_network"))):
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        updated, changed, message_changed = polls.update(conn, admin, poll["id"], body.version,
                                                         body.changes(), body.idempotency_key)
        if changed and message_changed and notifier.bot is not None:
            row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
            body_html = notify.poll_body(updated["question"], updated["description"], row["signature"])
            if updated["deadline_at"]:
                d = updated["deadline_at"]
                body_html += f"\n\n⏳ Опрос открыт до {d[8:10]}.{d[5:7]} {d[11:16]} МСК"
            html, _ = svc.prepare_message(body_html)
            notifier.spawn(notifier.edit_broadcast(broadcast_id, html, row["media_file_id"], row["media_kind"],
                                                   notify.poll_keyboard(updated["id"])))
        return {"poll": polls.view(conn, updated, admin), "changed": changed}

    @api.post("/admin/broadcasts/{broadcast_id}/poll/visibility")
    async def admin_broadcast_poll_visibility(broadcast_id: int, body: PollVisibility, admin: dict = Depends(staff("broadcast_network"))):
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        updated, changed = polls.set_visibility(conn, admin, poll["id"], body.hidden, body.idempotency_key)
        return {"poll": polls.view(conn, updated, admin), "changed": changed}

    @api.post("/admin/broadcasts/{broadcast_id}/poll/delete")
    async def admin_broadcast_poll_delete(broadcast_id: int, body: KeyOnly, admin: dict = Depends(staff("broadcast_network"))):
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        updated, changed = polls.delete(conn, admin, poll["id"], body.idempotency_key)
        result = None
        if changed and notifier.bot is not None:
            result = await notifier.delete_broadcast(broadcast_id)
        return {"poll": polls.view(conn, updated, admin), "changed": changed, "messages": result}

    @api.post("/admin/broadcasts/{broadcast_id}/poll/remind")
    async def admin_broadcast_poll_remind(broadcast_id: int, body: RemindBody, admin: dict = Depends(staff("broadcast_network"))):
        poll = polls.get_by_broadcast(conn, broadcast_id)
        if poll is None or not polls.can_manage(conn, admin, poll):
            raise svc.ServiceError("Опрос не найден", 404, "not_found")
        if poll["status"] != "active":
            raise svc.ServiceError("Опрос уже закрыт", 409, "closed")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        sent = await notifier.poll_remind(poll, dict(row), body.user_ids)
        return {"sent": sent}

    @api.post("/admin/broadcasts/{broadcast_id}/edit")
    async def admin_broadcast_edit(broadcast_id: int, body: BroadcastEdit, admin: dict = Depends(staff("broadcast_network"))):
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if row is None or (not perms.can(admin, "broadcast_all") and row["author_id"] != admin["telegram_id"]):
            raise svc.ServiceError("Рассылка не найдена", 404, "not_found")
        if polls.get_by_broadcast(conn, broadcast_id) is not None:
            raise svc.ServiceError("Опрос редактируется в разделе опроса", 409, "is_poll")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        updated, changed = broadcasts.edit_sent(conn, admin, broadcast_id, body.html, body.media_file_id,
                                                body.media_kind, body.idempotency_key)
        result = None
        if changed:
            html = notifier.broadcast_body(updated["html"], updated["signature"])
            result = await notifier.edit_broadcast(broadcast_id, html, updated["media_file_id"], updated["media_kind"],
                                                   notify_keyboard(broadcast_id, bool(updated["require_ack"]), bool(updated["allow_reply"])))
        return {"broadcast": updated, "changed": changed, "messages": result}

    @api.post("/admin/broadcasts/{broadcast_id}/delete-sent")
    async def admin_broadcast_delete_sent(broadcast_id: int, body: KeyOnly, admin: dict = Depends(staff("broadcast_network"))):
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if row is None or (not perms.can(admin, "broadcast_all") and row["author_id"] != admin["telegram_id"]):
            raise svc.ServiceError("Рассылка не найдена", 404, "not_found")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        updated, changed = broadcasts.delete_sent(conn, admin, broadcast_id, body.idempotency_key)
        result = await notifier.delete_broadcast(broadcast_id) if changed else None
        return {"broadcast": updated, "changed": changed, "messages": result}

    @api.get("/polls")
    async def my_polls(user: dict = Depends(current_user)):
        return {"items": [polls.view(conn, p, user) for p in polls.mine(conn, user)]}

    @api.get("/polls/{poll_id}")
    async def poll_view(poll_id: int, user: dict = Depends(current_user)):
        return {"poll": polls.view(conn, polls.readable(conn, user, poll_id), user)}

    @api.post("/polls/{poll_id}/vote")
    async def poll_vote(poll_id: int, body: PollVote, user: dict = Depends(current_user)):
        view, changed = polls.vote(conn, user, poll_id, body.option_ids, body.idempotency_key)
        return {"poll": view, "changed": changed}

    @api.post("/polls/{poll_id}/suggest")
    async def poll_suggest(poll_id: int, body: PollSuggest, user: dict = Depends(current_user)):
        view, changed = polls.suggest(conn, user, poll_id, body.text, body.idempotency_key)
        return {"poll": view, "changed": changed}

    @api.get("/media/broadcast/{broadcast_id}")
    async def broadcast_media(broadcast_id: int, exp: int, sig: str):
        """The photo or video of a sent broadcast — to see it in full in «Отправленные»."""
        if not media.verify(broadcast_id, exp, sig, kind="broadcast"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT media_file_id, media_kind FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        return await media_response(row["media_file_id"] if row else None, row["media_kind"] if row else None)

    @api.get("/media/draft/{object_id}")
    async def draft_media(object_id: int, exp: int, sig: str, admin: dict = Depends(admin_user)):
        """The payout wizard's photo from the server draft (ТЗ №15) — a blob in the database, a signed link
        like the other media."""
        if not media.verify(object_id, exp, sig, kind="draft"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT data, mime FROM payout_draft_files WHERE id = ?", (object_id,)).fetchone()
        if row is None:
            raise svc.ServiceError("Фото не найдено", 404, "not_found")
        return Response(row["data"], media_type=row["mime"], headers={"Cache-Control": "private, max-age=3600"})

    async def media_response(file_id: str | None, kind: str | None):
        if file_id and kind == "video":
            path = await notifier.fetch_video(file_id)
            if path is None:
                raise svc.ServiceError("Видео недоступно в приложении — оно есть в чате с ботом", 404, "not_found")
            return FileResponse(path, media_type=media.VIDEO_TYPES.get(path.suffix.lstrip("."), "video/mp4"),
                                headers={"Cache-Control": "private, max-age=3600"})
        found = await notifier.fetch_photo(file_id) if file_id else None
        if found is None:
            raise svc.ServiceError("Фото недоступно", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    @api.post("/admin/broadcasts/{broadcast_id}/remind")
    async def admin_broadcast_remind(broadcast_id: int, body: RemindBody, admin: dict = Depends(staff("broadcast_network"))):
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        if row is None or (not perms.can(admin, "broadcast_all") and row["author_id"] != admin["telegram_id"]):
            raise svc.ServiceError("Рассылка не найдена", 404, "not_found")
        if not row["require_ack"]:
            raise svc.ServiceError("В этой рассылке не просили подтверждать прочтение", 409, "no_ack")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        sent = await notifier.broadcast_remind(broadcast_id, body.user_ids)
        return {"sent": sent}

    @api.post("/admin/broadcasts/{broadcast_id}/retry")
    async def admin_broadcast_retry(broadcast_id: int, admin: dict = Depends(admin_user)):
        """08.12: повторить исходное сообщение только тем, кому оно не доставлено (без дублей доставленным).
        Уведомление о выплате может повторить и держатель гранта `money`."""
        row = conn.execute("SELECT * FROM broadcasts WHERE id = ?", (broadcast_id,)).fetchone()
        payout_notice = row is not None and perms.can(admin, "money") and conn.execute(
            "SELECT 1 FROM payout_batches WHERE notify_broadcast_id = ?", (broadcast_id,)).fetchone() is not None
        if row is None or not (perms.can(admin, "broadcast_all") or row["author_id"] == admin["telegram_id"]
                               or payout_notice):
            raise svc.ServiceError("Рассылка не найдена", 404, "not_found")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен", 503, "no_bot")
        return {"sent": await notifier.broadcast_retry(broadcast_id)}

    @api.post("/admin/broadcasts/test")
    async def admin_broadcast_test(body: BroadcastTest, admin: dict = Depends(staff("broadcast_network"))):
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: проверка недоступна", 503, "no_bot")
        if body.poll_question:
            html, _ = svc.prepare_message(notify.poll_body(body.poll_question, body.poll_description,
                                                           notify.broadcast_signature(admin, body.signed)))
            markup = notify.poll_keyboard(0)
        else:
            html, _ = svc.prepare_message(body.html)
            html = notifier.broadcast_body(html, notify.broadcast_signature(admin, body.signed))
            markup = notify_keyboard(0, body.require_ack, body.allow_reply)
        if await notifier._deliver(admin["telegram_id"], html, body.media_file_id, markup, body.media_kind) is None:
            raise svc.ServiceError("Telegram не принял сообщение. Проверьте ссылки и форматирование", 502, "send_failed")
        return {"ok": True}

    @api.post("/admin/export")
    async def admin_export(body: ExportBody, admin: dict = Depends(staff("export"))):
        if body.user_id is not None:
            require(admin, "export", body.user_id)
        date_from, date_to = svc.parse_date(body.date_from), svc.parse_date(body.date_to)
        if date_to < date_from or (date_to - date_from).days > 370:
            raise svc.ServiceError("Период от 1 дня до года", 422, "bad_range")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: файл некуда отправить", 503, "no_bot")
        data = export.build_xlsx(conn, date_from, date_to, body.user_id, visible_ids(admin, "export"))
        ok = await notifier.send_document(admin["telegram_id"], data, export.export_filename(date_from, date_to),
                                          "Выгрузка графика: итоги, смены и штрафы")
        if not ok:
            raise svc.ServiceError("Не удалось отправить файл. Напишите боту /start и попробуйте снова", 502, "send_failed")
        return {"ok": True}

    @api.get("/admin/raspred/tomorrow")
    async def admin_raspred(admin: dict = Depends(staff("raspred"))):
        return svc.raspred(conn, today_local() + timedelta(days=1), admin)

    @api.get("/admin/raspred/today")
    async def admin_raspred_today(admin: dict = Depends(staff("raspred"))):
        return svc.raspred(conn, today_local(), admin)

    @api.get("/admin/raspred")
    async def admin_raspred_day(date: str, admin: dict = Depends(staff("raspred"))):
        """ТЗ №21: the same text for any day, past or future; a trainer — their network only."""
        return svc.raspred(conn, svc.parse_date(date), admin)

    @api.get("/admin/day")
    async def admin_day(day: str = Query(...), admin: dict = Depends(admin_user)):
        d = svc.parse_date(day)
        today = today_local()
        items = []
        only = visible_ids(admin, ("schedule", "assign_points", "review"))
        for s in svc.shifts_on(conn, d):
            if only is not None and s["user_id"] not in only:
                continue
            item = svc.serialize_shift(s, today, conn, staff=True)
            item.update(user_id=s["user_id"], name=f"{s['first_name']} {s['last_name']}", username=s["username"],
                        telegram_id=s["telegram_id"])
            items.append(item)
        count, volume = svc.day_totals(conn, d)
        if only is not None:
            counted = [i for i in items if i["status"] in svc.ACTIVE]
            count, volume = len(counted), sum(i["volume"] or 0 for i in counted)
        nets = networks.names(conn)
        # customer 28.10, ТЗ 29.10 §5: who hasn't marked this day (no shift, no day off) — visible and fixable right
        # here, today and tomorrow alike; someone the 22:00 check already gave a violation stays on the list with it
        def violation_of(u: dict) -> dict | None:
            v = violations.unmarked_violation(conn, u["id"], d)
            if v is None:
                return None
            tx = finance.get(conn, v["linked_fine_transaction_id"]) if v["linked_fine_transaction_id"] else None
            return {"id": v["id"], "status": v["status"], "state": violations.state_text(conn, v),
                    "fine": {"status": tx["status"], "units": tx["pieces"], "amount": tx["amount"]} if tx else None}

        unmarked = [{"user_id": u["id"], "name": svc.full_name(u), "username": u["username"], "telegram_id": u["telegram_id"],
                     "network": nets.get(u["network_id"]), "unit_rate": violations._rate(conn, u["id"]),
                     # 25.12 (ТЗ «Пешеходы» №14): the repeat hint in the fine form — a text, nothing automatic
                     "repeat_hint": violations.repeat_hint(conn, u["id"], "unmarked"),
                     "violation": violation_of(u)}
                    for u in pending.unmarked(conn, admin, d, with_violations=True)]
        can_fine, fine_note = violations.fine_window(d, today)
        return {"date": d.isoformat(), "items": items, "total_count": count, "total_volume": volume,
                # 19.12 (ТЗ индикации): единая сводка объёма дня — у тренера/инструктора по его сфере,
                # лимит командный с team_requested/team_done для справки
                "volume_summary": limits.summary_for_ids(conn, d, only),
                "unmarked": unmarked, "can_mark": d >= today,
                # ТЗ 29.10 §5.3: the project's own today / tomorrow (TIMEZONE), not the phone's clock
                "today": today.isoformat(), "tomorrow": (today + timedelta(days=1)).isoformat(),
                "can_fine": can_fine and perms.can(admin, "review"), "fine_note": fine_note,
                "suggested_units": violations._units(conn),
                "default_comment": f"Не отмечен график на {d.strftime('%d.%m')}: ни смены, ни выходного.",
                # ТЗ «Яндекс Плюс» §12: the deadline to mark this day by the server's clock, and whether the viewer may
                # remind the unmarked from here
                "deadline": violations.mark_deadline_info(d),
                "can_remind": perms.can(admin, "schedule") and today <= d <= today + timedelta(days=1)}

    @api.post("/admin/day/{day}/remind")
    async def admin_day_remind(day: str, body: DayRemind, admin: dict = Depends(staff("schedule"))):
        """ТЗ «Яндекс Плюс» §12.3–12.4: «Напомнить» one person or «Напомнить всем» who haven't marked the day — only
        within the viewer's network (checked here for every id), only those still unmarked right now. A repeated
        request with the same key sends nothing again; a person reminded minutes ago is skipped. Not a fine."""
        d, today = svc.parse_date(day), today_local()
        if not today <= d <= today + timedelta(days=1):
            raise svc.ServiceError("Напоминать можно только про сегодня и завтра", 422, "bad_day")
        svc._check_key(body.idempotency_key)
        with transaction(conn):
            row = conn.execute("SELECT new_value FROM event_logs WHERE idempotency_key = ?", (body.idempotency_key,)).fetchone()
            if row is None:
                svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="MARK_REMIND",
                              key=body.idempotency_key, new={"day": d.isoformat(), "state": "sending"})
        if row is not None:  # the same tap again (or a network retry): what was done, nothing sent twice
            done = json.loads(row[0] or "{}")
            return {"sent": done.get("sent", 0), "failed": done.get("failed", []), "skipped": done.get("skipped", []),
                    "repeat": True}
        unmarked = {u["id"]: u for u in pending.unmarked(conn, admin, d, with_violations=True)}
        if body.all:
            people = list(unmarked.values())
        else:
            people, ids = [], list(dict.fromkeys(body.user_ids))[:200]
            if not ids:
                raise svc.ServiceError("Выберите, кому напомнить", 422, "nobody")
            for uid in ids:
                target = svc.get_user(conn, uid)
                if target is None or not (perms.sees_everyone(admin) or perms.manages(admin, target)):
                    raise svc.ServiceError("Напоминать можно только людям своей сети", 403, "forbidden")
            people = [unmarked[uid] for uid in ids if uid in unmarked]
        skipped = [{"user_id": uid, "name": svc.full_name(svc.get_user(conn, uid)), "why": "уже отметил(а) день"}
                   for uid in ([] if body.all else body.user_ids) if uid not in unmarked]
        since = (svc.clock() - timedelta(minutes=REMIND_GAP_MIN)).isoformat(timespec="seconds")
        fresh = []
        for u in people:  # a technical repeat (another key) minutes later doesn't send the same text again
            recent = conn.execute(
                """SELECT 1 FROM event_logs WHERE user_id = ? AND event_type = 'MARK_REMINDED' AND created_at >= ?
                   AND new_value LIKE ?""", (u["id"], since, f'%"day": "{d.isoformat()}"%')).fetchone()
            if recent:
                skipped.append({"user_id": u["id"], "name": svc.full_name(u), "why": f"уже напомнили за последние {REMIND_GAP_MIN} мин"})
            else:
                fresh.append(u)
        reached, failed = await notifier.remind_unmarked(fresh, d, violations.mark_deadline_info(d))
        result = {"day": d.isoformat(), "sent": len(reached), "failed": failed, "skipped": skipped}
        with transaction(conn):
            for uid in reached:
                svc.log_event(conn, user_id=uid, actor_id=admin["telegram_id"], event_type="MARK_REMINDED",
                              key=svc.new_key(), new={"day": d.isoformat()})
            conn.execute("UPDATE event_logs SET new_value = ? WHERE idempotency_key = ?",
                         (json.dumps(result, ensure_ascii=False), body.idempotency_key))
        return {**result, "repeat": False}

    @api.post("/admin/day/{day}/mark")
    async def admin_day_mark(day: str, body: DayMark, admin: dict = Depends(staff("schedule"))):
        payload = None if body.kind == "off" else {"start_time": body.start_time, "end_time": body.end_time,
                                                    "volume": body.volume, "location": body.location}
        result = svc.admin_mark_day(conn, admin, body.user_id, svc.parse_date(day), body.kind, payload, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.day_marked_by_manager(result.shift, admin))
        return {"shift": svc.serialize_shift(result.shift, today_local()), "changed": result.changed}

    @api.post("/admin/day/{day}/fine")
    async def admin_day_fine(day: str, body: UnmarkedFine, admin: dict = Depends(staff("review"))):
        """ТЗ 29.10 §6: «Оштрафовать» someone who hasn't marked today / tomorrow — the same violation and fine as in
        «Дисциплина», never a second one."""
        result = violations.fine_unmarked(conn, admin, body.user_id, svc.parse_date(day), body.units, body.comment,
                                          body.media_files, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.violation_resolved(result.violation, result.tx, admin))
        return {"violation": violation_out(result.violation), "changed": result.changed}

    @api.get("/admin/stats")
    async def admin_stats(user_id: int, date_from: str = Query(..., alias="from"), date_to: str = Query(..., alias="to"),
                    admin: dict = Depends(admin_user)):
        require(admin, "review", user_id)
        return svc.stats(conn, user_id, svc.parse_date(date_from), svc.parse_date(date_to))

    @api.get("/admin/analytics/people")
    async def analytics_people(show_blocked: bool = False, admin: dict = Depends(staff("analytics"))):
        """09.12: люди в сфере аналитики; заблокированные — только по тумблеру, скрытые исключены всегда."""
        return {"items": analytics.people(conn, visible_ids(admin, "analytics"), show_blocked)}

    @api.get("/admin/analytics/person")
    async def analytics_person(user_id: int, date_from: str = Query(..., alias="from"),
                               date_to: str = Query(..., alias="to"), admin: dict = Depends(staff("analytics"))):
        """09.12: индивидуальная карточка — объёмы, штрафы, производительность (ед/час с погрешностью)."""
        require(admin, "analytics", user_id)
        tolerance = app_settings.get_all(conn)["analytics_tolerance_hours"]
        return analytics.person(conn, user_id, svc.parse_date(date_from), svc.parse_date(date_to), tolerance)

    @api.post("/admin/analytics/quality")
    async def analytics_quality(body: QualityBody, admin: dict = Depends(staff("analytics"))):
        """09.12: оценка качества за неделю — дописывается в журнал (история кто/когда), текущая — последняя."""
        require(admin, "analytics", body.user_id)
        mark, changed = analytics.set_quality(conn, admin, body.user_id, svc.parse_date(body.week_start),
                                              body.pct, body.comment, body.idempotency_key)
        return {"mark": mark, "changed": changed}

    @api.get("/admin/analytics/series")
    async def analytics_series(user_id: int, date_from: str = Query(..., alias="from"),
                               date_to: str = Query(..., alias="to"), granularity: str = "day",
                               admin: dict = Depends(staff("analytics"))):
        """09.12: динамика по дням/неделям для графика (запрос/факт/штрафы/ед-час в бакете)."""
        require(admin, "analytics", user_id)
        tolerance = app_settings.get_all(conn)["analytics_tolerance_hours"]
        return analytics.series(conn, user_id, svc.parse_date(date_from), svc.parse_date(date_to), tolerance, granularity)

    @api.get("/admin/analytics/team")
    async def analytics_team(date_from: str = Query(..., alias="from"), date_to: str = Query(..., alias="to"),
                             show_blocked: bool = False, admin: dict = Depends(staff("analytics"))):
        """09.12: аналитика команды — сводка по людям, итоги, дни недели, проблемные (сфера актёра)."""
        tolerance = app_settings.get_all(conn)["analytics_tolerance_hours"]
        return analytics.team(conn, visible_ids(admin, "analytics"), svc.parse_date(date_from),
                              svc.parse_date(date_to), tolerance, show_blocked)

    @api.get("/admin/analytics/efficiency")
    async def analytics_efficiency(date_from: str = Query(..., alias="from"), date_to: str = Query(..., alias="to"),
                                   show_blocked: bool = False, admin: dict = Depends(staff("analytics"))):
        """25.12 (ТЗ «Пешеходы» №2): слой оценки эффективности — только расчёт и рекомендации, статусы LADDER
        и деньги не трогает (§23 п.16). Личная цель с поправкой на выданное; снимок настроек, команда, люди
        (по оценке), точки, тренеры/инструкторы, кандидаты, сравнение с PRIME."""
        values = app_settings.get_all(conn)
        cfg = {"norm_uph": values["eff_norm_uph"], "low_pct": values["eff_low_pct"],
               "high_pct": values["eff_high_pct"], "weight_fulfillment": values["eff_weight_fulfillment"],
               "weight_uph": values["eff_weight_uph"], "weight_quality": values["eff_weight_quality"]}
        return analytics.efficiency(conn, visible_ids(admin, "analytics"), svc.parse_date(date_from),
                                    svc.parse_date(date_to), values["analytics_tolerance_hours"], cfg, show_blocked)

    @api.get("/admin/analytics/requests")
    async def analytics_requests(date_from: str = Query(..., alias="from"), date_to: str = Query(..., alias="to"),
                                 admin: dict = Depends(staff("analytics"))):
        """10.12: «Запрошено / Выдано / Недобор» за период: запрос автоматом из смен, выдача — ручной ввод
        руководителя (хранится; у каждой сферы своя запись: 0 — вся команда, иначе сеть актёра)."""
        net = 0 if perms.sees_everyone(admin) else (admin.get("network_id") or 0)
        return analytics.requests_summary(conn, visible_ids(admin, "analytics"), svc.parse_date(date_from),
                                          svc.parse_date(date_to), net)

    @api.post("/admin/analytics/requests")
    async def analytics_requests_save(body: PeriodIssuedBody, admin: dict = Depends(staff("analytics"))):
        net = 0 if perms.sees_everyone(admin) else (admin.get("network_id") or 0)
        return analytics.set_period_issued(conn, admin, svc.parse_date(body.date_from), svc.parse_date(body.date_to),
                                           body.issued, net, body.idempotency_key)

    @api.get("/admin/analytics/bounds")
    async def analytics_bounds(admin: dict = Depends(staff("analytics"))):
        """09.12: первые дни хранения данных в сфере актёра — для «всё время» и честных границ."""
        return analytics.bounds(conn, visible_ids(admin, "analytics"))

    @api.post("/admin/analytics/export")
    async def analytics_export(body: AnalyticsExportBody, admin: dict = Depends(staff("analytics"))):
        """09.12: «Экспорт анализа» — Excel с листами (команда/сотрудники/дни/штрафы/качество/производительность/
        сравнение), исходные+расчётные; файл уходит в бот. Сфера как в аналитике."""
        if body.user_id is not None:
            require(admin, "analytics", body.user_id)
            only = {body.user_id}
        else:
            only = visible_ids(admin, "analytics")
        date_from, date_to = svc.parse_date(body.date_from), svc.parse_date(body.date_to)
        compare = None
        if body.compare_from and body.compare_to:
            compare = (svc.parse_date(body.compare_from), svc.parse_date(body.compare_to))
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: файл некуда отправить", 503, "no_bot")
        tolerance = app_settings.get_all(conn)["analytics_tolerance_hours"]
        data = export.analytics_xlsx(conn, only, date_from, date_to, tolerance, body.show_blocked, compare)
        ok = await notifier.send_document(admin["telegram_id"], data, export.analytics_filename(date_from, date_to),
                                          "Экспорт анализа: команда, сотрудники, дни, штрафы, качество, производительность")
        if not ok:
            raise svc.ServiceError("Не удалось отправить файл. Напишите боту /start и попробуйте снова", 502, "send_failed")
        return {"ok": True}

    @api.get("/admin/analytics/trends")
    async def analytics_trends(user_id: int, weeks: int = 8, admin: dict = Depends(staff("analytics"))):
        """09.12: тренд по последним завершённым неделям + направление (честно, null при нехватке данных)."""
        require(admin, "analytics", user_id)
        tolerance = app_settings.get_all(conn)["analytics_tolerance_hours"]
        return analytics.trends(conn, user_id, tolerance, weeks)

    @api.get("/admin/penalties")
    async def admin_penalties(user_id: int | None = None, date_from: str | None = Query(None, alias="from"),
                        date_to: str | None = Query(None, alias="to"), admin: dict = Depends(admin_user)):
        if user_id is not None:
            require(admin, "review", user_id)
        items = svc.penalty_log(
            conn,
            user_id,
            svc.parse_date(date_from) if date_from else None,
            svc.parse_date(date_to) if date_to else None,
        )
        only = visible_ids(admin)
        return {"items": [i for i in items if only is None or i["user_id"] in only]}

    @api.patch("/admin/shifts/{shift_id}")
    async def admin_edit(shift_id: int, body: AdminEdit, admin: dict = Depends(admin_user)):
        owner_id = shift_user(shift_id)
        require(admin, "schedule", owner_id)
        if body.penalty_amount is not None:
            require(admin, "fine_direct", owner_id)
        if body.action in ("approve_urgent", "reject_urgent"):
            # same path as the bot's [Разрешить]/[Запретить] buttons, incl. the push to the employee
            approve = body.action == "approve_urgent"
            result = svc.decide_urgent(conn, shift_id, approve, admin["telegram_id"])
            if result.changed:
                notifier.spawn(notifier.urgent_decided(result.shift, approve))
            elif result.shift["status"] != "awaiting_approval":
                raise svc.ServiceError("Заявка уже рассмотрена", 409, "already_decided")
            return {"shift": svc.serialize_shift(result.shift, today_local()), "changed": result.changed}
        before = svc.get_shift(conn, shift_id)
        result = svc.admin_edit_shift(conn, admin, shift_id, body.model_dump(exclude={"idempotency_key"}),
                                      body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.admin_edit(admin, result.shift, body.reason))
            if (before and result.shift["penalty_amount"] is not None
                    and result.shift["penalty_amount"] != before["penalty_amount"]):
                notifier.spawn(notifier.penalty_assigned(result.shift, svc.full_name(admin)))
        return {"shift": svc.serialize_shift(result.shift, today_local()), "changed": result.changed}

    # ------------------------------------------------------------ reports (ТЗ 3.3–3.4)

    @api.get("/admin/reports")
    async def admin_reports(kind: str = "review", day: str | None = None, admin: dict = Depends(staff("review"))):
        only = visible_ids(admin, "review")
        items = reports.queue(conn, kind, svc.parse_date(day) if day else None)
        items = [i for i in items if (only is None or i["user_id"] in only) and i["user_id"] != admin["id"]
                 or perms.is_owner(admin)]
        return {"items": items, "counts": reports.counts(conn, only)}

    # ------------------------------------------------------------ reason templates and bot texts (ТЗ 28.10 §2, В1–В2)

    @api.get("/reasons")
    async def reason_list(admin: dict = Depends(admin_user)):
        return {"kinds": templates.reason_catalog(conn)}

    @api.post("/admin/reasons")
    async def reason_add(body: TemplateReasonBody, admin: dict = Depends(staff("settings"))):
        templates.add_reason(conn, admin, body.kind or "", body.text or "", body.idempotency_key)
        return {"kinds": templates.reason_catalog(conn)}

    @api.patch("/admin/reasons/{reason_id}")
    async def reason_edit(reason_id: int, body: TemplateReasonBody, admin: dict = Depends(staff("settings"))):
        templates.edit_reason(conn, admin, reason_id, body.text, body.delete, body.idempotency_key)
        return {"kinds": templates.reason_catalog(conn)}

    @api.get("/admin/texts")
    async def text_list(admin: dict = Depends(staff("settings"))):
        return {"items": templates.text_catalog(conn)}

    @api.put("/admin/texts/{text_key}")
    async def text_save(text_key: str, body: TextBody, admin: dict = Depends(staff("settings"))):
        templates.save_text(conn, admin, text_key, body.text, body.idempotency_key)
        return {"items": templates.text_catalog(conn)}

    @api.get("/admin/reports/counts")
    @api.get("/admin/pending")
    async def admin_report_counts(admin: dict = Depends(admin_user)):
        """ТЗ 28.10 §14: every open request the viewer may decide — one count per request, same rules as the lists."""
        return pending.counts(conn, admin)

    # ------------------------------------------------------------ schedule violations (ТЗ 12.4)

    def with_media(item: dict) -> dict:
        item["media"] = [media.photo_url(item["id"], kind=f"violation{i}") for i in range(item["media_count"])]
        return item

    def violation_out(v: dict) -> dict:
        return with_media(violations.public(conn, v))

    @api.get("/admin/violations")
    async def admin_violations(status: str = "pending", admin: dict = Depends(staff("review"))):
        items = [with_media(i) for i in violations.listing(conn, admin, status)]
        cfg = app_settings.get_all(conn)
        quota = cfg["weekly_attendance_quota"] if cfg["attendance_check_enabled"] else 0
        return {"items": items, "pending": violations.pending_count(conn, admin), "quota": quota,
                "personal": violations.has_personal_norms(conn)}

    @api.post("/admin/team/{user_id}/norm")
    async def admin_set_norm(user_id: int, body: NormBody, admin: dict = Depends(staff("review"))):
        return {"user": public_user(violations.set_norm(conn, admin, user_id, body.norm, body.idempotency_key))}

    @api.get("/admin/violations/summary/{user_id}")
    async def admin_violations_summary(user_id: int, admin: dict = Depends(staff("review"))):
        """25.12 (ТЗ «Пешеходы» №14): the repeats by category for the «Дисциплина» block of the person's card —
        counters only, the fine stays the human's decision."""
        target = svc.get_user(conn, user_id)
        if target is None:
            raise svc.ServiceError("Сотрудник не найден", 404, "not_found")
        if not perms.can(admin, "review", target):
            raise svc.ServiceError("Нет прав на этого сотрудника", 403, "forbidden")
        cfg = app_settings.get_all(conn)
        return {"summary": violations.history_summary(conn, user_id, cfg["repeat_window_days"]),
                "window_days": cfg["repeat_window_days"], "titles": violations.CATEGORY_TITLES}

    @api.post("/admin/violations/scan")
    async def admin_violations_scan(admin: dict = Depends(staff("settings"))):
        """Check the last finished week right now (the Monday job does the same; repeats create nothing)."""
        cfg = app_settings.get_all(conn)
        created = violations.scan(conn, cfg["weekly_attendance_quota"] if cfg["attendance_check_enabled"] else 0)
        if created:
            notifier.spawn(notifier.violations_found(created))
        return {"created": len(created)}

    @api.post("/admin/violations/{violation_id}/fine")
    async def admin_violation_fine(violation_id: int, body: ViolationFine, admin: dict = Depends(staff("review"))):
        result = violations.fine(conn, admin, violation_id, body.units, body.comment, body.media_files,
                                 body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.violation_resolved(result.violation, result.tx, admin))
        return {"violation": violation_out(result.violation), "changed": result.changed}

    @api.post("/admin/violations/{violation_id}/waive")
    async def admin_violation_waive(violation_id: int, body: ViolationWaive, admin: dict = Depends(staff("review"))):
        result = violations.waive(conn, admin, violation_id, body.comment, body.media_files, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.violation_resolved(result.violation, None, admin))
        return {"violation": violation_out(result.violation), "changed": result.changed}

    @api.get("/media/achievement/{ach_id}")
    async def achievement_photo(ach_id: int, exp: int, sig: str, v: str | None = None):
        """10.12: своя картинка достижения — квадратная PNG владельца. 25.12 (ТЗ №4): v — версия от file_id;
        замена картинки меняет URL и браузер не берёт старые байты из кэша. Версионированную ссылку кэшируем
        надолго (байты по ней не меняются), ссылку без версии (старые клиенты) — по-прежнему на 5 минут."""
        if not media.verify(ach_id, exp, sig, kind="achievement"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT icon_image FROM ladder_achievements WHERE id = ?", (ach_id,)).fetchone()
        fid = row["icon_image"] if row else None
        if not fid:
            raise svc.ServiceError("Картинка не найдена", 404, "not_found")
        versioned = v == hashlib.sha256(fid.encode()).hexdigest()[:8]
        if v is not None and not versioned:
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        found = await notifier.fetch_photo(fid)
        if found is None:
            raise svc.ServiceError("Картинка не найдена", 404, "not_found")
        cache = "public, max-age=31536000, immutable" if versioned else "public, max-age=300"
        return Response(found[0], media_type=found[1], headers={"Cache-Control": cache})

    @api.get("/media/tx/{tx_id}")
    async def tx_photo(tx_id: int, exp: int, sig: str):
        if not media.verify(tx_id, exp, sig, kind="tx"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        tx = finance.get(conn, tx_id)
        found = await notifier.fetch_photo(tx["media_file_id"]) if tx and tx["media_file_id"] else None
        if found is None:
            raise svc.ServiceError("Файл не найден", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/media/violation/{violation_id}/{index}")
    async def violation_photo(violation_id: int, index: int, exp: int, sig: str):
        if not media.verify(violation_id, exp, sig, kind=f"violation{index}"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        v = violations.get(conn, violation_id)
        files = violations.media_ids(v) if v else []
        found = await notifier.fetch_photo(files[index]) if 0 <= index < len(files) else None
        if found is None:
            raise svc.ServiceError("Файл не найден", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    # ------------------------------------------------------------ live events (ТЗ модуль 7)

    def event_admin_view(e: dict, admin: dict) -> dict:
        out = {**events.view(conn, e), "in_feed": events.in_feed(conn, e),
               "can_manage": lifecycle.can_manage(conn, admin, "event", e),
               "entries": [{"id": x["id"], "user_id": x["user_id"], "value": x["value"], "status": x["status"],
                            "annulled": bool(x["annulled_at"]), "reason": x["reason"]}
                           for x in events.entries(conn, e["id"]) if x["status"] == "confirmed"],
               # 25.12 (ТЗ «Пешеходы» №10): замеры, привязанные к событию, — рядом с его статистикой
               "work_checks": workchecks.event_checks(conn, e["id"])}
        # 10.12: for whom the event is — the chosen people by name, for the card and the «Повторить» form
        chosen = events.audience_ids(e)
        if chosen:
            out["audience_people"] = [{"id": i, "name": svc.full_name(u)} for i in chosen if (u := svc.get_user(conn, i))]
        return out

    def when(value: str | None):
        if value is None:
            return None
        try:
            dt = datetime.fromisoformat(value)
        except ValueError as exc:
            raise svc.ServiceError("Некорректное время", 422, "bad_time") from exc
        return dt if dt.tzinfo else dt.replace(tzinfo=settings.tz)

    @api.get("/admin/events")
    async def admin_events(admin: dict = Depends(staff("review"))):
        return {"items": [event_admin_view(e, admin) for e in events.managed(conn, admin)],
                "pending": events.pending_entries(conn, admin), "prize_types": lifecycle.PRIZE_TYPES,
                "hide_after_days": lifecycle.hide_after_days(conn)}

    @api.post("/admin/events")
    async def admin_event_create(body: EventBody, admin: dict = Depends(staff("review"))):
        event = events.create(conn, admin, title=body.title, mode=body.mode, starts_at=when(body.starts_at),
                              ends_at=when(body.ends_at), key=body.idempotency_key, description=body.description,
                              prize=body.prize, target=body.target, max_winners=body.max_winners,
                              max_attempts=body.max_attempts, network_id=body.network_id, prize_type=body.prize_type,
                              prize_photo=body.prize_photo, prize_media_kind=body.prize_media_kind, product=body.product,
                              audience=body.audience, raffle_auto_min=body.raffle_auto_min)
        notifier.spawn(notifier.event_created(event))
        return {"event": events.view(conn, event)}

    @api.patch("/admin/events/{event_id}")
    async def admin_event_update(event_id: int, body: EventPatch, admin: dict = Depends(staff("review"))):
        """ТЗ №20: critical changes are announced only when the editor confirmed «уведомить»."""
        sent = body.model_fields_set - {"version", "notify", "idempotency_key"}
        changes = {k: getattr(body, k) for k in sent}
        if "prize_media_kind" in changes and "prize_photo" not in changes:
            raise svc.ServiceError("Видео или фото приза меняется вместе с файлом", 422, "bad_media")
        for k in ("starts_at", "ends_at"):
            if k in changes:
                changes[k] = when(changes[k])
        result = events.update(conn, admin, event_id, body.version, changes, body.idempotency_key)
        if result.finished:
            notifier.spawn(notifier.event_finished(result.event))
        elif result.critical and body.notify:
            notifier.spawn(notifier.event_updated(result))
        return {"event": event_admin_view(result.event, admin), "changed": result.changed, "critical": result.critical,
                "finished": result.finished, "restarted": result.restarted}

    @api.post("/admin/events/{event_id}/visibility")
    async def admin_event_visibility(event_id: int, body: Visibility, admin: dict = Depends(staff("review"))):
        event = lifecycle.set_visibility(conn, admin, "event", event_id, body.hidden, body.idempotency_key)
        return {"event": event_admin_view(event, admin)}

    @api.post("/admin/events/{event_id}/delete")
    async def admin_event_delete(event_id: int, body: KeyOnly, admin: dict = Depends(staff("review"))):
        lifecycle.delete(conn, admin, "event", event_id, body.idempotency_key)
        return {"deleted": True}

    @api.post("/admin/events/{event_id}/cancel")
    async def admin_event_cancel(event_id: int, body: KeyOnly, admin: dict = Depends(staff("review"))):
        return {"event": event_admin_view(events.cancel(conn, admin, event_id, body.idempotency_key), admin)}

    @api.post("/admin/event-entries/{entry_id}/annul")
    async def admin_entry_annul(entry_id: int, body: ReasonBody, admin: dict = Depends(staff("review"))):
        result = events.annul_entry(conn, admin, entry_id, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.entry_annulled(result, admin))
        return {"event": event_admin_view(result.event, admin), "changed": result.changed, "reopened": result.reopened}

    @api.post("/admin/event-entries/{entry_id}/review")
    async def admin_event_review(entry_id: int, body: EntryReview, admin: dict = Depends(staff("review"))):
        result = events.review(conn, admin, entry_id, body.approve, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.event_reviewed(result, admin))
        return {"event": event_admin_view(result.event, admin), "changed": result.changed}

    # 10.12: «Колесо удачи» — the call, the turn and the winner's bonus

    @api.post("/admin/events/{event_id}/raffle/invite")
    async def admin_event_raffle_invite(event_id: int, body: KeyOnly, admin: dict = Depends(staff("review"))):
        """«Позвать на розыгрыш»: the people in the wheel get a message with a button opening the event; with the
        timer set, the wheel spins by itself when the countdown ends."""
        event, people, changed = events.raffle_invite(conn, admin, event_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.event_raffle_invite(event, people))
        return {"event": event_admin_view(event, admin), "changed": changed}

    @api.post("/admin/events/{event_id}/raffle/spin")
    async def admin_event_raffle_spin(event_id: int, body: RaffleSpin, admin: dict = Depends(staff("review"))):
        """«Крутить колесо»: the server draws the winner; every open screen turns for the same eight seconds."""
        event, spin, changed = events.raffle_spin(conn, admin, event_id, body.exclude_previous, body.idempotency_key)
        if changed:  # the winner's message waits for the wheel to stop on the screens
            notifier.spawn(notifier.event_raffle_won(event, spin, events.spin_left(spin)))
        return {"event": event_admin_view(event, admin), "changed": changed}

    @api.post("/admin/events/{event_id}/raffle/bonus")
    async def admin_event_raffle_bonus(event_id: int, body: RaffleBonus, admin: dict = Depends(staff("review"))):
        """The winner's money bonus — the finance journal and the next payout; one person — once per event."""
        result = events.raffle_bonus(conn, admin, event_id, body.amount, body.idempotency_key)
        if result["changed"]:
            notifier.spawn(notifier.tx_created(result["tx"], admin))
        return {"event": event_admin_view(events.get(conn, event_id), admin), "tx": finance.public(result["tx"]),
                "changed": result["changed"]}

    # 10.12: «Дуэль» — a challenge to two people, the results on check, the stake

    @api.get("/admin/duels")
    async def admin_duels(admin: dict = Depends(staff("duels"))):
        return {"items": [duels.view(conn, d, admin) for d in duels.managed(conn, admin)],
                "pending": duels.pending_entries(conn, admin), "events": duels.event_options(conn, admin)}

    @api.post("/admin/duels")
    async def admin_duel_create(body: DuelBody, admin: dict = Depends(staff("duels"))):
        duel = duels.create(conn, admin, title=body.title, source=body.source, format=body.format,
                            stake_type=body.stake_type, key=body.idempotency_key, user_a=body.user_a, user_b=body.user_b,
                            description=body.description, photo_file_id=body.photo_file_id,
                            starts_at=when(body.starts_at), ends_at=when(body.ends_at), target=body.target,
                            event_id=body.event_id,
                            report_date=svc.parse_date(body.report_date) if body.report_date else None,
                            stake_amount=body.stake_amount, stake_text=body.stake_text)
        if duel["status"] == "offered":  # a repeated request returns the duel made before — nobody is called twice
            notifier.spawn(notifier.duel_created(duel))
        return {"duel": duels.view(conn, duel, admin)}

    @api.post("/admin/duel-entries/{entry_id}/review")
    async def admin_duel_review(entry_id: int, body: EntryReview, admin: dict = Depends(staff("duels"))):
        result = duels.review(conn, admin, entry_id, body.approve, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.duel_entry_reviewed(result, admin))
            if result.finished:  # the race is over: the stake moves at once, the result goes out with it
                settled = duels.apply_stake(conn, result.finished)
                notifier.spawn(notifier.duel_finished(settled["duel"], settled["txs"] if settled["changed"] else None))
        return {"duel": duels.view(conn, duels.get(conn, result.duel["id"]), admin), "changed": result.changed}

    @api.post("/admin/duels/{duel_id}/cancel")
    async def admin_duel_cancel(duel_id: int, body: DuelCancel, admin: dict = Depends(staff("duels"))):
        duel, changed = duels.cancel(conn, admin, duel_id, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.duel_closed(duel, "cancelled", admin))
        return {"duel": duels.view(conn, duel, admin), "changed": changed}

    @api.post("/admin/duels/{duel_id}/stake")
    async def admin_duel_stake(duel_id: int, body: KeyOnly, admin: dict = Depends(staff("duels"))):
        """The stake by hand — when it couldn't move by itself (the arranger left or lost the right)."""
        result = duels.stake(conn, admin, duel_id, body.idempotency_key)
        if result["changed"]:
            for tx in result["txs"]:
                notifier.spawn(notifier.tx_created(tx, admin))
        return {"duel": duels.view(conn, result["duel"], admin), "changed": result["changed"]}

    # ------------------------------------------------------------ goals (ТЗ модуль 5)

    @api.get("/admin/goals")
    async def admin_goals(admin: dict = Depends(admin_user)):
        return {"items": goals.listing(conn, admin), "prize_types": lifecycle.PRIZE_TYPES,
                "hide_after_days": lifecycle.hide_after_days(conn)}

    def goal_admin_view(goal: dict, admin: dict) -> dict:
        return {**goals.view(conn, goal), "in_feed": goals.in_feed(conn, goal),
                "can_manage": lifecycle.can_manage(conn, admin, "goal", goal)}

    @api.post("/admin/goals")
    async def admin_goal_create(body: GoalBody, admin: dict = Depends(admin_user)):
        date_to = date.fromisoformat(goals.FOREVER) if body.forever else svc.parse_date(body.date_to)
        goal = goals.create(conn, admin, title=body.title, kind=body.kind, target=body.target,
                            date_from=svc.parse_date(body.date_from), date_to=date_to, user_ids=body.user_ids,
                            location=body.location, reset_time=body.reset_time,
                            key=body.idempotency_key, description=body.description, user_id=body.user_id,
                            network_id=body.network_id, mode=body.mode, prize=body.prize, prize_type=body.prize_type,
                            prize_photo=body.prize_photo, product=body.product, grant_access=body.grant_access)
        notifier.spawn(notifier.goal_created(goal))
        return {"goal": goal_admin_view(goal, admin)}

    @api.patch("/admin/goals/{goal_id}")
    async def admin_goal_update(goal_id: int, body: GoalPatch, admin: dict = Depends(admin_user)):
        sent = body.model_fields_set - {"version", "notify", "idempotency_key", "forever"}
        changes = {k: getattr(body, k) for k in sent}
        for k in ("date_from", "date_to"):
            if changes.get(k) is not None:
                changes[k] = svc.parse_date(changes[k])
        if body.forever:
            changes["date_to"] = date.fromisoformat(goals.FOREVER)
        result = goals.update(conn, admin, goal_id, body.version, changes, body.idempotency_key)
        if result.critical and body.notify:
            notifier.spawn(notifier.goal_updated(result))
        # a lowered target: those who reach it now hear about it at once, not on the next tick
        done = goals.check_completions(conn)
        if done:
            notifier.spawn(notifier.goals_completed(done))
        return {"goal": goal_admin_view(goals.get(conn, goal_id), admin), "changed": result.changed,
                "critical": result.critical}

    @api.post("/admin/goals/{goal_id}/visibility")
    async def admin_goal_visibility(goal_id: int, body: Visibility, admin: dict = Depends(admin_user)):
        goal = lifecycle.set_visibility(conn, admin, "goal", goal_id, body.hidden, body.idempotency_key)
        return {"goal": goal_admin_view(goal, admin)}

    @api.post("/admin/goals/{goal_id}/archive")
    async def admin_goal_archive(goal_id: int, body: KeyOnly, admin: dict = Depends(admin_user)):
        """Older clients: «В архив» is hiding now (ТЗ №22)."""
        goal = lifecycle.set_visibility(conn, admin, "goal", goal_id, True, body.idempotency_key)
        return {"goal": goal_admin_view(goal, admin)}

    @api.post("/admin/goals/{goal_id}/delete")
    async def admin_goal_delete(goal_id: int, body: KeyOnly, admin: dict = Depends(admin_user)):
        lifecycle.delete(conn, admin, "goal", goal_id, body.idempotency_key)
        return {"deleted": True}

    @api.post("/admin/goals/{goal_id}/revoke")
    async def admin_goal_revoke(goal_id: int, body: KeyOnly, admin: dict = Depends(admin_user)):
        goal, lost = goals.revoke(conn, admin, goal_id, body.idempotency_key)
        if lost:
            notifier.spawn(notifier.goal_revoked(goal, lost))
        return {"goal": goal_admin_view(goal, admin), "revoked": len(lost)}

    @api.post("/admin/goals/{goal_id}/annul")
    async def admin_goal_annul(goal_id: int, body: GoalAnnul, admin: dict = Depends(admin_user)):
        goal, changed = goals.annul(conn, admin, goal_id, body.user_id, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.goal_annulled(goal, body.user_id, admin))
        return {"goal": goal_admin_view(goal, admin), "changed": changed}

    # ------------------------------------------------------------ networks (ТЗ модуль 8)

    @api.get("/admin/networks")
    async def admin_networks(archived: bool = False, admin: dict = Depends(admin_user)):
        return {"items": networks.listing(conn, admin, archived)}

    @api.post("/admin/networks")
    async def admin_network_create(body: NetworkBody, owner: dict = Depends(staff("networks"))):
        return {"network": networks.create(conn, owner, body.name, body.idempotency_key)}

    @api.patch("/admin/networks/{network_id}")
    async def admin_network_update(network_id: int, body: NetworkPatch, owner: dict = Depends(staff("networks"))):
        if body.archive:
            return {"network": networks.archive(conn, owner, network_id, body.idempotency_key)}
        net = None
        if body.name is not None:
            net = networks.rename(conn, owner, network_id, body.name, body.idempotency_key)
        if body.trainer_id is not None or body.clear_trainer:
            key = body.idempotency_key + (":trainer" if body.name is not None else "")
            net, previous = networks.set_trainer(conn, owner, network_id, None if body.clear_trainer else body.trainer_id, key)
            if body.trainer_id is not None:
                notifier.spawn(notifier.network_changed(svc.get_user(conn, body.trainer_id), net["name"], owner, trainer=True))
            if previous:
                notifier.spawn(notifier.role_changed(svc.get_user(conn, previous["id"]), owner, "trainer"))
        money = {}
        if body.ladder is not None:
            money["ladder"] = [{"from": s.from_, "rate": s.rate} for s in body.ladder]
        if body.ladder_period is not None:
            money["ladder_period"] = body.ladder_period
        if body.ladder_counts_trainer is not None:
            money["ladder_counts_trainer"] = body.ladder_counts_trainer
        if body.instructor_ladder is not None:
            money["instructor_ladder"] = [{"from": s.from_, "rate": s.rate} for s in body.instructor_ladder]
        if body.instructor_ladder_period is not None:
            money["instructor_ladder_period"] = body.instructor_ladder_period
        if money:
            if not perms.can(owner, "money"):
                raise svc.ServiceError("Ставки меняет только владелец", 403, "owner_only")
            net = networks.set_rates(conn, owner, network_id, money, body.idempotency_key + ":rates")
        if net is None:
            raise svc.ServiceError("Нет изменений", 422, "no_changes")
        return {"network": net}

    @api.post("/admin/team/{user_id}/rates")
    async def admin_user_rates(user_id: int, body: UserRates, owner: dict = Depends(staff("money"))):
        changes = {}
        if body.personal_rate is not None or body.clear_personal_rate:
            changes["personal_rate"] = None if body.clear_personal_rate else body.personal_rate
        if body.lazy_exempt is not None:
            changes["lazy_exempt"] = body.lazy_exempt
        if body.fines_exempt is not None:
            changes["fines_exempt"] = body.fines_exempt
        if body.personal_commission is not None or body.clear_personal_commission:
            changes["personal_commission"] = None if body.clear_personal_commission else body.personal_commission
        user = rates.set_user_rates(conn, owner, user_id, changes, body.idempotency_key)
        cleared = None
        if body.fines_exempt:
            # 19.11: the toggle is on — everything already waiting for a decision is forgiven at once,
            # so the staff never have to waive this person's fines by hand
            cleared = {"violations": violations.waive_pending(conn, user_id, owner),
                       "no_shows": reports.excuse_no_shows(conn, user_id, owner)}
        return {"user": {**public_user(user), **money_fields(user)}, **({"cleared": cleared} if cleared else {})}

    @api.post("/admin/finances/pieces")
    async def admin_piece_deduction(body: PieceDeduction, owner: dict = Depends(staff("money"))):
        if body.media_file_id and len(body.media_file_id) > 300:
            raise svc.ServiceError("Некорректный файл", 422, "bad_media")
        txs = finance.piece_deduction(conn, owner, body.user_id, svc.parse_date(body.day), body.pieces, body.reason,
                                      body.idempotency_key, body.media_file_id or None)
        for tx in txs:
            notifier.spawn(notifier.tx_created(tx, owner))
        return {"items": [finance.public(t) for t in txs]}

    @api.post("/admin/team/{user_id}/network")
    async def admin_member_network(user_id: int, body: MemberNetwork, owner: dict = Depends(staff("networks"))):
        user, changed = networks.set_member(conn, owner, user_id, body.network_id, body.idempotency_key)
        if changed:
            name = networks.get(conn, body.network_id)["name"] if body.network_id else None
            notifier.spawn(notifier.network_changed(user, name, owner))
        return {"user": public_user(user), "changed": changed}

    @api.post("/admin/team/{user_id}/instructor")
    async def admin_member_instructor(user_id: int, body: InstructorBody, owner: dict = Depends(staff("networks"))):
        """ТЗ 27.10 §22: assign a person to an instructor of their network, or back to the trainer (None)."""
        user, changed = networks.set_instructor(conn, owner, user_id, body.instructor_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.instructor_changed(user, owner))
        return {"user": public_user(user), "changed": changed}

    # ------------------------------------------------------------ money (ТЗ модуль 4)

    @api.get("/admin/finances")
    async def admin_finances(user_id: int | None = None, status: str | None = None, type: str | None = None,
                             date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to"),
                             admin: dict = Depends(staff("review"))):
        if user_id is not None:
            require(admin, "review", user_id)
        items = finance.journal(
            conn, user_id=user_id, only=visible_ids(admin, "review"), types=(type,) if type else None,
            statuses=(status,) if status else None,
            date_from=svc.parse_date(date_from) if date_from else None, date_to=svc.parse_date(date_to) if date_to else None,
        )
        balance = finance.balance(conn, user_id) if user_id is not None else None
        if balance is not None:
            from .rates import Book

            book = Book.load(conn)
            balance["lazy_pool"] = payouts.lazy_pool(conn, user_id, book.user_rates(user_id)["lazy_threshold"], today_local())
        return {"items": items, "balance": balance}

    @api.get("/admin/finances/summary")
    async def admin_finance_summary(admin: dict = Depends(staff("review"))):
        only = visible_ids(admin, "review")
        pending = finance.journal(conn, only=only, statuses=("pending_admin_approval",)) if perms.can(admin, "approve_fines") else []
        drafts = finance.journal(conn, only=only, statuses=("draft",))
        return {"people": finance.summary(conn, only), "pending": pending, "drafts": drafts}

    @api.post("/admin/finances")
    async def admin_tx_create(body: TxBody, admin: dict = Depends(admin_user)):
        # 30.11: a personal fine/bonus grant works without «review»; finance.create checks the exact right per type
        target = svc.get_user(conn, body.user_id)
        if target is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        if not any(perms.can(admin, c, target) for c in ("review", "fine_direct", "fine_request", "bonus", "money")):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        if body.media_file_id and len(body.media_file_id) > 300:
            raise svc.ServiceError("Некорректный файл", 422, "bad_media")
        result = finance.create(conn, admin, body.user_id, body.type, body.amount, body.reason, body.idempotency_key,
                                svc.parse_date(body.event_date) if body.event_date else None, body.media_file_id or None,
                                units=body.units, product=body.product, alice_task_id=body.alice_task_id,
                                customer_amount=body.customer_amount)
        if result.changed:
            notifier.spawn(notifier.tx_created(result.tx, admin))
        return {"tx": finance.public(result.tx), "changed": result.changed}

    @api.post("/admin/finances/{tx_id}/decide")
    async def admin_tx_decide(tx_id: int, body: TxDecision, owner: dict = Depends(staff("approve_fines"))):
        result = finance.decide(conn, owner, tx_id, body.approve, body.comment, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.tx_decided(result.tx, owner))
        return {"tx": finance.public(result.tx), "changed": result.changed}

    @api.post("/admin/finances/{tx_id}/cancel")
    async def admin_tx_cancel(tx_id: int, body: TxCancel, admin: dict = Depends(admin_user)):
        before = finance.get(conn, tx_id)
        result = finance.cancel(conn, admin, tx_id, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.tx_cancelled(result.tx, admin, before["status"]))
            # the trainer's part of a deduction in pieces is annulled together with it
            for row in conn.execute("SELECT * FROM financial_transactions WHERE linked_tx_id = ? AND status = 'cancelled'",
                                    (tx_id,)):
                notifier.spawn(notifier.tx_cancelled(dict(row), admin, "active"))
            await fund_sync({"user": result.tx["user_id"]})
        return {"tx": finance.public(result.tx), "changed": result.changed}

    @api.post("/admin/finances/{tx_id}/forgive")
    async def admin_tx_forgive(tx_id: int, body: TxForgive, admin: dict = Depends(staff("forgive_fines"))):
        """«Простить» a fine: owners and admins — anyone's, a trainer — their network's; the reason is optional."""
        before = finance.get(conn, tx_id)
        result = finance.forgive(conn, admin, tx_id, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.tx_forgiven(result.tx, admin, before["status"], (body.reason or "").strip() or None))
        return {"tx": finance.public(result.tx), "changed": result.changed}

    @api.post("/admin/finances/{tx_id}/amount")
    async def admin_tx_amount(tx_id: int, body: TxAmount, admin: dict = Depends(admin_user)):
        result = finance.fill_draft(conn, admin, tx_id, body.amount, body.idempotency_key)
        if result.changed and result.tx["shift_id"]:
            notifier.spawn(notifier.penalty_assigned(svc.get_shift(conn, result.tx["shift_id"]), svc.full_name(admin)))
        elif result.changed:
            notifier.spawn(notifier.tx_created(result.tx, admin))
        return {"tx": finance.public(result.tx), "changed": result.changed}

    @api.post("/admin/finances/pay-all")
    async def admin_pay_all(body: PayAll, owner: dict = Depends(staff("money"))):
        rows = finance.pay_all(conn, owner, body.user_id, body.idempotency_key)
        if rows:
            notifier.spawn(notifier.fines_paid(body.user_id, rows, owner))
            await fund_sync({"user": body.user_id})
        return {"paid": len(rows), "total": sum(r["amount"] for r in rows)}

    # ------------------------------------------------------------ payouts and SBP requisites (ТЗ модули 9–10, owners)

    @api.get("/admin/users/{user_id}/payment-profile")
    async def admin_payment_profile(user_id: int, admin: dict = Depends(admin_user)):
        target = svc.get_user(conn, user_id)
        if target is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        if not (perms.sees_everyone(admin) or perms.manages(admin, target)):  # a trainer — only their people
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        full = payouts.can_see(admin, target)
        history = payouts.profile_history(conn, user_id)[:10] if full else []
        return {"profile": payouts.public_profile(payouts.get_profile(conn, user_id), full), "full": full,
                "banks": payouts.BANKS, "history": history}

    @api.put("/admin/users/{user_id}/payment-profile")
    async def admin_save_payment_profile(user_id: int, body: ProfileBody, owner: dict = Depends(staff("money"))):
        profile = payouts.save_profile(conn, owner, user_id, body.phone, body.bank, body.recipient, body.idempotency_key,
                                       body.bank_name)
        with transaction(conn):  # an owner's edit settles the employee's waiting request
            conn.execute("""UPDATE profile_requests SET status = 'stale', decided_at = ? WHERE user_id = ? AND kind = 'payment'
                            AND status = 'pending'""", (now_iso(), user_id))
        return {"profile": payouts.public_profile(profile, True)}

    # ------------------------------------------------------------ profiles (ТЗ 28.10 §7)

    @api.get("/admin/profile-requests")
    async def admin_profile_requests(admin: dict = Depends(admin_user)):
        if not (perms.can(admin, "profiles") or perms.can(admin, "money") or perms.can(admin, "contacts")):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        return {"items": profiles.pending_list(conn, admin)}

    @api.post("/admin/profile-requests/{request_id}/decide")
    async def admin_profile_decide(request_id: int, body: ProfileDecision, admin: dict = Depends(admin_user)):
        r, changed = profiles.decide(conn, admin, request_id, body.approve, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.profile_decided(profiles.public_request(conn, r, full=False)))
        return {"items": profiles.pending_list(conn, admin)}

    @api.get("/admin/users/{user_id}/profile")
    async def admin_user_profile(user_id: int, admin: dict = Depends(admin_user)):
        # 30.11: any grant holder sees the whole team picker, so the profile view opens too
        target = svc.get_user(conn, user_id) if (perms.sees_everyone(admin) or admin.get("grants")) \
            else require(admin, "pause", user_id)
        if target is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        return {**profiles.view(conn, target), "history": profiles.history(conn, user_id) if perms.can(admin, "profiles") else [],
                "can_edit": perms.can(admin, "profiles")}

    @api.put("/admin/users/{user_id}/profile")
    async def admin_edit_profile(user_id: int, body: PersonBody, admin: dict = Depends(staff("profiles"))):
        user = profiles.admin_edit(conn, admin, user_id, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)
        return {**profiles.view(conn, user), "history": profiles.history(conn, user_id), "can_edit": True}

    def remind_targets(admin: dict) -> list[dict]:
        return [u for u in visible(admin, svc.list_users(conn))
                if u["status"] == "approved" and u["account_state"] != "blocked" and not u["hidden_at"]
                and u["id"] != admin["id"] and profiles.needs_reminder(conn, u)]

    @api.get("/admin/profile-reminder")
    async def admin_profile_reminder_preview(admin: dict = Depends(staff("remind_profiles"))):
        """«📢 Напомнить о заполнении»: how many get it (incomplete or rejected profile or payment details), and the text."""
        people = remind_targets(admin)
        return {"count": len(people), "names": [svc.full_name(u) for u in people][:50],
                "text": templates.render(conn, "profile_reminder")}

    @api.post("/admin/profile-reminder")
    async def admin_profile_reminder(body: KeyOnly, admin: dict = Depends(staff("remind_profiles"))):
        people = remind_targets(admin)
        if svc._seen(conn, body.idempotency_key):
            return {"sent": 0, "count": len(people)}
        with transaction(conn):
            svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="PROFILE_REMINDER_SENT",
                          key=body.idempotency_key, new={"count": len(people)})
        sent = await notifier.profile_reminder(people)
        return {"sent": sent, "count": len(people)}

    # ------------------------------------------------------------ contacts for calls and «Обзвон» (10.12)

    def actor_names(ids: set[int]) -> dict[int, str]:
        """users.id → «Фамилия Имя О.» for the journal lines, in one query."""
        ids = sorted(i for i in ids if i)
        if not ids:
            return {}
        rows = conn.execute(f"SELECT id, first_name, last_name, middle_name FROM users WHERE id IN ({','.join('?' * len(ids))})",
                            ids)
        return {r["id"]: svc.full_name(dict(r)) for r in rows}

    @api.get("/admin/users/{user_id}/contacts")
    async def admin_user_contacts(user_id: int, admin: dict = Depends(admin_user)):
        # the same people as in «Команда»: a trainer — their network, an instructor — their people
        target = svc.get_user(conn, user_id)
        if target is None:
            raise svc.ServiceError("Пользователь не найден", 404, "not_found")
        if not (perms.sees_everyone(admin) or perms.has_grant(admin, "schedule") or perms.has_grant(admin, "contacts")
                or perms.manages(admin, target)):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        rows = conn.execute("""SELECT * FROM event_logs WHERE user_id = ? AND event_type IN ('CONTACTS_CHANGED','CONTACT_REMOVED')
                               ORDER BY id DESC LIMIT 20""", (user_id,)).fetchall()
        names = actor_names({r["actor_id"] for r in rows})
        return {**contacts.view(conn, target), "can_edit": perms.can(admin, "contacts", target),
                "history": [{"at": r["created_at"], "by": names.get(r["actor_id"], str(r["actor_id"])),
                             "how": r["description"], "new": json.loads(r["new_value"] or "null"),
                             "old": json.loads(r["old_value"] or "null")} for r in rows]}

    @api.put("/admin/users/{user_id}/contacts")
    async def admin_save_contacts(user_id: int, body: ContactsBody, admin: dict = Depends(admin_user)):
        contacts.admin_save(conn, admin, user_id, {"contacts": [c.model_dump() for c in body.contacts]}, body.idempotency_key)
        return await admin_user_contacts(user_id, admin)

    # ------------------------------------------------- 25.12 (ТЗ «Пешеходы» №16): запрос замены номера

    @api.post("/admin/team/{user_id}/contact-request")
    async def admin_contact_request(user_id: int, body: ContactRequestBody, admin: dict = Depends(staff("contacts"))):
        """«Запросить замену номера»: сотрудник получает уведомление и указывает актуальный номер; активная
        заявка одна (409 already_requested). Право «contacts» — по своим людям, как в подтверждении заявок."""
        row, created = contacts.create_replacement(conn, admin, user_id, body.reason, body.idempotency_key)
        if created:
            notifier.spawn(notifier.contact_replacement_requested(svc.get_user(conn, user_id), row["reason"]))
        return {"request": contacts.request_view(conn, row)}

    @api.get("/admin/team/{user_id}/contact-requests")
    async def admin_contact_requests(user_id: int, admin: dict = Depends(staff("contacts"))):
        """История запросов замены номера: кто, когда, причина, исход."""
        contacts._target_of(conn, admin, user_id)
        return {"items": contacts.replacement_history(conn, user_id)}

    @api.post("/admin/contact-requests/{request_id}/cancel")
    async def admin_contact_request_cancel(request_id: int, body: KeyOnly, admin: dict = Depends(staff("contacts"))):
        row, _ = contacts.cancel_replacement(conn, admin, request_id, body.idempotency_key)
        return {"request": contacts.request_view(conn, row)}

    def call_list_view(admin: dict, d: date) -> dict:
        view = calllist.day_view(conn, admin, d)
        nets = networks.names(conn)
        names = actor_names({c["caller_id"] for c in view["calls"].values()})
        items = [{**public_user(u), "network": nets.get(u["network_id"]),
                  "contacts": view["contacts"].get(u["id"], []),
                  "contacts_pending": u["id"] in view["contacts_pending"],
                  "shift": shift_out(view["shifts"][u["id"]]) if u["id"] in view["shifts"] else None,
                  "attempts": view["attempts"].get(u["id"], 0),
                  "call": {**view["calls"][u["id"]], "caller": names.get(view["calls"][u["id"]]["caller_id"])}
                  if u["id"] in view["calls"] else None}
                 for u in view["users"]]
        return {"day": d.isoformat(), "today": today_local().isoformat(), "items": items, "results": calllist.TITLES}

    @api.get("/admin/call-list")
    async def admin_call_list(day: str | None = None, admin: dict = Depends(staff("schedule"))):
        """«Обзвон»: without a day — tomorrow; a past day can be looked through, not changed."""
        return call_list_view(admin, svc.parse_date(day) if day else today_local() + timedelta(days=1))

    def call_out(line: dict | None) -> dict | None:
        return line and {**line, "caller": actor_names({line["caller_id"]}).get(line["caller_id"])}

    @api.post("/admin/call-list/{user_id}/call")
    async def admin_call_start(user_id: int, body: CallDay, admin: dict = Depends(staff("schedule"))):
        """A tap on the number: the attempt is written at once, the app asks how the call went afterwards."""
        return {"call": call_out(calllist.start(conn, admin, user_id, svc.parse_date(body.day), body.contact_id,
                                                body.idempotency_key))}

    @api.post("/admin/call-list/{user_id}/result")
    async def admin_call_result(user_id: int, body: CallResult, admin: dict = Depends(staff("schedule"))):
        line, removed = calllist.mark(conn, admin, user_id, svc.parse_date(body.day), body.result, body.note,
                                      body.contact_id, body.idempotency_key)
        if removed is not None:
            notifier.spawn(notifier.contact_removed(svc.get_user(conn, user_id), removed))
        return {"call": call_out(line), "removed": removed, "contacts": contacts.listing(conn, user_id)}

    @api.post("/admin/call-list/{user_id}/schedule")
    async def admin_call_schedule(user_id: int, body: CallSchedule, admin: dict = Depends(staff("schedule"))):
        """«В график» right from the call: time, volume, point — the person gets a message about the shift."""
        replay = svc._seen(conn, body.idempotency_key)
        payload = body.model_dump(exclude={"day", "idempotency_key"})
        shift, created = calllist.to_schedule(conn, admin, user_id, svc.parse_date(body.day), payload, body.idempotency_key)
        if created and not replay:
            notifier.spawn(notifier.call_scheduled(shift, admin, True))
        return {"shift": shift_out(shift), "created": created}

    @api.get("/admin/call-list/{user_id}/history")
    async def admin_call_history(user_id: int, admin: dict = Depends(staff("schedule"))):
        target = svc.get_user(conn, user_id)
        if target is None:
            raise svc.ServiceError("Сотрудник не найден", 404, "not_found")
        if not perms.can(admin, "schedule", target):
            raise svc.ServiceError("Нет прав на этого сотрудника", 403, "forbidden")
        rows = calllist.history(conn, user_id)
        names = actor_names({r["caller_id"] for r in rows})
        return {"items": [{**r, "caller": names.get(r["caller_id"])} for r in rows]}

    @api.post("/admin/call-list/{user_id}/ask-number")
    async def admin_call_ask_number(user_id: int, body: KeyOnly, admin: dict = Depends(staff("remind_profiles"))):
        """«Попросить номер» on a card without a number: a personal message in the bot (the text is edited in
        «Настройки → Тексты сообщений»); to one person not oftener than once in ten minutes."""
        target = calllist.ask_number(conn, admin, user_id, body.idempotency_key)
        return {"sent": await notifier.contacts_reminder(target) if target else False}

    @api.post("/admin/media/video")
    async def admin_upload_video(request: Request, admin: dict = Depends(admin_user)):
        """A video for a broadcast or an event's prize (MP4/MOV up to 50 MB — Telegram's limit for bots)."""
        data = await request.body()
        if not data:
            raise svc.ServiceError("Выберите видео", 422, "video_required")
        if len(data) > media.MAX_VIDEO:
            raise svc.ServiceError("Видео больше 50 МБ — Telegram не примет его от бота", 413, "too_large")
        ext = media.sniff_video(data)
        if ext is None:
            raise svc.ServiceError("Нужно видео MP4 или MOV", 415, "bad_video")
        file_id = await notifier.store_video(admin["telegram_id"], data, ext, "🎬 Видео загружено в приложение")
        return {"file_id": file_id}

    # ------------------------------------------------------------ broadcast templates

    # ------------------------------------------------------------ onboarding (the customer's module 3)

    def application_out(a: dict) -> dict:
        return {**recruiting.view(conn, a), "avatar_url": media.photo_url(a["user_id"], kind="avatar")}

    @api.get("/admin/onboarding")
    async def admin_onboarding(tab: str = "new", admin: dict = Depends(staff("candidates_view"))):
        # §2: any active employee may train a candidate (the inviter is put first on each card); 18.11: the
        # owners and the trainers/instructors are marked and sorted first in the picker
        people = [{"id": u["id"], "name": svc.full_name(u), "username": u["username"], "role": perms.role_of(u)}
                  for u in svc.list_users(conn)
                  if u["status"] == "approved" and u["account_state"] == "active" and not u["hidden_at"]]
        cfg = app_settings.get_all(conn)
        return {"items": [application_out(a) for a in recruiting.listing(conn, tab)],
                # 18.12: the «Актуализация» pill counts those past the time limit; «Приглашения» — those who said «могу»
                "counts": {**recruiting.counts(conn), "refresh": recruiting.refresh_counts(conn)["overdue"],
                           "waves": waves.pending_choices(conn)},
                "trainers": people, "points": [p["name"] for p in svc.list_points(conn)],
                # 18.12 (ТЗ онбординга §6): the filter «опыт в продажах» is offered only while the category is in the list
                "sales": rating.sales_offered(cfg["experience_directions"]),
                "requests": training.pending_requests(conn),
                "targets": {k: cfg[k] for k in ("internship_units", "second_stage_units")},
                # 18.12 (ТЗ онбординга §12): what the windows of the access and of the acceptance offer — only to
                # who holds the right «Сети» (the decision of the owner, question 3)
                "networks": networks.for_placement(conn) if perms.can(admin, "networks") else []}

    def app_out(app_id: int) -> dict:
        return {"application": application_out(recruiting.get(conn, app_id))}

    @api.get("/admin/onboarding/{app_id}/history")
    async def admin_onboarding_history(app_id: int, _: dict = Depends(staff("candidates_view"))):
        """18.12 (ТЗ онбординга §15): the unified history of the candidate — one list, newest first."""
        a = recruiting.get(conn, app_id)
        if a is None:
            raise svc.ServiceError("Анкета не найдена", 404, "not_found")
        return {"items": candidate_history.items(conn, a)}

    @api.get("/admin/onboarding/refresh")
    async def admin_refresh_list(_: dict = Depends(staff("candidates_view"))):
        """18.12 (ТЗ онбординга §8–9): «Актуализация» — whom the request can still go to and how the sent ones stand."""
        return {"pool": [application_out(a) for a in recruiting.refresh_pool(conn)],
                "items": [application_out(a) for a in recruiting.refresh_listing(conn)],
                "counts": recruiting.refresh_counts(conn)}

    @api.post("/admin/onboarding/refresh")
    async def admin_refresh_send(body: RefreshBody, admin: dict = Depends(staff("registrations"))):
        """«Разослать просьбу обновить»: without ids — to everyone who can still be asked, with ids — to the chosen ones."""
        chosen, counts = recruiting.send_refresh(conn, admin, body.ids, body.idempotency_key)
        sent = 0
        for a in chosen:
            ok = bool(await notifier.refresh_request(a))
            # 25.12 (ТЗ «Пешеходы» №3): what Telegram said about the send stays on the application and in the cycle
            recruiting.refresh_delivered_mark(conn, a["id"], ok)
            sent += int(ok)
        return {"sent": sent, "counts": recruiting.refresh_counts(conn)}

    @api.post("/admin/onboarding/refresh/resend")
    async def admin_refresh_resend(body: KeyOnly, admin: dict = Depends(staff("registrations"))):
        """25.12 (ТЗ «Пешеходы» №3): «Повторить недоставленным» — the same request goes out again; the timers of the
        answer stay as they are («заблокировал бота» Telegram достоверно не сообщает)."""
        chosen = recruiting.refresh_resend(conn, admin, body.idempotency_key)
        sent = 0
        for a in chosen:
            ok = bool(await notifier.refresh_request(a))
            recruiting.refresh_delivered_mark(conn, a["id"], ok)
            sent += int(ok)
        return {"sent": sent, "counts": recruiting.refresh_counts(conn)}

    @api.post("/admin/onboarding/refresh/remind-overdue")
    async def admin_refresh_remind_overdue(body: KeyOnly, admin: dict = Depends(staff("registrations"))):
        """25.12 (хотфикс по слову владельца): «Напомнить всем просрочившим» — one reminder for every pending request
        past its time limit; the counters go up, the overdue timers start again from now."""
        chosen = recruiting.refresh_remind_overdue(conn, admin, body.idempotency_key)
        sent = 0
        for a in chosen:
            ok = bool(await notifier.refresh_reminder(a))
            recruiting.refresh_delivered_mark(conn, a["id"], ok)
            sent += int(ok)
        return {"sent": sent, "counts": recruiting.refresh_counts(conn)}

    @api.post("/admin/onboarding/{app_id}/refresh-remind")
    async def admin_refresh_remind(app_id: int, body: KeyOnly, admin: dict = Depends(staff("registrations"))):
        """25.12 (ТЗ «Пешеходы» №8): «Напомнить ещё» — a manual reminder for a pending request: the counter goes up,
        the overdue timer is pushed; the fact of the actualization (refreshed_at) never moves."""
        a = recruiting.refresh_remind(conn, admin, app_id, body.idempotency_key)
        ok = bool(await notifier.refresh_reminder(a))
        recruiting.refresh_delivered_mark(conn, app_id, ok)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/archive")
    async def admin_application_archive(app_id: int, body: ArchiveBody, admin: dict = Depends(staff("registrations"))):
        """25.12 (ТЗ «Пешеходы» №3, решение §23 п. 6): «В архив» вместо удаления — причина обязательна, история,
        аккаунт и выплаты остаются целыми."""
        recruiting.archive(conn, admin, app_id, body.reason, body.idempotency_key)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/restore")
    async def admin_application_restore(app_id: int, body: KeyOnly, admin: dict = Depends(staff("registrations"))):
        """25.12 (ТЗ «Пешеходы» №3): «Вернуть из архива» — the questionnaire comes back to its own list."""
        recruiting.restore(conn, admin, app_id, body.idempotency_key)
        return app_out(app_id)

    @api.get("/admin/onboarding/{app_id}/trainer-preview")
    async def admin_trainer_preview(app_id: int, trainer_id: int, _: dict = Depends(staff("training_assign"))):
        """§2: what the candidate will get — shown before anything is sent (no accidental sends)."""
        trainer = svc.get_user(conn, trainer_id)
        if trainer is None:
            raise svc.ServiceError("Сотрудник не найден", 404, "not_found")
        return {"text": notifier.trainer_message_text(trainer)}

    @api.post("/admin/onboarding/{app_id}/trainer")
    async def admin_assign_trainer(app_id: int, body: TrainerBody, admin: dict = Depends(staff("training_assign"))):
        a, changed, previous = training.assign_trainer(conn, admin, app_id, body.trainer_id, body.idempotency_key)
        if changed:
            delivered = await notifier.trainer_assigned(a, previous, body.send)
            if body.send:
                training.message_sent(conn, app_id, "trainer", admin["telegram_id"], delivered or notifier.bot is None, True)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/trainer-message")
    async def admin_trainer_message(app_id: int, body: KeyOnly, admin: dict = Depends(staff("training_assign"))):
        """§2: send «свяжитесь с тренером» again — a new 48-hour count, the earlier sends stay in the history."""
        a = recruiting.get(conn, app_id)
        if a is None or a["status"] != "scheduled" or not a["trainer_id"]:
            raise svc.ServiceError("Сначала назначьте тренера", 409, "bad_status")
        delivered = await notifier.trainer_message(a)
        training.message_sent(conn, app_id, "trainer", admin["telegram_id"], delivered or notifier.bot is None, True)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/timer-reset")
    async def admin_timer_reset(app_id: int, body: KeyOnly, admin: dict = Depends(staff("training_assign"))):
        training.reset_timer(conn, admin, app_id, body.idempotency_key)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/priority")
    async def admin_application_priority(app_id: int, body: PriorityBody, admin: dict = Depends(staff("training_assign"))):
        """Приоритетное обучение on any questionnaire: the candidate's own toggle or the staff's switch."""
        recruiting.set_priority(conn, admin, app_id, body.on, body.idempotency_key)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/hide")
    async def admin_application_hide(app_id: int, body: PriorityBody, admin: dict = Depends(staff("registrations"))):
        """19.11: «Скрыть»/«Вернуть» — a finished questionnaire leaves «Завершённые» (to «Скрытые») or comes back."""
        recruiting.set_hidden(conn, admin, app_id, body.on, body.idempotency_key)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/remind-referrer")
    async def admin_remind_referrer(app_id: int, body: KeyOnly, admin: dict = Depends(staff("training_assign"))):
        """§2: the inviter is asked to help the candidate reach the trainer."""
        a = recruiting.get(conn, app_id)
        if a is None or not a["referrer_id"] or not a["trainer_id"]:
            raise svc.ServiceError("У кандидата нет пригласившего или тренера", 409, "no_referrer")
        delivered = await notifier.referrer_help(a)
        training.message_sent(conn, app_id, "referrer_help", admin["telegram_id"], delivered, False)
        if not delivered and notifier.bot is not None:
            raise svc.ServiceError("Бот не смог написать пригласившему", 502, "send_failed")
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/training")
    async def admin_training(app_id: int, body: TrainingBody, admin: dict = Depends(staff("training_assign"))):
        a, changed, previous = training.schedule(conn, admin, app_id, svc.parse_date(body.date), body.time, body.location,
                                                 body.trainer_id, body.idempotency_key, body.force)
        if changed:
            notifier.spawn(notifier.training_assigned(a, previous))
        return {"application": application_out(a)}

    async def refused(a: dict, actor: dict) -> None:
        """§6: the refusal message, then out of «Предзакреп» if Telegram says they're there."""
        await notifier.application_rejected(a)
        user = svc.get_user(conn, a["user_id"])
        await groups.kick_blocked(conn, notifier.bot, notifier, user, actor)

    @api.post("/admin/onboarding/{app_id}/reject")
    async def admin_application_reject(app_id: int, body: RejectBody, admin: dict = Depends(staff("registrations"))):
        a, changed = training.reject(conn, admin, app_id, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(refused(a, admin))
        return {"application": application_out(a)}

    @api.post("/admin/onboarding/{app_id}/cancel-training")
    async def admin_training_cancel(app_id: int, body: CancelBody, admin: dict = Depends(staff("training_assign"))):
        a, changed = training.cancel(conn, admin, app_id, body.reason, body.idempotency_key, body.kind)
        if changed:
            notifier.spawn(notifier.training_cancelled(a))
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/start-training")
    async def admin_training_start(app_id: int, body: StartBody, admin: dict = Depends(staff("training_confirm"))):
        a, changed = training.start(conn, admin, app_id, body.idempotency_key, body.network_id, body.instructor_id)
        if changed:
            notifier.spawn(notifier.internship_started(a))
            if a["trainer_id"]:
                trainer = svc.get_user(conn, a["trainer_id"])
                notifier.spawn(notifier.send(trainer["telegram_id"], f"▶️ Обучение кандидата {a['full_name']} начато."))
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/cancel-ack")
    async def admin_training_continue(app_id: int, body: KeyOnly, admin: dict = Depends(staff("training_assign"))):
        training.ack_cancellations(conn, admin, app_id, body.idempotency_key)
        return app_out(app_id)

    @api.post("/admin/onboarding/{app_id}/return")
    async def admin_application_return(app_id: int, body: KeyOnly, admin: dict = Depends(staff("registrations"))):
        a, changed = training.return_to_reserve(conn, admin, app_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.application_returned(a))
        return {"application": application_out(a)}

    @api.post("/admin/onboarding/{app_id}/contact")
    async def admin_application_contact(app_id: int, body: ContactBody, admin: dict = Depends(staff("training_assign"))):
        a = recruiting.contact(conn, admin, app_id, body.manager)
        notifier.spawn(notifier.application_contact(a))
        return {"application": application_out(a)}

    @api.post("/admin/onboarding/{app_id}/internship")
    async def admin_internship(app_id: int, body: KeyOnly, admin: dict = Depends(staff("training_confirm"))):
        a, changed = recruiting.start_internship(conn, admin, app_id, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.internship_started(a))
        return {"application": application_out(a)}

    @api.post("/admin/onboarding/{app_id}/stage")
    async def admin_stage(app_id: int, body: StageBody, admin: dict = Depends(staff("training_confirm"))):
        """Stage 1 is «Принять в команду» (§6): the internship is counted and the main group invitation goes out."""
        before = recruiting.progress(conn, recruiting.get(conn, app_id) or {"status": None})
        a, tx, changed = recruiting.confirm_stage(conn, admin, app_id, body.stage, body.counted, body.bonus,
                                                  body.idempotency_key, body.network_id, body.instructor_id)
        if changed:
            notifier.spawn(notifier.stage_confirmed(a, body.stage, tx, before["units"] if before else None))
            if body.stage == 1:
                notifier.spawn(notifier.team_accepted(a, admin))
            await fund_sync({"application": app_id})
        return {"application": application_out(a)}

    @api.post("/admin/onboarding/{app_id}/internship-units")
    async def admin_internship_units(app_id: int, body: InternshipUnits, admin: dict = Depends(staff("training_confirm"))):
        """18.11: the owner corrects the internship's paid counter by hand; reaching the target closes it."""
        was_seen = svc._seen(conn, body.idempotency_key)
        a, closed = recruiting.set_internship_units(conn, admin, app_id, body.units, body.idempotency_key)
        if closed:
            notifier.spawn(notifier.stage_confirmed(a, 1, None))
            notifier.spawn(notifier.team_accepted(a, admin))
        if not was_seen:
            await fund_sync({"application": app_id})
        return {"application": application_out(a), "closed": closed}

    @api.post("/admin/training-requests/{request_id}/decide")
    async def admin_training_decide(request_id: int, body: DecideBody, admin: dict = Depends(staff("training_confirm"))):
        """«Ожидает согласования»: the same decision as the buttons in the bot."""
        payload = {k: v for k, v in body.model_dump(include={"date", "time", "location", "trainer_id", "force"}).items() if v}
        req, changed, effect = training.decide(conn, admin, request_id, body.approve, body.reason,
                                               body.idempotency_key, payload)
        if changed:
            await notifier.training_request_decided(req, admin, effect)
            if effect and effect["kind"] == "refuse":
                user = svc.get_user(conn, effect["app"]["user_id"])
                notifier.spawn(groups.kick_blocked(conn, notifier.bot, notifier, user, admin))
        return {"request": req, "requests": training.pending_requests(conn)}

    @api.post("/admin/team/{user_id}/training-access")
    async def admin_training_access(user_id: int, body: AllowBody, admin: dict = Depends(staff("registrations"))):
        training.set_access(conn, admin, user_id, body.allow, body.idempotency_key)
        return {"training": {"granted": training.granted(conn, user_id), "assigned": training.assigned(conn, user_id)}}

    @api.post("/admin/team/{user_id}/grants")
    async def admin_set_grants(user_id: int, body: GrantsBody, admin: dict = Depends(staff("grants"))):
        """30.11: personal permissions — any capability except roles/grants, acting on the whole team."""
        user, grants, changed = svc.set_grants(conn, admin, user_id, body.grants, body.idempotency_key)
        return {"user": public_user(user), "grants": grants, "changed": changed}

    @api.get("/admin/grants-catalog")
    async def admin_grants_catalog(admin: dict = Depends(staff("grants"))):
        """The granting UI's catalog: Russian titles, hints, groups, the danger flag and implications."""
        return {
            "groups": list(perms.GRANT_GROUPS),
            "items": [
                {"capability": c, "title": title, "hint": hint, "group": group,
                 "danger": c in perms.DANGEROUS_GRANTS, "implies": list(perms.GRANT_IMPLIES.get(c, ()))}
                for c, (title, hint, group) in sorted(perms.GRANT_CATALOG.items(),
                                                      key=lambda kv: (perms.GRANT_GROUPS.index(kv[1][2]), kv[0]))
            ],
        }

    # ------------------------------------------------------------ «Обучение» for the candidate's trainer (§3–§4)

    def trainer_user(user: dict = Depends(current_user)) -> dict:
        if not training.has_access(conn, user):
            raise svc.ServiceError("Раздел «Обучение» вам недоступен", 403, "no_training_access")
        return user

    def day_reader(user: dict = Depends(current_user)) -> dict:
        """18.12 (ТЗ онбординга §4): «Обучающие на дату» — who may look at the candidates or has «Обучение»."""
        if not (perms.can(user, "candidates_view") or training.has_access(conn, user)):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        return user

    @api.get("/training-day")
    async def training_day(day: str = "", user: dict = Depends(day_reader)):
        """18.12: the trainers who can be marked ready for the date, each one's load on it, and who is assigned."""
        return training.day_view(conn, day or None)

    @api.put("/admin/training-day")
    async def admin_training_day(body: TrainingDayBody, admin: dict = Depends(staff("training_assign"))):
        """18.12: mark the trainers ready for the date (with the recommended number of candidates)."""
        return training.set_day(conn, admin, body.date, [(t.id, t.recommended) for t in body.trainers], body.idempotency_key)

    # 18.12 (ТЗ онбординга §5): invitations on a date — «волна»: the new one's material, sending, answers, the repeat

    @api.get("/admin/training-waves")
    async def admin_waves(_: dict = Depends(staff("candidates_view"))):
        """The waves — the latest first, each with its counters and trainers."""
        return {"items": waves.listing(conn)}

    @api.get("/admin/training-waves/new")
    async def admin_wave_new(date: str = "", _: dict = Depends(staff("candidates_view"))):
        """The material of a new wave: who fits the date (and who is invited on it already), the trainers of the
        date, the time and the place of the last wave."""
        return waves.wizard(conn, date or None)

    @api.get("/admin/training-waves/preview")
    async def admin_wave_preview(date: str, time: str = "", location: str = "", _: dict = Depends(staff("candidates_view"))):
        """The message as the candidate will read it."""
        return {"text": waves.preview_text(conn, svc.parse_date(date).isoformat(), time or None, location or None)}

    @api.get("/admin/training-waves/{wave_id}")
    async def admin_wave(wave_id: int, _: dict = Depends(staff("candidates_view"))):
        return waves.wave_view(conn, wave_id)

    @api.post("/admin/training-waves")
    async def admin_wave_send(body: WaveBody, admin: dict = Depends(staff("training_waves"))):
        """«Отправить»: the wave is written at once; the messages go out one by one in the background, and what
        Telegram said about each is recorded (the screen follows it)."""
        wave, chosen, created = waves.create(conn, admin, body.date, body.time, body.location, body.candidates,
                                             [(t.id, t.recommended) for t in body.trainers], body.idempotency_key)
        if created:
            notifier.spawn(waves.deliver(conn, notifier, wave["id"], chosen))
        return {"wave": wave, "queued": len(chosen) if created else 0}

    @api.post("/admin/training-waves/{wave_id}/resend")
    async def admin_wave_resend(wave_id: int, body: KeyOnly, admin: dict = Depends(staff("training_waves"))):
        """«Повторить недоставленным»: those the bot could not write to get their invitation again."""
        chosen = waves.resend(conn, admin, wave_id, body.idempotency_key)
        if chosen:
            notifier.spawn(waves.deliver(conn, notifier, wave_id, chosen))
        return {"queued": len(chosen), "wave": waves.wave_view(conn, wave_id)}

    @api.post("/admin/training-waves/{wave_id}/select")
    async def admin_wave_select(wave_id: int, body: WaveSelectBody, admin: dict = Depends(staff("training_waves"))):
        """«Сформировать список»: the final choice — everything is written at once; the messages (the assignment to
        the chosen, «мест не хватило» to the rest) go out one by one in the background."""
        wave, taken, rest, created = waves.select(conn, admin, wave_id, body.time, body.location,
                                                  [(c.application_id, c.trainer_id) for c in body.chosen], body.force,
                                                  body.idempotency_key)
        if created:
            notifier.spawn(waves.notify_choice(conn, notifier, wave_id, taken, rest))
        return {"wave": wave, "queued": len(taken) + len(rest) if created else 0}

    @api.post("/admin/training-waves/{wave_id}/close")
    async def admin_wave_close(wave_id: int, body: KeyOnly, admin: dict = Depends(staff("training_waves"))):
        """«Закрыть без выбора»: nobody is scheduled; those who agreed learn that the date is closed."""
        wave, rest, closed = waves.close(conn, admin, wave_id, body.idempotency_key)
        if closed:
            notifier.spawn(waves.notify_choice(conn, notifier, wave_id, [], rest))
        return {"wave": wave, "queued": len(rest) if closed else 0}

    @api.get("/training")
    async def my_training(user: dict = Depends(trainer_user)):
        people = [{"id": u["id"], "name": svc.full_name(u)} for u in svc.list_users(conn)
                  if u["status"] == "approved" and u["account_state"] == "active" and not u["hidden_at"]
                  and u["id"] != user["id"]]
        return {"items": [application_out(a) for a in training.my_candidates(conn, user)], "trainers": people,
                "points": [p["name"] for p in svc.list_points(conn)],
                # 25.12 (ТЗ «Пешеходы» №17): «Начать обучение» goes at once, without a request to the admins
                "autostart": perms.can(user, "training_autostart")}

    @api.post("/training/{app_id}/request")
    async def my_training_request(app_id: int, body: TrainingRequestBody, user: dict = Depends(trainer_user)):
        # 25.12 (ТЗ «Пешеходы» №17): with the personal right «Начинать обучение без согласования» the start is not
        # a request — the training begins at once; the owners and the admins get an informational notice
        if body.kind == "start" and perms.can(user, "training_autostart"):
            a, changed = training.start_own(conn, user, app_id, body.idempotency_key)
            if changed:
                notifier.spawn(notifier.internship_started(a))
                notifier.spawn(notifier.training_autostart(user, a))
            return {"request": None, "started": changed, **app_out(app_id)}
        req, created = training.create_request(conn, user, app_id, body.kind, body.reason,
                                               body.model_dump(include={"date", "time", "location", "trainer_id", "note"}),
                                               body.idempotency_key)
        if created:
            notifier.spawn(notifier.training_request_created(req))
        return {"request": req, **app_out(app_id)}

    @api.post("/training/{app_id}/confirm")
    async def my_training_confirm(app_id: int, body: KeyOnly, user: dict = Depends(trainer_user)):
        a, changed = training.confirm_by_trainer(conn, user, app_id)
        if changed:
            notifier.spawn(notifier.invite_pre_if_agreed(a))
        return app_out(app_id)

    @api.post("/training/{app_id}/schedule")
    async def my_training_schedule(app_id: int, body: TrainerScheduleBody, user: dict = Depends(trainer_user)):
        """ТЗ 30.10 §2: «Назначить дату» / «Изменить дату» — the trainer's own candidate; the notifications go after
        the save only."""
        a, changed, old = training.schedule_by_trainer(conn, user, app_id, svc.parse_date(body.date), body.time,
                                                       body.location, body.idempotency_key, body.force)
        if changed:
            notifier.spawn(notifier.training_set_by_trainer(a, old))
        return {**app_out(app_id), "changed": changed}

    @api.post("/training/{app_id}/cancel")
    async def my_training_cancel(app_id: int, body: ReasonKeyBody, user: dict = Depends(trainer_user)):
        """ТЗ 30.10 §5: the trainer cancels their candidate's training (a reason, confirmed in the app)."""
        a, changed = training.cancel_by_trainer(conn, user, app_id, body.reason, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.training_cancelled(a))
        return {"application": application_out(recruiting.get(conn, app_id)), "changed": changed}

    @api.post("/training/{app_id}/finish")
    async def my_training_finish(app_id: int, body: KeyOnly, user: dict = Depends(trainer_user)):
        a, changed = training.finish(conn, user, app_id)
        if changed:
            notifier.spawn(notifier.finish_requested(a))
        return app_out(app_id)

    # ------------------------------------------------------------ manuals (ТЗ 28.10 §12)

    def header() -> str | None:
        h = app_settings.header_title(conn)
        return h["text"] if h["visible"] else None

    def header_url() -> str | None:
        fid = app_settings.get_raw(conn, "header_image")
        if not fid:
            return None
        # хотфикс 10.12: стабильный URL с версией от file_id — браузер кэширует шапку навсегда (immutable),
        # холодное открытие не качает её заново; замена картинки меняет v. Подпись с exp тут не нужна:
        # картинка общая для всех, а exp округлялся до 10 минут и сбрасывал кэш браузера каждые 10 минут.
        return "/api/media/header?v=" + hashlib.sha256(fid.encode()).hexdigest()[:8]

    # ТЗ 29.10 §7: the label above the role — owners and admins (settings), with a log entry like the button above
    @api.get("/admin/header-title")
    async def admin_header_title(_: dict = Depends(staff("settings"))):
        return {"header": app_settings.header_title(conn), "fallback": app_settings.HEADER_DEFAULT,
                "image_url": header_url()}

    @api.put("/admin/header-title")
    async def admin_header_title_save(body: HeaderTitle, admin: dict = Depends(staff("settings"))):
        old = app_settings.header_title(conn)
        new = app_settings.set_header_title(conn, body.text, body.visible)
        with transaction(conn):
            svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="HEADER_TITLE_SAVED",
                          key=svc.new_key(), old=old, new=new)
        return {"header": new, "fallback": app_settings.HEADER_DEFAULT,
                "image_url": header_url()}

    @api.delete("/admin/header-title")
    async def admin_header_title_reset(admin: dict = Depends(staff("settings"))):
        old = app_settings.header_title(conn)
        new = app_settings.reset_header_title(conn)
        with transaction(conn):
            svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="HEADER_TITLE_RESET",
                          key=svc.new_key(), old=old, new=new)
        return {"header": new, "fallback": app_settings.HEADER_DEFAULT,
                "image_url": header_url()}

    @api.post("/admin/header-image")
    async def admin_header_image_save(request: Request, admin: dict = Depends(staff("settings"))):
        """10.12: картинка шапки (PNG/JPEG/WebP до 5 МБ, ориентир 16:9) — хранится как фото в Telegram."""
        data, ext = await read_photo(request, required=True)
        if len(data) > 5 * 1024 * 1024:
            raise svc.ServiceError("Картинка больше 5 МБ", 413, "too_large")
        file_id = await notifier.store_photo(admin["telegram_id"], data, ext, "🖼 Картинка шапки приложения")
        app_settings.set_raw(conn, "header_image", file_id)
        return {"image_url": header_url()}

    @api.delete("/admin/header-image")
    async def admin_header_image_reset(admin: dict = Depends(staff("settings"))):
        app_settings.set_raw(conn, "header_image", None)
        return {"image_url": None}

    @api.get("/call")
    async def call_page(tel: str, name: str = ""):
        """10.12: запасной путь звонка — клиенты, которые молча глотают tel:-нажатие, открывают эту https-страницу
        во внешнем браузере, а она переводит в набор номера (система предлагает звонок).
        11.12: имя человека (name, экранируется) и кнопка возврата в Telegram (tg://)."""
        digits = tel[1:] if tel.startswith("+") else tel
        if not (7 <= len(digits) <= 15 and digits.isdigit()):
            raise svc.ServiceError("Некорректный номер", 422, "bad_phone")
        clean = name.strip()[:80]
        who = html.escape(clean)
        initials = html.escape("".join(w[0].upper() for w in clean.split()[:2])) if clean else ""
        # Safari разрешает tel: только по явному нажатию — большая кнопка; автопереход пробуем для других браузеров.
        # 25.12 (ТЗ «Пешеходы» №16): оформление в дизайн-системе приложения (DESIGN.md) — чернильная база,
        # один акцент на главную кнопку, Unbounded для имени, табличные цифры номера; номер — обычная
        # кликабельная строка, не синяя ссылка. Тема — по системе (страница живёт во внешнем браузере).
        phone_svg = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
                     'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
                     '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 '
                     '19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.84 12.84 0 0 0 .7 2.81 '
                     '2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45 12.84 12.84 0 0 0 '
                     '2.81.7A2 2 0 0 1 22 16.92z"/></svg>')
        avatar_inner = initials or phone_svg
        style = (
            "@font-face{font-family:'Unbounded Variable';font-style:normal;font-weight:200 900;font-display:swap;"
            "src:url('/fonts/unbounded-cyrillic.woff2') format('woff2-variations');unicode-range:U+0301,U+0400-045F,U+0490-0491,U+04B0-04B1,U+2116}"
            "@font-face{font-family:'Unbounded Variable';font-style:normal;font-weight:200 900;font-display:swap;"
            "src:url('/fonts/unbounded-latin.woff2') format('woff2-variations');unicode-range:U+0000-00FF,U+20BD}"
            "*{box-sizing:border-box;margin:0}"
            "body{font-family:'Onest Variable',-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',sans-serif;"
            "min-height:100vh;display:flex;align-items:center;justify-content:center;background:#F2F3F7;padding:1rem;"
            "color:#161A33;-webkit-font-smoothing:antialiased}"
            ".card{width:100%;max-width:22rem;background:#fff;border-radius:1rem;padding:2rem 1.5rem;text-align:center;"
            "box-shadow:0 1px 2px rgba(22,26,51,.05),0 8px 24px rgba(22,26,51,.08)}"
            ".avatar{width:5rem;height:5rem;margin:0 auto 1rem;border-radius:50%;background:rgba(22,26,51,.07);"
            "color:#161A33;display:flex;align-items:center;justify-content:center;"
            "font-family:'Unbounded Variable',sans-serif;font-size:1.6rem;font-weight:600;letter-spacing:-.02em}"
            ".avatar svg{width:2rem;height:2rem}"
            ".name{font-family:'Unbounded Variable',sans-serif;font-size:1.25rem;font-weight:600;line-height:1.25;"
            "letter-spacing:-.02em;word-break:break-word}"
            ".number{display:inline-block;margin-top:.5rem;color:#161A33;font-size:1.35rem;font-weight:600;"
            "font-variant-numeric:tabular-nums;letter-spacing:.01em;text-decoration:none}"
            ".hint{margin-top:.75rem;color:#6B7090;font-size:.85rem;line-height:1.45}"
            ".call{display:flex;align-items:center;justify-content:center;gap:.5rem;margin-top:1.4rem;min-height:3.25rem;"
            "background:#161A33;color:#fff;text-decoration:none;font-size:.95rem;font-weight:600;padding:.75rem 1rem;"
            "border-radius:.875rem;transition:transform 150ms cubic-bezier(0.2,0.8,0.2,1)}"
            ".call svg{width:1.1rem;height:1.1rem}"
            ".call:active{transform:scale(.98)}"
            ".back{display:inline-flex;align-items:center;gap:.4rem;margin-top:1.3rem;color:#6B7090;text-decoration:none;"
            "font-size:.9rem;font-weight:600;min-height:2.75rem}"
            ".back svg{width:1rem;height:1rem}"
            "@media (prefers-color-scheme:dark){body{background:#0D1024;color:#ECEEF8}"
            ".card{background:#161A33;box-shadow:inset 0 1px 0 rgba(255,255,255,.04),0 8px 24px rgba(0,0,0,.35)}"
            ".avatar{background:rgba(236,238,248,.09);color:#ECEEF8}.number{color:#ECEEF8}"
            ".hint,.back{color:#A6ABC8}.call{background:#ECEEF8;color:#161A33}}"
            "@media (prefers-reduced-motion:reduce){.call{transition:none}}"
        )
        back_svg = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
                    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
                    '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/></svg>')
        page = (
            '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta http-equiv="refresh" content="1;url=tel:+{digits}"><title>Звонок</title>'
            f'<style>{style}</style></head><body><div class="card">'
            f'<div class="avatar">{avatar_inner}</div>'
            f'<p class="name">{who or "Звонок"}</p>'
            f'<a class="number" href="tel:+{digits}">+{digits}</a>'
            '<p class="hint">Нажмите кнопку — телефон предложит звонок</p>'
            f'<a class="call" href="tel:+{digits}">{phone_svg} Позвонить</a>'
            f'<a class="back" href="tg://">{back_svg} Вернуться в Telegram</a>'
            '</div>'
            f'<script>setTimeout(function(){{location.replace("tel:+{digits}")}},300)</script>'
            '</body></html>'
        )
        return Response(page, media_type="text/html", headers={"Cache-Control": "no-store"})

    @api.get("/media/header")
    async def header_image(v: str):
        fid = app_settings.get_raw(conn, "header_image")
        if not fid or v != hashlib.sha256(fid.encode()).hexdigest()[:8]:
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        found = await notifier.fetch_photo(fid)
        if found is None:
            raise svc.ServiceError("Картинка не найдена", 404, "not_found")
        return Response(found[0], media_type=found[1],
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @api.get("/admin/global-link")
    async def admin_global_link(_: dict = Depends(staff("settings"))):
        return {"link": app_settings.global_link(conn)}

    @api.put("/admin/global-link")
    async def admin_global_link_save(body: GlobalLink, admin: dict = Depends(staff("settings"))):
        old = app_settings.global_link(conn)
        link = app_settings.set_global_link(conn, body.title, body.url, body.active)
        with transaction(conn):
            svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="GLOBAL_LINK_SAVED",
                          key=svc.new_key(), old=old, new=link)
        return {"link": link}

    @api.delete("/admin/global-link")
    async def admin_global_link_delete(admin: dict = Depends(staff("settings"))):
        old = app_settings.global_link(conn)
        app_settings.delete_global_link(conn)
        with transaction(conn):
            svc.log_event(conn, user_id=admin["id"], actor_id=admin["telegram_id"], event_type="GLOBAL_LINK_DELETED",
                          key=svc.new_key(), old=old)
        return {"link": None}

    @api.get("/admin/manuals")
    async def admin_manuals(_: dict = Depends(staff("manuals"))):
        return {"items": manuals.listing(conn)}

    @api.post("/admin/manuals")
    async def admin_manual_create(body: ManualBody, admin: dict = Depends(staff("manuals"))):
        m = manuals.create(conn, admin, body.title or "", body.idempotency_key)
        return {"manual": manuals.view_admin(conn, m["id"]), "items": manuals.listing(conn)}

    @api.get("/admin/manuals/{manual_id}")
    async def admin_manual(manual_id: int, _: dict = Depends(staff("manuals"))):
        return {"manual": manuals.view_admin(conn, manual_id)}

    @api.patch("/admin/manuals/{manual_id}")
    async def admin_manual_rename(manual_id: int, body: ManualBody, admin: dict = Depends(staff("manuals"))):
        manuals.rename(conn, admin, manual_id, body.title or "", body.idempotency_key)
        return {"manual": manuals.view_admin(conn, manual_id)}

    @api.post("/admin/manuals/{manual_id}/delete")
    async def admin_manual_delete(manual_id: int, body: KeyOnly, admin: dict = Depends(staff("manuals"))):
        manuals.delete(conn, admin, manual_id, body.idempotency_key)
        return {"items": manuals.listing(conn)}

    @api.put("/admin/manuals/{manual_id}/sections")
    async def admin_manual_sections(manual_id: int, body: ManualSections, admin: dict = Depends(staff("manuals"))):
        return {"manual": manuals.save_sections(conn, admin, manual_id, [x.model_dump() for x in body.sections],
                                                body.idempotency_key, body.note)}

    @api.post("/admin/manuals/{manual_id}/upload")
    async def admin_manual_upload(manual_id: int, request: Request, idempotency_key: str, admin: dict = Depends(staff("manuals"))):
        raw = await request.body()  # the file's own bytes: the encoding is found on the server (ТЗ 29.10 §3)
        return {"manual": manuals.upload(conn, admin, manual_id, raw, idempotency_key)}

    @api.put("/admin/manuals/{manual_id}/document")
    async def admin_manual_document(manual_id: int, body: ManualDocument, admin: dict = Depends(staff("manuals"))):
        """ТЗ 29.10 §4: the visual editor saves the whole page — the same manual, a new version."""
        return {"manual": manuals.save_document(conn, admin, manual_id, body.html, body.idempotency_key)}

    @api.get("/admin/users/{user_id}/manuals")
    async def admin_user_manuals(user_id: int, _: dict = Depends(staff("manuals"))):
        return {"items": manuals.assigned(conn, user_id)}

    @api.post("/admin/users/{user_id}/manuals")
    async def admin_user_manual_set(user_id: int, body: ManualAccess, admin: dict = Depends(staff("manuals"))):
        return {"items": manuals.set_access(conn, admin, user_id, body.manual_id, body.allow, body.idempotency_key)}

    @api.get("/manuals")
    async def my_manuals(user: dict = Depends(current_user)):
        return {"items": manuals.my_list(conn, user)}

    @api.get("/manuals/{manual_id}")
    async def my_manual(manual_id: int, user: dict = Depends(current_user)):
        return {"manual": manuals.read_view(conn, user, manual_id)}

    @api.post("/manuals/{manual_id}/sections/{section_id}/read")
    async def my_manual_read(manual_id: int, section_id: int, user: dict = Depends(current_user)):
        return {"manual": manuals.mark_read(conn, user, manual_id, section_id)}

    @api.get("/media/manualimg/{image_id}")
    async def manual_image(image_id: int, exp: int, sig: str):
        """A picture of a manual: only by a short-lived link given to someone who may read it."""
        if not media.verify(image_id, exp, sig, kind="manualimg"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        path = manuals.image_path(conn, image_id)
        if path is None:
            raise svc.ServiceError("Картинка недоступна", 404, "not_found")
        return FileResponse(path, media_type=media.TYPES.get(path.suffix.lstrip("."), "image/gif"),
                            headers={"Cache-Control": "private, max-age=600"})

    @api.get("/media/avatar/{user_id}")
    async def avatar(user_id: int, exp: int, sig: str):
        """The candidate's Telegram profile photo for the onboarding card."""
        if not media.verify(user_id, exp, sig, kind="avatar"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        user = svc.get_user(conn, user_id)
        found = await notifier.fetch_avatar(user["telegram_id"]) if user else None
        if found is None:
            raise svc.ServiceError("Фото нет", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    def template_access(admin: dict, kind: str) -> None:
        """19.11: the broadcast templates — for whoever writes broadcasts; the schedule ones («assign») — for
        whoever distributes points (a grant holder without the broadcast grant sees only those)."""
        if kind not in ("broadcast", "assign"):
            raise svc.ServiceError("Неизвестный вид шаблона", 422, "bad_kind")
        if not perms.can(admin, "broadcast_network" if kind == "broadcast" else "assign_points"):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")

    @api.get("/admin/broadcast-templates")
    async def admin_templates(kind: str = "broadcast", admin: dict = Depends(admin_user)):
        template_access(admin, kind)
        return {"items": [{**t, "can_edit": perms.sees_everyone(admin) or t["created_by"] == admin["telegram_id"],
                           "author": svc.full_name(t) if t["first_name"] else None}
                          for t in broadcasts.templates(conn, kind)]}

    @api.post("/admin/broadcast-templates")
    async def admin_template_create(body: TemplateBody, admin: dict = Depends(admin_user)):
        template_access(admin, body.kind)
        return {"template": broadcasts.save_template(conn, admin, body.title, body.html, kind=body.kind)}

    @api.patch("/admin/broadcast-templates/{template_id}")
    async def admin_template_update(template_id: int, body: TemplateBody, admin: dict = Depends(admin_user)):
        template_access(admin, broadcasts.kind_of(conn, template_id))  # the kind stays as it was
        return {"template": broadcasts.save_template(conn, admin, body.title, body.html, template_id)}

    @api.post("/admin/broadcast-templates/{template_id}/delete")
    async def admin_template_delete(template_id: int, admin: dict = Depends(admin_user)):
        template_access(admin, broadcasts.kind_of(conn, template_id))
        broadcasts.delete_template(conn, admin, template_id)
        return {"deleted": True}

    # ------------------------------------------------------------ «Распределение по точкам» (19.11)

    @api.get("/admin/assign")
    async def admin_assign_day(day: str, admin: dict = Depends(staff("assign_points"))):
        """Дата → люди, которых этот руководитель вправе распределить, с их сменами на дату, и точки с надбавками."""
        return assign.day(conn, admin, svc.parse_date(day))

    @api.post("/admin/assign")
    async def admin_assign(body: AssignBody, admin: dict = Depends(staff("assign_points"))):
        """«Назначить»: no shift — one is created with this point («время уточняется»); without a point — the
        point is set; another point — replaced (the client asks first). Nothing is sent to the person here —
        the schedule notice goes only by «Отправить график»."""
        result = assign.assign(conn, admin, body.user_id, svc.parse_date(body.date), body.location,
                               body.idempotency_key)
        return {"shift_id": result["shift_id"], "location": result["location"], "changed": result["changed"]}

    @api.post("/admin/assign/notice")
    async def admin_assign_notice(body: AssignNoticeBody, admin: dict = Depends(staff("assign_points"))):
        """«Отправить график» за дату: one registry row, a personal rendering per person (their point, their
        colleagues, the point's allowance of that weekday) — through the bot, by the button only."""
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: отправка недоступна", 503, "no_bot")
        row, recipients, bodies, repeated = assign.send(conn, admin, svc.parse_date(body.date), body.html, body.mode,
                                                         notify.broadcast_signature(admin, body.signed),
                                                         body.idempotency_key, body.user_ids)
        if not repeated:
            notifier.spawn(notifier.assign_broadcast(row["id"], recipients, bodies, row["signature"]))
        return {"broadcast": row, "repeated": repeated}

    @api.post("/admin/media")
    async def admin_upload_media(request: Request, admin: dict = Depends(admin_user)):
        """An image for a payout or a fine (proof); kept in Telegram, the id goes back to the client."""
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(admin["telegram_id"], data, ext, "📎 Документ загружен в приложение")
        return {"file_id": file_id}

    @api.post("/admin/payouts/preview")
    async def admin_payout_preview(body: PayoutPreview, _: dict = Depends(staff("money"))):
        rates = payouts.Rates.from_dict(body.rates.model_dump())
        d_from, d_to = svc.parse_date(body.date_from), svc.parse_date(body.date_to)
        # 18.11: the wizard's hand-entered amounts; JSON keys are strings → int user ids
        amounts = {int(uid): rub for uid, rub in body.amounts.items()} if body.manual else None
        included = set(body.included) if body.manual else None
        # 12.12: the wizard lists the whole active team — also the people with nothing in the period
        rows = payouts.calculate(conn, d_from, d_to, rates, body.network_id, amounts, included, body.show_blocked,
                                 everyone=True)
        s = app_settings.get_all(conn)
        return {"rows": [{k: v for k, v in r.items() if k != "tx_ids"} for r in rows], "rates": rates.as_dict(),
                "summary": payouts.summary(conn, rows, d_from, d_to, body.network_id),
                # 25.12 (№1): параметры правила v3 — для формулы налога в мастере (множитель)
                "lazy_rule": {"enabled": s["lazy_shortfall_tax"], "allowance_pct": s["lazy_allowance_pct"],
                              "multiplier": s["lazy_tax_multiplier"]}}

    @api.post("/admin/payouts/notice-preview")
    async def admin_payout_notice_preview(body: PayoutPreview, _: dict = Depends(staff("money"))):
        """12.12: предпросмотр сообщения сотруднику о выплате — тот же текст, что уйдёт после фиксации
        (редактируемый шаблон «payout_paid»). Показываем на первом включённом человеке с суммой; остальные
        включённые нужны отчёту тренера или инструктора — из них собирается его команда."""
        rates = payouts.Rates.from_dict(body.rates.model_dump())
        d_from, d_to = svc.parse_date(body.date_from), svc.parse_date(body.date_to)
        amounts = {int(uid): rub for uid, rub in body.amounts.items()} if body.manual else None
        included = set(body.included) if body.manual else None
        rows = payouts.calculate(conn, d_from, d_to, rates, body.network_id, amounts, included, body.show_blocked)
        if included is not None:
            rows = [r for r in rows if r["user_id"] in included]
        if not rows:
            raise svc.ServiceError("Нет людей для предпросмотра — включите кого-нибудь в выплату", 422, "nobody")
        r = next((x for x in rows if x["total"] > 0), rows[0])
        period = f"{d_from:%d.%m}–{d_to:%d.%m}"
        return {"name": r["name"], "text": payouts.payout_paid_text(conn, r, period, rates.as_dict(), rows)}

    @api.post("/admin/lazy-pool/reset")
    async def admin_lazy_pool_reset(body: ResetBody, owner: dict = Depends(staff("money"))):
        """18.11: wipe everyone's accumulated «налог на лень» pools and count from today on."""
        since = payouts.reset_lazy_pools(conn, owner, body.idempotency_key)
        return {"since": since}

    @api.post("/admin/lazy-pool/reset-user")
    async def admin_lazy_pool_reset_user(body: ResetUserBody, owner: dict = Depends(staff("money"))):
        """09.12: «Обнулить копилку» одного человека — его налог на лень считается с сегодня."""
        since = payouts.reset_lazy_pool_user(conn, owner, body.user_id, body.idempotency_key)
        return {"since": since, "user_id": body.user_id}

    @api.get("/admin/lazy-history")
    async def admin_lazy_history(user_id: int, owner: dict = Depends(staff("money"))):
        """09.12: история налога на лень человека с причинами — цифры запроса/выдачи команды и личного плана/факта.
        25.12 (№1): для дней правила v3 — личная цель, недобор, % недобора, допуск, кратность и единицы налога;
        рядом параметры правила v3 (для формулы в интерфейсе)."""
        from .rates import Book

        book = Book.load(conn)
        threshold = book.user_rates(user_id)["lazy_threshold"]
        s = app_settings.get_all(conn)
        return {"user_id": user_id, "threshold": threshold,
                "pool": payouts.lazy_pool(conn, user_id, threshold, today_local()),
                "days": payouts.lazy_history(conn, user_id, threshold),
                "rule_v3": {"enabled": s["lazy_shortfall_tax"],
                            "since": app_settings.get_raw(conn, "lazy_rule_v3_since"),
                            "allowance_pct": s["lazy_allowance_pct"],
                            "multiplier": s["lazy_tax_multiplier"]}}

    @api.post("/admin/lazy-pool/convert/preview")
    async def admin_lazy_convert_preview(body: LazyPreviewBody, owner: dict = Depends(staff("money"))):
        """25.12 (№7): предпросмотр конвертации копилки налога на лень в штрафные единицы — только расчёт."""
        return payouts.lazy_convert_preview(conn, owner, body.user_id)

    @api.post("/admin/lazy-pool/convert")
    async def admin_lazy_convert(body: ResetUserBody, owner: dict = Depends(staff("money"))):
        """25.12 (№7): конвертация по подтверждении — списывает единицы из копилки (lazy_writes) и создаёт
        штрафные единицы (finance.record_fine, ставка заморожена). Отдельная операция: правка или аннулирование
        выплаты её не откатывает. Сотруднику — уведомление в штуках, без рублей."""
        result = payouts.lazy_convert(conn, owner, body.user_id, body.idempotency_key)
        user = svc.get_user(conn, body.user_id)
        notifier.spawn(notifier.lazy_converted(user, result["pool_units"], result["fine_units"]))
        return {"conversion": result}

    @api.get("/admin/lazy-conversions")
    async def admin_lazy_conversions(user_id: int, owner: dict = Depends(staff("money"))):
        """25.12 (№7): история конвертаций копилки человека — что списано, во что превращено, кто и когда."""
        return {"items": payouts.lazy_conversions(conn, user_id)}

    async def fund_sync(scope: dict | None) -> None:
        """Сверка фонда после действия (промпт №2, 6.5): отдельный вызов после основной транзакции;
        ошибка обработчика не влияет на ответ маршрута и на само действие — только log.exception.
        После выплаты сначала пересчитываются периоды подписок (этап 4), затем сверка охватывает и их."""
        try:
            if scope and "batch" in scope:
                await fund_subscriptions.after_payout(conn, notifier, scope["batch"])
            await fund.sync_events(conn, notifier, scope)
        except Exception:
            log.exception("fund sync failed")

    @api.post("/admin/payouts")
    async def admin_payout_commit(body: PayoutCommit, owner: dict = Depends(staff("money"))):
        expected = ({int(uid): rub for uid, rub in body.expected.items()}
                    if body.expected is not None else None)  # 25.12 (ТЗ №15): финальная сверка расчёта
        batch = payouts.commit(conn, owner, body.title, svc.parse_date(body.date_from), svc.parse_date(body.date_to),
                               payouts.Rates.from_dict(body.rates.model_dump()), body.network_id,
                               [c.model_dump() for c in body.choices], body.proof, body.deduction_proof,
                               body.idempotency_key, expected)
        if not batch.get("repeated"):  # a repeated tap gets the same payout and sends nothing again
            await fund_sync({"batch": batch["id"]})
            notifier.spawn(notifier.payout_committed(batch, owner))
            # 25.12 (ТЗ №15): «Сообщение от администратора» — текст-шаблон payout_commit_notice; сама отправка
            # выключается настройкой, по умолчанию включена (как было)
            if body.notify and app_settings.get_all(conn)["payout_commit_notice_enabled"]:
                notice = payouts.commit_notice(conn, owner, batch, body.notify_all)
                if notice:
                    row, recipients = notice
                    notifier.spawn(notifier.broadcast(row["id"], recipients, row["html"], row["signature"],
                                                      row["media_file_id"], bool(row["require_ack"]), row["media_kind"],
                                                      bool(row["allow_reply"]), row["ack_deadline_min"], row["ack_fine_units"]))
        for a in batch.get("internship_closed") or []:  # 18.11: the goal paid up — the trainee is in the team
            notifier.spawn(notifier.stage_confirmed(a, 1, None))
            notifier.spawn(notifier.team_accepted(a, owner))
        return {"batch": batch, "bank_text": payouts.bank_text(batch)}

    @api.post("/admin/payouts/{batch_id}/edit")
    async def admin_payout_edit(batch_id: int, body: PayoutEdit, owner: dict = Depends(staff("money"))):
        """§25: the same payout, recalculated (no duplicate); the previous version is kept."""
        before = payouts.batch(conn, batch_id)
        if before is None:
            raise svc.ServiceError("Выплата не найдена", 404, "not_found")
        was_seen = svc._seen(conn, body.idempotency_key)
        if before.get("product") in alice.KINDS:
            alice.edit_payout(conn, owner, batch_id, body.confirmed, body.idempotency_key, body.note)
            batch = payouts.batch(conn, batch_id)
        else:
            result = payouts.edit(conn, owner, batch_id, [c.model_dump() for c in body.choices],
                                  body.idempotency_key, body.note)
            batch = payouts.batch(conn, batch_id)
            batch["internship_closed"] = result.get("internship_closed") or []
        if not was_seen:
            await fund_sync({"batch": batch_id})
        notifier.spawn(notifier.payout_changed(before, batch, owner))
        for a in batch.get("internship_closed") or []:  # 18.11: the goal paid up by the edited amounts
            notifier.spawn(notifier.stage_confirmed(a, 1, None))
            notifier.spawn(notifier.team_accepted(a, owner))
        return {"batch": batch, "bank_text": payouts.bank_text(batch)}

    @api.post("/admin/payouts/{batch_id}/annul")
    async def admin_payout_annul(batch_id: int, body: PayoutAnnul, owner: dict = Depends(staff("money"))):
        was_seen = svc._seen(conn, body.idempotency_key)
        batch, made = payouts.annul(conn, owner, batch_id, body.reason, body.money_sent, body.idempotency_key)
        if not was_seen:
            await fund_sync({"batch": batch_id})
        if batch["status"] == "annulled" and batch["annulled_at"] and not svc._seen(conn, body.idempotency_key + "#n"):
            with transaction(conn):
                svc.log_event(conn, user_id=owner["id"], actor_id=owner["telegram_id"], event_type="PAYOUT_ANNUL_NOTIFIED",
                              key=body.idempotency_key + "#n", new={"batch": batch_id})
            notifier.spawn(notifier.payout_annulled(batch, owner, made))
            if batch.get("product") in alice.KINDS:
                for t in batch.get("tasks", []) or []:
                    notifier.spawn(alice.post_status(conn, notifier.bot, t["id"]))
        return {"batch": batch, "items": payouts.history(conn)}

    @api.get("/admin/payouts")
    async def admin_payouts(_: dict = Depends(staff("money"))):
        # 18.12: how many recognitions are left before the pause (ocr.budget; null when not configured)
        return {"items": payouts.history(conn), "rates": pricing.current(), "ocr": ocr.configured(),
                "ocr_budget": ocr.budget(conn) if ocr.configured() else None}

    # ------------------------------------------------------------ черновик мастера выплат (ТЗ «Пешеходы» №15)
    # (before /admin/payouts/{batch_id} — «draft» is not a batch id)

    @api.get("/admin/payouts/draft")
    async def admin_payout_draft_get(_: dict = Depends(staff("money"))):
        return {"draft": payouts.draft_get(conn, _["id"])}

    @api.put("/admin/payouts/draft")
    async def admin_payout_draft_put(body: PayoutDraftPut, admin: dict = Depends(staff("money"))):
        """Автосохранение мастера: состояние на сервере переживает закрытие вкладки и перезапуск;
        устаревшая ревизия — 409 stale_revision, две вкладки не затирают друг друга."""
        return payouts.draft_put(conn, admin, body.revision, body.state)

    @api.delete("/admin/payouts/draft")
    async def admin_payout_draft_delete(admin: dict = Depends(staff("money"))):
        return payouts.draft_delete(conn, admin)

    @api.post("/admin/payouts/draft/photo")
    async def admin_payout_draft_photo(request: Request, admin: dict = Depends(staff("money"))):
        """Фото ведомости в черновик: в БД (ocr._cache живёт только в памяти процесса); ид-шаблон в состояние."""
        data, ext = await read_photo(request, required=True)
        return payouts.draft_photo_save(conn, admin, data, "image/jpeg" if ext == "jpg" else f"image/{ext}")

    @api.post("/admin/payouts/parse-photo")
    async def admin_payout_parse_photo(request: Request, network_id: int | None = None, confirm: bool = False,
                                       fresh: bool = False, owner: dict = Depends(staff("money"))):
        """18.11: the accountant's photo → rows «name → rubles» matched to the team. Nothing is saved.
        18.12: `confirm=1` — the app asked before spending one of the last recognitions (409 ocr_confirm);
        `fresh=1` — ask the model even though this photo was recognized a minute ago (otherwise the earlier
        result comes back, `cached: true`)."""
        data, ext = await read_photo(request, required=True)
        mime = "image/jpeg" if ext == "jpg" else f"image/{ext}"
        try:
            out = await ocr.parse_photo(conn, data, mime, network_id, owner["id"], confirm, fresh)
        except svc.ServiceError as exc:
            ocr_pause_notice(exc)
            raise
        ocr_pause_notice(None)
        return out

    @api.get("/admin/payouts/{batch_id}")
    async def admin_payout(batch_id: int, _: dict = Depends(staff("money"))):
        batch = payouts.batch(conn, batch_id)
        if batch is None:
            raise svc.ServiceError("Выплата не найдена", 404, "not_found")
        return {"batch": batch, "bank_text": payouts.bank_text(batch)}

    @api.post("/admin/payouts/{batch_id}/excel")
    async def admin_payout_excel(batch_id: int, owner: dict = Depends(staff("money"))):
        batch = payouts.batch(conn, batch_id)
        if batch is None:
            raise svc.ServiceError("Выплата не найдена", 404, "not_found")
        if notifier.bot is None:
            raise svc.ServiceError("Бот не запущен: файл некуда отправить", 503, "no_bot")
        ok = await notifier.send_document(owner["telegram_id"], export.payout_xlsx(batch), f"vyplata_{batch_id}.xlsx",
                                          f"Реестр выплаты «{batch['title']}»")
        if not ok:
            raise svc.ServiceError("Не удалось отправить файл. Напишите боту /start", 502, "send_failed")
        return {"ok": True}

    # ------------------------------------------------------------ «Переводы» и отметки «Выплачено» (ТЗ №15, §23 п. 12–13)

    @api.get("/admin/payouts/{batch_id}/transfers")
    async def admin_payout_transfers(batch_id: int, _: dict = Depends(staff("money"))):
        """Экран «Переводы»: строки с отметками, группы по банкам и прогресс. Отметки расчёт не меняют."""
        return payouts.transfers(conn, batch_id)

    @api.post("/admin/payouts/{batch_id}/mark")
    async def admin_payout_mark(batch_id: int, body: PayoutMark, admin: dict = Depends(staff("money"))):
        """«Выплачено» — ручное подтверждение владельца (банковской интеграции нет); частичная отметка
        — сумма меньше строки; сумма отметок строки не больше самой строки (422 overpay)."""
        return payouts.mark_paid(conn, admin, batch_id, body.item_id, body.amount, body.comment,
                                 body.idempotency_key)

    @api.post("/admin/payouts/{batch_id}/unmark")
    async def admin_payout_unmark(batch_id: int, body: PayoutUnmark, admin: dict = Depends(staff("money"))):
        """Снять отметку — всегда; в историю пишутся кто/когда и комментарий (необязателен)."""
        return payouts.unmark_paid(conn, admin, batch_id, body.item_id, body.mark_id, body.comment,
                                   body.idempotency_key)

    # ------------------------------------------------------------ the day's global actual (ТЗ 3.5, owners)

    @api.get("/admin/day-actuals")
    async def admin_day_actuals(days: int = Query(day_actual.LOOKBACK_DAYS, ge=1, le=400),
                                _: dict = Depends(staff("global_actual"))):
        return {"items": day_actual.overview(conn, days=days), "missing": [d.isoformat() for d in day_actual.missing_days(conn)],
                # В56: older than two weeks and still without the global actual — «просрочено», shown apart
                "overdue": [d.isoformat() for d in pending.overdue_actual_days(conn, today_local())],
                "since": day_actual.since(conn) or None}

    # 18.12 (аудит): the boundary route stands before {day} — «since» is not a date
    @api.post("/admin/day-actuals/since")
    async def admin_day_actual_since(body: DayActualSinceBody, owner: dict = Depends(staff("global_actual"))):
        d = svc.parse_date(body.since) if body.since else None
        if d and d > today_local():
            raise svc.ServiceError("Граница не может быть позже сегодня", 422, "bad_date")
        return {"since": day_actual.set_since(conn, owner, d, body.idempotency_key)}

    @api.post("/admin/day-actuals/{day}")
    async def admin_set_day_actual(day: str, body: ActualBody, owner: dict = Depends(staff("global_actual"))):
        d = svc.parse_date(day)
        result = day_actual.set_actual(conn, owner, d, body.actual, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.global_actual_set(d, result, owner))
        return {"changed": result.changed, "met": bool(result.row["met"]), "approved": len(result.approved),
                "fined": [{"shift_id": s["id"], "amount": s["shortfall_penalty"]} for s in result.fined]}

    @api.post("/admin/day-actuals/{day}/annul")
    async def admin_annul_day_fines(day: str, body: AnnulBody, owner: dict = Depends(staff("global_actual"))):
        done = day_actual.annul_fines(conn, owner, svc.parse_date(day), body.shift_ids, body.idempotency_key)
        if done:
            notifier.spawn(notifier.fines_annulled(done, owner))
        return {"annulled": len(done)}

    @api.post("/admin/shifts/{shift_id}/review")
    async def admin_review(shift_id: int, body: ReviewBody, admin: dict = Depends(staff("review"))):
        result = reports.review(conn, admin, shift_id, body.action, body.idempotency_key, body.units, body.comment)
        if result.changed:
            notifier.spawn(notifier.report_reviewed(result.shift, result.report, admin))
        return {"shift": shift_out(result.shift), "changed": result.changed}

    @api.post("/admin/shifts/{shift_id}/review-fine")
    async def admin_review_fine(shift_id: int, body: ReviewFineBody, admin: dict = Depends(staff("review"))):
        """09.12: «Оштрафовать» при проверке — отчёт остаётся на проверке, «Принять» доступно после."""
        tx, changed = reports.review_fine(conn, admin, shift_id, body.units, body.comment, body.idempotency_key)
        if changed:
            notifier.spawn(notifier.tx_created(tx, admin))
        return {"tx": finance.public(tx) if tx else None, "changed": changed}

    @api.post("/admin/shifts/{shift_id}/no-show")
    async def admin_no_show(shift_id: int, body: ReviewBody, admin: dict = Depends(staff("review"))):
        result = reports.resolve_no_show(conn, admin, shift_id, body.action, body.idempotency_key, body.units,
                                         body.comment)
        if result.changed:
            notifier.spawn(notifier.no_show_resolved(result.shift, admin))
        return {"shift": shift_out(result.shift), "changed": result.changed}

    @api.post("/admin/shifts/{shift_id}/result")
    async def admin_result(shift_id: int, request: Request, fact_volume: int = Query(...),
                           idempotency_key: str = Query(...), comment: str | None = None,
                           admin: dict = Depends(staff("review"))):
        if svc._seen(conn, idempotency_key):
            return {"shift": shift_out(svc.get_shift(conn, shift_id)), "changed": False}
        require(admin, "review", shift_user(shift_id))
        photo = await read_photo(request, required=False)
        file_id = None
        if photo:
            file_id = await notifier.store_photo(admin["telegram_id"], photo[0], photo[1],
                                                 "📎 Подтверждение к результату, внесённому вручную")
        result = reports.manual_result(conn, admin, shift_id, fact_volume, idempotency_key, file_id, comment)
        if result.changed:
            notifier.spawn(notifier.manual_result(result.shift, result.report, admin))
        return {"shift": shift_out(result.shift), "changed": result.changed}

    @api.post("/admin/shifts/{shift_id}/delete")
    async def admin_delete(shift_id: int, body: AdminDelete, admin: dict = Depends(admin_user)):
        require(admin, "schedule", shift_user(shift_id))
        result = svc.admin_delete_shift(conn, admin, shift_id, body.reason, body.idempotency_key)
        if result.changed:
            notifier.spawn(notifier.admin_edit(admin, result.shift, body.reason))
        return {"changed": result.changed}

    # ------------------------------------------------------------ «Финансы владельца» (11.12, ТЗ финансовой системы)
    # Право finance — только владелец (permissions.py), грантом не выдаётся. Чтение работает и при выключенной
    # системе (пустые суммы и списки), изменяющие запросы — 409 finance_disabled, кроме настроек фонда.

    finance_owner = staff("finance")

    @api.get("/admin/finance")
    async def fund_summary(_: dict = Depends(finance_owner)):
        return fund.summary(conn)

    @api.get("/admin/finance/analytics")
    async def fund_analytics(date_from: str, date_to: str, _: dict = Depends(finance_owner)):
        """Аналитика фонда за период — один ответ со всеми блоками для графиков (этап 5)."""
        return fund.analytics(conn, svc.parse_date(date_from), svc.parse_date(date_to))

    @api.get("/admin/finance/settings")
    async def fund_settings_get(_: dict = Depends(finance_owner)):
        return fund.settings(conn)

    @api.patch("/admin/finance/settings")
    async def fund_settings_set(body: dict, owner: dict = Depends(finance_owner)):
        key = body.get("idempotency_key")
        changes = {k: v for k, v in body.items() if k != "idempotency_key"}
        old = fund.settings(conn)
        new = fund.update_settings(conn, owner, changes, key)
        # включение системы или модулей начисления — догон сверки по всем данным (промпт №2, 6.5)
        if any(not old[k] and new[k] for k in ("finance_enabled", "finance_mod_calc", "finance_mod_payouts",
                                               "finance_mod_fines", "finance_mod_referrals",
                                               "finance_mod_collections", "finance_mod_subscriptions")):
            await fund_sync(None)
        return new

    @api.get("/admin/finance/sources")
    async def fund_sources(_: dict = Depends(finance_owner)):
        return fund.sources_view(conn)

    @api.post("/admin/finance/sources")
    async def fund_source_add(body: FundSourceAdd, owner: dict = Depends(finance_owner)):
        return fund.add_source(conn, owner, body.title, body.idempotency_key)

    @api.patch("/admin/finance/sources/{source_id}")
    async def fund_source_patch(source_id: int, body: FundSourcePatch, owner: dict = Depends(finance_owner)):
        changes = body.model_dump(exclude_unset=True, exclude={"idempotency_key"})
        return fund.patch_source(conn, owner, source_id, changes, body.idempotency_key)

    @api.delete("/admin/finance/sources/{source_id}")
    async def fund_source_archive(source_id: int, idempotency_key: str = Query(...),
                                  owner: dict = Depends(finance_owner)):
        return fund.archive_source(conn, owner, source_id, idempotency_key)

    @api.get("/admin/finance/split")
    async def fund_split_get(_: dict = Depends(finance_owner)):
        return fund.split_view(conn)

    @api.post("/admin/finance/split")
    async def fund_split_set(body: FundSplit, owner: dict = Depends(finance_owner)):
        return fund.set_split(conn, owner, body.ops, body.team, body.reserve, body.note, body.idempotency_key)

    @api.get("/admin/finance/tasks")
    async def fund_tasks(status: str | None = None, limit: int = 50, offset: int = 0,
                         _: dict = Depends(finance_owner)):
        return fund.tasks_view(conn, status, limit, offset)

    @api.post("/admin/finance/tasks")
    async def fund_task_create(body: FundTaskCreate, owner: dict = Depends(finance_owner)):
        return fund.create_task(conn, owner, body.accrual_ids, body.comment, body.idempotency_key)

    @api.post("/admin/finance/tasks/merge")
    async def fund_tasks_merge(body: FundMerge, owner: dict = Depends(finance_owner)):
        return fund.merge_tasks(conn, owner, body.task_ids, body.idempotency_key)

    @api.get("/admin/finance/tasks/{task_id}")
    async def fund_task_get(task_id: int, _: dict = Depends(finance_owner)):
        return fund.task_view(conn, task_id)

    @api.post("/admin/finance/tasks/{task_id}/pay")
    async def fund_task_pay(task_id: int, body: FundPay, owner: dict = Depends(finance_owner)):
        return fund.pay_task(conn, owner, task_id, body.amount, body.comment, body.idempotency_key)

    @api.post("/admin/finance/tasks/{task_id}/annul")
    async def fund_task_annul(task_id: int, body: FundReason, owner: dict = Depends(finance_owner)):
        return fund.annul_task(conn, owner, task_id, body.reason, body.idempotency_key)

    @api.post("/admin/finance/tasks/{task_id}/check")
    async def fund_task_check(task_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        """«Проверено: внесённое остаётся в фонде» — закрытие задачи «требует проверки» (этап 2)."""
        return fund.check_task(conn, owner, task_id, body.idempotency_key)

    @api.get("/admin/finance/accruals")
    async def fund_accruals(status: str | None = None, kind: str | None = None, task_id: int | None = None,
                            limit: int = 50, offset: int = 0, _: dict = Depends(finance_owner)):
        return fund.accruals_view(conn, status, kind, task_id, limit, offset)

    @api.post("/admin/finance/accruals")
    async def fund_accrual_add(body: FundAccrualAdd, owner: dict = Depends(finance_owner)):
        return fund.add_accrual(conn, owner, body.source_id, body.amount, body.comment, body.place,
                                body.idempotency_key)

    @api.post("/admin/finance/accruals/{accrual_id}/void")
    async def fund_accrual_void(accrual_id: int, body: FundReason, owner: dict = Depends(finance_owner)):
        return fund.void_accrual(conn, owner, accrual_id, body.reason, body.idempotency_key)

    @api.post("/admin/finance/accruals/{accrual_id}/adjust")
    async def fund_accrual_adjust(accrual_id: int, body: FundAdjust, owner: dict = Depends(finance_owner)):
        return fund.adjust_accrual(conn, owner, accrual_id, body.amount, body.reason, body.idempotency_key)

    @api.get("/admin/finance/ops")
    async def fund_ops(kind: str | None = None, category: str | None = None, source_id: int | None = None,
                       task_id: int | None = None, expense_id: int | None = None,
                       date_from: str | None = Query(default=None, alias="from"),
                       date_to: str | None = Query(default=None, alias="to"),
                       limit: int = 50, offset: int = 0, _: dict = Depends(finance_owner)):
        return fund.ops_view(conn, kind, category, source_id, task_id, expense_id, date_from, date_to, limit, offset)

    @api.post("/admin/finance/ops/{op_id}/correct")
    async def fund_op_correct(op_id: int, body: FundCorrect, owner: dict = Depends(finance_owner)):
        return fund.correct_op(conn, owner, op_id, body.delta, body.comment, body.idempotency_key)

    @api.get("/admin/finance/expenses")
    async def fund_expenses(status: str | None = None, category: str | None = None, subcategory_id: int | None = None,
                            q: str | None = None, hidden: bool | None = None,
                            date_from: str | None = Query(default=None, alias="from"),
                            date_to: str | None = Query(default=None, alias="to"),
                            limit: int = 50, offset: int = 0, _: dict = Depends(finance_owner)):
        return fund.expenses_view(conn, status, category, subcategory_id, q, hidden, date_from, date_to, limit, offset)

    @api.post("/admin/finance/expenses")
    async def fund_expense_add(body: FundExpenseAdd, owner: dict = Depends(finance_owner)):
        return fund.create_expense(conn, owner, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)

    @api.get("/admin/finance/expenses/{expense_id}")
    async def fund_expense_get(expense_id: int, _: dict = Depends(finance_owner)):
        return fund.expense_view(conn, fund._expense(conn, expense_id))

    @api.patch("/admin/finance/expenses/{expense_id}")
    async def fund_expense_patch(expense_id: int, body: FundExpensePatch, owner: dict = Depends(finance_owner)):
        changes = body.model_dump(exclude_unset=True, exclude={"idempotency_key"})
        return fund.patch_expense(conn, owner, expense_id, changes, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/post")
    async def fund_expense_post(expense_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund.post_expense(conn, owner, expense_id, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/annul")
    async def fund_expense_annul(expense_id: int, body: FundReason, owner: dict = Depends(finance_owner)):
        return fund.annul_expense(conn, owner, expense_id, body.reason, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/restore")
    async def fund_expense_restore(expense_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund.restore_expense(conn, owner, expense_id, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/refund")
    async def fund_expense_refund(expense_id: int, body: FundRefund, owner: dict = Depends(finance_owner)):
        return fund.refund_expense(conn, owner, expense_id, body.amount, body.comment, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/hide")
    async def fund_expense_hide(expense_id: int, body: FundHide, owner: dict = Depends(finance_owner)):
        return fund.hide_expense(conn, owner, expense_id, body.hidden, body.idempotency_key)

    @api.post("/admin/finance/expenses/{expense_id}/media")
    async def fund_expense_media(expense_id: int, request: Request, idempotency_key: str = Query(...),
                                 owner: dict = Depends(finance_owner)):
        fund.ensure_expense_media(conn, expense_id)  # система включена, расход существует, фото допустимо
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(owner["telegram_id"], data, ext, "🧾 Чек расхода фонда")
        return fund.add_expense_media(conn, owner, expense_id, file_id, idempotency_key)

    @api.delete("/admin/finance/expenses/{expense_id}/media/{index}")
    async def fund_expense_media_delete(expense_id: int, index: int, idempotency_key: str = Query(...),
                                        owner: dict = Depends(finance_owner)):
        return fund.remove_expense_media(conn, owner, expense_id, index, idempotency_key)

    @api.get("/admin/finance/subcategories")
    async def fund_subcategories(_: dict = Depends(finance_owner)):
        return fund.subcategories_view(conn)

    @api.post("/admin/finance/subcategories")
    async def fund_subcategory_add(body: FundSubcategoryAdd, owner: dict = Depends(finance_owner)):
        return fund.add_subcategory(conn, owner, body.category, body.title, body.idempotency_key)

    @api.patch("/admin/finance/subcategories/{sub_id}")
    async def fund_subcategory_patch(sub_id: int, body: FundSubcategoryPatch, owner: dict = Depends(finance_owner)):
        return fund.patch_subcategory(conn, owner, sub_id, body.title, body.idempotency_key)

    @api.delete("/admin/finance/subcategories/{sub_id}")
    async def fund_subcategory_archive(sub_id: int, idempotency_key: str = Query(...),
                                       owner: dict = Depends(finance_owner)):
        return fund.archive_subcategory(conn, owner, sub_id, idempotency_key)

    @api.get("/admin/finance/reconciliations")
    async def fund_reconciliations(limit: int = 50, offset: int = 0, _: dict = Depends(finance_owner)):
        return fund.reconciliations_view(conn, limit, offset)

    @api.post("/admin/finance/reconciliations")
    async def fund_reconcile(body: FundReconcile, owner: dict = Depends(finance_owner)):
        return fund.reconcile(conn, owner, body.entered_amount, body.comment, body.idempotency_key)

    @api.get("/admin/finance/audit")
    async def fund_audit(action: str | None = None, entity: str | None = None, entity_id: int | None = None,
                         limit: int = 50, offset: int = 0, _: dict = Depends(finance_owner)):
        return fund.audit_view(conn, action, entity, entity_id, limit, offset)

    @api.post("/admin/finance/export")
    async def fund_export(body: FundExport, owner: dict = Depends(finance_owner)):
        date_from = svc.parse_date(body.date_from) if body.date_from else None
        date_to = svc.parse_date(body.date_to) if body.date_to else None
        data, repeated = fund.export_fund(conn, owner, body.kind, date_from, date_to, body.idempotency_key)
        if repeated:
            return {"ok": True}
        ok = await notifier.send_document(owner["telegram_id"], data, export.fund_filename(body.kind, date_from, date_to),
                                          "Выгрузка «Финансы владельца»")
        if not ok:
            raise svc.ServiceError("Не удалось отправить файл. Напишите боту /start и попробуйте снова", 502,
                                   "send_failed")
        return {"ok": True}

    # ------------------------------------------------------------ сборы (фонд, этап 3): владелец
    # Обязательство участника создаёт только его согласие (join/accept), владелец лишь приглашает и одобряет.

    @api.get("/admin/finance/collections")
    async def fund_collections_list(status: str | None = None, q: str | None = None, limit: int = 50, offset: int = 0,
                                    _: dict = Depends(finance_owner)):
        return fund_collections.owner_list(conn, status, q, limit, offset)

    @api.post("/admin/finance/collections")
    async def fund_collection_create(body: CollectionCreate, owner: dict = Depends(finance_owner)):
        return fund_collections.create(conn, owner, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)

    @api.get("/admin/finance/collections/{collection_id}")
    async def fund_collection_get(collection_id: int, _: dict = Depends(finance_owner)):
        return fund_collections.owner_card(conn, collection_id)

    @api.patch("/admin/finance/collections/{collection_id}")
    async def fund_collection_patch(collection_id: int, body: CollectionPatch, owner: dict = Depends(finance_owner)):
        changes = body.model_dump(exclude_unset=True, exclude={"idempotency_key"})
        return fund_collections.patch(conn, owner, collection_id, changes, body.idempotency_key)

    @api.post("/admin/finance/collections/{collection_id}/media")
    async def fund_collection_media(collection_id: int, request: Request, idempotency_key: str = Query(...),
                                    owner: dict = Depends(finance_owner)):
        fund_collections.ensure_media(conn, collection_id)  # проверки до приёма фото
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(owner["telegram_id"], data, ext, "📷 Фото сбора")
        return fund_collections.add_media(conn, owner, collection_id, file_id, idempotency_key)

    @api.delete("/admin/finance/collections/{collection_id}/media/{index}")
    async def fund_collection_media_delete(collection_id: int, index: int, idempotency_key: str = Query(...),
                                           owner: dict = Depends(finance_owner)):
        return fund_collections.remove_media(conn, owner, collection_id, index, idempotency_key)

    @api.post("/admin/finance/collections/{collection_id}/pause")
    async def fund_collection_pause(collection_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund_collections.set_status(conn, owner, collection_id, "pause", body.idempotency_key)

    @api.post("/admin/finance/collections/{collection_id}/resume")
    async def fund_collection_resume(collection_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund_collections.set_status(conn, owner, collection_id, "resume", body.idempotency_key)

    @api.post("/admin/finance/collections/{collection_id}/close")
    async def fund_collection_close(collection_id: int, body: CollectionClose, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.set_status(conn, owner, collection_id, "close", body.idempotency_key, body.comment)
        if not was_seen:
            for p in card["participants"]:
                if p["status"] == "joined" and p["left"] > 0:
                    user = svc.get_user(conn, p["user_id"])
                    if user is not None:
                        notifier.spawn(notifier.collection_closed(card, user, p["left"]))
        return card

    @api.post("/admin/finance/collections/{collection_id}/annul")
    async def fund_collection_annul(collection_id: int, body: FundReason, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        before = fund_collections.owner_card(conn, collection_id)
        card = fund_collections.set_status(conn, owner, collection_id, "annul", body.idempotency_key, body.reason)
        if not was_seen:
            for p in before["participants"]:
                if p["status"] == "joined":
                    user = svc.get_user(conn, p["user_id"])
                    if user is not None:
                        notifier.spawn(notifier.collection_annulled(card, user, bool(card["cancel_refund"])))
            await fund_sync({"collection": collection_id})
        return card

    @api.post("/admin/finance/collections/{collection_id}/participants")
    async def fund_collection_invite(collection_id: int, body: CollectionInvite, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.invite(conn, owner, collection_id, body.user_id, body.amount, body.idempotency_key)
        if not was_seen:
            user = svc.get_user(conn, body.user_id)
            c = fund_collections._get(conn, collection_id)
            notifier.spawn(notifier.collection_invite(c, user, fund_collections.rules(conn, c)))
        return card

    @api.post("/admin/finance/collections/{collection_id}/participants/{pid}/approve")
    async def fund_collection_approve(collection_id: int, pid: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.decide_participant(conn, owner, collection_id, pid, "approve", body.idempotency_key)
        if not was_seen:
            p = next((x for x in card["participants"] if x["id"] == pid), None)
            if p is not None:
                user = svc.get_user(conn, p["user_id"])
                notifier.spawn(notifier.collection_decided(card, user, True, p["promised"]))
            await fund_sync({"collection": collection_id})
        return card

    @api.post("/admin/finance/collections/{collection_id}/participants/{pid}/decline")
    async def fund_collection_decline(collection_id: int, pid: int, body: CollectionDecide,
                                      owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.decide_participant(conn, owner, collection_id, pid, "decline", body.idempotency_key,
                                                 reason=body.reason)
        if not was_seen:
            p = next((x for x in card["participants"] if x["id"] == pid), None)
            if p is not None:
                user = svc.get_user(conn, p["user_id"])
                notifier.spawn(notifier.collection_decided(card, user, False, 0))
        return card

    @api.post("/admin/finance/collections/{collection_id}/participants/{pid}/remove")
    async def fund_collection_remove(collection_id: int, pid: int, body: CollectionRemove,
                                     owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.decide_participant(conn, owner, collection_id, pid, "remove", body.idempotency_key,
                                                 reason=body.reason, refund=body.refund)
        if not was_seen:
            p = next((x for x in card["participants"] if x["id"] == pid), None)
            if p is not None:
                user = svc.get_user(conn, p["user_id"])
                notifier.spawn(notifier.collection_removed(card, user, body.reason, p["refunded"]))
            await fund_sync({"collection": collection_id})
        return card

    # ------------------------------------------------------------ сборы: сотрудник (согласие — только своё)

    @api.get("/collections")
    async def my_collections(user: dict = Depends(current_user)):
        return fund_collections.my_list(conn, user)

    @api.get("/collections/{collection_id}")
    async def my_collection(collection_id: int, user: dict = Depends(current_user)):
        return fund_collections.my_card(conn, user, collection_id)

    @api.post("/collections/{collection_id}/join")
    async def my_collection_join(collection_id: int, body: CollectionJoin, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.join(conn, user, collection_id, body.amount, body.version, body.idempotency_key)
        if not was_seen and card["me"]:
            c = fund_collections._get(conn, collection_id)
            if card["me"]["status"] == "requested":
                fund_collections._notify_owners(conn, notifier,
                                                f"Заявка ждёт одобрения: {svc.full_name(user)} — сбор «{c['title']}», "
                                                f"{card['me']['promised']} ₽.", c)
            else:
                fund_collections._notify_owners(conn, notifier,
                                                f"Новый участник: {svc.full_name(user)} — сбор «{c['title']}», "
                                                f"{card['me']['promised']} ₽.", c)
        return card

    @api.post("/collections/{collection_id}/leave")
    async def my_collection_leave(collection_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_collections.leave(conn, user, collection_id, body.idempotency_key)
        if not was_seen:
            c = fund_collections._get(conn, collection_id)
            notifier.spawn(notifier.collection_left(c, user, card["me"]["refunded"] if card["me"] else 0))
            await fund_sync({"collection": collection_id})
        return card

    @api.post("/collections/{collection_id}/decline")
    async def my_collection_decline(collection_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        return fund_collections.decline(conn, user, collection_id, body.idempotency_key)

    @api.get("/media/collection/{collection_id}/{index}")
    async def collection_media(collection_id: int, index: int, exp: int, sig: str,
                               user: dict = Depends(current_user)):
        """Обложка (index 0) и фотографии (1…): подписанная ссылка + право смотреть этот сбор."""
        if not media.verify(collection_id, exp, sig, kind=f"collection{index}"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        c = fund_collections._get(conn, collection_id)
        if not fund_collections.can_view(conn, user, c):
            raise svc.ServiceError("Сбор не найден", 404, "not_found")
        if index == 0:
            return await media_response(c["cover_file_id"], c["cover_kind"])
        files = json.loads(c["media"]) if c["media"] else []
        if not 1 <= index <= len(files):
            raise svc.ServiceError("Файл не найден", 404, "not_found")
        return await media_response(files[index - 1], "photo")

    # ------------------------------------------------------------ подписки (фонд, этап 4): владелец

    @api.get("/admin/finance/subscriptions")
    async def fund_subscriptions_list(status: str | None = None, q: str | None = None, limit: int = 50, offset: int = 0,
                                      _: dict = Depends(finance_owner)):
        return fund_subscriptions.owner_list(conn, status, q, limit, offset)

    @api.post("/admin/finance/subscriptions")
    async def fund_subscription_create(body: SubscriptionCreate, owner: dict = Depends(finance_owner)):
        return fund_subscriptions.create(conn, owner, body.model_dump(exclude={"idempotency_key"}), body.idempotency_key)

    @api.get("/admin/finance/subscriptions/{subscription_id}")
    async def fund_subscription_get(subscription_id: int, _: dict = Depends(finance_owner)):
        return fund_subscriptions.owner_card(conn, subscription_id)

    @api.patch("/admin/finance/subscriptions/{subscription_id}")
    async def fund_subscription_patch(subscription_id: int, body: SubscriptionPatch, owner: dict = Depends(finance_owner)):
        changes = body.model_dump(exclude_unset=True, exclude={"idempotency_key"})
        return fund_subscriptions.patch(conn, owner, subscription_id, changes, body.idempotency_key)

    @api.post("/admin/finance/subscriptions/{subscription_id}/media")
    async def fund_subscription_media(subscription_id: int, request: Request, idempotency_key: str = Query(...),
                                      owner: dict = Depends(finance_owner)):
        fund_subscriptions.ensure_media(conn, subscription_id)
        data, ext = await read_photo(request, required=True)
        file_id = await notifier.store_photo(owner["telegram_id"], data, ext, "📷 Фото подписки")
        return fund_subscriptions.add_media(conn, owner, subscription_id, file_id, idempotency_key)

    @api.delete("/admin/finance/subscriptions/{subscription_id}/media/{index}")
    async def fund_subscription_media_delete(subscription_id: int, index: int, idempotency_key: str = Query(...),
                                             owner: dict = Depends(finance_owner)):
        return fund_subscriptions.remove_media(conn, owner, subscription_id, index, idempotency_key)

    @api.post("/admin/finance/subscriptions/{subscription_id}/pause")
    async def fund_subscription_pause(subscription_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund_subscriptions.set_status(conn, owner, subscription_id, "pause", body.idempotency_key)

    @api.post("/admin/finance/subscriptions/{subscription_id}/resume")
    async def fund_subscription_resume(subscription_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        return fund_subscriptions.set_status(conn, owner, subscription_id, "resume", body.idempotency_key)

    @api.post("/admin/finance/subscriptions/{subscription_id}/close")
    async def fund_subscription_close(subscription_id: int, body: FundReason, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        before = fund_subscriptions.owner_card(conn, subscription_id)
        card = fund_subscriptions.set_status(conn, owner, subscription_id, "close", body.idempotency_key, body.reason)
        if not was_seen:
            for m in before["members"]:
                if m["period"] and m["period"]["status"] in fund_subscriptions.LIVE_PERIOD:
                    user = svc.get_user(conn, m["user_id"])
                    refunded = conn.execute("SELECT refunded FROM subscription_periods WHERE id = ?",
                                            (m["period"]["id"],)).fetchone()[0]
                    if user is not None:
                        notifier.spawn(notifier.subscription_cancelled(card, user, m["period"], refunded, body.reason))
            await fund_sync({"subscription": subscription_id})
        return card

    @api.post("/admin/finance/subscriptions/{subscription_id}/members")
    async def fund_subscription_invite(subscription_id: int, body: SubscriptionInvite, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_subscriptions.invite(conn, owner, subscription_id, body.user_id, body.idempotency_key)
        if not was_seen:
            user = svc.get_user(conn, body.user_id)
            s = fund_subscriptions._get(conn, subscription_id)
            notifier.spawn(notifier.subscription_invite(s, user, fund_subscriptions.rules(conn, s)))
        return card

    @api.post("/admin/finance/subscriptions/members/{member_id}/pause")
    async def fund_subscription_member_pause(member_id: int, body: SubscriptionPause, owner: dict = Depends(finance_owner)):
        m = fund_subscriptions.fund._get(conn, "subscription_members", member_id, "Подключение")
        return fund_subscriptions.member_pause(conn, owner, m["subscription_id"], member_id, True,
                                               body.idempotency_key, body.reason)

    @api.post("/admin/finance/subscriptions/members/{member_id}/resume")
    async def fund_subscription_member_resume(member_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        m = fund_subscriptions.fund._get(conn, "subscription_members", member_id, "Подключение")
        return fund_subscriptions.member_pause(conn, owner, m["subscription_id"], member_id, False, body.idempotency_key)

    @api.post("/admin/finance/subscriptions/members/{member_id}/disconnect")
    async def fund_subscription_disconnect(member_id: int, body: SubscriptionDisconnect,
                                           owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        m = fund_subscriptions.fund._get(conn, "subscription_members", member_id, "Подключение")
        p_before = fund_subscriptions._current_period(conn, member_id)
        card = fund_subscriptions.disconnect(conn, owner, m["subscription_id"], member_id, body.reason, body.refund,
                                             body.idempotency_key)
        if not was_seen:
            user = svc.get_user(conn, m["user_id"])
            refunded = conn.execute("SELECT refunded FROM subscription_periods WHERE id = ?",
                                    (p_before["id"],)).fetchone()[0] if p_before else 0
            if user is not None:
                notifier.spawn(notifier.subscription_cancelled(card, user, p_before or {"n": 0}, refunded, body.reason))
            await fund_sync({"subscription": m["subscription_id"]})
        return card

    @api.post("/admin/finance/subscriptions/periods/{period_id}/confirm-payment")
    async def fund_subscription_confirm(period_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        p = fund_subscriptions._period(conn, period_id)
        m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        card = fund_subscriptions.confirm_payment(conn, owner, period_id, body.idempotency_key)
        if not was_seen:
            user = svc.get_user(conn, m["user_id"])
            s = fund_subscriptions._get(conn, m["subscription_id"])
            now_p = fund_subscriptions._period(conn, period_id)
            notifier.spawn(notifier.subscription_paid(s, user, now_p, "manual"))
            if now_p["status"] == "awaiting_activation":
                fund_subscriptions._notify_delivery(conn, notifier, s, user, now_p)
            await fund_sync({"subscription": m["subscription_id"]})
        return card

    @api.post("/admin/finance/subscriptions/periods/{period_id}/refund")
    async def fund_subscription_refund(period_id: int, body: SubscriptionRefund, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        p = fund_subscriptions._period(conn, period_id)
        m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        card = fund_subscriptions.refund_period(conn, owner, period_id, body.amount, body.reason, body.idempotency_key)
        if not was_seen:
            await fund_sync({"subscription": m["subscription_id"]})
        return card

    @api.post("/admin/finance/subscriptions/periods/{period_id}/activate")
    async def fund_subscription_activate_owner(period_id: int, body: KeyOnly, owner: dict = Depends(finance_owner)):
        was_seen = svc._seen(conn, body.idempotency_key)
        result = fund_subscriptions.activate(conn, owner, period_id, body.idempotency_key)
        if not was_seen:
            p = result["period"]
            m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
            user = svc.get_user(conn, m["user_id"])
            s = fund_subscriptions._get(conn, m["subscription_id"])
            notifier.spawn(notifier.subscription_activated(s, user, p))
        return result

    # ------------------------------------------------------------ выдача услуги (право subscription_delivery)

    @api.get("/admin/subscription-delivery")
    async def subscription_delivery_queue(user: dict = Depends(current_user)):
        if not perms.can(user, "subscription_delivery"):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        return fund_subscriptions.delivery_queue(conn)

    @api.post("/admin/subscription-delivery/periods/{period_id}/activate")
    async def subscription_delivery_activate(period_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        result = fund_subscriptions.activate(conn, user, period_id, body.idempotency_key)
        if not was_seen:
            p = result["period"]
            m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
            person = svc.get_user(conn, m["user_id"])
            s = fund_subscriptions._get(conn, m["subscription_id"])
            notifier.spawn(notifier.subscription_activated(s, person, p))
        return result

    # ------------------------------------------------------------ подписки: сотрудник

    @api.get("/subscriptions")
    async def my_subscriptions(user: dict = Depends(current_user)):
        return fund_subscriptions.my_list(conn, user)

    @api.get("/subscriptions/{subscription_id}")
    async def my_subscription(subscription_id: int, user: dict = Depends(current_user)):
        return fund_subscriptions.my_card(conn, user, subscription_id)

    @api.post("/subscriptions/{subscription_id}/subscribe")
    async def my_subscription_subscribe(subscription_id: int, body: SubscriptionSubscribe,
                                        user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_subscriptions.subscribe(conn, user, subscription_id, body.pay_method, body.version,
                                            body.idempotency_key)
        if not was_seen and card["me"] and card["me"]["period"]:
            s = fund_subscriptions._get(conn, subscription_id)
            p = card["me"]["period"]
            notifier.spawn(notifier.subscription_subscribed(s, user, p, p["grace_until"]))
        return card

    @api.post("/subscriptions/members/{member_id}/accept")
    async def my_subscription_accept(member_id: int, body: SubscriptionAccept, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_subscriptions.accept(conn, user, member_id, body.pay_method, body.idempotency_key)
        if not was_seen and card["me"] and card["me"]["period"]:
            s = fund_subscriptions._get(conn, card["me"]["subscription_id"])
            p = card["me"]["period"]
            notifier.spawn(notifier.subscription_subscribed(s, user, p, p["grace_until"]))
        return card

    @api.post("/subscriptions/members/{member_id}/decline")
    async def my_subscription_decline(member_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        return fund_subscriptions.decline(conn, user, member_id, body.idempotency_key)

    @api.post("/subscriptions/members/{member_id}/auto-renew")
    async def my_subscription_auto_renew(member_id: int, body: SubscriptionAutoRenew, user: dict = Depends(current_user)):
        return fund_subscriptions.set_auto_renew(conn, user, member_id, body.on, body.idempotency_key)

    @api.post("/subscriptions/periods/{period_id}/mark-paid")
    async def my_subscription_mark_paid(period_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        card = fund_subscriptions.mark_paid(conn, user, period_id, body.idempotency_key)
        if not was_seen:
            p = fund_subscriptions._period(conn, period_id)
            m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
            s = fund_subscriptions._get(conn, m["subscription_id"])
            fund_subscriptions._notify_owners(conn, notifier,
                                              f"Сообщение об оплате подписки «{s['title']}» от {svc.full_name(user)} — "
                                              f"проверьте счёт и подтвердите.", s)
        return card

    @api.post("/subscriptions/periods/{period_id}/cancel")
    async def my_subscription_cancel(period_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        p = fund_subscriptions._period(conn, period_id)
        m = fund_subscriptions.fund._get(conn, "subscription_members", p["member_id"], "Подключение")
        card = fund_subscriptions.cancel_period(conn, user, period_id, body.idempotency_key)
        if not was_seen:
            s = fund_subscriptions._get(conn, m["subscription_id"])
            now_p = fund_subscriptions._period(conn, period_id)
            notifier.spawn(notifier.subscription_cancelled(s, user, now_p, now_p["refunded"], None))
            await fund_sync({"subscription": m["subscription_id"]})
        return card

    @api.get("/media/subscription/{subscription_id}/{index}")
    async def subscription_media(subscription_id: int, index: int, exp: int, sig: str,
                                 user: dict = Depends(current_user)):
        if not media.verify(subscription_id, exp, sig, kind=f"subscription{index}"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        s = fund_subscriptions._get(conn, subscription_id)
        if not fund_subscriptions.can_view(conn, user, s):
            raise svc.ServiceError("Подписка не найдена", 404, "not_found")
        if index == 0:
            return await media_response(s["cover_file_id"], s["cover_kind"])
        files = json.loads(s["media"]) if s["media"] else []
        if not 1 <= index <= len(files):
            raise svc.ServiceError("Файл не найден", 404, "not_found")
        return await media_response(files[index - 1], "photo")

    # ------------------------------------------------------------ магазин (25.12, ТЗ «Пешеходы» №11)

    @api.get("/shop/my")
    async def shop_my(user: dict = Depends(current_user)):
        """Баланс, история начислений и покупок со снимками цены (вкладка «Магазин»)."""
        return shop.my_units(conn, user)

    @api.get("/shop")
    async def shop_catalog(user: dict = Depends(current_user)):
        return shop.catalog(conn, user)

    @api.get("/shop/{subscription_id}")
    async def shop_card(subscription_id: int, user: dict = Depends(current_user)):
        return shop.card(conn, user, subscription_id)

    @api.post("/shop/{subscription_id}/buy")
    async def shop_buy(subscription_id: int, body: KeyOnly, user: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        result = shop.buy(conn, user, subscription_id, body.idempotency_key)
        if not was_seen and result["period_id"]:
            s = fund_subscriptions._get(conn, subscription_id)
            p = fund_subscriptions._period(conn, result["period_id"])
            notifier.spawn(notifier.shop_purchased(s, user, p, p["units_price"] or 0))
            if p["status"] == "awaiting_activation":
                fund_subscriptions._notify_delivery(conn, notifier, s, user, p)
        return result["card"]

    @api.get("/admin/shop/accrual/preview")
    async def shop_accrual_preview(date_from: str, date_to: str, admin: dict = Depends(current_user)):
        return shop.accrual_preview(conn, admin, date_from, date_to)

    @api.post("/admin/shop/accrual")
    async def shop_accrual(body: ShopAccrual, admin: dict = Depends(current_user)):
        items = [i.model_dump() for i in body.items]
        was_seen = svc._seen(conn, body.idempotency_key)
        result = shop.accrue(conn, admin, body.date_from, body.date_to, items, body.proof_media, body.note,
                             body.idempotency_key)
        if not was_seen:
            for i in items:
                if i["units"] > 0:
                    user = svc.get_user(conn, i["user_id"])
                    if user is not None:
                        notifier.spawn(notifier.shop_accrued(user, i["units"], body.date_from, body.date_to))
        return result

    @api.post("/admin/shop/accruals/{accrual_id}/correct")
    async def shop_accrual_correct(accrual_id: int, body: ShopCorrect, admin: dict = Depends(current_user)):
        was_seen = svc._seen(conn, body.idempotency_key)
        result = shop.correct(conn, admin, accrual_id, body.units, body.note, body.idempotency_key)
        if not was_seen:
            parent = fund._get(conn, "shop_accruals", accrual_id, "Начисление")
            user = svc.get_user(conn, parent["user_id"])
            if user is not None:
                notifier.spawn(notifier.shop_corrected(user, body.units, body.note))
        return result

    @api.get("/admin/shop/accruals")
    async def shop_accruals(limit: int = 50, offset: int = 0, user_id: int | None = None,
                            admin: dict = Depends(current_user)):
        return shop.accruals_view(conn, admin, limit, offset, user_id)

    @api.get("/media/fund-expense/{expense_id}/{index}")
    async def fund_expense_photo(expense_id: int, index: int, exp: int, sig: str,
                                 user: dict = Depends(current_user)):
        """Фото чека расхода: подписанная ссылка + только владелец (раздел финансов закрыт от всех остальных)."""
        if not perms.is_owner(user):
            raise svc.ServiceError("Недостаточно прав", 403, "forbidden")
        if not media.verify(expense_id, exp, sig, kind=f"fundexpense{index}"):
            raise svc.ServiceError("Ссылка устарела", 403, "bad_link")
        row = conn.execute("SELECT media FROM fund_expenses WHERE id = ?", (expense_id,)).fetchone()
        files = json.loads(row["media"]) if row and row["media"] else []
        found = await notifier.fetch_photo(files[index]) if 0 <= index < len(files) else None
        if found is None:
            raise svc.ServiceError("Файл не найден", 404, "not_found")
        return Response(found[0], media_type=found[1], headers={"Cache-Control": "private, max-age=3600"})

    app.include_router(api)

    @app.get("/healthz")
    async def healthz():
        conn.execute("SELECT 1")
        return {"ok": True, "date": date.today().isoformat()}

    dist = Path(settings.frontend_dist).resolve()
    if (dist / "index.html").exists():
        # Next.js static export: real files (/_next/..., icons) or the single-page index.html
        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            file = (dist / path).resolve()
            if path and file.is_file() and dist in file.parents:
                # 08.12: emblem PNGs are cached briefly so tab switches paint from cache, not the network
                cache = ("public, max-age=31536000, immutable" if path.startswith("_next/static/")
                         else "public, max-age=300" if path.startswith("ladder/") else "no-cache")
                return FileResponse(file, headers={"Cache-Control": cache})
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app
