import { patch, post, request, upload } from "./api";

/** «Фонд» (11.12, ТЗ финансовой системы): the owner's closed finance section. The calls live here, apart from
 * `api`, so that the section's chunk is lazy and the first load does not grow. Backend: backend/app/fund.py. */

export type FundCategory = "ops" | "team" | "reserve";
export type FundModuleKey = "finance_mod_calc" | "finance_mod_payouts" | "finance_mod_subscriptions"
  | "finance_mod_referrals" | "finance_mod_fines" | "finance_mod_collections" | "finance_mod_notify" | "finance_mod_analytics";
export type FundTaskStatus = "pending" | "partial" | "full" | "check" | "adjusted" | "annulled";
export type FundAccrualStatus = "queued" | "in_task" | "filled" | "void";
/** `lazy_tax`, `company_fine`, `referral`, `collection`, `subscription` — the automatic ones: their accruals are made
 * by the reconciliation with what has already happened in the bot (payouts, fines, onboarding stages) */
export type FundAutoKind = "lazy_tax" | "company_fine" | "referral" | "collection" | "subscription";
export type FundSourceKind = "manual" | "custom" | "subscription" | "referral" | "lazy_tax" | "company_fine" | "collection";
export type FundOpKind = "inflow" | "expense" | "refund" | "correction" | "annul";
export type FundExpenseStatus = "draft" | "planned" | "posted" | "annulled" | "partial_refund" | "refunded";
/** `report` — the analytics of a period as one book (six sheets) */
export type FundExportKind = "ops" | "expenses" | "tasks" | "audit" | "report";
export type FundLazyMode = "withheld" | "full";
export type FundReferralMode = "each" | "after_both";

export interface FundSettings {
  finance_enabled: boolean;
  finance_mod_calc: boolean;
  finance_mod_payouts: boolean;
  finance_mod_subscriptions: boolean;
  finance_mod_referrals: boolean;
  finance_mod_fines: boolean;
  finance_mod_collections: boolean;
  finance_mod_notify: boolean;
  finance_mod_analytics: boolean;
  finance_reserve_target: number;
  finance_big_expense: number;
  /** the base of the laziness tax: what the person really did not receive, or the pieces at the full rate */
  finance_lazy_mode: FundLazyMode;
  /** referrals: an accrual for every confirmed stage, or one when stage 2 is confirmed */
  finance_referral_mode: FundReferralMode;
}

export interface FundSplit {
  id: number;
  ops_pct: number;
  team_pct: number;
  reserve_pct: number;
  created_at: string;
  created_by: number;
  note: string | null;
}

export interface FundSource {
  id: number;
  kind: FundSourceKind;
  title: string;
  percent: number | null;
  fixed_amount: number | null;
  builtin: 0 | 1;
  created_at: string;
  archived: 0 | 1;
}

export interface FundSourceRule {
  id: number;
  source_id: number;
  percent: number | null;
  fixed_amount: number | null;
  created_at: string;
  created_by: number;
}

/** One line of a task's breakdown: how many accruals and how many roubles came from one source. */
export interface FundDetail {
  source_id: number | null;
  kind: string;
  title: string;
  count: number;
  amount: number;
  /** the line of collections carries the budget of the targeted collection, if it has one */
  category?: FundCategory | null;
}

export interface FundPayment {
  id: number;
  task_id: number;
  amount: number;
  split_rule_id: number;
  created_at: string;
  created_by: number;
}

export interface FundHistoryLine {
  at: string;
  text: string;
}

export interface FundAccrualChange {
  id: number;
  accrual_id: number;
  old_amount: number;
  new_amount: number;
  reason: string | null;
  created_at: string;
  created_by: number;
}

