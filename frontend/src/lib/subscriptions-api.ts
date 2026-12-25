import { patch, post, request, upload } from "./api";

/** «Подписки» (11.12, ТЗ финансовой системы §14, этап 4 фонда): the calls live here, apart from `api`, so that
 * the screens (the owner's section, the delivery queue, the employee's block) stay lazy and the first load
 * does not grow — the same way as `lib/fund-api.ts`. Backend: backend/app/fund_subscriptions.py, the routes —
 * backend/app/api.py (`/api/admin/finance/subscriptions*`, `/api/admin/subscription-delivery*`, `/api/subscriptions*`).
 * The employee's answers never carry the fund's fields (no `fund_percent`, no `stats`, no versions, no history),
 * and the delivery queue carries no money at all — the server leaves them out, the types keep only what arrives. */

export type SubscriptionStatus = "active" | "paused" | "closed";
export type PayMethod = "payout" | "manual" | "units";
/** 25.12 (ТЗ «Пешеходы» №11): 'rub' — as before; 'units' — fixed in units; 'dynamic' — units from the ruble price by the person's rate */
export type PriceKind = "rub" | "units" | "dynamic";
export type RefundMode = "full" | "prorated";
export type DeliveryMode = "auto" | "manual";
export type SubProduct = "alice" | "plus";
export type MemberStatus = "invited" | "active" | "declined" | "disconnected";
export type PeriodStatus =
  | "awaiting_payment" | "unpaid" | "awaiting_activation" | "active" | "cancelled" | "completed";

/** The frozen terms of one version — what a person agrees to. */
export interface SubscriptionTerms {
  price: number;
  period_days: number;
  pay_payout: 0 | 1;
  pay_manual: 0 | 1;
  payment_note: string | null;
  /** the one-time manual-payment window of the first period, minutes; null — off */
  grace_minutes: number | null;
  /** the grace days when a payout did not cover the price */
  grace_days: number;
  /** 0 — no refund on cancel */
  refund_days: number;
  refund_mode: RefundMode;
  delivery: DeliveryMode;
  /** 25.12 (№11): the shop's price fields are frozen with the version, as the price itself */
  price_kind?: PriceKind;
  price_units?: number | null;
  market_price?: number | null;
}

/** What the owner's routes count: connections, working, waiting, paid and expected money. */
export interface SubStats {
  members: number;
  working: number;
  awaiting_payment: number;
  awaiting_activation: number;
  paid_total: number;
  expected: number;
}

/** One period of a connection; `paid`/`left` are counted on the server. `price` and `fund_percent` are frozen
 * at the moment of consent; the employee's answers come without `fund_percent`. */
export interface SubPeriod {
  id: number;
  member_id: number;
  n: number;
  status: PeriodStatus;
  starts_at: string;
  ends_at: string;
  price: number;
  fund_percent?: number;
  terms_version: number;
  pay_method: PayMethod;
  tx_id: number | null;
  paid_at: string | null;
  paid_by: PayMethod | null;
  /** 25.12 (№11): the shop purchase — the frozen units price, the rate, the formula, the market price and the balance after */
  units_price?: number | null;
  rate_snapshot?: number | null;
  formula?: string | null;
  balance_after?: number | null;
  grace_until: string | null;
  /** the employee's «Я оплатил» mark — a claim, not a payment */
  claimed_paid_at: string | null;
  activated_at: string | null;
  activated_by: number | null;
  refunded: number;
  closed_at: string | null;
  close_reason: string | null;
  created_at: string;
  updated_at: string;
  paid: number;
  left: number;
}

export interface SubMember {
  id: number;
  subscription_id: number;
  user_id: number;
  status: MemberStatus;
  auto_renew: 0 | 1;
  pay_method: PayMethod;
  invited_at: string | null;
  accepted_at: string | null;
  /** the one-time manual window is used up for this person+subscription pair — forever */
  window_used: 0 | 1;
  paused: 0 | 1;
  pause_reason: string | null;
  created_at: string;
  updated_at: string;
  name: string | null;
  /** `paused` when the connection is suspended, otherwise the status itself */
  display_status: MemberStatus | "paused";
  period: SubPeriod | null;
}

