"use client";

import { useState } from "react";
import { fund, type FundAudit } from "@/lib/fund-api";
import { plural, rub } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { CATEGORY_TITLE, EXPENSE_TITLE, Empty, FilterStrip, Loading, TASK_TITLE, when } from "./fund-ui";

/** «Аудит»: what was done with the fund, by whom and when; the old and the new value of every change.
 * The journal is append-only — here is nothing to edit or delete. */

const PAGE = 50;
const ENTITIES: { id: Entity; label: string }[] = [
  { id: "all", label: "Всё" }, { id: "task", label: "Пополнения" }, { id: "accrual", label: "Начисления" }, { id: "expense", label: "Расходы" },
  { id: "op", label: "Корректировки" }, { id: "reconciliation", label: "Сверки" }, { id: "settings", label: "Переключатели" },
  { id: "source", label: "Источники" }, { id: "split", label: "Распределение" }, { id: "subcategory", label: "Подкатегории" },
  { id: "collection", label: "Сборы" }, { id: "collection_participant", label: "Участники сборов" },
  { id: "subscription", label: "Подписки" }, { id: "subscription_member", label: "Подключения" },
  { id: "subscription_period", label: "Периоды" },
];
type Entity = "all" | "task" | "accrual" | "expense" | "op" | "reconciliation" | "settings" | "source" | "split" | "subcategory"
  | "collection" | "collection_participant" | "subscription" | "subscription_member" | "subscription_period";