export interface FundAccrual {
  id: number;
  event_key: string;
  kind: string;
  user_id: number | null;
  payout_id: number | null;
  payout_version: number | null;
  source_amount: number | null;
  percent: number | null;
  amount: number;
  rule_id: number | null;
  status: FundAccrualStatus;
  task_id: number | null;
  paid: number;
  /** paid more than the event now expects (the payout changed or the money was returned after the top-up) */
  excess: number;
  created_at: string;
  voided_at: string | null;
  void_reason: string | null;
  source: { id: number; title: string } | null;
  user_name: string | null;
  left: number;
  changes: FundAccrualChange[];
  /** accruals of collections and subscriptions know their own one */
  collection_id?: number | null;
  collection_title?: string | null;
  subscription_id?: number | null;
  subscription_title?: string | null;
}

export interface FundTask {
  id: number;
  status: FundTaskStatus;
  amount: number;
  paid: number;
  detail: FundDetail[] | null;
  payout_ids: number[] | null;
  merged_into: number | null;
  /** the budget of a targeted collection's top-up (one journal line there); null — by the percentages */
  category: FundCategory | null;
  /** the sum of `excess` over the live accruals — more than zero means the task needs a check */
  excess: number;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
  history: FundHistoryLine[] | null;
  left: number;
  accruals_count: number;
  /** only in the single task response */
  accruals?: FundAccrual[];
  payments?: FundPayment[];
}

export interface FundOp {
  id: number;
  kind: FundOpKind;
  category: FundCategory;
  delta: number;
  source_id: number | null;
  task_id: number | null;
  accrual_id: number | null;
  expense_id: number | null;
  payment_id: number | null;
  split_rule_id: number | null;
  reverses_id: number | null;
  corrects_id: number | null;
  comment: string | null;
  created_at: string;
  created_by: number;
  source: string | null;
  expense_title: string | null;
  created_by_name: string;
}

export interface FundRefund {
  id: number;
  expense_id: number;
  amount: number;
  comment: string | null;
  created_at: string;
  created_by: number;
}

export interface FundExpense {
  id: number;
  title: string;
  category: FundCategory;
  subcategory_id: number | null;
  subcategory: string | null;
  description: string | null;
  comment: string | null;
  amount: number;
  expense_date: string;
  status: FundExpenseStatus;
  refunded: number;
  hidden: 0 | 1;
  /** signed links (an hour each); the route asks for the Telegram signature, so they are fetched, not put in <img> */
  media: string[];
  big: boolean;
  refunds: FundRefund[];
  created_at: string;
  created_by: number;
  created_by_name: string;
  updated_at: string;
  posted_at: string | null;
  posted_by: number | null;
  annulled_at: string | null;
  annul_reason: string | null;
}

export interface FundSubcategory {
  id: number;
  category: FundCategory;
  title: string;
  archived: 0 | 1;
}

export interface FundReconciliation {
  id: number;
  calculated_amount: number;
  entered_amount: number;
  difference: number;
  comment: string | null;
  created_at: string;
  created_by: number;
}

export interface FundAudit {
  id: number;
  created_at: string;
  created_by: number;
  created_by_name: string;
  action: string;
  entity: string;
  entity_id: number | null;
  old_value: unknown;
  new_value: unknown;
  comment: string | null;
}

export interface FundSummary {
  enabled: boolean;
  modules: Record<FundModuleKey, boolean>;
  split: FundSplit;
  balances: { ops: number; team: number; reserve: number; total: number };
  /** `queued` — accruals waiting for a task, `tasks` — the open tasks' remainder, `count` — how many are open */
  expected: { queued: number; tasks: number; count: number };
  reserve_target: number;
  reserve_progress: number;
  big_expense: number;
  /** `refunds` — the expenses of the month returned */
  month: { in: number; out: number; in_year: number; refunds: number };
  last_reconciliation: FundReconciliation | null;
  recent_ops: FundOp[];
  open_tasks: FundTask[];
}

export interface FundOpsQuery {
  kind?: FundOpKind;
  category?: FundCategory;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}

export interface FundExpensesQuery {
  status?: FundExpenseStatus;
  category?: FundCategory;
  subcategory_id?: number;
  q?: string;
  hidden?: boolean;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}

export interface FundExpenseInput {
  title: string;
  category: FundCategory;
  subcategory_id?: number | null;
  description?: string | null;
  comment?: string | null;
  amount: number;
  expense_date: string;
  status?: "draft" | "planned" | "posted";
  media?: string[];
}

