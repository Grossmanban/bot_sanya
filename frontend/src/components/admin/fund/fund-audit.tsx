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
];
type Entity = "all" | "task" | "accrual" | "expense" | "op" | "reconciliation" | "settings" | "source" | "split" | "subcategory";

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
};
const ENTITY_TITLE: Record<string, (id: number | null) => string> = {
  task: (id) => `Задача №${id}`, accrual: (id) => `Начисление №${id}`, expense: (id) => `Расход №${id}`, op: (id) => `Операция №${id}`,
  reconciliation: (id) => `Сверка №${id}`, source: (id) => `Источник №${id}`, subcategory: (id) => `Подкатегория №${id}`,
  settings: () => "Переключатели", split: () => "Распределение", export: () => "Выгрузка",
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
};
/** The order the fields are read in: first what the thing is and for how much. */
const FIELD_ORDER = ["title", "amount", "calculated", "entered", "difference", "delta", "paid", "refunded", "fixed_amount", "percent",
  "ops", "team", "reserve", "category", "status", "expense_date", "from", "to", "kind", "place", "media_count", "voided", "hidden", "archived",
  ...Object.keys(FIELD_TITLE).filter((k) => k.startsWith("finance_"))];
/** Values that are words in one field and other words in another. */
const VALUE_TITLE: Record<string, Record<string, string>> = {
  kind: { ops: "журнал", expenses: "расходы", tasks: "задачи", audit: "аудит", custom: "свой источник", manual: "ручное пополнение" },
  place: { queue: "в очередь", task: "в задачу" },
  category: CATEGORY_TITLE,
};
const DATE_KEYS = new Set(["expense_date", "from", "to"]);
const FLAG_KEYS = new Set(["hidden", "archived"]);
const PCT_KEYS = new Set(["percent", "ops", "team", "reserve"]);
const SUMS = new Set(["amount", "paid", "refunded", "fixed_amount", "calculated", "entered", "difference", "delta",
  "finance_reserve_target", "finance_big_expense", "old_amount", "new_amount"]);
const STATUS_TITLE: Record<string, string> = { ...TASK_TITLE, ...EXPENSE_TITLE, queued: "В очереди", in_task: "В задаче", filled: "Внесено",
  void: "Аннулировано" };
/** The same status is «Аннулирована» about a task and «Аннулирован» about an expense. */
const STATUS_WORDS: Record<string, Record<string, string>> = { task: { ...EXPENSE_TITLE, ...TASK_TITLE }, expense: EXPENSE_TITLE };

function show(key: string, v: unknown, entity: string): string {
  if (v === null || v === undefined || v === "") return "—";
  if (typeof v === "boolean") return v ? "вкл" : "выкл";
  if (typeof v === "number") {
    if (FLAG_KEYS.has(key)) return v ? "да" : "нет";
    return PCT_KEYS.has(key) ? `${v} %` : SUMS.has(key) ? rub(v) : String(v);
  }
  if (typeof v !== "string") return JSON.stringify(v);
  if (DATE_KEYS.has(key) && /^\d{4}-\d{2}-\d{2}$/.test(v)) return when(v);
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
