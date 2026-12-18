import { patch, post, request, upload, newKey } from "./api";

/** Клиент командных сборов (ТЗ 11.12 §13): вынесен в отдельный модуль, чтобы основной кусок приложения
 * не рос — экраны сборов подключаются лениво. Бэкенд: `backend/app/fund_collections.py`. */

export type CollectionStatus = "open" | "paused" | "closed" | "cancelled";
export type CollectionMode = "voluntary" | "paid_event";
export type CollectionKind = "target" | "fixed" | "free";
export type ParticipantStatus = "invited" | "requested" | "joined" | "declined" | "left" | "removed";
export type CollectionCategory = "ops" | "team" | "reserve";

export interface CollectionLink {
  title: string;
  url: string;
}

export interface CollectionTotals {
  confirmed: number;
  received: number;
  expected: number;
  refunds: number;
  free_count: number;
  progress: number | null;
}

export interface CollectionParticipant {
  id: number;
  collection_id: number;
  user_id: number;
  status: ParticipantStatus;
  terms_id: number | null;
  amount: number | null;
  tx_id: number | null;
  consent_at: string | null;
  decided_by: number | null;
  decided_at: string | null;
  reason: string | null;
  created_at: string;
  updated_at: string;
  name: string;
  promised: number;
  paid: number;
  left: number;
  refunded: number;
  terms_version: number | null;
}

export interface CollectionBase {
  id: number;
  status: CollectionStatus;
  title: string;
  description: string | null;
  description_html: string | null;
  cover_kind: "photo" | "video" | null;
  mode: CollectionMode;
  kind: CollectionKind;
  goal: number | null;
  amount: number | null;
  recommended: number;
  allow_more: number;
  min_amount: number | null;
  max_amount: number | null;
  limit: number | null;
  deadline_at: string | null;
  free_cancel_until: string | null;
  late_cancel: number;
  late_refund: number;
  cancel_refund: number;
  approval: number;
  anonymous: number;
  show_participants: number;
  version: number;
  created_at: string;
  closed_at: string | null;
  links: CollectionLink[];
  media: string[];
  organizer_name: string | null;
  totals: CollectionTotals;
}

export interface CollectionListItem extends CollectionBase {
  cover_file_id: string | null;
  network_id: number | null;
  audience: number[] | null;
  organizer_id: number | null;
  category: CollectionCategory | null;
  created_by: number;
  updated_at: string;
  close_reason: string | null;
}

export interface CollectionVersion {
  version: number;
  created_at: string;
  created_by: number;
  terms: Record<string, unknown>;
}

export interface CollectionHistoryItem {
  id: number;
  collection_id: number;
  text: string;
  created_by: number;
  created_at: string;
}

export interface CollectionOwnerCard extends CollectionListItem {
  terms: Record<string, unknown>;
  versions: CollectionVersion[];
  participants: CollectionParticipant[];
  history: CollectionHistoryItem[];
}

export interface CollectionMyItem extends CollectionBase {
  participants_count: number;
  me: CollectionParticipant | null;
}

export interface CollectionCan {
  join: boolean;
  join_why: string | null;
  leave: boolean;
  leave_why: string | null;
  decline: boolean;
  decline_why: string | null;
}

export interface CollectionMyCard extends CollectionMyItem {
  terms: Record<string, unknown>;
  terms_version: number;
  rules: string[];
  can: CollectionCan;
  participants?: CollectionParticipant[];
}

export interface CollectionPayload {
  title: string;
  mode: CollectionMode;
  kind: CollectionKind;
  description?: string | null;
  cover_file_id?: string | null;
  cover_kind?: "photo" | "video" | null;
  links?: CollectionLink[] | null;
  network_id?: number | null;
  audience?: number[] | null;
  organizer_id?: number | null;
  goal?: number | null;
  amount?: number | null;
  recommended?: boolean;
  allow_more?: boolean;
  min_amount?: number | null;
  max_amount?: number | null;
  limit?: number | null;
  approval?: boolean;
  anonymous?: boolean;
  show_participants?: boolean;
  deadline_at?: string | null;
  free_cancel_until?: string | null;
  late_cancel?: boolean;
  late_refund?: boolean;
  cancel_refund?: boolean;
  category?: CollectionCategory | null;
}

const ADMIN = "/api/admin/finance/collections";
const enc = encodeURIComponent;

export const collectionsApi = {
  // ------------------------------------------------------------ владелец
  list: (params: { status?: string; q?: string; limit?: number; offset?: number } = {}) => {
    const qs = new URLSearchParams();
    if (params.status) qs.set("status", params.status);
    if (params.q) qs.set("q", params.q);
    if (params.limit) qs.set("limit", String(params.limit));
    if (params.offset) qs.set("offset", String(params.offset));
    const tail = qs.toString();
    return request<{ items: CollectionListItem[]; total: number; enabled: boolean }>(
      `${ADMIN}${tail ? `?${tail}` : ""}`,
    );
  },
  get: (id: number) => request<CollectionOwnerCard>(`${ADMIN}/${id}`),
  create: (body: CollectionPayload, key = newKey()) =>
    post<CollectionOwnerCard>(ADMIN, { ...body, idempotency_key: key }),
  patch: (id: number, body: Partial<CollectionPayload>, key = newKey()) =>
    patch<CollectionOwnerCard>(`${ADMIN}/${id}`, { ...body, idempotency_key: key }),
  setStatus: (id: number, action: "pause" | "resume", key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/${action}`, { idempotency_key: key }),
  close: (id: number, comment: string | null, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/close`, { comment, idempotency_key: key }),
  annul: (id: number, reason: string, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/annul`, { reason, idempotency_key: key }),
  invite: (id: number, user_id: number, amount: number | null, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/participants`, { user_id, amount, idempotency_key: key }),
  approve: (id: number, pid: number, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/participants/${pid}/approve`, { idempotency_key: key }),
  decline: (id: number, pid: number, reason: string | null, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/participants/${pid}/decline`, { reason, idempotency_key: key }),
  remove: (id: number, pid: number, reason: string, refund: boolean, key = newKey()) =>
    post<CollectionOwnerCard>(`${ADMIN}/${id}/participants/${pid}/remove`, { reason, refund, idempotency_key: key }),
  uploadMedia: (id: number, blob: Blob, key = newKey()) =>
    upload<CollectionOwnerCard>(`${ADMIN}/${id}/media?idempotency_key=${enc(key)}`, blob),
  deleteMedia: (id: number, index: number) =>
    request<CollectionOwnerCard>(`${ADMIN}/${id}/media/${index}`, { method: "DELETE" }),

  // ------------------------------------------------------------ сотрудник
  myList: () => request<{ items: CollectionMyItem[]; enabled: boolean }>("/api/collections"),
  myCard: (id: number) => request<CollectionMyCard>(`/api/collections/${id}`),
  myJoin: (id: number, amount: number | null, version: number, key = newKey()) =>
    post<CollectionMyCard>(`/api/collections/${id}/join`, { amount, version, idempotency_key: key }),
  myLeave: (id: number, key = newKey()) =>
    post<CollectionMyCard>(`/api/collections/${id}/leave`, { idempotency_key: key }),
  myDecline: (id: number, key = newKey()) =>
    post<CollectionMyCard>(`/api/collections/${id}/decline`, { idempotency_key: key }),
};