const BASE = "/api/admin/finance";

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** A delete request carries its idempotency key in the query string — there is no body. */
const del = <T>(path: string, key: string) => request<T>(`${path}${path.includes("?") ? "&" : "?"}idempotency_key=${encodeURIComponent(key)}`, { method: "DELETE" });

export const fund = {
  summary: () => request<FundSummary>(BASE),
  settings: () => request<FundSettings>(`${BASE}/settings`),
  setSettings: (changes: Partial<FundSettings>, key: string) =>
    patch<FundSettings>(`${BASE}/settings`, { ...changes, idempotency_key: key }),
  sources: () => request<{ items: FundSource[]; rules: FundSourceRule[] }>(`${BASE}/sources`),
  addSource: (title: string, key: string) => post<{ source: FundSource }>(`${BASE}/sources`, { title, idempotency_key: key }),
  patchSource: (id: number, changes: { title?: string; percent?: number; fixed_amount?: number }, key: string) =>
    patch<{ source: FundSource }>(`${BASE}/sources/${id}`, { ...changes, idempotency_key: key }),
  archiveSource: (id: number, key: string) => del<{ source: FundSource }>(`${BASE}/sources/${id}`, key),
  split: () => request<{ current: FundSplit; history: FundSplit[] }>(`${BASE}/split`),
  setSplit: (ops: number, team: number, reserve: number, note: string | null, key: string) =>
    post<{ current: FundSplit; history: FundSplit[] }>(`${BASE}/split`, { ops, team, reserve, note, idempotency_key: key }),
  tasks: (status?: FundTaskStatus | "open", limit?: number, offset?: number) =>
    request<{ items: FundTask[]; total: number; enabled: boolean }>(`${BASE}/tasks${query({ status, limit, offset })}`),
  task: (id: number) => request<FundTask>(`${BASE}/tasks/${id}`),
  createTask: (accrual_ids: number[] | null, comment: string | null, key: string) =>
    post<{ task: FundTask }>(`${BASE}/tasks`, { accrual_ids, comment, idempotency_key: key }),
  mergeTasks: (task_ids: number[], key: string) => post<{ task: FundTask }>(`${BASE}/tasks/merge`, { task_ids, idempotency_key: key }),
  pay: (id: number, amount: number, comment: string | null, key: string) =>
    post<{ task: FundTask; payment: FundPayment }>(`${BASE}/tasks/${id}/pay`, { amount, comment, idempotency_key: key }),
  annulTask: (id: number, reason: string, key: string) =>
    post<{ task: FundTask }>(`${BASE}/tasks/${id}/annul`, { reason, idempotency_key: key }),
  /** «Проверено: внесённое остаётся в фонде» — closes the check of a task (only for the `check` status) */
  checkTask: (id: number, key: string) => post<{ task: FundTask }>(`${BASE}/tasks/${id}/check`, { idempotency_key: key }),
  accruals: (q: { status?: FundAccrualStatus; kind?: string; task_id?: number } = {}) =>
    request<{ items: FundAccrual[]; total: number; enabled: boolean }>(`${BASE}/accruals${query({ ...q, limit: 200 })}`),
  addAccrual: (source_id: number, amount: number, comment: string | null, place: "queue" | "task", key: string) =>
    post<{ accrual: FundAccrual; task: FundTask | null }>(`${BASE}/accruals`, { source_id, amount, comment, place, idempotency_key: key }),
  voidAccrual: (id: number, reason: string, key: string) =>
    post<{ accrual: FundAccrual }>(`${BASE}/accruals/${id}/void`, { reason, idempotency_key: key }),
  adjustAccrual: (id: number, amount: number, reason: string, key: string) =>
    post<{ accrual: FundAccrual; task: FundTask | null }>(`${BASE}/accruals/${id}/adjust`, { amount, reason, idempotency_key: key }),
  ops: (q: FundOpsQuery = {}) =>
    request<{ items: FundOp[]; total: number; sums: { ops: number; team: number; reserve: number; total: number }; enabled: boolean }>(
      `${BASE}/ops${query({ kind: q.kind, category: q.category, from: q.from, to: q.to, limit: q.limit ?? 50, offset: q.offset ?? 0 })}`),
  correct: (op_id: number, delta: number, comment: string, key: string) =>
    post<{ op: FundOp }>(`${BASE}/ops/${op_id}/correct`, { delta, comment, idempotency_key: key }),
  expenses: (q: FundExpensesQuery = {}) =>
    request<{ items: FundExpense[]; total: number; sums: Record<string, { count: number; amount: number }>; enabled: boolean }>(
      `${BASE}/expenses${query({ status: q.status, category: q.category, subcategory_id: q.subcategory_id, q: q.q,
                                 hidden: q.hidden, from: q.from, to: q.to, limit: q.limit, offset: q.offset })}`),
  expense: (id: number) => request<FundExpense>(`${BASE}/expenses/${id}`),
  addExpense: (body: FundExpenseInput, key: string) => post<{ expense: FundExpense }>(`${BASE}/expenses`, { ...body, idempotency_key: key }),
  patchExpense: (id: number, changes: Partial<FundExpenseInput> & { hidden?: boolean }, key: string) =>
    patch<{ expense: FundExpense }>(`${BASE}/expenses/${id}`, { ...changes, idempotency_key: key }),
  postExpense: (id: number, key: string) => post<{ expense: FundExpense }>(`${BASE}/expenses/${id}/post`, { idempotency_key: key }),
  annulExpense: (id: number, reason: string, key: string) =>
    post<{ expense: FundExpense }>(`${BASE}/expenses/${id}/annul`, { reason, idempotency_key: key }),
  restoreExpense: (id: number, key: string) => post<{ expense: FundExpense }>(`${BASE}/expenses/${id}/restore`, { idempotency_key: key }),
  refundExpense: (id: number, amount: number, comment: string | null, key: string) =>
    post<{ expense: FundExpense }>(`${BASE}/expenses/${id}/refund`, { amount, comment, idempotency_key: key }),
  hideExpense: (id: number, hidden: boolean, key: string) =>
    post<{ expense: FundExpense }>(`${BASE}/expenses/${id}/hide`, { hidden, idempotency_key: key }),
  addExpensePhoto: (id: number, photo: Blob, key: string) =>
    upload<{ expense: FundExpense }>(`${BASE}/expenses/${id}/media?idempotency_key=${encodeURIComponent(key)}`, photo),
  removeExpensePhoto: (id: number, index: number, key: string) =>
    del<{ expense: FundExpense }>(`${BASE}/expenses/${id}/media/${index}`, key),
  subcategories: () => request<{ items: FundSubcategory[] }>(`${BASE}/subcategories`),
  addSubcategory: (category: FundCategory, title: string, key: string) =>
    post<{ subcategory: FundSubcategory }>(`${BASE}/subcategories`, { category, title, idempotency_key: key }),
  patchSubcategory: (id: number, title: string, key: string) =>
    patch<{ subcategory: FundSubcategory }>(`${BASE}/subcategories/${id}`, { title, idempotency_key: key }),
  archiveSubcategory: (id: number, key: string) => del<{ subcategory: FundSubcategory }>(`${BASE}/subcategories/${id}`, key),
  reconciliations: () => request<{ items: FundReconciliation[]; total: number; enabled: boolean }>(`${BASE}/reconciliations`),
  reconcile: (entered_amount: number, comment: string | null, key: string) =>
    post<{ reconciliation: FundReconciliation }>(`${BASE}/reconciliations`, { entered_amount, comment, idempotency_key: key }),
  audit: (q: { action?: string; entity?: string; limit?: number; offset?: number } = {}) =>
    request<{ items: FundAudit[]; total: number; enabled: boolean }>(`${BASE}/audit${query({ action: q.action, entity: q.entity, limit: q.limit ?? 50, offset: q.offset ?? 0 })}`),
  exportExcel: (kind: FundExportKind, from: string | null | undefined, to: string | null | undefined, key: string) =>
    post<{ ok: boolean }>(`${BASE}/export`, { kind, from, to, idempotency_key: key }),
};