/** What both the owner and the employee get (the employee — without `fund_percent`, `stats`, `audience`). */
export interface SubscriptionBase {
  id: number;
  status: SubscriptionStatus;
  title: string;
  description: string | null;
  description_html: string | null;
  cover_kind: string | null;
  /** signed links (an hour each); fetched like any other call, not put in <img> */
  media: string[];
  price: number;
  currency: string;
  period_days: number;
  limit: number | null;
  self_subscribe: 0 | 1;
  auto_renew: 0 | 1;
  pay_payout: 0 | 1;
  pay_manual: 0 | 1;
  payment_note: string | null;
  grace_minutes: number | null;
  grace_days: number;
  refund_days: number;
  refund_mode: RefundMode;
  delivery: DeliveryMode;
  product: SubProduct | null;
  /** 25.12 (ТЗ «Пешеходы» №11): the shop — the price kind, the fixed units price, the market price, the visibility */
  price_kind: PriceKind;
  price_units: number | null;
  market_price: number | null;
  shop: 0 | 1;
  version: number;
  created_at: string;
  closed_at: string | null;
}

/** The owner's list item: everything, the audience ids, the signed media and the stats. */
export interface Subscription extends SubscriptionBase {
  fund_percent: number;
  network_id: number | null;
  audience: number[];
  created_by: number;
  updated_at: string;
  close_reason: string | null;
  stats: SubStats;
}

export interface SubscriptionCard extends Subscription {
  terms: SubscriptionTerms;
  versions: { version: number; created_at: string; created_by: number; terms: SubscriptionTerms }[];
  members: SubMember[];
  history: { id: number; subscription_id: number; text: string; created_by: number; created_at: string }[];
}

/** The employee's list item: their connection (`me`) or null while not connected. */
export type MySubscription = SubscriptionBase & { me: SubMember | null };

export interface MySubscriptionCard extends MySubscription {
  terms: SubscriptionTerms;
  /** the short rules, the same lines the bot sends */
  rules: string[];
  can: {
    subscribe: boolean; subscribe_why: string | null;
    accept: boolean; accept_why: string | null;
    cancel: boolean; cancel_why: string | null;
    mark_paid: boolean; mark_paid_why: string | null;
    auto_renew: boolean; auto_renew_why: string | null;
  };
}

/** The delivery queue: the person, the service, the period number and term — no money anywhere. */
export interface DeliveryItem {
  period_id: number;
  n: number;
  starts_at: string;
  ends_at: string;
  user_id: number;
  name: string | null;
  subscription_title: string;
}

/** The body of create/patch; the flags are sent as booleans (the server stores 0/1). */
export interface SubscriptionInput {
  title: string;
  description?: string | null;
  cover_file_id?: string | null;
  cover_kind?: string | null;
  price?: number;
  period_days?: number;
  limit?: number | null;
  self_subscribe?: boolean;
  auto_renew?: boolean;
  pay_payout?: boolean;
  pay_manual?: boolean;
  payment_note?: string | null;
  grace_minutes?: number | null;
  grace_days?: number;
  refund_days?: number;
  refund_mode?: RefundMode;
  delivery?: DeliveryMode;
  product?: SubProduct | null;
  /** 0–100, the owner only; null — the default of the «Подписки» source */
  fund_percent?: number | null;
  network_id?: number | null;
  audience?: number[] | null;
  /** 25.12 (ТЗ «Пешеходы» №11): the shop — the price kind, the fixed units price, the market price, the visibility */
  price_kind?: PriceKind;
  price_units?: number | null;
  market_price?: number | null;
  shop?: boolean;
}