const ACTION: Record<string, string> = {
  settings: "Изменение переключателей", split: "Новое распределение", source_created: "Новый источник", source_patched: "Источник изменён",
  source_archived: "Источник в архиве", accrual_created: "Новое начисление", accrual_voided: "Начисление аннулировано",
  accrual_adjusted: "Сумма начисления изменена", task_created: "Задача собрана", task_paid: "Взнос в фонд", task_annulled: "Задача аннулирована",
  tasks_merged: "Задачи объединены", task_closed_by_adjust: "Задача закрылась после правки суммы", op_corrected: "Корректировка журнала",
  reconciled: "Сверка", expense_created: "Новый расход",
  expense_patched: "Расход изменён", expense_posted: "Расход проведён", expense_annulled: "Расход аннулирован",
  expense_restored: "Расход восстановлен", expense_refunded: "Возврат по расходу", expense_hidden: "Расход скрыт или показан снова",
  expense_media_added: "Фото чека добавлено", expense_media_removed: "Фото чека убрано", subcategory_created: "Новая подкатегория",
  subcategory_patched: "Подкатегория переименована", subcategory_archived: "Подкатегория в архиве", export: "Выгрузка в Excel",
  // the fund's own work (the reconciliation) and the owner's answer to it
  accrual_auto: "Автоматическое начисление", accrual_auto_voided: "Автоматическое начисление аннулировано",
  accrual_recalc: "Сумма начисления пересчитана", task_check: "Задача требует проверки",
  task_checked: "Проверено: внесённое остаётся в фонде", task_auto_closed: "Задача закрылась сама — начислений не осталось",
  // collections
  collection_created: "Сбор создан", collection_terms: "Условия сбора изменены", collection_updated: "Сбор изменён",
  collection_paused: "Сбор приостановлен", collection_resumed: "Сбор возобновлён", collection_closed: "Сбор закрыт",
  collection_annulled: "Сбор отменён", collection_media_added: "Фото сбора добавлено", collection_media_removed: "Фото сбора убрано",
  collection_participant_invited: "Приглашение в сбор", collection_participant_joined: "Сотрудник присоединился к сбору",
  collection_participant_approved: "Заявка на сбор одобрена", collection_participant_declined: "Заявка или приглашение отклонены",
  collection_participant_left: "Выход из сбора", collection_participant_removed: "Участник исключён",
  // subscriptions
  subscription_created: "Подписка создана", subscription_terms: "Условия подписки изменены", subscription_updated: "Подписка изменена",
  subscription_paused: "Подписка приостановлена", subscription_resumed: "Подписка возобновлена", subscription_closed: "Подписка закрыта",
  subscription_media_added: "Фото подписки добавлено", subscription_media_removed: "Фото подписки убрано",
  subscription_member_invited: "Приглашение к подписке", subscription_member_joined: "Сотрудник подключился",
  subscription_member_declined: "Сотрудник отклонил подписку", subscription_member_paused: "Подключение приостановлено",
  subscription_member_resumed: "Подключение возобновлено", subscription_member_disconnected: "Подключение отключено",
  subscription_auto_renew: "Автопродление переключено", subscription_period_created: "Период создан",
  subscription_period_paid: "Оплата подтверждена", subscription_period_refunded: "Возврат по подписке",
  subscription_period_activated: "Услуга выдана", subscription_period_unpaid: "Период остался неоплаченным",
  subscription_period_cancelled: "Отказ от периода",
};
const ENTITY_TITLE: Record<string, (id: number | null) => string> = {
  task: (id) => `Задача №${id}`, accrual: (id) => `Начисление №${id}`, expense: (id) => `Расход №${id}`, op: (id) => `Операция №${id}`,
  reconciliation: (id) => `Сверка №${id}`, source: (id) => `Источник №${id}`, subcategory: (id) => `Подкатегория №${id}`,
  settings: () => "Переключатели", split: () => "Распределение", export: () => "Выгрузка",
  collection: (id) => `Сбор №${id}`, collection_participant: (id) => `Участник №${id}`,
  subscription: (id) => `Подписка №${id}`, subscription_member: (id) => `Подключение №${id}`, subscription_period: (id) => `Период №${id}`,
};
/** What a field is called in a row. A key without a title (ids, lists, long texts) is not shown in a row. */
const FIELD_TITLE: Record<string, string> = {
  title: "Название", amount: "Сумма", paid: "Внесено", refunded: "Возвращено", status: "Статус", percent: "Процент",
  fixed_amount: "Сумма", hidden: "Скрыт", archived: "В архиве", ops: "Операционные", team: "Команда", reserve: "Резерв",
  calculated: "По журналу", entered: "На счёте", difference: "Разница", delta: "Изменение", media_count: "Фото", place: "Куда",
  voided: "Аннулировано начислений", kind: "Вид", category: "Бюджет", expense_date: "Дата расхода", from: "С", to: "По",
  finance_enabled: "Финансовая система", finance_mod_calc: "Модуль: автоматический расчёт", finance_mod_payouts: "Модуль: мастер выплат",
  finance_mod_subscriptions: "Модуль: подписки", finance_mod_referrals: "Модуль: реферальные начисления",
  finance_mod_fines: "Модуль: налог на лень и штрафы", finance_mod_collections: "Модуль: командные сборы",
  finance_mod_notify: "Модуль: финансовые уведомления", finance_mod_analytics: "Модуль: финансовая аналитика",
  finance_reserve_target: "Целевой размер резерва", finance_big_expense: "Порог крупных расходов",
  finance_lazy_mode: "Налог на лень — от какой суммы", finance_referral_mode: "Реферальные начисления",
  // the reconciliation's sums
  source_amount: "База расчёта", excess: "Внесено сверх ожидаемого", count: "Начислений", payout: "Выплата", batch: "Выплата",
  // collections: terms and organisational fields
  mode: "Режим", goal: "Цель", min_amount: "Минимальный взнос", max_amount: "Максимальный взнос", recommended: "Рекомендуемый",
  allow_more: "Можно больше", deadline_at: "Срок", free_cancel_until: "Бесплатная отмена до", late_cancel: "Отмена после срока",
  late_refund: "Возврат при поздней отмене", cancel_refund: "Возврат при отмене сбора", organizer_id: "Организатор",
  description: "Описание", limit: "Лимит", approval: "Одобрение заявок", anonymous: "Анонимность",
  show_participants: "Показывать участников", network_id: "Сеть",
  // subscriptions
  price: "Цена", period_days: "Дней в периоде", pay_payout: "Оплата из выплаты", pay_manual: "Оплата вручную",
  payment_note: "Как оплатить вручную", grace_minutes: "Льготное окно, минут", grace_days: "Льготные дни", refund_days: "Дни на возврат",
  refund_mode: "Режим возврата", delivery: "Выдача услуги", self_subscribe: "Самостоятельное подключение", auto_renew: "Автопродление",
  on: "Автопродление", product: "Продукт", fund_percent: "Процент в фонд", currency: "Валюта", version: "Версия условий",
  period: "Период", member: "Подключение", subscription: "Подписка", collection: "Сбор", participant: "Участник", user: "Человек",
  pay_method: "Оплата", paid_by: "Подтвердил", n: "Период по счёту",
};
/** The order the fields are read in: first what the thing is and for how much. */
const FIELD_ORDER = ["title", "amount", "source_amount", "excess", "calculated", "entered", "difference", "delta", "paid", "refunded", "fixed_amount",
  "percent", "goal", "min_amount", "max_amount", "price", "ops", "team", "reserve", "category", "status", "kind", "mode", "pay_method",
  "paid_by", "expense_date", "from", "to", "deadline_at", "free_cancel_until", "place", "media_count", "voided", "count", "payout", "batch",
  "period", "member", "subscription", "collection", "participant", "user", "n", "hidden", "archived",
  ...Object.keys(FIELD_TITLE).filter((k) => k.startsWith("finance_"))];