// ---------------------------------------------------------------- аналитика (этап 5, 18.12): GET /analytics одним ответом.
// Контракт — backend/app/fund.py `analytics` и backend/tests/test_fund_analytics.py; числа честные:
// где делить не на что, сервер отдаёт null — экран показывает «—», а не ноль.

/** The row step the server picked: up to 92 days — by days, up to 3 years — by weeks, longer — by calendar months */
export type FundAnalyticsStep = "day" | "week" | "month";

export interface FundAnalyticsBalances { ops: number; team: number; reserve: number; total: number }

export interface FundAnalyticsStepPoint { from: string; to: string }

/** One line of inflow by source; collections and subscriptions get their own row each (with the entity's id). */
export interface FundAnalyticsSourceRow {
  source_id: number | null;
  kind: string;
  title: string;
  amount: number;
  /** whole percents of the period's inflow, summing to exactly 100; null — there was nothing to divide */
  share: number | null;
  collection_id?: number;
  subscription_id?: number;
}

export interface FundAnalyticsExpenseCategory { category: FundCategory; title: string; amount: number }

export interface FundAnalyticsExpenseSubcategory { category: FundCategory; subcategory: string; amount: number }

export interface FundAnalyticsSeriesPoint extends FundAnalyticsStepPoint { amount: number }