function query(params: Record<string, string | number | boolean | undefined | null>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

const ADMIN = "/api/admin/finance/subscriptions";
/** A delete carries its idempotency key in the query string — there is no body. */
const del = <T,>(path: string, key: string) =>
  request<T>(`${path}${path.includes("?") ? "&" : "?"}idempotency_key=${encodeURIComponent(key)}`, { method: "DELETE" });

export const subs = {
  // ------------------------------------------------------------ владелец (право finance)
  list: (status?: SubscriptionStatus, q?: string) =>
    request<{ items: Subscription[]; total: number; enabled: boolean }>(`${ADMIN}${query({ status, q, limit: 200 })}`),
  card: (id: number) => request<SubscriptionCard>(`${ADMIN}/${id}`),
  create: (body: SubscriptionInput, key: string) => post<SubscriptionCard>(ADMIN, { ...body, idempotency_key: key }),
  /** change-of-terms fields lift the version server-side — the current periods keep their own */
  patch: (id: number, changes: Partial<SubscriptionInput>, key: string) =>
    patch<SubscriptionCard>(`${ADMIN}/${id}`, { ...changes, idempotency_key: key }),
  addPhoto: (id: number, photo: Blob, key: string) =>
    upload<SubscriptionCard>(`${ADMIN}/${id}/media?idempotency_key=${encodeURIComponent(key)}`, photo),
  removePhoto: (id: number, index: number, key: string) => del<SubscriptionCard>(`${ADMIN}/${id}/media/${index}`, key),
  pause: (id: number, key: string) => post<SubscriptionCard>(`${ADMIN}/${id}/pause`, { idempotency_key: key }),
  resume: (id: number, key: string) => post<SubscriptionCard>(`${ADMIN}/${id}/resume`, { idempotency_key: key }),
  /** closing cancels the live periods and refunds by their terms */
  close: (id: number, reason: string, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/${id}/close`, { reason, idempotency_key: key }),
  invite: (id: number, user_id: number, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/${id}/members`, { user_id, idempotency_key: key }),
  memberPause: (memberId: number, reason: string | null, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/members/${memberId}/pause`, { reason, idempotency_key: key }),
  memberResume: (memberId: number, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/members/${memberId}/resume`, { idempotency_key: key }),
  /** the live period is cancelled, the refund — by its terms when `refund` */
  disconnect: (memberId: number, reason: string, refund: boolean, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/members/${memberId}/disconnect`, { reason, refund, idempotency_key: key }),
  /** «Оплата получена» — the only thing that counts as a manual payment */
  confirmPayment: (periodId: number, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/periods/${periodId}/confirm-payment`, { idempotency_key: key }),
  /** a refund without cancelling: not more than paid minus refunded, a comment is required */
  refundPeriod: (periodId: number, amount: number, reason: string, key: string) =>
    post<SubscriptionCard>(`${ADMIN}/periods/${periodId}/refund`, { amount, reason, idempotency_key: key }),
  /** the owner may confirm the delivery from the card too (the right `subscription_delivery` decides on the server) */
  activatePeriod: (periodId: number, key: string) =>
    post<{ period: SubPeriod }>(`${ADMIN}/periods/${periodId}/activate`, { idempotency_key: key }),

  // ------------------------------------------------------------ выдача (право subscription_delivery)
  delivery: () => request<{ items: DeliveryItem[] }>("/api/admin/subscription-delivery"),
  /** the confirmation does not depend on the module's switch — the service is already paid for */
  activateFromQueue: (periodId: number, key: string) =>
    post<{ period: SubPeriod }>(`/api/admin/subscription-delivery/periods/${periodId}/activate`, { idempotency_key: key }),

  // ------------------------------------------------------------ сотрудник (своё)
  my: () => request<{ items: MySubscription[]; enabled: boolean }>("/api/subscriptions"),
  myCard: (id: number) => request<MySubscriptionCard>(`/api/subscriptions/${id}`),
  /** the consent: creates the connection and the first period; `pay_method` null — the subscription's first method */
  subscribe: (id: number, pay_method: PayMethod | null, version: number, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/${id}/subscribe`, { pay_method, version, idempotency_key: key }),
  acceptInvite: (memberId: number, pay_method: PayMethod | null, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/members/${memberId}/accept`, { pay_method, idempotency_key: key }),
  declineInvite: (memberId: number, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/members/${memberId}/decline`, { idempotency_key: key }),
  autoRenew: (memberId: number, on: boolean, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/members/${memberId}/auto-renew`, { on, idempotency_key: key }),
  /** «Я оплатил» — a claim only, the owner's confirmation stays the payment */
  markPaid: (periodId: number, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/periods/${periodId}/mark-paid`, { idempotency_key: key }),
  /** giving up the live period: the refund follows the period's own version */
  cancelPeriod: (periodId: number, key: string) =>
    post<MySubscriptionCard>(`/api/subscriptions/periods/${periodId}/cancel`, { idempotency_key: key }),
};