/** Values that are words in one field and other words in another. */
const VALUE_TITLE: Record<string, Record<string, string>> = {
  kind: {
    ops: "журнал", expenses: "расходы", tasks: "задачи", audit: "аудит", report: "отчёт", custom: "свой источник", manual: "ручное пополнение",
    lazy_tax: "налог на лень", company_fine: "штраф компании", referral: "реферальные начисления", collection: "сбор",
    subscription: "подписка", target: "целевой", fixed: "фиксированный", free: "свободный",
  },
  mode: { voluntary: "добровольный", paid_event: "платное мероприятие" },
  finance_lazy_mode: { withheld: "сколько недополучил", full: "по полной ставке" },
  finance_referral_mode: { each: "за каждый этап", after_both: "одно за оба" },
  pay_method: { payout: "из выплаты", manual: "вручную" }, paid_by: { payout: "выплата", manual: "владелец" },
  refund_mode: { full: "вся сумма", prorated: "за неиспользованные дни" },
  delivery: { auto: "сразу после оплаты", manual: "после подтверждения" },
  product: { alice: "Яндекс Алиса", plus: "Яндекс Плюс" },
  place: { queue: "в очередь", task: "в задачу" },
  category: CATEGORY_TITLE,
};
const DATE_KEYS = new Set(["expense_date", "from", "to", "deadline_at", "free_cancel_until"]);
const FLAG_KEYS = new Set(["hidden", "archived"]);
/** Numbers that are the number of a thing: «Выплата: №12» */
const ID_KEYS = new Set(["payout", "batch", "period", "member", "subscription", "collection", "participant", "user", "organizer_id", "network_id"]);
const PCT_KEYS = new Set(["percent", "ops", "team", "reserve", "fund_percent"]);
const SUMS = new Set(["amount", "paid", "refunded", "fixed_amount", "calculated", "entered", "difference", "delta",
  "finance_reserve_target", "finance_big_expense", "old_amount", "new_amount", "source_amount", "excess", "goal", "min_amount",
  "max_amount", "price"]);
const STATUS_TITLE: Record<string, string> = { ...TASK_TITLE, ...EXPENSE_TITLE, queued: "В очереди", in_task: "В задаче", filled: "Внесено",
  void: "Аннулировано" };
/** The same status is «Аннулирована» about a task and «Аннулирован» about an expense. */
const STATUS_WORDS: Record<string, Record<string, string>> = { task: { ...EXPENSE_TITLE, ...TASK_TITLE }, expense: EXPENSE_TITLE };

