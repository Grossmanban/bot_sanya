import { post, request } from "./api";

/** «Магазин» (25.12, ТЗ «Пешеходы» №11): the calls live here, apart from `api`, so the screens stay lazy —
 * the same way as `lib/subscriptions-api.ts`. A shop item is a subscription with price_kind 'units'/'dynamic'
 * and shop=1 (backend/app/shop.py; routes `/api/shop*`, `/api/admin/shop/accrual*`). Units depend on the
 * person's own rate — the server counts them, the client never recalculates. */

export type PriceKind = "rub" | "units" | "dynamic";

/** A catalog item with the price FOR this person (units by their rate, market price, economy). */
export interface ShopItem {
  id: number;
  title: string;
  description: string | null;
  description_html: string | null;
  cover_kind: string | null;
  media: string[];
  period_days: number;
  /** the internal ruble price — the basis of the units for 'dynamic' */
  price: number;
  price_kind: PriceKind;
  price_units: number | null;
  market_price: number | null;
  /** the units this person pays now (server-counted) */
  price_units_now: number | null;
  /** the rate used for the count (null for a fixed price) */
  rate_snapshot: number | null;
  /** "3600 ₽ ÷ 150 ₽ = 24 ед. (0,5 — вверх)" */
  formula: string | null;
  economy: number | null;
  pay_kind_title: string;
  regular_title: string;
  auto_renew: 0 | 1;
}

export interface ShopCatalog {
  items: ShopItem[];
  balance: number;
  enabled: boolean;
}

export interface ShopCard extends ShopItem {
  rules: string[];
  balance: number;
  me: { connected: boolean };
}

/** The person's balance, their accruals/corrections and their purchases with the price snapshots. */
export interface ShopMy {
  balance: number;
  accruals: {
    id: number; kind: "accrual" | "correction"; units: number;
    period_from: string | null; period_to: string | null;
    note: string | null; parent_id: number | null; created_at: string;
  }[];
  purchases: {
    period_id: number; title: string; n: number;
    status: string; starts_at: string; ends_at: string;
    units_price: number; rate_snapshot: number | null; formula: string | null;
    market_price: number | null; balance_after: number | null; created_at: string;
  }[];
}

/** One row of the owner's accrual history (corrections carry a parent and a sign). */
export interface ShopAccrualRow {
  id: number; user_id: number; name: string | null;
  kind: "accrual" | "correction";
  period_from: string | null; period_to: string | null;
  proposed_units: number | null; units: number;
  proof_media: string[]; note: string | null;
  parent_id: number | null; batch_id: number | null;
  created_by: number; created_at: string;
}

export interface ShopPreviewRow {
  user_id: number; name: string; network_id: number | null;
  proposed_units: number; balance: number;
}

const ADMIN = "/api/admin/shop";

export const shopApi = {
  // ------------------------------------------------------------ сотрудник
  catalog: () => request<ShopCatalog>("/api/shop"),
  card: (id: number) => request<ShopCard>(`/api/shop/${id}`),
  buy: (id: number, key: string) => post<ShopCard>(`/api/shop/${id}/buy`, { idempotency_key: key }),
  my: () => request<ShopMy>("/api/shop/my"),

  // ------------------------------------------------------------ начисления (право money)
  preview: (dateFrom: string, dateTo: string) =>
    request<{ date_from: string; date_to: string; items: ShopPreviewRow[] }>(
      `${ADMIN}/accrual/preview?date_from=${encodeURIComponent(dateFrom)}&date_to=${encodeURIComponent(dateTo)}`),
  accrue: (body: { date_from: string; date_to: string; items: { user_id: number; units: number }[];
                   proof_media: string[]; note: string | null }, key: string) =>
    post<{ batch_id: number }>(`${ADMIN}/accrual`, { ...body, idempotency_key: key }),
  correct: (accrualId: number, units: number, note: string | null, key: string) =>
    post<{ accrual: ShopAccrualRow }>(`${ADMIN}/accruals/${accrualId}/correct`, { units, note, idempotency_key: key }),
  history: () => request<{ items: ShopAccrualRow[]; total: number }>(`${ADMIN}/accruals?limit=200`),
};