export interface FundAnalyticsDynamicsPoint extends FundAnalyticsStepPoint, FundAnalyticsBalances {}

export interface FundAnalytics {
  /** false — the module (or the whole system) is off and nothing else came: 200 with only this field */
  enabled: boolean;
  range?: FundAnalyticsStepPoint & { days: number; step: FundAnalyticsStep };
  balances?: { opening: FundAnalyticsBalances; closing: FundAnalyticsBalances; current: FundAnalyticsBalances };
  inflow?: {
    total: number;
    /** how many top-ups (fund_payments) made the period's inflow */
    count: number;
    by_source: FundAnalyticsSourceRow[];
    by_category: Record<FundCategory, number>;
    series: FundAnalyticsSeriesPoint[];
  };
  expenses?: {
    total: number;
    count: number;
    refunds: number;
    /** total minus refunds */
    net: number;
    /** drafts and planned with a date up to the period's end */
    planned: number;
    by_category: FundAnalyticsExpenseCategory[];
    /** top-15 by sum, no subcategory — «Прочее» */
    by_subcategory: FundAnalyticsExpenseSubcategory[];
    series: FundAnalyticsSeriesPoint[];
  };
  dynamics?: FundAnalyticsDynamicsPoint[];
  split?: {
    current: FundSplit;
    /** how the period's inflow really landed, whole percents; all three null — there was no inflow */
    actual: { ops: number | null; team: number | null; reserve: number | null } | null;
  };
  reserve?: {
    target: number;
    balance: number;
    /** whole percents of the target; null — no target set */
    progress: number | null;
    /** expenses minus refunds over the last 365 days per a month with expenses; null — less than a month of history */
    avg_monthly_expense: number | null;
  };
  subscriptions?: { id: number; title: string; amount: number }[];
  collections?: { id: number; title: string; amount: number }[];
  expected?: {
    tasks: number;
    queued: number;
    total: number;
    by_source: { kind: string; title: string; amount: number }[];
    /** promised by collections/subscriptions but not withheld by payouts yet */
    not_yet_withheld: { collections: number; subscriptions: number };
  };
  previous?: { inflow: number; expenses: number; refunds: number };
  reconciliation?: { last: FundReconciliation | null; count: number; diff: number | null };
  /** the sum of the period's correction lines (signed) */
  corrections?: number;
}

export const fundAnalytics = {
  get: (from: string, to: string) =>
    request<FundAnalytics>(`${BASE}/analytics${query({ date_from: from, date_to: to })}`),
};