function show(key: string, v: unknown, entity: string): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "вкл" : "выкл";
  if (typeof v === "number") {
    if (FLAG_KEYS.has(key)) return v ? "да" : "нет";
    if (ID_KEYS.has(key)) return `№${v}`;
    return PCT_KEYS.has(key) ? `${v} %` : SUMS.has(key) ? rub(v) : String(v);
  }
  if (typeof v !== "string") return JSON.stringify(v);
  if (DATE_KEYS.has(key) && /^\d{4}-\d{2}-\d{2}/.test(v)) return when(v, v.includes("T"));
  return VALUE_TITLE[key]?.[v] ?? STATUS_WORDS[entity]?.[v] ?? STATUS_TITLE[v] ?? v;
}

/** A creation — «Название: Аренда офиса · Сумма: 45 000 ₽ · Бюджет: Операционные»; a change — «Сумма: 1 000 ₽ → 1 500 ₽».
 * Only the keys the new value carries: a field the old one had and the new one does not is not a change. */
function changes(old: unknown, now: unknown, entity: string): string[] {
  if (!now || typeof now !== "object") return [];
  const b = now as Record<string, unknown>;
  const keys = Object.keys(b).filter((k) => k in FIELD_TITLE)
    .sort((x, y) => FIELD_ORDER.indexOf(x) - FIELD_ORDER.indexOf(y));
  if (!old || typeof old !== "object") return keys.map((k) => `${FIELD_TITLE[k]}: ${show(k, b[k], entity)}`);
  const a = old as Record<string, unknown>;
  return keys.filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k]))
    .map((k) => `${FIELD_TITLE[k]}: ${show(k, a[k], entity)} → ${show(k, b[k], entity)}`);
}

export function FundAudit() {
  const [entity, setEntity] = useState<Entity>("all");
  const [limit, setLimit] = useState(PAGE);
  const audit = useLoad(() => fund.audit({ entity: entity === "all" ? undefined : entity, limit }), [entity, limit]);
  const items = audit.data?.items ?? [];
  const total = audit.data?.total ?? 0;
  return (
    <div className="space-y-4">
      <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
        Каждое действие с фондом записывается сюда вместе с прежним и новым значением. Записи нельзя изменить или удалить.
      </p>
      <FilterStrip value={entity} onChange={(e) => { setEntity(e); setLimit(PAGE); }} options={ENTITIES} />
      {!audit.data ? <Loading /> : items.length === 0 ? (
        <Empty>Записей пока нет.</Empty>
      ) : (
        <>
          <ul className="overflow-hidden rounded-3xl bg-card shadow-lift">
            {items.map((a: FundAudit) => (
              <li key={a.id} className="border-b border-border/60 px-5 py-3 last:border-b-0 md:px-6">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="text-sm font-medium">{ACTION[a.action] ?? a.action}</span>
                  <span className="shrink-0 text-xs text-muted-foreground tabular">{when(a.created_at, true)}</span>
                </div>
                <p className="text-xs text-muted-foreground">
                  {ENTITY_TITLE[a.entity]?.(a.entity_id) ?? a.entity} · {a.created_by_name}
                </p>
                {a.comment && <p className={cn("mt-1 text-sm", a.entity === "settings" && "text-muted-foreground")}>{a.comment}</p>}
                {changes(a.old_value, a.new_value, a.entity).map((line, i) => (
                  <p key={i} className="mt-1 text-xs text-muted-foreground">{line}</p>
                ))}
              </li>
            ))}
          </ul>
          {items.length < total && (
            <button onClick={() => setLimit((l) => l + PAGE)}
                    className="press h-11 w-full rounded-xl border bg-background text-sm font-semibold shadow-xs">
              Показать ещё ({Math.min(PAGE, total - items.length)})
            </button>
          )}
          {total > PAGE && (
            <p className="text-center text-xs text-muted-foreground">
              Показано {items.length} из {total} {plural(total, "записи", "записей", "записей")}
            </p>
          )}
        </>
      )}
    </div>
  );
}
