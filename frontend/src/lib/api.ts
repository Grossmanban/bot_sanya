import { initData } from "./telegram";

export type ShiftStatus =
  | "active"
  | "restored"
  | "cancelled"
  | "finally_cancelled"
  | "awaiting_approval"
  | "rejected_by_admin"
  | "pre_declared_off";

export interface User {
  id: number;
  telegram_id: number;
  first_name: string;
  last_name: string;
  /** 19.11: «Фамилия Имя О.» — the admin display style, composed on the server */
  name: string;
  /** 08.12: «Имя Ф.» — the employee-facing display, composed on the server */
  short_name: string;
  username: string | null;
  status: "pending" | "approved" | "rejected";
  /** effective role: owners come from the server config (ADMIN_IDS) */
  role: Role;
  work_status: "working" | "not_working";
  account_state: "active" | "paused" | "blocked";
  /** 19.11: a hidden blocked member — tucked under «Скрытые» in «Команда», out of every other list */
  hidden?: boolean;
  state_reason: string | null;
  network_id: number | null;
  /** network name (team listing) */
  network?: string | null;
  is_owner?: boolean;
  /** pending with an open questionnaire: decided in «Онбординг» (team listing) */
  candidate?: boolean;
  /** ТЗ 28.10 §7 (team listing): the profile's and the payment details' review state; 10.12 — the contacts for calls too */
  profile_state?: { profile: { status: ProfileStatus; reason: string | null }; payment: { status: ProfileStatus; reason: string | null };
    contacts?: { status: ProfileStatus; reason: string | null } };
  /** ТЗ 28.10 §3 (team listing): «Обучение» granted by an admin, and how many candidates are assigned */
  training?: { granted: boolean; assigned: number };
  created_at?: string;
  notify_reminders?: boolean;
  /** since when the current work status is on, and how many days that is */
  work_status_at?: string | null;
  status_days?: number | null;
  /** personal norm of work days a week; null — the common norm, 0 — no norm */
  min_weekly_shifts?: number | null;
  /** owners only: personal rate (null — the network's or the common) and «не применять налог на лень» */
  personal_rate?: number | null;
  lazy_exempt?: boolean;
  /** 19.11: «без штрафов» — the automatic fines don't apply to this person (manual ones still do) */
  fines_exempt?: boolean;
  /** 01.12: «не требовать график» — the marking system leaves this person alone (no «День», reminders, fines) */
  schedule_exempt?: boolean;
  /** 09.12: «не показывать в распределении» — человек вне «Смены → Распределение» у всех, включая себя */
  assign_exempt?: boolean;
  /** 09.12: «не учитывать в рейтинге» — человек вне рейтинга LADDER и снапшотов мест */
  rating_exempt?: boolean;
  /** 10.12: «не включать в аналитику» — человек вне списка людей, командных итогов и экспорта аналитики */
  analytics_exempt?: boolean;
  /** 12.12: «не учитывать в выплатах» — человек вообще не появляется в мастере выплат; долги и история остаются */
  payout_exempt?: boolean;
  /** 11.12: «показывать объём прошлых дней» — в «Графике» виден факт прошлых дней против лимита («430 из 400») */
  limits_history?: boolean;
  /** owners only («Команда», 18.11): the accumulated «налог на лень» pool, pieces */
  lazy_pool?: number;
  /** owners only: a trainer's or an instructor's own rate per piece of their people (null — the ladder / common) */
  personal_commission?: number | null;
  /** ТЗ 27.10 §22: the instructor this person works under (null — directly under the trainer) */
  instructor_id?: number | null;
  /** 30.11: the personal grants from «Команда» — the capabilities granted to this person, acting on the whole team */
  grants?: Capability[];
  /** 01.12 LADDER: career status and the total LP balance (protected/bonus split is computed from the status) */
  ladder_status?: LadderStatus;
  lp_total?: number;
}

export type Role = "owner" | "admin" | "trainer" | "instructor" | "employee";

export const ROLE_TITLES: Record<Role, string> = {
  owner: "Владелец",
  admin: "Администратор",
  trainer: "Тренер",
  instructor: "Инструктор",
  employee: "Сотрудник",
};

/** see backend/app/permissions.py */
export type Capability =
  | "money" | "block" | "roles" | "global_actual" | "networks" | "fine_direct" | "approve_fines" | "fine_request"
  | "bonus" | "pause" | "review" | "schedule" | "broadcast_all" | "broadcast_network" | "settings" | "points"
  | "registrations" | "candidates_view" | "training_assign" | "training_waves" | "training_confirm"
  | "export" | "raspred" | "all_people" | "forgive_fines" | "invites" | "access_log" | "groups"
  | "products" | "alice" | "profiles" | "contacts" | "remind_profiles" | "manuals" | "grants" | "work_status" | "assign_points"
  | "delete_accounts" | "ladder" | "lp" | "achievements" | "achievement_confirm" | "lp_manage" | "analytics"
  | "duels" | "duels_all"
  /** 25.12 (ТЗ «Пешеходы» №10): «Замеры работы» — скриншоты промежуточных результатов; тренер/инструктор —
   * свои люди, личный тумблер открывает всю команду */
  | "work_checks"
  /** 11.12: «Фонд» — the owner's closed finance section; nobody else holds it, it is not granted. The delivery of
   * subscription services (owners, admins and the people granted «Выдача подписок») — the queue has no money in it */
  | "finance" | "subscription_delivery";

/** ТЗ 27.10 §28: «Работа» — products a person has access to */
export type Product = "alice" | "plus";
export const PRODUCT_TITLES: Record<Product, string> = { alice: "Яндекс Алиса", plus: "Яндекс Плюс" };
/** The screen's own header: «Алиса» as it always was, «Яндекс Плюс» in full */
export const PRODUCT_SHORT: Record<Product, string> = { alice: "Алиса", plus: "Яндекс Плюс" };

export type AliceStatus = "in_progress" | "sending" | "send_failed" | "moderation" | "rejected" | "accepted" | "paid" | "abandoned" | "yandex_rejected" | "deleted";

export interface AliceStage {
  stage: number;
  title: string;
  hint: string;
  fixed_at: string | null;
  photo_url: string | null;
}

/** ТЗ 27.10 §31: one execution; step 0 — the QR on screen, 1..N — the photo stage, last_step — ready to finish
 * («Алиса»: three photos, last_step 4; «Яндекс Плюс»: one photo, last_step 2) */
export interface AliceTask {
  id: number;
  product?: Product;
  product_title?: string;
  last_step?: number;
  /** ТЗ 28.10 §18, §21: «Алиса #152» and the QR as «QR 5» when it has no own number */
  title?: string;
  qr_label?: string;
  number: string;
  status: AliceStatus;
  status_title: string;
  step: number;
  query: string | null;
  qr_number: string | null;
  qr_url: string | null;
  started_at: string;
  scanned_at: string | null;
  completed_at: string | null;
  stages: AliceStage[];
  send_error: string | null;
  reject_reason: string | null;
  moderated_at: string | null;
  paid_at: string | null;
  // staff only
  user_id?: number;
  name?: string;
  username?: string | null;
  telegram_id?: number;
  qr_id?: number;
  duplicates?: number[];
  moderated_by?: string | null;
  payout_id?: number | null;
  message_link?: string | null;
}

export interface AliceCounts {
  completed: number;
  moderation: number;
  rejected: number;
  accepted: number;
  paid: number;
  yandex_rejected?: number;
}

export interface AliceStats {
  today: AliceCounts;
  week: AliceCounts;
  period: AliceCounts | null;
  all: AliceCounts;
}

export interface AliceQr {
  id: number;
  product?: Product;
  number: string | null;
  created_at: string;
  archived_at: string | null;
  image_url: string;
  people: { user_id: number; name: string; since: string }[];
  used: { submitted: number; accepted: number; paid: number; rejected: number };
}

/** ТЗ 27.10 §43: the grid by QR codes for Yandex's report */
export interface AliceReconcile {
  rate: number;
  rows: { qr_id: number; number: string | null; accepted: number; paid: number; waiting: number; confirmed: number | null;
    amount: number; left: number; yandex_rejected: number; people: { user_id: number; name: string }[] }[];
  /** §24: the person's open fines, deductions and bonuses are taken by this payout too (one debt) */
  pay: { user_id: number; name: string; count: number; amount: number; task_ids: number[]; fines: number; deductions: number;
    bonuses: number; total: number; carried_debt: number }[];
  rejected: number[];
  total: number;
}

export type GroupKind = "pre" | "main";
export type GroupMember = "member" | "out" | "unknown" | null;

/** ТЗ 27.10 §26–27: a person's place by confirmed work days and what Telegram says about membership */
export interface GroupRow {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  days: number;
  first_day: string | null;
  expected: GroupKind | "both" | null;
  member: Record<GroupKind, GroupMember>;
  checked_at: string | null;
  invites: Record<GroupKind, { created_at: string; used_at: string | null; expires_at: string; revoked: boolean; auto: boolean } | null>;
  issues: string[];
  action: GroupAction | null;
  action_label: string | null;
  // ТЗ 28.10 §15
  required: GroupKind[];
  mode: "pre" | "main" | "both" | null;
  mode_title: string;
  not_newbie: boolean;
  blocked: boolean;
  who: "employee" | "candidate" | "trainee" | "blocked";
  problems: { text: string; actions: GroupAction[] }[];
}

export type GroupAction = "invite_pre" | "invite_main" | "remove_main" | "remove_pre" | "allow_both" | "not_newbie" | "check";

export interface GroupsBoard {
  threshold: number;
  groups: Record<GroupKind, { title: string; chat_id: number } | null>;
  rights: Partial<Record<GroupKind, { ok: boolean; admin: boolean; invite: boolean; remove: boolean; error: string | null }>>;
  bot: boolean;
  items: GroupRow[];
  actions?: Record<GroupAction, string>;
}

/** ТЗ 27.10 §6: an owner's invitation link */
export interface Invite {
  id: number;
  kind: "ref" | "owner";
  url: string | null;
  label: string | null;
  max_uses: number | null;
  uses: number;
  ttl_minutes: number;
  expires_at: string;
  created_at: string;
  revoked_at: string | null;
  state: "active" | "expired" | "revoked" | "used_up";
  people: { telegram_id: number; used_at: string; user_id: number | null; name: string | null; status: string | null }[];
}

/** ТЗ 27.10 §5: a stranger knocked without a live link */
export interface AccessAttempt {
  id: number;
  telegram_id: number;
  kind: "no_link" | "bad_link" | "app_no_link";
  param: string;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  first_at: string;
  last_at: string;
  count: number;
  known: boolean;
  /** ТЗ 30.10 §3: where the person stands now */
  access: "none" | "invited" | "applied" | "member" | "rejected" | "blocked";
  restored_at: string | null;
  restored_by: number | null;
  restored_by_name: string | null;
  restore_result: "granted" | "sent" | "not_delivered" | null;
}

/** 30.11: any personal grant from «Команда» opens the admin tab even for a plain employee */
export const isStaff = (u: User) =>
  (u.role !== "employee" || (u.grants?.length ?? 0) > 0) && u.account_state !== "blocked";

/** 30.11: the catalog of grantable rights (GET /api/admin/grants-catalog) — the server owns titles and groups */
export interface GrantCatalogItem {
  capability: Capability;
  title: string;
  hint: string;
  group: string;
  danger: boolean;
  implies: Capability[];
}
export interface GrantCatalog { groups: string[]; items: GrantCatalogItem[] }

export interface Pricing {
  base_rate: number;
  lazy_rate: number;
  lazy_threshold: number;
  /** a trainee: shifts are training ones, not paid */
  training?: boolean;
  /** 19.11: the setting «Запретить самостоятельно выбирать точку» binds this person — the shift form has no
   * point picker and books the day without a point (the manager assigns it) */
  point_locked?: boolean;
}

export interface Me {
  registered: boolean;
  /** a stranger (ТЗ 27.10 §5): how they may come in — by an employee's link, by an owner's invitation, or not at all */
  entry?: "ref" | "owner" | null;
  /** they came with a link that expired or was revoked */
  stale_link?: boolean;
  user?: User;
  pricing?: Pricing;
  bot_username?: string | null;
  role_title?: string;
  capabilities?: Capability[];
  network?: string | null;
  events?: number;
  /** 10.12: the duels of this person — the «События» tab holds both halves */
  duels?: number;
  /** 11.12: the polls delivered to this person — the third half of the «События» tab */
  polls?: number;
  /** a candidate (status pending): their questionnaire — none yet / returned to the reserve, or where it stands.
   * 18.12 (ТЗ онбординга §8): `form` — the questionnaire's values («Обновить анкету» opens with them), `editable` —
   * while the application is new or scheduled, `updated_at` — when the candidate last saved it */
  application?: { status: ApplicationStatus; priority: boolean; training: { training_date: string | null;
    training_time: string | null; training_location: string | null;
    /** 18.12 (ТЗ онбординга §5): the candidate confirmed the record — with the button or by the answer «Я могу» */
    training_confirmed_at?: string | null };
    form?: ApplicationForm | null; editable?: boolean; updated_at?: string | null; updated?: boolean; id?: number;
    /** 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire; whose refusal closed it */
    refresh?: RefreshInfo | null; reject_side?: "staff" | "candidate" | null } | null;
  /** 18.12: the list the questionnaire's «Предыдущий опыт работы» offers (the owner edits it in «Настройки») */
  experience_directions?: string[];
  /** a trainee: the internship's progress */
  internship?: StageProgress | null;
  /** ТЗ 27.10 §28: products in «Работа» */
  products?: Product[];
  /** 18.11: whether «Алиса»/«Яндекс Плюс» are on at all (false — every product section is hidden) */
  products_enabled?: boolean;
  /** 01.12 LADDER: the career system is on (owner enables it in «Настройки») */
  ladder_enabled?: boolean;
  /** 09.12/19.12: the owner's New Year theme — festive palette, garland and heroes in every section */
  festive_theme?: boolean;
  /** 19.12: snow over the screens — its own switch, independent of the theme */
  snow_enabled?: boolean;
  header_image_url?: string | null;
  /** ТЗ «Яндекс Плюс» §11: products this person may tie goals and events to (owner, admins — all; others — their own) */
  manageable_products?: Product[];
  /** ТЗ 28.10 §3: «Обучение» — the trainer of a candidate or a grant */
  training?: boolean;
  /** ТЗ 28.10 §12: how many manuals are given to this person */
  manuals?: number;
  /** ТЗ 28.10 §10: the button to another bot, when created and active */
  global_link?: { title: string; url: string } | null;
  /** ТЗ 29.10 §7: the label above the role in the header; null — hidden */
  header?: string | null;
}

export type HeaderTitleState = { header: { text: string; visible: boolean; default: boolean }; fallback: string; image_url?: string | null };

export type ApplicationStatus = "new" | "scheduled" | "internship" | "done" | "rejected" | "returned";

/** 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire — pending (waiting for the answer),
 * overdue (the time limit passed), done (the candidate saved it), declined (refused the onboarding). The times are
 * ISO strings, `*_text` — as the screen shows them, `wait` / `overdue_wait` — how long since.
 * 25.12 (ТЗ «Пешеходы» №3, №8): `delivered` — what Telegram said about the last send (1/0, null — not attempted);
 * `remind_count` — how many reminders went; `history` — the past cycles, one row per request. */
export interface RefreshCycle {
  sent_at: string; sent_text: string;
  delivered: 0 | 1 | null;
  reminded_at: string | null; remind_count: number;
  overdue_at: string | null;
  outcome: "refreshed" | "declined";
  closed_at: string | null; refreshed_text: string | null;
}

export interface RefreshInfo {
  state: "pending" | "overdue" | "done" | "declined";
  sent_at: string; sent_text: string; hours: number; wait: string;
  delivered: 0 | 1 | null;
  reminded: boolean; reminded_at: string | null; remind_count: number;
  overdue_at: string | null; overdue_text: string | null; overdue_hours: number | null; overdue_wait: string | null;
  refreshed_at: string | null; refreshed_text: string | null;
  history: RefreshCycle[];
}

export type RefreshCounts = { pool: number; pending: number; overdue: number; done: number; declined: number;
  undelivered: number };

/** 18.12 (ТЗ онбординга §7): «Предыдущий опыт работы» — не работал / без общения с людьми / с людьми / оба */
export type ExperienceKind = "none" | "no_people" | "people" | "both";

export interface StageProgress {
  stage: 1 | 2;
  units: number;
  /** 18.11 (stage 1): how much of the goal is paid by the payouts already; `fact` — the approved pieces */
  paid?: number;
  fact?: number;
  pending: number;
  target: number;
  review: boolean;
  finished?: boolean;
}

export interface ApplicationForm {
  full_name: string;
  age: number;
  metro: string;
  min_days: number;
  training_days: number[];
  communication: number;
  truthful: boolean;
  consent: boolean;
  /** 19.11: «приоритетная анкета» — the candidate's own mark with the responsibility warning */
  priority: boolean;
  /** 18.12: «Предыдущий опыт работы» — the sphere follows «без общения», the directions follow «с людьми»;
   * absent/null — the block was never filled (a questionnaire from before the update) */
  exp_kind?: ExperienceKind | null;
  exp_sphere?: string | null;
  exp_people?: string[];
  exp_duration?: string | null;
}

/** 18.12 (ТЗ онбординга §6): the candidate's rating, 0–100 — counted when a list is shown, stored nowhere; the
 *  parts say where the points come from («Опыт с людьми +25», «Продажи +10», «7 дней +25», «Ждёт 6 дней +15»). */
export interface RatingPart {
  key: "experience" | "sales" | "communication" | "days" | "waiting";
  title: string;
  points: number;
}

export interface Rating {
  score: number;
  /** how many hours the person has been waiting in the onboarding (0 — not waiting) */
  hours: number;
  parts: RatingPart[];
}

/** The onboarding card (the customer's module 3). */
export interface Application {
  id: number;
  status: ApplicationStatus;
  full_name: string;
  age: number;
  metro: string;
  min_days: number;
  communication: number;
  training_days: number[];
  created_at: string;
  /** 18.12: «Предыдущий опыт работы» — as stored and in plain words (`experience`); null — never filled */
  exp_kind?: ExperienceKind | null;
  exp_sphere?: string | null;
  exp_people?: string[];
  exp_duration?: string | null;
  experience?: string | null;
  /** 18.12 (ТЗ онбординга §6): the rating with its explanation */
  rating?: Rating;
  /** 18.12: when the candidate last saved the questionnaire (equal to created_at until then) */
  updated_at?: string | null;
  /** 18.12 (ТЗ онбординга §8–9): the request to actualize the questionnaire (null — was not asked) and, on a
   * refused one, who refused: staff (the account is blocked) or the candidate themselves (it is not) */
  refresh?: RefreshInfo | null;
  reject_side?: "staff" | "candidate" | null;
  reject_reason: string | null;
  decided_at: string | null;
  training_date: string | null;
  training_time: string | null;
  training_location: string | null;
  training_confirmed_at: string | null;
  contact_manager: string | null;
  contacted_at: string | null;
  contact_answer: "wrote" | "cant_write" | null;
  contact_answer_at: string | null;
  stage1_counted: number | null;
  stage1_at: string | null;
  stage2_counted: number | null;
  stage2_at: string | null;
  /** 25.12 (ТЗ «Пешеходы» №3): the archive instead of deletion — who and why; null — not archived */
  archived_at?: string | null;
  archived_by?: number | null;
  archive_reason?: string | null;
  user_id: number;
  telegram_id: number;
  username: string | null;
  referrer: string | null;
  /** to open the referrer's Telegram profile */
  referrer_tg: { telegram_id: number; username: string | null } | null;
  trainer: { id: number; name: string; username: string | null } | null;
  earlier: number;
  progress: StageProgress | null;
  /** 19.11: «приоритетное обучение» — the candidate's own mark or the staff's switch */
  priority?: boolean;
  /** 19.11: hidden from «Завершённые» — the card sits under «Скрытые» until brought back */
  hidden?: boolean;
  /** 19.11: how long the questionnaire has been waiting in «Ожидают рассмотрения» (the server's MSK clock) */
  waiting?: { hours: number; text: string } | null;
  avatar_url: string;
  // ТЗ 28.10 §2–§6
  trainer_tg?: { telegram_id: number; username: string | null } | null;
  referrer_id?: number | null;
  stage?: TrainingStage;
  stage_title?: string;
  cancellations?: { at: string; kind: "cancel" | "no_show"; reason: string | null; initiator: string | null; role: string | null; legacy: boolean;
    trainer?: string | null; training_date?: string | null; training_time?: string | null }[];
  cancel_count?: number;
  cancel_limit?: number;
  cancel_warning?: boolean;
  requests?: TrainingRequest[];
  version?: number;
  trainer_confirmed_at?: string | null;
  training_started_at?: string | null;
  finish_requested_at?: string | null;
  trainer_assigned_at?: string | null;
  contact_timer_at?: string | null;
  messages?: { kind: string; sent_at: string; delivered: number }[];
  pre_invited_at?: string | null;
  team_invited_at?: string | null;
  // ТЗ 30.10
  /** §7: «30.10.2026 в 03:47 МСК» — when the candidate sent the questionnaire */
  submitted_text?: string | null;
  /** §4: the agreement of the date; green only for «agreed» */
  agreement?: Agreement | null;
  agreement_title?: string | null;
  agreement_rank?: number | null;
  attempt?: number;
  /** §5: every attempt of training with its history */
  attempts?: TrainingAttempt[];
  /** 18.12 (ТЗ онбординга §5): the dates the candidate was invited on and how they answered */
  invitations?: { wave_id: number; date: string; time: string | null; location: string | null; status: Invitation["status"];
    answer_title: string | null; overdue: boolean; changes: number; late_answer: WaveAnswer | null; wave_status: WaveStatus }[];
  /** 18.12 (ТЗ онбординга, этап 8): where the person stands — the network, the instructor and the one who manages
   *  them (the instructor, or — without one — the trainer of the network); null — not in any network yet */
  network_id?: number | null;
  network?: string | null;
  instructor?: string | null;
  manager?: string | null;
  /** 18.12 (аудит): «Руководитель» opens the Telegram profile like the inviter and the trainer */
  manager_tg?: { telegram_id: number; username: string | null } | null;
}

/** 18.12 (ТЗ онбординга, этап 8): where to put the person on «Выдать доступ» and «Принять в команду» — the network
 *  and the instructor of that network; null — leave as is (the network alone is «directly under the trainer») */
export type Placement = { network_id: number | null; instructor_id: number | null };

/** 18.12 (ТЗ онбординга, этап 8): a network as the placement window needs it — whom to put under */
export interface PlacementNetwork {
  id: number;
  name: string;
  trainer: { id: number; name: string } | null;
  instructors: { id: number; name: string }[];
}

/** 18.12 (ТЗ онбординга §15): one line of the candidate's unified history; `by` — who did it (null — the system) */
export interface CandidateHistoryItem {
  at: string;
  kind: string;
  title: string;
  text: string | null;
  by: string | null;
}

export type Agreement = "agreed" | "candidate_confirmed" | "waiting_candidate" | "no_date" | "cancelled";

export interface TrainingAttempt {
  n: number;
  status: "cancelled" | "active";
  status_title: string;
  trainer: string | null;
  training_date: string | null;
  training_time: string | null;
  training_location: string | null;
  candidate_confirmed_at: string | null;
  trainer_confirmed_at: string | null;
  attempt_started_at: string | null;
  training_started_at: string | null;
  reason: string | null;
  initiator: string | null;
  role: string | null;
  legacy: boolean;
  cancelled_at: string | null;
  events: { at: string; title: string }[];
}

export type TrainingStage = "new" | "cancelled" | "trainer" | "new_date" | "confirm" | "agreed" | "started" | "internship" | "finish_review"
  | "done" | "rejected" | "returned";
export type TrainingRequestKind = "start" | "refuse" | "cancel" | "change" | "internship";

/** ТЗ 28.10 §3–§4: a trainer's (or a candidate's) request that waits for an admin — «Ожидает согласования». */
export interface TrainingRequest {
  id: number;
  application_id: number;
  kind: TrainingRequestKind;
  title: string;
  status: "pending" | "approved" | "rejected" | "stale";
  reason: string | null;
  created_at: string;
  initiator: string | null;
  initiator_role: "trainer" | "candidate";
  initiator_tg: { telegram_id: number; username: string | null } | null;
  candidate: string | null;
  /** 19.11: the candidate's questionnaire is priority (⭐ on the request card) */
  priority?: boolean;
  payload: { date?: string; time?: string; location?: string; trainer_id?: number; note?: string };
  old: { training_date?: string | null; training_time?: string | null; training_location?: string | null; trainer_id?: number | null };
  new_trainer: string | null;
  decision_reason: string | null;
}

/** 18.12 (ТЗ онбординга §4): «Обучающие на дату» — who can be marked ready for the date, each one's load on it
 * (the training already assigned) and the recommended number of candidates; and who is already assigned. */
export interface TrainingDay {
  date: string;
  trainers: { id: number; name: string; username: string | null; telegram_id: number; role: Role; ready: boolean;
    recommended: number; current: number }[];
  assigned: { id: number; full_name: string; time: string | null; location: string | null; trainer_id: number | null;
    trainer_name: string | null; confirmed: boolean }[];
  /** how many candidates are assigned on the date and how many the marked trainers are recommended in total */
  current: number;
  recommended: number;
}

/** 18.12 (ТЗ онбординга §5): the candidate's answer to an invitation; null — no answer yet */
export type WaveAnswer = "can" | "cannot";

/** One invitation of a wave: the candidate, the answer with its exact time (and how soon it came after the message),
 * the changes, the reminder, the overdue mark, and whether the message reached the person. */
export interface Invitation {
  id: number;
  wave_id: number;
  application_id: number;
  date: string;
  time: string | null;
  location: string | null;
  /** invited (no answer yet) / overdue (no answer past the time limit) / can / cannot / selected / not_selected */
  state: "invited" | "overdue" | "can" | "cannot" | "selected" | "not_selected";
  status: "invited" | "can" | "cannot" | "selected" | "not_selected";
  status_title: string;
  /** null — the message is not sent yet */
  delivered: boolean | null;
  /** the message is on its way right now */
  sending: boolean;
  /** the bot could not write to the person — «Повторить недоставленным» */
  undelivered: boolean;
  /** the candidate is still in the onboarding */
  active: boolean;
  application_status: ApplicationStatus | null;
  stage_title: string | null;
  invited_at: string;
  invited_text: string | null;
  hours: number;
  wait: string;
  answer: WaveAnswer | null;
  answer_title: string | null;
  answered_at: string | null;
  answered_text: string | null;
  answer_minutes: number | null;
  first_answered_at: string | null;
  answer_prev: WaveAnswer | null;
  answer_prev_title: string | null;
  answer_changes: number;
  /** an answer that came after the final choice — the history only */
  late_answer: WaveAnswer | null;
  late_answer_title: string | null;
  late_answered_at: string | null;
  late_answered_text: string | null;
  reminded: boolean;
  reminded_at: string | null;
  reminded_text: string | null;
  overdue_at: string | null;
  overdue_text: string | null;
  overdue_hours: number | null;
  overdue_wait: string | null;
  selected_at: string | null;
  selected_text: string | null;
  trainer: { id: number; name: string } | null;
  full_name: string;
  username: string | null;
  telegram_id: number;
  priority: boolean;
  experience: string | null;
  /** 18.12 (ТЗ онбординга §6): the rating with its explanation; null — the application is gone */
  rating: Rating | null;
  /** 18.12 (ТЗ онбординга §5): how the training of this choice ended later — a cancellation or a no-show; null — it did not */
  ended?: { kind: "cancel" | "no_show"; at: string; text: string | null; reason: string | null } | null;
}

export type WaveStatus = "sent" | "selected" | "closed";

export interface WaveCounts {
  total: number;
  delivered: number;
  sending: number;
  undelivered: number;
  can: number;
  cannot: number;
  /** invited and not answered (the overdue ones among them) */
  waiting: number;
  overdue: number;
  selected: number;
  not_selected: number;
  /** left the onboarding since the wave went out */
  left: number;
}

/** 18.12 (ТЗ онбординга §5): a wave of invitations on a date — one message with «Я могу» / «Я не могу» to each
 *  candidate chosen; the counters follow the answers and the delivery. */
export interface Wave {
  id: number;
  date: string;
  date_text: string;
  weekday: string;
  time: string | null;
  location: string | null;
  status: WaveStatus;
  created_at: string;
  sent_text: string | null;
  hours: number;
  wait: string;
  author: string | null;
  counts: WaveCounts;
  /** the ready list of the date as it was when the wave went out, with the load on the date */
  trainers: { id: number; name: string | null; recommended: number; current: number }[];
}

export interface WaveOption {
  id: number;
  name: string | null;
  /** the seats the trainer recommends for the date */
  recommended: number;
  /** the candidates already assigned to the trainer on the date */
  current: number;
}

export interface WaveDetail extends Wave {
  /** those who agreed — by the rating (the ⭐ ones first, an equal rating — the earlier answer); the screen can
   *  switch the order to the pure answer time */
  can: Invitation[];
  cannot: Invitation[];
  waiting: Invitation[];
  rest: Invitation[];
  /** 18.12 (ТЗ онбординга §5): whom the chosen are assigned to at the final choice, with the seats and the load;
   *  `seats` — the recommended seats in total */
  options: WaveOption[];
  seats: number;
}

/** The candidate as the new wave's wizard shows them: the card and what is known about them on the date. */
export interface WaveCandidate extends Application {
  /** the training already assigned — on another date */
  training_on?: string | null;
  /** invited on this date by a wave still in work */
  invited?: { id: number; wave_id: number; status: Invitation["status"]; answer: WaveAnswer | null } | null;
}

/** The material of a new wave: who fits the date (by the rating, each with it), the trainers of the date, the time
 *  and the place of the last wave. */
export interface WaveMaterial {
  date: string;
  date_text: string;
  weekday: string;
  time: string | null;
  location: string | null;
  candidates: WaveCandidate[];
  trainers: TrainingDay["trainers"];
  points: string[];
  /** 18.12 (ТЗ онбординга §6): the filter «опыт в продажах» is offered — the category is in the list of directions */
  sales: boolean;
}

export interface Referral {
  id: number;
  name: string;
  status: ApplicationStatus;
  created_at: string;
  progress: StageProgress | null;
  stage1_counted: number | null;
  stage2_counted: number | null;
  telegram_id?: number | null;
  username?: string | null;
  /** 19.11: the referrer hid the card — it sits under «Скрытые» until brought back */
  hidden?: boolean;
  /** 19.11: the bonuses for the confirmed stages; `paid` comes from the money (the payout took the bonus) */
  bonuses?: { stage: number; amount: number; paid: boolean; status: string }[];
  /** 18.12 (ТЗ онбординга §8): the invited person refused the onboarding themselves */
  declined?: boolean;
}

/** ТЗ №20, №22: what goals and events share once running. */
export interface Lifecycle {
  prize: string | null;
  prize_type: string | null;
  prize_photo_url: string | null;
  /** optimistic locking: sent back with every edit */
  version: number;
  visibility: "auto" | "shown" | "hidden";
  hidden_at: string | null;
  /** admin lists only */
  in_feed?: boolean;
  can_manage?: boolean;
}

/** 10.12: one row of the event's board — everyone taking part, with a result or without one. */
export interface EventRow {
  user_id: number;
  name: string;
  short_name: string;
  score: number;
  confirmed: number;
  pending: number;
  place: number;
  winner: boolean;
  out: boolean;
  /** taken in by the start of the event */
  joined_at?: string | null;
  has_result?: boolean;
  /** minutes from the start of the event to the result, and pieces an hour (confirmed results only) */
  elapsed_min?: number | null;
  pace?: number | null;
  /** the wheel of fortune: the person reached the threshold */
  in_raffle?: boolean;
}

/** 10.12: after the finish — how many took part, the best pace, the fastest to the goal. */
export interface EventSummary {
  took_part: number;
  participants: number;
  best_pace: { user_id: number; name: string; short_name: string; pace: number } | null;
  fastest: { user_id: number; name: string; short_name: string; minutes: number } | null;
}

/** 10.12: where the wheel of fortune stands — one picture for every screen. */
export interface RaffleState {
  /** entries — still taken; empty — nobody reached the threshold; ready — call people up; invited — waiting
   * for the turn; spinning; done; closed — the event is cancelled */
  state: "entries" | "empty" | "ready" | "invited" | "spinning" | "done" | "closed";
  /** why nothing can be done yet (the server's wording) */
  why: string | null;
  /** the wheel spins by itself so many minutes after the call (null — only by hand) */
  auto_min: number | null;
  invited_at: string | null;
  spins: number;
  spun_at: string | null;
  /** how long one turn lasts, seconds */
  spin_s: number;
  spin_ends_at: string | null;
  /** when the timer turns the wheel */
  raffle_at: string | null;
  wheel: number;
  /** who is in the wheel, in the order of the wheel's sectors */
  wheel_ids: number[];
  can_invite: boolean;
  can_spin: boolean;
  winner: { user_id: number; name: string; short_name: string } | null;
  history: { spin: number; spun_at: string; by_hand: boolean; user_id: number; name: string; short_name: string }[];
  /** the winner's money bonus for this event */
  prize_paid: boolean;
  prize_amount: number | null;
}

export interface LiveEvent extends Lifecycle {
  id: number;
  title: string;
  description: string | null;
  /** the description with formatting (Telegram HTML, sanitized by the server) */
  description_html: string | null;
  /** «Гонка до 30 шт., 1 победитель» */
  rule: string;
  /** «Побеждает первый, кто сделает 30 шт. и подтвердит скриншот» */
  how_to_win: string;
  prize_media_kind?: "photo" | "video" | null;
  /** raffle — 10.12, «Колесо удачи»: who confirms the threshold gets into the wheel */
  mode: "first_to_reach" | "accumulative" | "raffle";
  target: number | null;
  max_winners: number;
  max_attempts: number;
  starts_at: string;
  ends_at: string;
  buffer_min: number;
  status: "active" | "finished" | "cancelled";
  phase: "upcoming" | "live" | "review" | "finished" | "cancelled";
  network: string | null;
  /** 10.12: the server's clock — the wheel turns on every screen at the same moment */
  server_now: string;
  /** 10.12: for whom the event is */
  audience?: { kind: "all" | "network" | "people"; count: number };
  participants?: number;
  with_result?: number;
  leaderboard: EventRow[];
  winners_count: number;
  summary?: EventSummary | null;
  raffle?: RaffleState | null;
  finished_at: string | null;
  created_at: string;
  /** admin list: confirmed results that can be taken back */
  entries?: { id: number; user_id: number; value: number; status: string; annulled: boolean; reason: string | null }[];
  /** admin list: 10.12, the chosen people by name */
  audience_people?: { id: number; name: string }[];
  my: {
    score: number;
    confirmed: number;
    winner: boolean;
    attempts_left: number;
    pending: boolean;
    can_submit: boolean;
    /** ТЗ 28.10 §9: «Не работаю» — entries are closed until the status is back */
    not_working?: boolean;
    /** 10.12: the person is in the event since it started; how long, and the pace of the result */
    participating?: boolean;
    has_result?: boolean;
    /** minutes in the event (until now, or until the finish) */
    elapsed_min?: number | null;
    pace?: number | null;
    in_raffle?: boolean;
    entries: { id: number; attempt: number; value: number; status: "pending_review" | "confirmed" | "rejected"; reason: string | null; annulled: boolean; submitted_at: string;
      /** 10.12: minutes from the start to this result, and pieces an hour */
      elapsed_min?: number | null; pace?: number | null }[];
  };
}

export interface EventChanges {
  title?: string;
  description?: string | null;
  starts_at?: string;
  ends_at?: string;
  target?: number;
  max_winners?: number;
  max_attempts?: number;
  prize?: string | null;
  prize_type?: string | null;
  prize_photo?: string | null;
  prize_media_kind?: "photo" | "video";
  /** 10.12: the wheel's timer, minutes after the call (null — only by hand) */
  raffle_auto_min?: number | null;
}

export interface GoalChanges {
  title?: string;
  reset_time?: string;
  location?: string;
  forever?: boolean;
  description?: string | null;
  target?: number;
  date_from?: string;
  date_to?: string;
  prize?: string | null;
  prize_type?: string | null;
  prize_photo?: string | null;
}

export interface PendingEntry {
  id: number;
  event_id: number;
  event: string;
  mode: LiveEvent["mode"];
  target: number | null;
  user_id: number;
  name: string;
  value: number;
  attempt: number;
  submitted_at: string;
  photo_url: string;
  /** 10.12: how long since the start of the event the result came, and the pace */
  elapsed_min?: number | null;
  pace?: number | null;
}

/** 10.12: «Дуэль» — one rival as the screen shows them: a manager sees the full name, a rival — «Имя Ф.». */
export interface DuelSide {
  user_id: number;
  name: string;
  accepted: boolean;
  score: number;
  /** results of theirs still waiting for the check */
  pending: number;
  won: boolean;
  lost: boolean;
}

export interface DuelEntry {
  id: number;
  user_id: number;
  name: string | null;
  attempt: number;
  value: number;
  status: "pending_review" | "confirmed" | "rejected";
  reason: string | null;
  submitted_at: string;
  /** minutes from the start of the duel to the result */
  elapsed_min: number | null;
  reviewed_at: string | null;
  reviewer: string | null;
  photo_url: string;
}

/** 10.12: «Дуэль» — a challenge to two people, on only with both «yes». */
export interface Duel {
  id: number;
  title: string;
  description: string | null;
  description_html: string | null;
  photo_url: string | null;
  created_at: string;
  starts_at: string;
  ends_at: string;
  /** the answer is waited for until then; a refusal or silence — and the duel doesn't take place */
  accept_until: string;
  status: "offered" | "active" | "finished" | "declined" | "expired" | "cancelled";
  phase: "offered" | "upcoming" | "live" | "review" | "finished" | "declined" | "expired" | "cancelled";
  version: number;
  /** entries — by results sent inside the duel; report — by the accepted shift report; event — by an event */
  source: "entries" | "report" | "event";
  /** first — whoever makes the target first; most — whoever makes more by the finish */
  format: "first" | "most";
  target: number | null;
  rule: string;
  how_to_win: string;
  report_date: string | null;
  event: { id: number; title: string; status: string } | null;
  a: DuelSide;
  b: DuelSide;
  stake: { type: "none" | "fine" | "transfer" | "prize"; amount: number | null; text: string | null; line: string };
  /** after the finish: what became of the stake */
  stake_outcome: string | null;
  stake_txs: Tx[];
  result: "win" | "draw" | "none" | null;
  winner_id: number | null;
  finished_at: string | null;
  reason: string | null;
  server_now: string;
  can_manage: boolean;
  /** a manager sees every result of the duel, a rival — only their own */
  entries: DuelEntry[];
  /** the half the signed-in duellist stands on; null for a manager who isn't one of the two */
  my: null | {
    accepted: boolean;
    rival_accepted: boolean;
    /** the rival gave it up (the one who refused knows it themselves) */
    rival_refused: boolean;
    rival_name: string;
    can_answer: boolean;
    score: number;
    pending: boolean;
    rival_score: number;
    can_submit: boolean;
    not_working: boolean;
    won: boolean;
    lost: boolean;
  };
}

export type DuelChanges = {
  title: string;
  user_a: number;
  user_b: number;
  source?: Duel["source"];
  format?: Duel["format"];
  stake_type?: Duel["stake"]["type"];
  /** units of a fine or rubles of a transfer */
  stake_amount?: number | null;
  stake_text?: string | null;
  description?: string | null;
  photo_file_id?: string | null;
  /** entries: both; report: only the finish; event: taken from the event */
  starts_at?: string | null;
  ends_at?: string | null;
  target?: number | null;
  event_id?: number | null;
  report_date?: string | null;
};

export type PendingDuelEntry = DuelEntry & { duel_id: number; duel: string };

/** an event a duel can be tied to right now */
export type DuelEventOption = { id: number; title: string; rule: string; starts_at: string; ends_at: string };

export interface Goal extends Lifecycle {
  id: number;
  title: string;
  description: string | null;
  kind: "personal" | "team" | "network" | "group" | "point";
  mode: "shared" | "each";
  target: number;
  /** ТЗ 27.10 §29: «alice» — counts accepted executions, only for people with access */
  product?: Product | null;
  date_from: string;
  date_to: string;
  status: "active" | "completed" | "archived";
  network: string | null;
  person?: string;
  progress: number;
  total: number;
  participants: { user_id: number; name: string; short_name: string; volume: number; done: boolean; annulled: boolean; annul_reason: string | null;
    /** a point goal: this fact is still under review */
    on_review?: boolean }[];
  /** a point's daily norm: the point, when its day starts, the day counted now, «каждый день», the day's plan */
  location?: string;
  reset_time?: string;
  day?: string;
  forever?: boolean;
  plan?: number;
  completed_at: string | null;
  /** ТЗ №20: how many have «выполнено» while below the (raised) target */
  revocable: number;
  /** the viewer's result here was annulled — the reason */
  my_annulled: string | null;
  joined: boolean;
  done: boolean;
  my_volume: number;
  /** ТЗ №18: approved before the goal was created (counted automatically) and still under review */
  backfill?: number;
  pending?: number;
}

export interface NetworkMember {
  id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  role: Role;
  work_status: User["work_status"];
  account_state: User["account_state"];
  status_days?: number | null;
  instructor_id?: number | null;
}

export interface Network {
  id: number;
  name: string;
  status: "active" | "archived";
  trainer: { id: number; name: string; username: string | null; telegram_id: number; is_owner?: boolean } | null;
  members: NetworkMember[];
  /** owners only (customer round B): the trainer's ladder; null — the common commission */
  ladder?: LadderStep[];
  ladder_period?: "day" | "week";
  ladder_counts_trainer?: boolean;
  /** ТЗ 27.10 §25: the instructors' ladder of this network; empty — the common instructor rate */
  instructor_ladder?: LadderStep[];
  instructor_ladder_period?: "day" | "week";
}

/** «From N pieces → R ₽ per piece»: the reached step pays every piece. */
export interface LadderStep {
  from: number;
  rate: number;
}

export interface SettingsResponse {
  settings: ScheduleSettings;
  timezone: string;
  archive: { connected: boolean; title: string | null };
}

export interface Shift {
  id: number;
  date: string;
  status: ShiftStatus;
  start_time: string | null;
  end_time: string | null;
  volume: number | null;
  location: string | null;
  edit_count: number;
  is_urgent: boolean;
  penalty_amount: number | null;
  admin_locked: boolean;
  can_edit: boolean;
  can_cancel: boolean;
  can_restore: boolean;
  can_clear_off: boolean;
  /** ТЗ 27.10 §16: open — change anything; late (22:00–00:00) — the time and the point; started — nothing */
  phase?: "open" | "late" | "started" | "past";
  /** 22:00 the day before, ISO */
  deadline?: string;
  /** the volume can still be changed (before the deadline) */
  volume_open?: boolean;
  /** after the deadline: «Связаться с администратором» */
  can_contact_admin?: boolean;
  rate?: number;
  expected_pay?: number;
  lazy?: boolean;
  /** a trainee's training shift: not paid */
  training?: boolean;
  fact_volume: number | null;
  fact_pay?: number;
  report_state: ReportState | null;
  /** present on the employee's own cards and in the admin day view */
  report?: ReportView | null;
  shortfall: number;
  shortfall_status: "fined" | "waived" | null;
  shortfall_penalty: number | null;
  /** the employee's own card: the shortfall fine in units */
  shortfall_units?: number | null;
  /** 19.11: the point has an allowance — its steps as of this date, the progress and the next step */
  location_bonus?: LocationBonus;
}

export type ReportState = "pending_review" | "approved" | "needs_fix" | "rejected" | "no_show";

export interface ReportAttempt {
  id: number;
  attempt: number;
  fact_volume: number;
  status: "pending_review" | "approved" | "auto_approved" | "approved_team" | "rejected_penalty" | "rejected_retry";
  source: "app" | "bot" | "admin" | "legacy";
  submitted_at: string;
  review_comment: string | null;
  penalty_amount: number | null;
  photo_url: string | null;
}

export interface ReportView {
  state: ReportState | null;
  deadline: string;
  can_submit: boolean;
  started: boolean;
  note: string | null;
  fine: number | null;
  decided: "fined" | "waived" | null;
  last: ReportAttempt | null;
  team: TeamDay | null;
  /** why a shortfall fine can't be given now (no global actual yet, or the team met the plan) */
  fine_block: string | null;
  /** a trainer's fine waiting for an owner */
  fine_pending?: number | null;
  fine_units?: number | null;
  fine_pending_units?: number | null;
}

export interface TeamDay {
  plan: number;
  actual: number;
  met: boolean;
}

export interface DayActual {
  date: string;
  is_today: boolean;
  shifts: number;
  plan: number;
  facts: number;
  reported: number;
  pending: number;
  actual: number | null;
  met: boolean | null;
  set_by: string | null;
  set_at: string | null;
  fined: { shift_id: number; user_id: number; amount: number; name: string }[];
  log: { id: number; old_value: number | null; new_value: number; plan: number; actor_name: string; created_at: string }[];
}

export type QueueKind = "review" | "no_show" | "missing";

export interface QueueItem {
  shift_id: number;
  date: string;
  user_id: number;
  telegram_id: number;
  name: string;
  username: string | null;
  location: string | null;
  start_time: string;
  end_time: string;
  volume: number;
  fact_volume: number | null;
  state: ReportState | null;
  decided: "fined" | "waived" | null;
  fine: number | null;
  note: string | null;
  deadline: string;
  attempts: ReportAttempt[];
  team: TeamDay | null;
  fine_block: string | null;
  fine_pending?: number | null;
  fine_units?: number | null;
  fine_pending_units?: number | null;
  /** one fine unit in rubles — the person's own rate */
  unit_rate?: number | null;
  /** 25.12 (ТЗ «Пешеходы» №14): the repeat hint for the fine form (null — below the threshold) */
  repeat_hint?: string | null;
}

/** ТЗ 28.10 §14: open requests the viewer may decide, one count per request (keys they can't decide are 0). */
export type ReportCounts = {
  review: number;
  no_show: number;
  actual_missing?: number;
  actual_overdue?: number;
  fines_pending?: number;
  fines_draft?: number;
  violations?: number;
  registrations?: number;
  onboarding_new?: number;
  internship_review?: number;
  training_requests?: number;
  urgent?: number;
  limit_requests?: number;
  ladder_promotions?: number;
  ladder_demotions?: number;
  achievement_claims?: number;
  /** 16.12 (ТЗ): заявки на инструкторство, решает владелец */
  instructor_requests?: number;
  profile_changes?: number;
  contact_changes?: number;
  payment_changes?: number;
  unmarked?: number;
  events_pending?: number;
  /** 10.12: the results of duels waiting for the check */
  duels_pending?: number;
  /** 18.11: approved employees of no network — a decision for «Сети» → «Без сети» */
  no_network?: number;
  alice_moderation?: number;
  alice_failed?: number;
  plus_moderation?: number;
  plus_failed?: number;
  total?: number;
};

export interface ReasonKind {
  kind: string;
  title: string;
  items: { id: number; text: string; position: number }[];
}

/** ТЗ 28.10 §12 */
export interface ManualSummary { id: number; title: string; read: number; total: number }
export interface ManualRead {
  id: number; title: string; read: number; total: number;
  /** ТЗ 29.10 §3: the page's cleaned style sheet and body class — shown in a sandboxed frame */
  css?: string; body_class?: string;
  /** heading — the section's HTML carries its own heading (then the app doesn't add the title above it) */
  sections: { id: number; title: string; read: boolean; html: string; heading?: boolean }[];
}
export interface ManualAdmin {
  id: number; title: string; version: number; created_at: string;
  css?: string; body_class?: string;
  sections: { id: number; title: string; html: string; heading?: boolean }[];
  /** the whole manual as one page body — for the visual editor (ТЗ 29.10 §4) */
  document?: string;
  versions: { version: number; created_at: string; note: string | null }[];
}
export interface ManualListItem { id: number; title: string; version: number; sections: number; people: number }

export interface MessageText {
  key: string;
  title: string;
  text: string;
  default: string;
  edited: boolean;
  placeholders: string[];
  updated_at: string | null;
}

export interface UnmarkedPerson {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  network: string | null;
  /** one fine unit in rubles — for the «Оштрафовать» form */
  unit_rate?: number;
  /** 25.12 (ТЗ «Пешеходы» №14): the repeat hint for the fine form (null — below the threshold) */
  repeat_hint?: string | null;
  /** ТЗ 29.10 §5–6: the «не отмечен день» violation already on record for this day (the 22:00 check or a manager) */
  violation?: { id: number; status: "pending" | "penalized" | "waived"; state: string;
    fine: { status: string; units: number | null; amount: number } | null } | null;
}

export interface AdminDay {
  date: string; items: AdminShift[]; total_count: number; total_volume: number; unmarked: UnmarkedPerson[];
  can_mark: boolean;
  /** 19.12 (ТЗ индикации): единая сводка объёма дня (у тренера — его сферы + командный лимит) */
  volume_summary?: DayVolumeSummary | null;
  /** ТЗ 29.10 §5.3: the project's today / tomorrow (its time zone) */
  today?: string; tomorrow?: string;
  /** ТЗ 29.10 §6: «Оштрафовать» allowed for this day (today — at once, tomorrow — after the deadline) */
  can_fine?: boolean; fine_note?: string | null; suggested_units?: number; default_comment?: string;
  /** ТЗ «Яндекс Плюс» §12.5: the deadline to mark this day by the server's clock (seconds_left — at server_now) */
  deadline?: { at: string; time: string; day: string; seconds_left: number; passed: boolean; server_now: string };
  /** §12.3–12.4: «Напомнить» / «Напомнить всем» are open for this day and viewer */
  can_remind?: boolean;
}

/** §12: what a reminder did — reached, not delivered (with the reason), skipped (already marked / reminded just now) */
export interface RemindResult {
  sent: number;
  failed: { user_id: number; name: string; error: string | null }[];
  skipped: { user_id: number; name: string; why: string }[];
  repeat: boolean;
}

/** ТЗ 12.4: a week below the norm of work days, waiting for «штраф» or «оправдание». */
export interface Violation {
  id: number;
  /** weekly — below the norm of work days; unmarked — nothing marked for one day by the deadline */
  kind: "weekly" | "unmarked";
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  network: string | null;
  week_start: string;
  week_end: string;
  week_number: number;
  required_days: number;
  actual_days: number;
  absent_dates: string[];
  status: "pending" | "penalized" | "waived";
  default_comment: string;
  /** an unmarked day (ТЗ 27.10 §17): N fine units × the person's rate */
  suggested_units?: number | null;
  suggested_amount?: number | null;
  /** one fine unit in rubles — the person's own rate */
  unit_rate?: number | null;
  /** 25.12 (ТЗ «Пешеходы» №14): the repeat hint — a text, the fine stays the human's decision (null — below the threshold) */
  repeat_hint?: string | null;
  resolution_comment: string | null;
  resolved_by: string | null;
  resolved_at: string | null;
  media_count: number;
  media: string[];
  fine: { id: number; amount: number; units?: number | null; status: TxStatus } | null;
  created_at: string;
}

export type TxType = "fine" | "bonus" | "deduction" | "payout_offset";
export type TxStatus = "draft" | "pending_admin_approval" | "active" | "paid" | "offset" | "cancelled" | "rejected";

export interface Tx {
  id: number;
  user_id: number;
  type: TxType;
  amount: number | null;
  status: TxStatus;
  reason: string;
  source: "manual" | "final_cancel" | "report" | "no_show" | "payout" | "attendance" | "broadcast";
  shift_id: number | null;
  event_date: string;
  created_at: string;
  created_by: string | null;
  decided_at: string | null;
  decided_by: string | null;
  decision_comment: string | null;
  has_media: boolean;
  media_url?: string | null;
  /** a deduction entered in pieces: pieces × rate = amount */
  pieces?: number | null;
  rate?: number | null;
  linked_tx_id?: number | null;
  /** journal rows carry the person */
  name?: string;
  username?: string | null;
  telegram_id?: number;
  /** 11.12 (фонд): «из них штраф заказчика» — this part of a fine does not go to the company's fund */
  customer_amount?: number | null;
  /** 11.12: the row is a person's obligation — a collection's contribution or a subscription's period */
  link_kind?: "collection" | "subscription" | null;
  link_id?: number | null;
}

/** What the employee sees (ТЗ 27.10 §19): fines in units, bonuses and deductions in rubles. */
export interface MoneySummary {
  fine_units: number;
  /** approved pieces after the last payout — pieces, not rubles: the payout may come out lower */
  to_pay_pieces: number;
  paid_through: string | null;
  /** the «налог на лень» pool */
  lazy_units: number;
  /** fines from before units: counted without a number of units */
  old_fines: number;
  bonuses: number;
  deductions: number;
}

/** 09.12: день истории налога на лень — цифры запроса/выдачи команды и личного плана/факта.
 *  25.12 (ТЗ «Пешеходы» №1): у дней правила v3 — личная цель, недобор, % недобора, допуск, кратность и единицы налога. */
export interface LazyDay {
  shift_date: string;
  plan: number;
  fact: number;
  team_plan: number;
  issued: number | null;
  threshold: number;
  /** 10.12: допуск недобора выдачи команды, % (у дней до правила v2 — 0) */
  tolerance: number;
  accrued: boolean;
  /** 25.12: правило дня — old (до v2), v2, v3 («налог на недобор») */
  rule?: "old" | "v2" | "v3";
  /** сколько единиц день добавил в копилку (v2 и старое — все штуки дня, v3 — пол(недобор × кратность)) */
  units?: number;
  goal?: number;
  shortfall?: number;
  shortfall_pct?: number;
  allowance?: number;
  multiplier?: number;
  gate_ok?: boolean;
}

/** 25.12 (№1): параметры правила v3 рядом с историей налога — для формулы в интерфейсе */
export interface LazyRuleV3 {
  enabled: boolean;
  since: string | null;
  allowance_pct: number;
  multiplier: number;
}

/** 25.12 (№7): расчёт конвертации копилки налога на лень в штрафные единицы (предпросмотр) */
export interface LazyConvertPreview {
  user_id: number;
  name: string;
  units: number;
  rate_base: number;
  rate_lazy: number;
  unit_rate: number;
  fine_units: number;
  written_units: number;
  remainder_units: number;
  rub_equivalent: number;
  formula: string;
}

/** 25.12 (№7): проведённая конвертация — ставки и результат заморожены */
export interface LazyConversion {
  id: number;
  user_id: number;
  name: string | null;
  pool_units: number;
  rate_base: number;
  rate_lazy: number;
  unit_rate: number;
  fine_units: number;
  /** сколько штук списано из копилки (пул − дробный остаток) */
  written_units: number;
  remainder_units: number;
  tx_id: number | null;
  tx_pieces: number | null;
  tx_status: string | null;
  created_by: string;
  created_at: string;
}

/** 25.12 (№13): одна выплата глазами сотрудника — без рублей штрафов (ТЗ 27.10 §19) */
export interface MyPayout {
  id: number;
  batch_id: number;
  title: string;
  period_from: string;
  period_to: string;
  fixed_at: string;
  personal_volume: number;
  accepted_units: number;
  quality_pct: number | null;
  earned: number;
  base: number | null;
  commission: number;
  team_volume: number;
  pieces_pay: number | null;
  lazy_units: number;
  full_units: number;
  rate_base: number;
  rate_lazy: number;
  fine_units: number;
  bonuses: number;
  deductions: number;
  total: number | null;
  formula: string;
}

export interface MyPayoutTotals {
  earned: number;
  paid: number;
  to_pay_pieces: number;
  paid_through: string | null;
  lazy_units: number;
}

export interface Balance {
  fines: number;
  bonuses: number;
  deductions: number;
  balance: number;
  pending?: number;
  drafts: number;
  /** 09.12: копилка налога на лень, шт. — видна в балансах и карточке человека */
  lazy_pool?: number;
}

export interface MoneyPerson extends Balance {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  /** 08.12: заблокированный аккаунт — в балансах живёт в отдельном блоке «Скрытые сотрудники» */
  blocked: boolean;
}

export interface Point {
  id: number;
  name: string;
  capacity: number | null;
  active: number;
  /** 19.11: «Надбавка за точку» — an empty tier list means there is none */
  bonus?: PointBonus;
  /** 11.12: «Лимит по дням недели» — {weekday (0 = Monday): people}; a weekday without a row lives by the general limit */
  capacity_days?: Record<string, number>;
}

/** 11.12: the point's rating for a weekday — the manager's («хорошая / средняя / плохая») or, while the setting
 * «Автоматическая оценка точек» is on, the system's; none — no rating (for the system: too little data) */
export type PointRating = "good" | "avg" | "bad" | "none";

/** 11.12: what the point's card in «Настройки → Точки» shows besides the name — by weekday the manager's rating,
 * the system's one and the one in force, the last 90 days as a hint (`hints` — a sentence for the day the manager
 * is rating, `facts` — the same numbers as a short line for the list under the system's chips), the age and the
 * month's numbers */
export interface PointCard {
  created_days: number | null;
  outings_30: number;
  people_30: number;
  rank_30: { place: number; of: number } | null;
  rating: Record<string, PointRating>;
  auto: Record<string, PointRating>;
  effective: Record<string, PointRating>;
  hints: Record<string, string>;
  facts: Record<string, string>;
}
export type AdminPoint = Point & PointCard;

/** 11.12: the point's statistics screen — a month, three months or all the time */
export interface PointStats {
  point: { id: number; name: string };
  period: "month" | "quarter" | "all";
  /** null — «всё время» */
  days: number | null;
  from: string | null;
  to: string;
  created_days: number | null;
  outings: number;
  confirmed: number;
  people: number;
  fact: number;
  plan: number;
  plan_pct: number | null;
  weekdays: { weekday: number; outings: number; confirmed: number; plan_pct: number | null }[];
  people_top: { name: string; outings: number }[];
  rank: { place: number; of: number } | null;
}

/** 19.11: the point's allowance — steps «от N оплаченных штук → R ₽ за день» (sorted by «от», up to 5) and the
 * weekdays they act on (0 = Monday). The reached step pays its sum in full, never stacked with the lower ones. */
export interface PointBonus {
  tiers: { from: number; amount: number }[];
  days: number[];
}

/** 19.11: the allowance of the shift's point as of the shift's date — the day sheet shows the plate, how much
 * is paid so far and the next step to reach */
export interface LocationBonus {
  point: string;
  tiers: { from: number; amount: number }[];
  days: number[];
  /** the shift's weekday is one of the allowance's */
  weekday_ok: boolean;
  /** approved pieces so far */
  paid_now: number;
  /** the first step above what is paid (null — every step is covered) */
  next: { from: number; amount: number } | null;
  reached: { from: number; amount: number } | null;
}

/** 19.11: one day of «Распределение по точкам» — the people this manager may distribute with what they have
 * on that date, and the points with their allowances */
export interface AssignDay {
  date: string;
  weekday: number;
  /** 19.12 (ТЗ индикации): единая сводка объёма дня */
  volume_summary?: DayVolumeSummary | null;
  /** 11.12: capacity_today — the limit of this very weekday; rating — the one in force on it; auto_rating — the system rates */
  points: (Point & { bonus_today: (PointBonus & { weekday_ok: boolean }) | null; taken: number;
                    /** 16.12 (ТЗ, уточнение владельца): сумма запрошенных объёмов людей точки за дату (план) */
                    requested: number;
                    capacity_today: number | null; rating: PointRating })[];
  auto_rating: boolean;
  items: {
    user_id: number;
    name: string;
    username: string | null;
    shift_id: number | null;
    status: Shift["status"] | null;
    start_time: string | null;
    end_time: string | null;
    volume: number | null;
    location: string | null;
    trainee: boolean;
    /** false where another kind of record is in the way (a day off, a cancelled shift) — changed in «День» */
    assignable: boolean;
  }[];
}

export interface Colleague {
  name: string;
  first_name: string;
  start_time: string | null;
  end_time: string | null;
  location: string | null;
}

export interface Day {
  date: string;
  /** ТЗ 27.10 §16: what can still be done for this date */
  phase: "open" | "late" | "started" | "past";
  /** 22:00 the day before, ISO without seconds */
  deadline: string;
  weekday: number;
  is_past: boolean;
  is_today: boolean;
  my_shift: Shift | null;
  colleagues: Colleague[];
  colleagues_off: { name: string; first_name: string }[];
  /** the owner hid colleagues' names from employees: only how many */
  names_hidden?: boolean;
  /** 08.12: colleagues' shift times / points hidden from employees (independent toggles) */
  times_hidden?: boolean;
  locations_hidden?: boolean;
  points_load: Record<string, number>;
  /** 11.12: the limit in force on this day per point — the weekday's own, else the general one */
  points_limit?: Record<string, number>;
}

/** 10.12: «как в прошлый раз» — the person's latest shift with a time and a volume, the template of a new booking */
export interface LastShift { date: string; start_time: string; end_time: string; location: string | null; volume: number }
/** 10.12: «Норма выходов» — the week's booked exits against the norm; null where the person has no norm */
export interface NormProgress {
  required: number;
  done: number;
  left: number;
  /** the days of the week left to book in — today still counts */
  days_left: number;
  /** ok — met, progress — there is still time to book, risk — the days left are fewer than the exits needed */
  state: "ok" | "progress" | "risk";
  /** the norm is the person's own, not the common one */
  personal: boolean;
}
export interface Week {
  offset: number;
  start: string;
  end: string;
  today: string;
  days: Day[];
  /** 01.12: team daily limits — present when the system is enabled */
  limits?: LimitsInfo;
  last_shift?: LastShift | null;
  norm?: NormProgress | null;
}

/** 01.12: an individual «выйти сверх лимита» request */
export interface LimitRequest {
  id: number;
  date: string;
  volume: number;
  comment: string | null;
  /** 25.12 (ТЗ «Пешеходы» №12): точка из заявки, когда включена настройка limit_request_point */
  point?: string | null;
  status: "pending" | "approved" | "rejected" | "cancelled" | "expired";
  created_at: string;
  decided_at: string | null;
  decision_reason: string | null;
  expires_at: string | null;
  used: boolean;
}

/** 19.12 (ТЗ индикации объёма дня): единая сводка дня — «Запрошено / Сделано / Лимит / %».
 *  У тренера/инструктора в админке requested/done/pct_done — его сферы, limit — командный,
 *  team_requested/team_done — справка «вся команда». */
export interface DayVolumeSummary {
  requested: number;
  done: number;
  pending_fact: number;
  people: number;
  limit: number | null;
  available: number | null;
  over: number;
  pct_done: number | null;
  pct_fill: number | null;
  team_requested?: number;
  team_done?: number;
}

export interface LimitDay {
  date: string;
  weekday: number;
  /** null when the visibility toggle hides the numbers from employees */
  limit: number | null;
  reserved: number | null;
  available: number | null;
  done: number | null;
  /** staff only: reserved over the limit after it was lowered */
  over: number | null;
  /** 19.12: проценты и факт на проверке считает сервер, клиент не пересчитывает */
  pct_done?: number | null;
  pct_fill?: number | null;
  pending_fact?: number | null;
  people?: number | null;
  state: "open" | "low" | "full" | "done" | "requested" | "allowed" | "rejected";
  /** 19.12 (§7.3): качественная заполненность объёма — видна и при скрытых цифрах */
  fill_level?: "low" | "mid" | "high" | "full" | null;
  /** 25.12 (ТЗ «Пешеходы» №12): в заявке сверх лимита обязательна точка (настройка limit_request_point) */
  point_required?: boolean;
  my_request: LimitRequest | null;
}

export interface LimitsInfo {
  enabled: boolean;
  show_numbers?: boolean;
  is_staff?: boolean;
  /** 11.12: the personal «показывать объём прошлых дней» toggle of the viewing user */
  show_history?: boolean;
  /** 25.12 (ТЗ «Пешеходы» №12): в заявке сверх лимита обязательна точка */
  point_required?: boolean;
  week?: { done: number | null; requested: number | null; limit: number | null; pct_done?: number | null };
  days?: LimitDay[];
}

export interface AdminLimitRequest extends LimitRequest {
  name: string;
  username: string | null;
  telegram_id: number;
  limit: number;
  reserved: number;
  available: number;
  decided_by_name: string | null;
}

// ---------------------------------------------------------------- 01.12 LADDER (docs/tz-ladder.md)

export type LadderStatus = "BROKE" | "GRINDER" | "CHAMP" | "HUSTLER" | "PRIME";
export const LADDER_STATUSES: LadderStatus[] = ["BROKE", "GRINDER", "CHAMP", "HUSTLER", "PRIME"];
export interface LpBalance { total: number; protected: number; bonus: number }
export interface LadderWeek {
  week_start?: string; done: number; rejected: number; pct: number | null; plan: number; fulfillment: number | null;
}
export interface LadderRecommendation {
  id: number; user_id: number; name: string | null; kind: "promote" | "demote"; target_status: LadderStatus;
  current_status: LadderStatus | null; weeks: LadderWeek[]; lp_at_creation: number;
  status: "pending" | "confirmed" | "rejected"; created_at: string; decided_at: string | null;
  decision_reason: string | null; decided_by_name: string | null;
}
export interface LadderMe {
  enabled: boolean; status: LadderStatus; lp: LpBalance;
  next: { status: LadderStatus; norm: number; min_total: number; protected: number; lp_enough: boolean } | null;
  requirements: { norm: number; min_activity: number; min_total: number; quality_max: number };
  week: LadderWeek; warnings: { quality_over: number; below_activity: number; lp_below: boolean };
  exceptions: { used: number; limit: number; month: string }; pending: LadderRecommendation[];
  /** 16.12 (ТЗ): справка по всем статусам и заявка на инструкторство */
  statuses: { status: LadderStatus; norm: number; min_activity: number; min_total: number; protected: number;
              quality_max: number; opens_instructor: boolean }[];
  instructor_from: LadderStatus;
  instructor_request: InstructorRequest | null;
  can_apply_instructor: boolean;
  is_employee: boolean;
}
export interface InstructorRequest {
  id: number; user_id: number; name: string | null; ladder_status: LadderStatus | null;
  status: "pending" | "accepted" | "rejected" | "cancelled";
  created_at: string; decided_at: string | null; reason: string | null; decided_by_name: string | null;
}
export interface LpTx {
  id: number; user_id: number; delta: number; kind: "award" | "deduct" | "annul" | "manual"; category: string;
  reason: string | null; comment: string | null; recommended: number | null; status: "active" | "annulled";
  linked_tx_id: number | null; annulled_by: number | null; annulled_at: string | null; annul_reason: string | null;
  balance_after: number; created_by: number; created_at: string; author_name?: string | null;
}
export interface LpTemplate {
  id: number; kind: "award" | "deduct"; title: string; min: number; max: number; free_form: number;
  recommended: number; enabled: number; created_by: number; created_at: string; updated_at: string | null;
}
export interface LpJournal { period: string; stats: { awarded: number; deducted: number; net: number }; items: LpTx[] }
export interface LadderOverviewItem {
  user: User; lp: LpBalance; week: { done: number; rejected: number; pct: number | null; plan: number; fulfillment: number | null };
  warnings: { quality_over: number; below_activity: number; lp_below: boolean }; pending: LadderRecommendation[];
}
export interface LpRecommendations {
  week: LadderWeek;
  quality: { amount: number; category: string; deduct?: boolean; min?: number; max?: number } | null;
  performance: { amount: number; category: string; fulfillment: number } | null;
}
export type Rarity = "common" | "uncommon" | "rare" | "epic" | "legendary";
export interface Achievement {
  id: number; title?: string; description?: string; rarity: Rarity; icon?: string; secret: boolean;
  /** 11.12: уникальное — скрыто полностью до получения (без заглушки), в отличие от секретного */
  unique?: boolean;
  /** 10.12: своя картинка владельца (file_id) и подписанный URL для показа */
  icon_image?: string | null; icon_url?: string | null;
  condition_type?: string; condition_label?: string; condition_params?: Record<string, unknown>;
  reward?: { lp?: number; title?: string; badge?: string; custom?: string };
  progress?: { current: number; target: number; met: boolean }; confirmed?: boolean; confirmed_at?: string | null;
  enabled?: number; version?: number; deleted_at?: string | null;
}
export interface MyAchievements {
  catalog: Achievement[];
  records: { highest_status: LadderStatus; week_volume: number; lp_earned: number };
}
export interface AchievementClaim {
  id: number; achievement_id: number; user_id: number; name: string; title: string; rarity: Rarity; icon: string;
  icon_url?: string | null;
  status: "pending" | "confirmed" | "rejected" | "revoked"; progress: { current?: number; target?: number; met?: boolean };
  detected_at: string; decided_at: string | null; decision_reason: string | null;
}
export interface LeaderboardRow {
  place: number; status: LadderStatus; lp: LpBalance; name: string; inactive: boolean;
  week_delta: number | null; week: { awarded: number; deducted: number; net: number };
  achievements: { id: number; title: string; rarity: string; icon: string; icon_url?: string | null }[];
  user_id?: number; telegram_id?: number; username?: string | null;
  /** 09.12: the viewer's own row — works under the anonymity protections too (no identifiers needed) */
  mine?: boolean;
}
export interface Leaderboard {
  enabled: boolean; protected: boolean; hide_names: boolean; items: LeaderboardRow[];
  /** 10.12: «моя сеть» — the rating of the viewer's own network; `network` is set while it is open,
   * `can_network` — the viewer has a network to filter by */
  network?: { id: number; name: string } | null;
  can_network?: boolean;
}
/** 10.12: достижения человека из строки рейтинга */
export interface CareerOcrRow {
  text: string; name: string | null; matched: boolean; user_id: number | null; role: string | null;
  alternatives: { user_id: number; name: string }[]; done: number; published: number; quality: number | null;
}
export interface UserAchievement {
  id: number; title: string; description: string; rarity: string; icon: string; icon_url?: string | null; earned_at: string;
}
export interface LadderHistoryItem {
  id: number; old_status: LadderStatus | null; new_status: LadderStatus; kind: "promotion" | "demotion" | "manual" | "initial";
  reason: string | null; changed_at: string; basis?: { weeks?: LadderWeek[]; lp?: number; exceptions?: number } | null;
  changed_by_name?: string | null; hidden_from_employee?: boolean; recommendation_id?: number | null;
}

export interface ShiftPayload {
  start_time: string;
  end_time: string;
  volume: number;
  /** 19.11: null — a shift without a point (the setting «Запретить самостоятельно выбирать точку») */
  location: string | null;
}

export interface AdminShift extends Shift {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id?: number;
}

export interface Raspred {
  date: string;
  rows: { shift_id: number; name: string; username: string | null; start_time: string; end_time: string; volume: number; location: string;
    /** a trainee's training shift */ trainee?: boolean }[];
  total_count: number;
  total_volume: number;
  /** 19.12 (ТЗ индикации): единая сводка объёма дня */
  volume_summary?: DayVolumeSummary | null;
  text: string;
}

export interface StatsItem {
  id: number;
  date: string;
  status: ShiftStatus;
  start_time: string | null;
  end_time: string | null;
  volume: number | null;
  location: string | null;
  rate: number | null;
  expected_pay: number | null;
  penalty_amount: number | null;
  fact_volume: number | null;
  shortfall: number;
  shortfall_status: "fined" | "waived" | null;
  shortfall_penalty: number | null;
  notes: string;
}

export interface Stats {
  user: { id: number; name: string; username: string | null };
  from: string;
  to: string;
  items: StatsItem[];
  totals: {
    shifts: number;
    active_shifts: number;
    active_volume: number;
    cancelled_volume: number;
    penalties: number;
    expected_pay: number;
    fact_volume: number;
    fact_pay: number;
    fact_missing: number;
    shortfall_shifts: number;
    shortfall_volume: number;
    shortfall_pending: number;
  };
}

/** 09.12: аналитика — человек в списке (заблокированные по тумблеру) */
export interface AnalyticsPersonRow {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  blocked: boolean;
  network_id: number | null;
}

export interface AnalyticsProdItem {
  shift_id: number;
  date: string;
  fact: number | null;
  elapsed_hours?: number;
  hours?: number;
  units_per_hour?: number;
  invalid?: "no_start" | "no_report" | "before_start" | "non_positive" | "manual";
}

/** 09.12: качество за календарную неделю — последняя оценка или null («нет оценки»), история кто/когда */
export interface AnalyticsQualityWeek {
  week_start: string;
  pct: number | null;
  marks: number;
  set_by: string | null;
  set_at: string | null;
  history: { pct: number; comment: string | null; set_by: string; set_at: string }[];
}

/** 09.12: бакет динамики (день/неделя) для графика */
export interface AnalyticsBucket {
  start: string;
  end: string;
  requested: number;
  done: number;
  pct: number | null;
  fines: number;
  confirmed_shifts: number;
  units_per_hour: number | null;
}

export interface AnalyticsSeries {
  granularity: "day" | "week";
  buckets: AnalyticsBucket[];
  truncated: boolean;
}

/** 09.12: аналитика команды (этап 5) */
export interface AnalyticsTeamPerson {
  user_id: number; name: string; username: string | null; telegram_id: number; blocked: boolean;
  requested: number; done: number; pct: number | null; fines: number; units_per_hour: number | null;
  confirmed_shifts: number; active_shifts: number;
  /** 09.12: дни недоработок при полном объёме команды */
  underwork_days: number;
}

/** 09.12: день недоработки — команде выдали ≥ запрошенного, человек сделал меньше своего запроса */
export interface AnalyticsUnderworkDay {
  shift_date: string; plan: number; fact: number; shortfall: number; team_plan: number; issued: number;
}

export interface AnalyticsWeekday {
  weekday: number; requested: number; done: number; pct: number | null; fines: number; shifts: number;
  units_per_hour: number | null;
}

/** 09.12: тренд по последним завершённым неделям + направление (этап 8) */
export interface AnalyticsTrends {
  from: string;
  to: string;
  weeks: AnalyticsBucket[];
  direction: {
    pct: "up" | "down" | "flat" | null;
    units_per_hour: "up" | "down" | "flat" | null;
    done: "up" | "down" | "flat" | null;
  };
}

/** 10.12: «Запрошено / Выдано / Недобор» за период — запрос автоматом, выдача вручную (хранится) */
export interface RequestsSummary {
  requested: number;
  issued: number | null;
  shortfall_pct: number | null;
  set_by: number | null;
  set_at: string | null;
}

/** 09.12: первые дни хранения данных (для «всё время» и честных границ) */
export interface AnalyticsBounds {
  first_shift: string | null;
  first_fine: string | null;
  first_quality: string | null;
  first_date: string | null;
}

export interface AnalyticsTeam {
  people: AnalyticsTeamPerson[];
  totals: {
    requested: number; done: number; pct: number | null; fines: number; confirmed_shifts: number;
    active_shifts: number; sum_fact: number; sum_hours: number; people: number; units_per_hour: number | null;
  };
  weekdays: AnalyticsWeekday[];
  problems: { user_id: number; name: string; reasons: string[] }[];
}

/** 25.12 (ТЗ «Пешеходы» №2): слой «Эффективность» — только расчёт и рекомендации, статусы LADDER и деньги
 * не трогает. Личная цель = запрос × min(1, выдано команде ÷ план команды) за день. */
export type EffZone = "low" | "norm" | "high" | null;
export type EffDirection = "up" | "down" | "flat" | null;

export interface EfficiencyPerson {
  user_id: number; name: string; username: string | null; telegram_id: number; blocked: boolean;
  ladder_status: LadderStatus | null;
  requested: number; goal: number; done: number; accepted: number;
  confirmed_shifts: number; active_shifts: number; hours: number;
  fulfillment_pct: number | null; raw_pct: number | null;
  units_per_hour: number | null; quality_pct: number | null;
  score: number | null; zone: EffZone; zone_ru: string | null; flags: string[];
  dynamics: { fulfillment: EffDirection; units_per_hour: EffDirection };
  recommendation: string;
}

export interface EfficiencyPoint {
  name: string; registered: boolean; point_id: number | null;
  requested: number; done: number; confirmed_shifts: number; people: number; hours: number;
  units_per_hour: number | null; norm_share: number | null; zone: EffZone; zone_ru: string | null;
  bonus_tiers: number; bonus_days: number[]; bonus_max: number | null; created_at: string | null;
}

export interface EfficiencyLeader {
  leader_id: number; name: string; people: number;
  requested: number; done: number; hours: number;
  avg_fulfillment_pct: number | null; units_per_hour: number | null; avg_quality_pct: number | null;
  dynamics: { fulfillment: EffDirection; units_per_hour: EffDirection };
}

export interface EfficiencyCandidate {
  user_id: number; name: string; requested_at: string;
  window: { from: string; to: string };
  own: { requested: number; done: number; hours: number; units_per_hour: number | null };
  training: { count: number; statuses: Record<string, number> };
  assigned_people: number;
}

export interface Efficiency {
  from: string; to: string; prev_from: string; prev_to: string;
  settings: { norm_uph: number; low_pct: number; high_pct: number; weight_fulfillment: number;
              weight_uph: number; weight_quality: number; tolerance_hours: number };
  team: {
    people: number; requested: number; done: number; hours: number;
    units_per_hour: number | null; norm_share: number | null; zone: EffZone; zone_ru: string | null;
    issued: number; issued_days: number; days: number; fulfillment_pct: number | null;
    prime_uph: number | null; prime_count: number; summary: string;
    skipped: { no_start: number; no_report: number; before_start: number; non_positive: number; manual: number };
    dynamics: { fulfillment: EffDirection; units_per_hour: EffDirection };
  };
  people: EfficiencyPerson[];
  points: EfficiencyPoint[];
  trainers: EfficiencyLeader[];
  instructors: EfficiencyLeader[];
  candidates: EfficiencyCandidate[];
}

/** 09.12: индивидуальная карточка аналитики */
export interface AnalyticsCard {
  user: { id: number; name: string; username: string | null; telegram_id: number; blocked: boolean };
  from: string;
  to: string;
  quality: { weeks: AnalyticsQualityWeek[]; truncated: boolean };
  volumes: {
    requested: number; done: number; pct: number | null;
    confirmed_shifts: number; active_shifts: number; shifts: number; cancelled: number;
  };
  fines: {
    total: number; units: number; count: number;
    by_source: Record<string, number>; by_status: Record<string, number>;
  };
  productivity: {
    units_per_hour: number | null; tolerance_hours: number; counted_shifts: number;
    sum_fact: number; sum_hours: number;
    skipped: { no_start: number; no_report: number; before_start: number; non_positive: number; manual: number };
    items: AnalyticsProdItem[];
  };
  underwork: { days: number; shortfall: number; items: AnalyticsUnderworkDay[] };
}

export interface PenaltyRow {
  shift_id: number;
  kind: "final_cancel" | "report" | "no_show" | "manual" | "payout" | "attendance";
  status: "fined" | "waived" | null;
  date: string;
  user_id: number;
  name: string;
  username: string | null;
  reason: string;
  amount: number | null;
  set_by: string | null;
  set_at: string | null;
}

export interface ScheduleSettings {
  weekly_attendance_quota: number;
  show_colleague_names: boolean;
  /** 08.12: hide colleagues' shift times / points from employees (independent of names) */
  hide_colleague_times: boolean;
  hide_colleague_locations: boolean;
  /** 19.11: «Запретить самостоятельно выбирать точку» — plain employees book the day without a point */
  shift_point_locked: boolean;
  /** 11.12: «Автоматическая оценка точек» — the system rates each weekday by the last 90 days */
  points_auto_rating: boolean;
  /** 01.12: team daily volume limits in «График» */
  team_limits_enabled: boolean;
  team_daily_limit: number;
  team_limit_days: (number | null)[] | null;
  team_limits_show_remaining: boolean;
  /** 25.12 (ТЗ «Пешеходы» №12): в заявке сверх лимита сотрудник обязан выбрать точку */
  limit_request_point: boolean;
  ladder_enabled: boolean;
  ladder_hide_names: boolean;
  ladder_block_profiles: boolean;
  ladder_group_tags: boolean;
  /** 16.12 (ТЗ): с какого статуса открывается заявка на инструкторство */
  ladder_instructor_from: LadderStatus;
  /** 10.12/19.12: новогодняя тема владельца — праздничное оформление (цвета, гирлянда, герои) во всех разделах у всех */
  festive_theme: boolean;
  /** 19.12: снег поверх экранов — отдельный тумблер, не зависит от новогодней темы */
  snow_enabled: boolean;
  /** 09.12: аналитика — погрешность (часы), вычитаемая из времени сдачи отчёта при расчёте ед/час; 0 — выключена */
  analytics_tolerance_hours: number;
  /** 25.12 (ТЗ «Пешеходы» №2): слой «Эффективность» — норма ед/час, зоны статуса и веса оценки (сумма = 100) */
  eff_norm_uph: number;
  eff_low_pct: number;
  eff_high_pct: number;
  eff_weight_fulfillment: number;
  eff_weight_uph: number;
  eff_weight_quality: number;
  /** 25.12 (ТЗ «Пешеходы» №10): напоминания о промежуточных скриншотах — каждые N часов от начала смены
   * (0 — выкл.) и итоговый скриншот за день ('' — выкл.) */
  workcheck_remind_every_hours: number;
  workcheck_final_time: string;
  /** ТЗ №22: finished goals and events move to «Архив» after this many days */
  feed_hide_after_days: number;
  /** recruiting: units of the internship and of the second stage (the referrer's bonuses) */
  internship_units: number;
  /** ТЗ 27.10 §8: referral links (and their QR codes) change this often, minutes */
  link_ttl_minutes: number;
  /** ТЗ 27.10 §26: «Основная команда» from this many confirmed work days */
  main_team_days: number;
  groups_auto_invite: boolean;
  groups_check_time: string;
  /** 18.12: направления опыта работы «с людьми» в анкете кандидата — редактируемый список */
  experience_directions: string[];
  /** 18.12 (ТЗ онбординга §9): through how many hours without an answer the reminder goes and the request is overdue */
  reply_reminder_hours: number;
  reply_overdue_hours: number;
  second_stage_units: number;
  training_cancel_limit: number;
  attendance_check_enabled: boolean;
  attendance_check_time: string;
  daily_mark_enabled: boolean;
  daily_mark_reminder_time: string;
  daily_mark_deadline: string;
  eve_reminder_enabled: boolean;
  eve_reminder_time: string;
  auto_raspred_enabled: boolean;
  auto_raspred_time: string;
  week_reminder_enabled: boolean;
  week_reminder_weekday: number;
  week_reminder_time: string;
  fact_request_enabled: boolean;
  fact_request_delay: number;
  weekly_report_enabled: boolean;
  weekly_report_time: string;
  backup_enabled: boolean;
  backup_time: string;
  report_reminder_enabled: boolean;
  report_reminder_lead: number;
  report_digest_enabled: boolean;
  report_digest_time: string;
  report_digest_to: "owners" | "admins" | "staff";
  global_actual_evening_enabled: boolean;
  global_actual_evening_time: string;
  global_actual_morning_enabled: boolean;
  global_actual_morning_time: string;
  rate_base: number;
  rate_lazy: number;
  lazy_threshold: number;
  /** 10.12: допуск недобора выдачи команды, % — день копится при выдаче ≥ (100 − допуск)% плана */
  lazy_day_tolerance: number;
  /** 25.12 (ТЗ «Пешеходы» №1): правило v3 — «налог на недобор»; по умолчанию выключено, включение фиксирует
   *  границу «с сегодня» (дни до неё — по прежним правилам), выключение границу стирает */
  lazy_shortfall_tax: boolean;
  /** 25.12: личный допуск недовыполнения, % цели — включительно, налога нет */
  lazy_allowance_pct: number;
  /** 25.12: кратность налога — единицы = пол(недобор × кратность), 1–100 */
  lazy_tax_multiplier: number;
  trainer_commission: number;
  instructor_commission: number;
  /** ТЗ 27.10 §25: a piece costs at most this, the trainer and the instructor share what's above the common rate */
  piece_cap: number;
  /** ТЗ 27.10 §42: rubles per paid «Яндекс Алиса» execution (owners only) */
  alice_rate?: number;
  /** ТЗ «Яндекс Плюс»: rubles per paid «Яндекс Плюс» execution, its own (owners only) */
  plus_rate?: number;
  /** owners only: what the business gets per piece (the owner's earnings in payouts) */
  revenue_per_piece?: number;
  /** 25.12 (ТЗ «Пешеходы» №15): «Сообщение от администратора» уходит после фиксации выплаты (текст —
   * шаблон payout_commit_notice); off — не отправляется */
  payout_commit_notice_enabled: boolean;
  /** 19.11: service notices to managers are grouped into one digest instead of pinging every time */
  staff_digest_enabled: boolean;
  /** how often the digest flushes: 15|30|60|120|180|360|720|1440 minutes */
  staff_digest_every_min: number;
  /** the notices come without sound and vibration, in both modes */
  staff_digest_silent: boolean;
  /** during the night window the digest only accumulates and comes when they end */
  staff_digest_quiet: boolean;
  staff_digest_quiet_from: string;
  staff_digest_quiet_to: string;
}

export interface PaymentProfile {
  phone: string;
  bank: string;
  /** «Другой банк» + the name the person wrote (ТЗ 28.10 В22) */
  bank_option?: string;
  bank_name?: string | null;
  recipient: string | null;
  updated_at: string;
}

/** ТЗ 28.10 §7: the employee's data that goes through the admin's review */
export interface PersonData {
  last_name: string | null;
  first_name: string | null;
  middle_name: string | null;
  age: number | null;
  metro: string | null;
  min_days: number | null;
  work_days: number[];
}

export type ProfileStatus = "complete" | "incomplete" | "pending" | "rejected";

export interface ProfileRequest {
  id: number;
  kind: "profile" | "payment" | "contacts";
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  data: Record<string, unknown>;
  old: Record<string, unknown> | null;
  status: "pending" | "approved" | "rejected" | "stale";
  created_at: string;
  decided_at: string | null;
  reason: string | null;
}

export interface ProfileView {
  profile: PersonData;
  draft: PersonData;
  missing: string[];
  state: { status: ProfileStatus; reason: string | null };
  pending: ProfileRequest | null;
  rejected: ProfileRequest | null;
  weekdays: string[];
  titles: Record<string, string>;
  history?: { at: string; by: string; how: string | null; old: PersonData | null; new: PersonData | null }[];
  can_edit?: boolean;
}

export interface PaymentView {
  profile: PaymentProfile | null;
  banks: string[];
  pending: ProfileRequest | null;
  rejected: ProfileRequest | null;
}

/** 10.12: contacts for calls — the numbers a superior confirmed after calling them */
export interface Contact {
  id: number;
  phone: string;
  /** +7 900 123-45-67 — as it is read */
  pretty: string;
  /** «Запасной», «Жена» — the person's note for the caller */
  label: string | null;
  /** the first of the list — rung first */
  primary: boolean;
  /** tel:+7… — the call link */
  tel: string;
}

export interface ContactInput {
  phone: string;
  label?: string | null;
}

export type ContactsData = { contacts: (ContactInput & { pretty?: string })[] };

/** 25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» — sent «Отправлен» → waiting «Ждёт номер» →
 * done «Выполнен» (контакты подтверждены) либо cancelled «Отменён» руководителем. */
export interface ContactReplacement {
  id: number;
  user_id: number;
  status: "sent" | "waiting" | "done" | "cancelled";
  status_label: string;
  reason: string | null;
  created_at: string;
  seen_at: string | null;
  decided_at: string | null;
  cancelled_at: string | null;
  requested_by: string | null;
}

export interface ContactsView {
  contacts: Contact[];
  state: { status: ProfileStatus; reason: string | null };
  pending: (Omit<ProfileRequest, "data" | "old"> & { data: ContactsData; old: ContactsData | null }) | null;
  rejected: (Omit<ProfileRequest, "data" | "old"> & { data: ContactsData; old: ContactsData | null }) | null;
  /** 25.12 (№16): активная заявка на замену номера — плашка у сотрудника, статус в карточке руководителя */
  replacement?: ContactReplacement | null;
  max?: number;
  /** the manager's card: the numbers may be written at once */
  can_edit?: boolean;
  history?: { at: string; by: string; how: string | null; old: { contacts: string[] } | null; new: { contacts: string[] } | null }[];
}

/** 10.12: «Обзвон» — how the call ended; null — the call has started, the result is not marked yet */
export type CallResult = "yes" | "no" | "later" | "no_answer" | "wrong";

export interface CallLine {
  id: number;
  result: CallResult | null;
  note: string | null;
  started_at: string;
  decided_at: string | null;
  contact_id: number | null;
  caller: string | null;
}

export interface CallPerson extends User {
  network?: string;
  contacts: Contact[];
  /** the person sent their numbers again — a request is waiting for the manager's decision */
  contacts_pending: boolean;
  /** the person's record of the day being called about */
  shift: Shift | null;
  call: CallLine | null;
  attempts: number;
}

export interface CallList {
  day: string;
  today: string;
  items: CallPerson[];
  results: Record<CallResult, string>;
}

export interface PayoutRates {
  rate_base: number;
  rate_lazy: number;
  lazy_threshold: number;
  trainer_commission: number;
  instructor_commission: number;
  piece_cap: number;
}

export interface PayoutRow {
  user_id: number;
  name: string;
  role: Role;
  /** 30.11: the person is blocked — shown only with «Показывать заблокированных», badge in the row */
  blocked?: boolean;
  network: string | null;
  /** 09.12: группировка в мастере — сеть и инструктор человека */
  network_id?: number | null;
  instructor_id?: number | null;
  phone: string | null;
  bank: string | null;
  recipient: string | null;
  personal_volume: number;
  team_volume: number;
  base_calc: number;
  bonuses: number;
  fines: number;
  deductions: number;
  total: number;
  carried_debt: number;
  has_deductions: boolean;
  /** 24.11: the open deductions and fines (oldest first) — the wizard subtracts them from the typed
   * amount live, before any «Пересчитать»; the same order the server settles on commit */
  open_debts?: { id: number; type: "deduction" | "fine"; amount: number; pieces?: number | null; event_date: string }[];
  /** pieces × the person's rate of each day */
  pieces_pay: number;
  /** the trainer's ladder money for the network */
  commission: number;
  /** step_rate — the ladder's rate, rate — what is paid within the shared delta */
  commission_days?: { date: string; volume: number; step_volume: number; step_rate?: number; rate: number; amount: number }[];
  commission_kind?: "trainer" | "instructor" | null;
  /** ТЗ 27.10 §25: piece_cap − the common rate, shared by the trainer and the instructor */
  delta?: number;
  rates?: { rate_base: number; rate_lazy: number; lazy_threshold: number };
  /** «налог на лень» (ТЗ 27.10 §21): min(P, L) pieces at the lazy rate, the rest at the full one */
  lazy_units: number;
  full_units?: number;
  lazy_before: number | null;
  lazy_after?: number;
  rate_base: number | null;
  rate_lazy: number | null;
  /** fine units taken by this payout (their rubles are in `fines`) */
  fine_units?: number;
  /** 18.11: what the team PLANNED for the period — a reference next to the fact */
  plan_volume?: number;
  /** 18.11: the owner's hand-entered amount and the units derived from it (amount / the person's rate) */
  entered_amount?: number | null;
  entered_units?: number | null;
  /** 18.11: what the shifts alone would have paid — the reference under the amount field */
  auto_pay?: number;
  /** 18.11: a trainee's internship — `take` of this payout's units goes to the goal, `left` is still missing */
  internship?: { app_id: number; target: number; left: number; take: number } | null;
  /** 12.12: команда тренера/инструктора работала в периоде — галочка включается сама, даже если он не работал */
  team_active?: boolean;
  /** 12.12: оплаченные прошлыми выплатами штуки за период (три показателя: план / сделано / оплачено) */
  paid_volume?: number;
  /** 18.11: the manual commission aggregate {volume, step_rate, rate, amount} of the included people's units */
  commission_detail?: { volume: number; step_rate: number; rate: number; amount: number } | null;
  /** 25.12 (ТЗ «Пешеходы» №15): расшифровка командной выплаты тренера/инструктора — одной карточкой */
  team_math?: {
    kind: "trainer" | "instructor"; gross_units: number; intern_units: number; lost_units: number;
    fines: number; deductions: number; volume: number; step_rate: number; rate: number; delta: number; amount: number;
  } | null;
}

/** The owner's side of a payout (customer round B). */
export interface PayoutSummary {
  pieces: number;
  revenue_per_piece: number;
  revenue: number;
  pieces_pay: number;
  commission: number;
  bonuses: number;
  withheld: number;
  paid: number;
  owner: number;
}

/** 18.11: «Заполнить по фото» — a row of the accountant's report matched to the team. */
export interface ParsedReportRow {
  /** the name as written on the photo */
  text: string;
  amount: number;
  /** 12.12: the model saw the person but couldn't read the sum — the owner types it (amount is 0) */
  no_amount?: boolean;
  matched: boolean;
  /** 12.12: matched by the first name — the surname is spelled differently on the photo; the pair is flagged */
  by_name?: boolean;
  user_id: number | null;
  name: string | null;
  role?: Role | null;
  /** close candidates for the manual picker */
  alternatives: { user_id: number; name: string }[];
}

/** 18.12: лимит распознаваний — сколько осталось до перерыва и когда перерыв закончится (бэкенд, ocr.budget). */
export interface OcrBudget {
  limit: number;
  /** сколько распознаваний осталось до перерыва; null — лимит не считается */
  left: number | null;
  /** столько последних уходят только после вопроса приложению (409 ocr_confirm) */
  reserve: number;
  paused: boolean;
  /** перерыв выставил сам OpenCode (отказ): его замок неизвестной длины, `until` — не раньше чем */
  refused?: boolean;
  /** конец перерыва, ISO со смещением по времени бота; null — перерыва нет */
  until: string | null;
  until_hm: string | null;
}

export interface ParsedReport {
  rows: ParsedReportRow[];
  /** lines dropped on purpose: «тренерские», «Итого», headers */
  dropped: string[];
  /** 18.12: это фото уже распознавали — показан прежний результат, лимит не потрачен */
  cached?: boolean;
  ocr_budget?: OcrBudget | null;
}

/** 25.12 (ТЗ «Пешеходы» №10): «Замеры» — промежуточный результат человека по скриншоту. Один замер — одна
 * строка; сомнительное распознавание живёт черновиком (status draft, ничего не записано) до подтверждения. */
export interface WorkCheck {
  id: number;
  user_id: number | null;
  user_name: string | null;
  shift_id: number | null;
  point: string | null;
  kind: "cumulative" | "increment";
  /** распознанные/введённые единицы (для increment — дельта) */
  units: number | null;
  /** накопительный итог на момент замера */
  total: number | null;
  growth: number | null;
  /** часов от начала смены; null — смены нет или замер раньше начала */
  hours: number | null;
  uph: number | null;
  plan_units: number | null;
  issued_team: number | null;
  done_team: number | null;
  event_id: number | null;
  note: string | null;
  status: "draft" | "confirmed" | "corrected";
  supersedes_id: number | null;
  measured_at: string | null;
  created_at: string;
  confirmed_at: string | null;
  photo_url: string | null;
  /** причины сомнительного распознавания (только у черновика) */
  reasons: string[];
  reason_texts: string[];
  /** что распознано: имя со скриншота и строки модели */
  ocr_name: string | null;
  ocr_rows: { text: string | null; matched: boolean; user_id: number | null; value: number | null }[];
}

/** Итог дня по человеку: итог последнего замера, суммарный прирост, ед/час и % запроса. */
export interface WorkCheckPerson {
  user_id: number;
  user_name: string | null;
  total: number | null;
  growth: number;
  hours: number | null;
  uph: number | null;
  plan_units: number | null;
  pct_request: number | null;
  checks: number;
}

export interface WorkCheckDay {
  day: string;
  items: WorkCheck[];
  people: WorkCheckPerson[];
  /** командный результат из day_actuals: выдано / сделано */
  team: { plan: number; actual: number; met: boolean; pct: number | null } | null;
}

export interface PayoutItem extends Omit<PayoutRow, "has_deductions" | "commission_days" | "rates"> {
  id: number;
  base: number;
}

export interface PayoutBatch {
  id: number;
  title: string;
  period_from: string;
  period_to: string;
  total: number;
  created_at: string;
  rates: PayoutRates;
  proof_media: string[];
  deduction_media: string[];
  items: PayoutItem[];
  summary?: PayoutSummary | null;
  // ТЗ 28.10 §25
  product?: Product | null;
  status?: "processed" | "annulled";
  version?: number;
  network_id?: number | null;
  annulled_at?: string | null;
  annul_reason?: string | null;
  annulled_by_name?: string | null;
  money_sent?: number | null;
  versions?: { version: number; created_at: string; by: string | null; note: string | null }[];
  tasks?: { id: number; status: string; user_id: number }[];
}

/** 25.12 (ТЗ «Пешеходы» №15): серверный черновик мастера выплат — состояние переживает закрытие вкладки
 * и перезапуск; revision защищает от затирания двух вкладок; committed — выплата из этого черновика. */
export interface PayoutDraft {
  id: number;
  state: Record<string, unknown>;
  revision: number;
  committed_batch_id: number | null;
  committed_at: string | null;
  created_at: string;
  updated_at: string;
}

/** 25.12 (ТЗ №15, §23 п. 12–13): строка «Переводов» — ручные отметки «Выплачено» без банковской интеграции. */
export interface PayoutMarkEntry {
  id: number;
  amount: number;
  comment: string | null;
  marked_by_name: string | null;
  marked_at: string;
  undone_at: string | null;
  undone_by_name: string | null;
}

export interface PayoutTransferItem {
  id: number;
  user_id: number;
  name: string;
  recipient: string | null;
  phone: string | null;
  bank: string | null;
  amount: number;
  paid: number;
  remaining: number;
  status: "unpaid" | "partial" | "paid";
  marks: PayoutMarkEntry[];
}

export interface PayoutTransfers {
  batch_id: number;
  title: string;
  status: string;
  items: PayoutTransferItem[];
  banks: { bank: string; people: number; paid_people: number; total: number; paid: number; closed: boolean }[];
  progress: { people: number; paid_people: number; total: number; paid: number; left_transfers: number };
}

export interface Broadcast {
  id: number;
  audience: string;
  text: string;
  html: string | null;
  signed: number;
  recipients: number;
  delivered: number;
  created_at: string;
  first_name: string | null;
  last_name: string | null;
  require_ack: number;
  media_file_id: string | null;
  media_kind?: "photo" | "video";
  network_id: number | null;
  read: number;
  /** «Возможность ответить»: how many people replied */
  allow_reply?: number;
  replied?: number;
  /** the photo or video, signed — to see the sent message in full */
  media_url?: string | null;
  /** ТЗ 28.10 §13: the header the message carried («Сообщение от тренера» + name), as plain text */
  signature_text?: string | null;
  /** 19.11: the read deadline — minutes given, the absolute moment it passed and how many were auto-fined */
  ack_deadline_min?: number | null;
  ack_fine_units?: number | null;
  ack_deadline_at?: string | null;
  fined?: number;
  /** 11.12: «Опрос» — this broadcast is a poll */
  poll_id?: number | null;
  poll_status?: "active" | "closed" | null;
  poll_voted?: number;
  poll_deadline_at?: string | null;
  /** 11.12: правка/удаление отправленного */
  deleted_at?: string | null;
  edited_at?: string | null;
}

export interface BroadcastTemplate {
  id: number;
  title: string;
  html: string;
  author: string | null;
  can_edit: boolean;
}

export interface BroadcastReply {
  text: string | null;
  created_at: string;
  photos: number;
  videos: number;
}

export interface BroadcastPerson {
  id: number;
  name: string;
  working: boolean;
  admin: boolean;
  network_id: number | null;
  network: string | null;
  /** has a shift or a day off tomorrow */
  marked_tomorrow: boolean;
  /** 18.11: stands in the schedule today / tomorrow (an active shift, like the «Распред») */
  shift_today: boolean;
  shift_tomorrow: boolean;
}

export interface Receipt {
  user_id: number;
  name: string;
  username: string | null;
  telegram_id: number;
  delivered: boolean;
  read_at: string | null;
  reminders: number;
  reminded_at: string | null;
  /** 19.11: the auto-fine for missing the read deadline took this delivery already */
  fined_at: string | null;
  replies: BroadcastReply[];
}

export interface BroadcastDraft {
  audiences: string[];
  html: string;
  signed: boolean;
  network_id: number | null;
  user_ids: number[] | null;
  require_ack: boolean;
  media_file_id: string | null;
  /** only those of the chosen who haven't marked tomorrow (no shift, no day off) */
  only_unmarked_tomorrow?: boolean;
  media_kind?: "photo" | "video";
  allow_reply?: boolean;
  /** 19.11: the read deadline and the fine in units for missing it (null — no deadline; units null — tracking only) */
  ack_deadline_min?: number | null;
  ack_fine_units?: number | null;
  /** 11.12: «Опрос» — when present the broadcast is a poll */
  poll?: PollDraft | null;
}

/** 11.12: «Опрос» в рассылке — голосование в Mini App (кнопка бота «Пройти опрос» открывает экран). */
export interface PollOption {
  id: number;
  text: string;
  suggested_by: number | null;
  /** только при закрытии (или автору) — правильный ответ викторины */
  correct?: boolean;
}

export interface PollResultOption {
  id: number;
  text: string;
  votes: number;
  voters: string[];
  suggested_by: number | null;
  correct?: boolean;
}

export interface PollResults {
  total_voters: number;
  recipients: number;
  options: PollResultOption[];
  /** 11.12: не проголосовавшие — только автору/администратору */
  non_voters?: { user_id: number; name: string }[];
}

export interface Poll {
  id: number;
  broadcast_id: number;
  question: string;
  description_html: string | null;
  description?: string | null;
  media_url: string | null;
  media_kind: "photo" | "video" | null;
  multiple: boolean;
  show_names: boolean;
  allow_suggest: boolean;
  allow_change: boolean;
  random_order: boolean;
  quiz: boolean;
  deadline_at: string | null;
  deadline_min?: number | null;
  deadline_value?: number | null;
  deadline_unit?: "sec" | "min" | "hour" | "day" | null;
  phase: "active" | "closed";
  closed_reason: "deadline" | "manual" | null;
  visibility?: "auto" | "shown" | "hidden";
  version?: number;
  deleted_at?: string | null;
  can_manage?: boolean;
  reward_type?: "money" | "lp" | "prize" | "none";
  reward_amount?: number | null;
  reward_text?: string | null;
  penalty_type?: "money" | "lp" | "none";
  penalty_amount?: number | null;
  options: PollOption[];
  my: {
    voted: boolean;
    option_ids: number[];
    can_vote: boolean;
    can_change: boolean;
    can_suggest: boolean;
    suggestions_left: number;
  };
  results: PollResults | null;
}

export interface PollOptionDraft {
  text: string;
  correct?: boolean;
}

export interface PollDraft {
  question: string;
  description?: string | null;
  options: PollOptionDraft[];
  multiple?: boolean;
  show_names?: boolean;
  allow_suggest?: boolean;
  allow_change?: boolean;
  random_order?: boolean;
  quiz?: boolean;
  deadline_min?: number | null;
  deadline_value?: number | null;
  deadline_unit?: "sec" | "min" | "hour" | "day" | null;
  reward_type?: "money" | "lp" | "prize" | "none";
  reward_amount?: number | null;
  reward_text?: string | null;
  penalty_type?: "money" | "lp" | "none";
  penalty_amount?: number | null;
  idempotency_key: string;
}

export type AdminAction = "force_cancel" | "force_restore" | "approve_urgent" | "reject_urgent";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    /** 18.12: the rest of the error answer — e.g. `ocr_budget` comes with ocr_limit / ocr_confirm */
    public data: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

export const newKey = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(16).slice(2)}-${Math.random().toString(16).slice(2)}`;

/** 09.12: a call must not hang forever on a poor mobile connection — 20 s for everything, 60 s for a file,
 * 120 s for the payout photo (the model behind the server may think for up to 90 s). */
const TIMEOUT_MS = { call: 20_000, upload: 60_000, photo: 120_000 } as const;

let authLost: (() => void) | null = null;
/** 09.12: the shell subscribes to swap the whole app for the «обновите приложение» screen once the signature is stale. */
export function onAuthLost(listener: (() => void) | null) {
  authLost = listener;
}

/** 11.12: exported for lib/fund-api.ts — the fund's calls live in its own lazy chunk, the first load does not grow. */
export async function request<T>(path: string, init: RequestInit = {}, timeoutMs: number = TIMEOUT_MS.call): Promise<T> {
  let res: Response;
  const guard = new AbortController();
  const timer = setTimeout(() => guard.abort(), timeoutMs);
  try {
    res = await fetch(path, {
      ...init,
      signal: guard.signal,
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Init-Data": initData(),
        ...(init.headers ?? {}),
      },
    });
  } catch {
    if (guard.signal.aborted) throw new ApiError(0, "timeout", "Сервер долго не отвечает. Проверьте связь и повторите ещё раз.");
    throw new ApiError(0, "network", "Нет связи с сервером. Проверьте интернет.");
  } finally {
    clearTimeout(timer);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const code = data.code ?? "error";
    // 09.12: the Mini App was opened more than a day ago — Telegram does not refresh the signature inside the page
    if (res.status === 401 && code === "init_data_expired") authLost?.();
    const detail = typeof data.detail === "string" ? data.detail : "Что-то пошло не так";
    throw new ApiError(res.status, code, detail, data);
  }
  return data as T;
}

/** Raw file body (a compressed screenshot); parameters go in the query string. */
export const upload = <T>(path: string, file: Blob | null, timeoutMs: number = TIMEOUT_MS.upload) =>
  request<T>(path, { method: "POST", body: file ?? undefined, headers: { "Content-Type": file?.type || "application/octet-stream" } },
    timeoutMs);

export const post = <T>(path: string, body: object) => request<T>(path, { method: "POST", body: JSON.stringify(body) });
export const patch = <T>(path: string, body: object) => request<T>(path, { method: "PATCH", body: JSON.stringify(body) });
const put = <T>(path: string, body: object) => request<T>(path, { method: "PUT", body: JSON.stringify(body) });

type ShiftResponse = { shift: Shift | null; changed: boolean };

export const api = {
  me: () => request<Me>("/api/me"),
  setWorkStatus: (work_status: User["work_status"]) =>
    patch<{ user: User }>("/api/me/work-status", { work_status, idempotency_key: newKey() }),
  setNotify: (enabled: boolean) => patch<{ user: User }>("/api/me/notifications", { enabled }),
  points: () => request<{ items: Point[] }>("/api/points"),
  submitReport: (id: number, fact_volume: number, photo: Blob, key: string) =>
    upload<ShiftResponse>(`/api/shifts/${id}/report?fact_volume=${fact_volume}&idempotency_key=${key}`, photo),
  myPenalties: () =>
    request<{
      items: { id: number; kind: string; shift_date: string; penalty_amount: number | null; reason: string }[];
    }>("/api/me/penalties"),
  paymentProfile: () => request<PaymentView>("/api/me/payment-profile"),
  myProfile: () => request<ProfileView>("/api/me/profile"),
  submitProfile: (body: PersonData, key: string) => post<ProfileView>("/api/me/profile", { ...body, idempotency_key: key }),
  /** 10.12: the numbers for calls go to the managers for a confirmation after a call */
  myContacts: () => request<ContactsView>("/api/me/contacts"),
  saveContacts: (contacts: ContactInput[], key: string) =>
    post<ContactsView>("/api/me/contacts", { contacts, idempotency_key: key }),
  savePaymentProfile: (body: { phone: string; bank: string; recipient: string; bank_name?: string | null }, key: string) =>
    request<PaymentView>("/api/me/payment-profile", {
      method: "PUT",
      body: JSON.stringify({ ...body, idempotency_key: key }),
    }),
  events: () => request<{ items: LiveEvent[] }>("/api/events"),
  /** 25.12 (ТЗ «Пешеходы» №17): `autostart` — «Начать обучение» goes at once, without a request to the admins */
  training: () => request<{ items: Application[]; trainers: { id: number; name: string }[]; points: string[]; autostart: boolean }>("/api/training"),
  manuals: () => request<{ items: ManualSummary[] }>("/api/manuals"),
  manual: (id: number) => request<{ manual: ManualRead }>(`/api/manuals/${id}`),
  manualRead: (id: number, sectionId: number) => post<{ manual: ManualRead }>(`/api/manuals/${id}/sections/${sectionId}/read`, {}),
  /** 25.12 (ТЗ «Пешеходы» №17): with the right «Начинать обучение без согласования» `kind: "start"` begins the
   *  training at once — then `request` is null and `started` says whether it began */
  trainingRequest: (id: number, body: { kind: TrainingRequestKind; reason?: string | null; date?: string; time?: string;
    location?: string; trainer_id?: number }, key: string) =>
    post<{ request: TrainingRequest | null; application: Application; started?: boolean }>(`/api/training/${id}/request`, { ...body, idempotency_key: key }),
  trainingConfirm: (id: number, key: string) => post<{ application: Application }>(`/api/training/${id}/confirm`, { idempotency_key: key }),
  /** ТЗ 30.10 §2: the trainer sets or changes the date of their own candidate; 18.12: `force` — «Всё равно назначить»
   *  past the recommended load (without it the server answers 409 `trainer_overloaded`) */
  trainingSchedule: (id: number, body: { date: string; time: string; location: string; force?: boolean }, key: string) =>
    post<{ application: Application; changed: boolean }>(`/api/training/${id}/schedule`, { ...body, idempotency_key: key }),
  /** 18.12 (ТЗ онбординга §4): the trainers who can be marked ready for the date (none — today), each one's load
   *  on it, and who is assigned; whoever leads the onboarding or has «Обучение» reads it */
  trainingDay: (day?: string) => request<TrainingDay>(day ? `/api/training-day?day=${day}` : "/api/training-day"),
  /** ТЗ 30.10 §5: the trainer cancels — the candidate goes back to «Ожидают рассмотрения» */
  trainingCancel: (id: number, reason: string, key: string) =>
    post<{ application: Application; changed: boolean }>(`/api/training/${id}/cancel`, { reason, idempotency_key: key }),
  trainingFinish: (id: number, key: string) => post<{ application: Application }>(`/api/training/${id}/finish`, { idempotency_key: key }),
  event: (id: number) => request<{ event: LiveEvent }>(`/api/events/${id}`),
  submitEntry: (id: number, value: number, photo: Blob, key: string) =>
    upload<{ event: LiveEvent; changed: boolean }>(`/api/events/${id}/entries?value=${value}&idempotency_key=${key}`, photo),
  /** 10.12: «Дуэли» — the second half of the tab */
  duels: () => request<{ items: Duel[] }>("/api/duels"),
  duel: (id: number) => request<{ duel: Duel }>(`/api/duels/${id}`),
  /** «Принять» / «Отказаться»: the duel is on only with the second «yes» */
  answerDuel: (id: number, accept: boolean, key: string) =>
    post<{ duel: Duel; changed: boolean }>(`/api/duels/${id}/${accept ? "accept" : "decline"}`, { idempotency_key: key }),
  submitDuelEntry: (id: number, value: number, photo: Blob, key: string) =>
    upload<{ duel: Duel; changed: boolean }>(`/api/duels/${id}/entries?value=${value}&idempotency_key=${key}`, photo),
  /** 11.12: «Опросы» — the polls delivered to this person, and voting/suggesting in one */
  polls: () => request<{ items: Poll[] }>("/api/polls"),
  poll: (id: number) => request<{ poll: Poll }>(`/api/polls/${id}`),
  votePoll: (id: number, option_ids: number[], key: string) =>
    post<{ poll: Poll; changed: boolean }>(`/api/polls/${id}/vote`, { option_ids, idempotency_key: key }),
  suggestPoll: (id: number, text: string, key: string) =>
    post<{ poll: Poll; changed: boolean }>(`/api/polls/${id}/suggest`, { text, idempotency_key: key }),
  goals: () => request<{ items: Goal[] }>("/api/goals"),
  archive: () => request<{ events: LiveEvent[]; goals: Goal[] }>("/api/archive"),
  joinGoal: (id: number) => post<{ goal: Goal }>(`/api/goals/${id}/join`, {}),
  register: (form: ApplicationForm) => post<{ application: { status: ApplicationStatus } }>("/api/register", form),
  /** 18.12 (ТЗ онбординга §8): the candidate rewrites their questionnaire — the same application, the block of
   * experience is required; `applicationId` protects from saving over another one */
  updateApplication: (form: ApplicationForm, applicationId?: number | null) =>
    post<{ application: { status: ApplicationStatus; updated_at: string | null; form: ApplicationForm } }>(
      "/api/me/application", { ...form, priority: undefined, application_id: applicationId ?? undefined }),
  /** the link changes every `ttl_minutes` (ТЗ 27.10 §8): the old one and its QR stop working */
  referrals: () => request<{ link: string | null; expires_at: string; seconds_left: number; ttl_minutes: number;
    items: Referral[]; targets: { internship_units: number; second_stage_units: number } }>("/api/me/referrals"),
  referralQr: () => request<{ svg: string; link: string; expires_at: string; seconds_left: number }>("/api/me/referrals/qr"),
  // 19.11: the referrer hides their own referral from the list («Скрыть», «Вернуть» from «Скрытые»)
  hideReferral: (id: number, on: boolean, key: string) =>
    post<{ ok: boolean }>(`/api/me/referrals/${id}/hide`, { on, idempotency_key: key }),
  /** ТЗ 27.10 §11: a person without a username — the bot sends a card with a link to the profile */
  profileLink: (telegram_id: number) => post<{ sent: boolean; opens: boolean | null; bot_username: string | null }>("/api/profile-link", { telegram_id }),
  work: () => request<{ items: { product: Product; title: string }[] }>("/api/work"),
  /** «Работа» → «Яндекс Алиса» / «Яндекс Плюс»: one set of calls, the product in the path */
  alice: (p: Product = "alice") =>
    request<{ task: AliceTask | null; has_qr: boolean; stats: AliceStats; history: AliceTask[] }>(`/api/work/${p}`),
  aliceStart: (key: string, p: Product = "alice") =>
    post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/start`, { idempotency_key: key }),
  aliceScanned: (id: number, p: Product = "alice") => post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/scanned`, {}),
  alicePhoto: (id: number, stage: number, photo: Blob, p: Product = "alice") =>
    request<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/photo/${stage}`,
      { method: "PUT", body: photo, headers: { "Content-Type": photo.type || "image/jpeg" } }),
  aliceDropPhoto: (id: number, stage: number, p: Product = "alice") =>
    request<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/photo/${stage}`, { method: "DELETE" }),
  aliceNext: (id: number, p: Product = "alice") => post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/next`, {}),
  aliceGoto: (id: number, stage: number, p: Product = "alice") =>
    post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/goto/${stage}`, {}),
  aliceFinish: (id: number, key: string, p: Product = "alice") =>
    post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/finish`, { idempotency_key: key }),
  aliceRetry: (id: number, p: Product = "alice") => post<{ task: AliceTask; stats: AliceStats }>(`/api/work/${p}/${id}/retry`, {}),
  aliceAbandon: (id: number, p: Product = "alice") => post<{ task: AliceTask | null }>(`/api/work/${p}/${id}/abandon`, {}),
  myFinances: () => request<{ summary: MoneySummary; items: Tx[] }>("/api/me/finances"),
  /** 25.12 (ТЗ «Пешеходы» №13): история выплат сотрудника и суммы «заработано / выплачено / к выплате» */
  myPayouts: () => request<{ items: MyPayout[]; totals: MyPayoutTotals }>("/api/me/payouts"),
  /** 25.12 (№13): карточка одной выплаты с расчётом */
  myPayout: (id: number) => request<MyPayout>(`/api/me/payouts/${id}`),
  week: (offset: number) => request<Week>(`/api/schedule/week?offset=${offset}`),
  history: (weeksBack = 12) =>
    request<{ weeks: { start: string; end: string; shifts: Shift[] }[] }>(`/api/history?weeks_back=${weeksBack}`),

  // every mutation carries a fresh idempotency key created when the user taps,
  // so a double tap or a network retry of the same action is applied once
  create: (shift_date: string, p: ShiftPayload, key: string) =>
    post<ShiftResponse>("/api/shifts/create", { shift_date, ...p, idempotency_key: key }),
  edit: (id: number, p: ShiftPayload, key: string) =>
    patch<ShiftResponse>(`/api/shifts/${id}`, { ...p, idempotency_key: key }),
  cancel: (id: number, key: string) => post<ShiftResponse>(`/api/shifts/${id}/cancel`, { idempotency_key: key }),
  restore: (id: number, p: ShiftPayload, key: string) =>
    post<ShiftResponse>(`/api/shifts/${id}/restore`, { ...p, idempotency_key: key }),
  preDeclareOff: (shift_date: string, key: string) =>
    post<ShiftResponse>("/api/shifts/pre-declare-off", { shift_date, idempotency_key: key }),
  clearOff: (id: number, key: string) => post<ShiftResponse>(`/api/shifts/${id}/clear-off`, { idempotency_key: key }),
  /** after the deadline: a message to the admins about this shift (the shift itself doesn't change) */
  contactAdmin: (id: number, text: string, key: string) =>
    post<{ ok: boolean }>(`/api/shifts/${id}/contact-admin`, { text, idempotency_key: key }),

  /** 01.12: individual over-limit exception requests (team daily limits) */
  limitRequest: (date: string, volume: number, comment: string | null, key: string, point?: string | null) =>
    post<{ request: LimitRequest; changed: boolean }>("/api/limit-requests",
      { date, volume, ...(comment ? { comment } : {}), ...(point ? { point } : {}), idempotency_key: key }),
  limitCancel: (id: number, key: string) =>
    post<{ request: LimitRequest; changed: boolean }>(`/api/limit-requests/${id}/cancel`, { idempotency_key: key }),
  myLimitRequests: () => request<{ items: LimitRequest[] }>("/api/limit-requests/mine"),

  // 01.12 LADDER — employee views
  ladderMe: () => request<LadderMe>("/api/ladder/me"),
  ladderInstructorRequest: (idempotency_key: string) =>
    post<{ request: InstructorRequest; changed: boolean }>("/api/ladder/instructor-request", { idempotency_key }),
  ladderInstructorCancel: (idempotency_key: string) =>
    post<{ request: InstructorRequest; changed: boolean }>("/api/ladder/instructor-request/cancel", { idempotency_key }),
  ladderHistory: (period: "week" | "month" | "all") => request<LpJournal>(`/api/ladder/me/history?period=${period}`),
  ladderStatusHistory: () => request<{ items: LadderHistoryItem[] }>("/api/ladder/me/status-history"),
  ladderLeaderboard: (network = false) =>
    request<Leaderboard>(`/api/ladder/leaderboard${network ? "?network=true" : ""}`),
  ladderUserAchievements: (userId: number) => request<{ name: string; items: UserAchievement[] }>(`/api/ladder/user/${userId}/achievements`),
  ladderMyAchievements: () => request<MyAchievements>("/api/ladder/me/achievements"),

  admin: {
    alice: (p: Product = "alice") => request<{ forum: { chat_id: number; title: string | null } | null;
      counts: Partial<Record<AliceStatus, number>>; people: { id: number; name: string }[]; rate: number; title: string;
      command: string }>(`/api/admin/alice?product=${p}`),
    aliceQueue: (q: { status?: string; user_id?: number; qr_id?: number; from?: string; to?: string; product?: Product }) =>
      request<{ items: AliceTask[] }>(`/api/admin/alice/queue?${new URLSearchParams(
        Object.entries(q).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]))}`),
    aliceDecide: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ task: AliceTask }>(`/api/admin/alice/${id}/decide`, { approve, reason, idempotency_key: key }),
    aliceQrs: (archived = false, p: Product = "alice") =>
      request<{ items: AliceQr[] }>(`/api/admin/alice/qr?archived=${archived}&product=${p}`),
    aliceQrCreate: (image: Blob, number: string, key: string, p: Product = "alice") =>
      upload<{ items: AliceQr[] }>(`/api/admin/alice/qr?idempotency_key=${encodeURIComponent(key)}&number=${encodeURIComponent(number)}&product=${p}`, image),
    aliceQrImage: (id: number, image: Blob, key: string) =>
      request<{ items: AliceQr[] }>(`/api/admin/alice/qr/${id}/image?idempotency_key=${encodeURIComponent(key)}`,
        { method: "PUT", body: image, headers: { "Content-Type": image.type || "image/jpeg" } }),
    aliceQrPatch: (id: number, body: { number?: string; archive?: boolean }, key: string) =>
      patch<{ items: AliceQr[] }>(`/api/admin/alice/qr/${id}`, { ...body, idempotency_key: key }),
    aliceAssign: (id: number, user_id: number, on: boolean, key: string) =>
      post<{ items: AliceQr[] }>(`/api/admin/alice/qr/${id}/assign`, { user_id, on, idempotency_key: key }),
    aliceQrHistory: (id: number) => request<{ items: { at: string; what: string; by: string | null }[] }>(`/api/admin/alice/qr/${id}/history`),
    aliceQueries: () => request<{ items: string[] }>("/api/admin/alice/queries"),
    aliceSetQueries: (text: string, key: string) =>
      request<{ items: string[] }>("/api/admin/alice/queries", { method: "PUT", body: JSON.stringify({ text, idempotency_key: key }) }),
    aliceStats: (from: string, to: string, p: Product = "alice") => request<{ total: AliceCounts; people: ({ user_id: number; name: string } & AliceCounts)[];
      qrs: ({ qr_id: number; number: string | null } & AliceCounts)[]; days: ({ date: string } & AliceCounts)[] }>(
      `/api/admin/alice/stats?from=${from}&to=${to}&product=${p}`),
    alicePayoutPreview: (body: { date_from: string; date_to: string; confirmed: Record<number, number>; product?: Product }) =>
      post<AliceReconcile>("/api/admin/alice/payout/preview", body),
    alicePayoutCommit: (body: { title: string; date_from: string; date_to: string; confirmed: Record<number, number>;
      proof_media: string[]; product?: Product }, key: string) =>
      post<{ batch: PayoutBatch; bank_text: string }>("/api/admin/alice/payout/commit", { ...body, idempotency_key: key }),
    userProducts: (userId: number) => request<{ items: { product: Product; title: string; active: boolean }[];
      history: { product: Product; title: string; granted_at: string; granted_by: string | null; revoked_at: string | null;
        revoked_by: string | null }[] }>(`/api/admin/team/${userId}/products`),
    setUserProduct: (userId: number, product: Product, allow: boolean, key: string) =>
      post<{ items: { product: Product; title: string; active: boolean }[]; history: { product: Product; title: string;
        granted_at: string; granted_by: string | null; revoked_at: string | null; revoked_by: string | null }[] }>(
        `/api/admin/team/${userId}/products`, { product, allow, idempotency_key: key }),
    groups: () => request<GroupsBoard>("/api/admin/groups"),
    checkGroups: () => post<GroupsBoard & { checked: number }>("/api/admin/groups/check", {}),
    groupInvite: (user_id: number, kind: GroupKind) => post<GroupsBoard>("/api/admin/groups/invite", { user_id, kind }),
    groupRemove: (user_id: number, kind: GroupKind) => post<GroupsBoard>("/api/admin/groups/remove", { user_id, kind }),
    invites: () => request<{ items: Invite[]; ttl_minutes: number }>("/api/admin/invites"),
    createInvite: (body: { label: string; ttl_minutes: number; max_uses: number | null }, key: string) =>
      post<{ invite: Invite; items: Invite[]; ttl_minutes: number }>("/api/admin/invites", { ...body, idempotency_key: key }),
    revokeInvite: (id: number, key: string) =>
      post<{ items: Invite[]; ttl_minutes: number }>(`/api/admin/invites/${id}/revoke`, { idempotency_key: key }),
    inviteQr: (id: number) => request<{ svg: string; link: string }>(`/api/admin/invites/${id}/qr`),
    rotateInvites: (key: string) =>
      post<{ rotated: { ref: number; owner: number }; items: Invite[]; ttl_minutes: number }>("/api/admin/invites/rotate",
        { idempotency_key: key }),
    accessAttempts: () => request<{ items: AccessAttempt[]; people: { id: number; name: string; username: string | null }[]; me: number }>(
      "/api/admin/access-attempts"),
    /** ТЗ 30.10 §3: «Разрешить доступ / Отправить в онбординг» — owners only */
    restoreAccess: (telegramId: number, referrerId: number | null, key: string) =>
      post<{ delivered: boolean; link: string | null; referrer: string; items: AccessAttempt[] }>("/api/admin/access-attempts/restore",
        { telegram_id: telegramId, referrer_id: referrerId, idempotency_key: key }),
    users: () => request<{ items: User[] }>("/api/admin/users"),
    points: () => request<{ items: AdminPoint[]; auto_rating: boolean }>("/api/admin/points"),
    /** 11.12: the point's statistics — month | quarter | all */
    pointStats: (id: number, period: "month" | "quarter" | "all") =>
      request<PointStats>(`/api/admin/points/${id}/stats?period=${period}`),
    createPoint: (name: string, capacity: number | null, bonus?: PointBonus | null) =>
      post<{ point: Point }>("/api/admin/points", { name, capacity, ...(bonus ? { bonus } : {}) }),
    /** 19.11: bonus — the allowance {tiers, days}; null clears it, left out — untouched.
     * 11.12: rating / capacity_days — the weekday ratings and limits {weekday: value}; null clears a weekday,
     * {} — all of them, left out — untouched */
    updatePoint: (id: number, body: { name?: string; capacity?: number; clear_capacity?: boolean; active?: boolean;
      bonus?: PointBonus | null; rating?: Record<string, PointRating | null> | null;
      capacity_days?: Record<string, number | null> | null }) => patch<{ point: Point }>(`/api/admin/points/${id}`, body),
    settings: () => request<SettingsResponse>("/api/admin/settings"),
    saveSettings: (body: Partial<ScheduleSettings>) => patch<SettingsResponse>("/api/admin/settings", body),
    broadcasts: () =>
      request<{
        items: Broadcast[];
        audiences: Record<string, string>;
        people: BroadcastPerson[];
        networks: { id: number; name: string }[];
        scope: "all" | "network";
        signer: { optional: boolean; text: string | null };
      }>("/api/admin/broadcasts"),
    broadcast: (draft: BroadcastDraft) => post<{ broadcast: Broadcast; poll?: Poll }>("/api/admin/broadcasts", draft),
    broadcastTest: (body: { html: string; signed: boolean; require_ack: boolean; media_file_id: string | null;
      media_kind: "photo" | "video"; allow_reply: boolean; poll_question?: string | null; poll_description?: string | null }) =>
      post<{ ok: boolean }>("/api/admin/broadcasts/test", body),
    pollResults: (broadcastId: number) => request<{ poll: Poll; window?: { delete_until: string | null; can_delete: boolean; can_edit: boolean } }>(`/api/admin/broadcasts/${broadcastId}/poll`),
    closePoll: (broadcastId: number, key: string) =>
      post<{ poll: Poll; changed: boolean }>(`/api/admin/broadcasts/${broadcastId}/poll/close`, { idempotency_key: key }),
    pollUpdate: (broadcastId: number, version: number, changes: Record<string, unknown>, key: string) =>
      request<{ poll: Poll; changed: boolean }>(`/api/admin/broadcasts/${broadcastId}/poll`,
        { method: "PATCH", body: JSON.stringify({ version, ...changes, idempotency_key: key }) }),
    pollVisibility: (broadcastId: number, hidden: boolean, key: string) =>
      post<{ poll: Poll; changed: boolean }>(`/api/admin/broadcasts/${broadcastId}/poll/visibility`, { hidden, idempotency_key: key }),
    pollDelete: (broadcastId: number, key: string) =>
      post<{ poll: Poll; changed: boolean; messages: { deleted: number; failed: number; expired: number } | null }>(
        `/api/admin/broadcasts/${broadcastId}/poll/delete`, { idempotency_key: key }),
    pollRemind: (broadcastId: number, userIds: number[] | null, key: string) =>
      post<{ sent: number }>(`/api/admin/broadcasts/${broadcastId}/poll/remind`, { user_ids: userIds, idempotency_key: key }),
    broadcastEdit: (id: number, html: string, mediaFileId: string | null, mediaKind: "photo" | "video", key: string) =>
      post<{ broadcast: Broadcast; changed: boolean; messages: { edited: number; failed: number } | null }>(
        `/api/admin/broadcasts/${id}/edit`, { html, media_file_id: mediaFileId, media_kind: mediaKind, idempotency_key: key }),
    broadcastDeleteSent: (id: number, key: string) =>
      post<{ broadcast: Broadcast; changed: boolean; messages: { deleted: number; failed: number; expired: number } | null }>(
        `/api/admin/broadcasts/${id}/delete-sent`, { idempotency_key: key }),
    uploadVideo: (file: Blob) => upload<{ file_id: string }>("/api/admin/media/video", file),
    /** 25.12 (ТЗ «Пешеходы» №3): tab "archived" — the archive instead of deletion, with the reasons kept */
    onboarding: (tab: "new" | "scheduled" | "internship" | "done" | "rejected" | "archived") =>
      request<{ items: Application[]; counts: Record<"new" | "scheduled" | "internship" | "done" | "rejected" | "refresh" | "waves" | "archived", number>;
        trainers: { id: number; name: string; username: string | null }[]; points: string[]; requests: TrainingRequest[];
        targets: { internship_units: number; second_stage_units: number };
        /** 18.12 (ТЗ онбординга §6): the filter «опыт в продажах» is offered — the category is in the list of directions */
        sales: boolean;
        /** 18.12 (ТЗ онбординга, этап 8): the networks to place into on «Выдать доступ» and «Принять в команду» —
         *  only for who holds the right «Сети», the rest get an empty list */
        networks: PlacementNetwork[] }>(`/api/admin/onboarding?tab=${tab}`),
    /** 18.12 (ТЗ онбординга §8): «Актуализация» — whom the request can still go to and how the sent ones stand */
    onboardingRefresh: () =>
      request<{ pool: Application[]; items: Application[]; counts: RefreshCounts }>("/api/admin/onboarding/refresh"),
    /** without ids — to everyone who can still be asked, with ids — to the chosen ones */
    sendRefresh: (ids: number[] | null, key: string) =>
      post<{ sent: number; counts: RefreshCounts }>("/api/admin/onboarding/refresh", { ids, idempotency_key: key }),
    /** 25.12 (ТЗ «Пешеходы» №3): the same request again — only to those Telegram could not write to */
    resendRefresh: (key: string) =>
      post<{ sent: number; counts: RefreshCounts }>("/api/admin/onboarding/refresh/resend", { idempotency_key: key }),
    /** 25.12 (ТЗ «Пешеходы» №8): «Напомнить ещё» — a manual reminder, the counter and the overdue timer move */
    refreshRemind: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/refresh-remind`, { idempotency_key: key }),
    /** 25.12 (хотфикс по слову владельца): «Напомнить всем просрочившим» — one reminder for each past the time limit */
    refreshRemindOverdue: (key: string) =>
      post<{ sent: number; counts: RefreshCounts }>("/api/admin/onboarding/refresh/remind-overdue", { idempotency_key: key }),
    /** 25.12 (ТЗ «Пешеходы» №3): «В архив» instead of deletion — the reason is required; «Вернуть из архива» */
    archiveApplication: (id: number, reason: string, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/archive`, { reason, idempotency_key: key }),
    restoreApplication: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/restore`, { idempotency_key: key }),
    trainerPreview: (id: number, trainerId: number) =>
      request<{ text: string }>(`/api/admin/onboarding/${id}/trainer-preview?trainer_id=${trainerId}`),
    assignTrainer: (id: number, trainerId: number, send: boolean, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/trainer`, { trainer_id: trainerId, send, idempotency_key: key }),
    trainerMessage: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/trainer-message`, { idempotency_key: key }),
    timerReset: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/timer-reset`, { idempotency_key: key }),
    /** 19.11: the training priority on any questionnaire (⭐ on the cards and in the bot's messages) */
    setPriority: (id: number, on: boolean, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/priority`, { on, idempotency_key: key }),
    // 19.11: «Скрыть»/«Вернуть» on a finished questionnaire
    hideApplication: (id: number, on: boolean, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/hide`, { on, idempotency_key: key }),
    remindReferrer: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/remind-referrer`, { idempotency_key: key }),
    /** 18.12 (ТЗ онбординга, этап 8): with a placement the network and the instructor are set in the same request —
     *  whoever has no right «Сети» sends null and the owner places later */
    startTraining: (id: number, placement: Placement | null, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/start-training`, { ...placement, idempotency_key: key }),
    cancelAck: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/cancel-ack`, { idempotency_key: key }),
    decideRequest: (id: number, body: { approve: boolean; reason?: string | null; date?: string; time?: string; location?: string;
      trainer_id?: number; force?: boolean }, key: string) =>
      post<{ request: TrainingRequest; requests: TrainingRequest[] }>(`/api/admin/training-requests/${id}/decide`, { ...body, idempotency_key: key }),
    trainingAccess: (userId: number, allow: boolean, key: string) =>
      post<{ training: { granted: boolean; assigned: number } }>(`/api/admin/team/${userId}/training-access`, { allow, idempotency_key: key }),
    setGrants: (userId: number, grants: Partial<Record<Capability, boolean>>, key: string) =>
      post<{ user: User; grants: Capability[]; changed: boolean }>(
        `/api/admin/team/${userId}/grants`, { grants, idempotency_key: key }),
    grantsCatalog: () => request<GrantCatalog>("/api/admin/grants-catalog"),
    // 18.11: «Работаю» switches only whoever stands above the person (the employee themself can't)
    setUserWorkStatus: (userId: number, work_status: User["work_status"], key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/work-status`, { work_status, idempotency_key: key }),
    setScheduleExempt: (userId: number, on: boolean, key: string) =>
      post<{ user: User; cleared: number }>(`/api/admin/team/${userId}/schedule-exempt`, { on, idempotency_key: key }),
    setAssignExempt: (userId: number, on: boolean, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/assign-exempt`, { on, idempotency_key: key }),
    setRatingExempt: (userId: number, on: boolean, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/rating-exempt`, { on, idempotency_key: key }),
    setAnalyticsExempt: (userId: number, on: boolean, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/analytics-exempt`, { on, idempotency_key: key }),
    setPayoutExempt: (userId: number, on: boolean, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/payout-exempt`, { on, idempotency_key: key }),
    setLimitsHistory: (userId: number, on: boolean, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/limits-history`, { on, idempotency_key: key }),
    // 25.12 (ТЗ «Пешеходы» №6): username tools in the person's card
    refreshUsername: (userId: number, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/refresh-username`, { idempotency_key: key }),
    remindUsername: (userId: number, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/remind-username`, { idempotency_key: key }),
    // 25.12 (ТЗ «Пешеходы» №16): «Запросить замену номера» and its history
    contactRequest: (userId: number, reason: string | null, key: string) =>
      post<{ request: ContactReplacement | null }>(`/api/admin/team/${userId}/contact-request`,
        { ...(reason ? { reason } : {}), idempotency_key: key }),
    contactRequests: (userId: number) =>
      request<{ items: ContactReplacement[] }>(`/api/admin/team/${userId}/contact-requests`),
    cancelContactRequest: (id: number, key: string) =>
      post<{ request: ContactReplacement | null }>(`/api/admin/contact-requests/${id}/cancel`, { idempotency_key: key }),
    groupMode: (user_id: number, mode: "pre" | "main" | "both" | null, key: string) =>
      post<GroupsBoard>("/api/admin/groups/mode", { user_id, mode, idempotency_key: key }),
    notNewbie: (user_id: number, value: boolean, key: string) =>
      post<GroupsBoard>("/api/admin/groups/not-newbie", { user_id, value, idempotency_key: key }),
    assignTraining: (id: number, body: { date: string; time: string; location: string; trainer_id?: number | null; force?: boolean },
      key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/training`, { ...body, idempotency_key: key }),
    /** 18.12 (ТЗ онбординга §4): who is ready to teach on the date and how many candidates each is recommended —
     *  the named ones replace the old list of the date (who is not named is no longer ready) */
    setTrainingDay: (date: string, trainers: { id: number; recommended: number }[], key: string) =>
      put<TrainingDay>("/api/admin/training-day", { date, trainers, idempotency_key: key }),
    /** 18.12 (ТЗ онбординга §5): the waves of invitations on a date — the list, one wave, the new wave's material,
     *  the message as the candidate will read it, «Отправить» and «Повторить недоставленным» */
    waves: () => request<{ items: Wave[] }>("/api/admin/training-waves"),
    wave: (id: number) => request<WaveDetail>(`/api/admin/training-waves/${id}`),
    waveNew: (date: string) => request<WaveMaterial>(`/api/admin/training-waves/new?date=${date}`),
    wavePreview: (date: string, time: string, location: string) =>
      request<{ text: string }>(`/api/admin/training-waves/preview?date=${date}&time=${encodeURIComponent(time)}&location=${encodeURIComponent(location)}`),
    sendWave: (body: { date: string; time?: string | null; location?: string | null; candidates: number[];
      trainers: { id: number; recommended: number }[] }, key: string) =>
      post<{ wave: Wave; queued: number }>("/api/admin/training-waves", { ...body, idempotency_key: key }),
    resendWave: (id: number, key: string) =>
      post<{ queued: number; wave: WaveDetail }>(`/api/admin/training-waves/${id}/resend`, { idempotency_key: key }),
    /** 18.12 (ТЗ онбординга §5): «Сформировать список» — the final choice: the time and the place of the training
     *  and the chosen with their trainers (`force` — «Всё равно сформировать» past the recommended seats); «Закрыть
     *  без выбора» */
    selectWave: (id: number, body: { time: string | null; location: string | null;
      chosen: { application_id: number; trainer_id: number }[]; force: boolean }, key: string) =>
      post<{ wave: WaveDetail; queued: number }>(`/api/admin/training-waves/${id}/select`, { ...body, idempotency_key: key }),
    closeWave: (id: number, key: string) =>
      post<{ wave: WaveDetail; queued: number }>(`/api/admin/training-waves/${id}/close`, { idempotency_key: key }),
    rejectApplication: (id: number, reason: string | null, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/reject`, { reason, idempotency_key: key }),
    cancelTraining: (id: number, reason: string, kind: "cancel" | "no_show", key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/cancel-training`, { reason, kind, idempotency_key: key }),
    returnApplication: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/return`, { idempotency_key: key }),
    contactApplication: (id: number, manager: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/contact`, { manager }),
    startInternship: (id: number, key: string) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/internship`, { idempotency_key: key }),
    /** 18.12 (ТЗ онбординга, этап 8): the placement is taken only by the first stage — «Принять в команду» */
    confirmStage: (id: number, stage: 1 | 2, counted: number, bonus: number, key: string, placement?: Placement | null) =>
      post<{ application: Application }>(`/api/admin/onboarding/${id}/stage`,
        { stage, counted, bonus, ...placement, idempotency_key: key }),
    /** 18.12 (ТЗ онбординга §15): the candidate's whole path in one list, newest first */
    onboardingHistory: (id: number) =>
      request<{ items: CandidateHistoryItem[] }>(`/api/admin/onboarding/${id}/history`),
    // 18.11: the owner corrects the internship's paid counter by hand; reaching the target closes it
    setInternshipUnits: (id: number, units: number, key: string) =>
      post<{ application: Application; closed: boolean }>(`/api/admin/onboarding/${id}/internship-units`,
        { units, idempotency_key: key }),
    /** 19.11: kind — «broadcast» (default) or «assign», the texts of «Отправить график» */
    templates: (kind: "broadcast" | "assign" = "broadcast") =>
      request<{ items: BroadcastTemplate[] }>(`/api/admin/broadcast-templates?kind=${kind}`),
    saveTemplate: (title: string, html: string, id?: number, kind: "broadcast" | "assign" = "broadcast") =>
      id ? patch<{ template: BroadcastTemplate }>(`/api/admin/broadcast-templates/${id}`, { title, html })
        : post<{ template: BroadcastTemplate }>("/api/admin/broadcast-templates", { title, html, kind }),
    deleteTemplate: (id: number) => post<{ deleted: boolean }>(`/api/admin/broadcast-templates/${id}/delete`, {}),
    receipts: (id: number) => request<{ broadcast: Broadcast; items: Receipt[]; poll?: Poll | null;
      window?: { delete_until: string | null; can_delete: boolean; can_edit: boolean } }>(`/api/admin/broadcasts/${id}`),
    remind: (id: number, userIds: number[] | null) =>
      post<{ sent: number }>(`/api/admin/broadcasts/${id}/remind`, { user_ids: userIds }),
    /** 08.12: повтор исходного сообщения только недоставленным — без дублей доставленным */
    retryBroadcast: (id: number) => post<{ sent: number }>(`/api/admin/broadcasts/${id}/retry`, {}),
    exportXlsx: (date_from: string, date_to: string, user_id?: number) =>
      post<{ ok: boolean }>("/api/admin/export", { date_from, date_to, user_id }),
    reports: (kind: QueueKind, day?: string) =>
      request<{ items: QueueItem[]; counts: ReportCounts }>(`/api/admin/reports?kind=${kind}${day ? `&day=${day}` : ""}`),
    dayActuals: (days?: number) => request<{ items: DayActual[]; missing: string[]; overdue?: string[]; since?: string | null }>(
      `/api/admin/day-actuals${days ? `?days=${days}` : ""}`),
    /** 18.12 (аудит): «Не требовать факт раньше даты…» — null/undefined = today */
    dayActualSince: (since: string | null, key: string) =>
      post<{ since: string }>("/api/admin/day-actuals/since", { since, idempotency_key: key }),
    setDayActual: (day: string, actual: number, key: string) =>
      post<{ changed: boolean; met: boolean; approved: number; fined: { shift_id: number; amount: number }[] }>(
        `/api/admin/day-actuals/${day}`, { actual, idempotency_key: key }),
    annulDayFines: (day: string, shiftIds: number[] | null, key: string) =>
      post<{ annulled: number }>(`/api/admin/day-actuals/${day}/annul`, { shift_ids: shiftIds, idempotency_key: key }),
    finances: (params: { userId?: number; status?: TxStatus; type?: TxType } = {}) => {
      const q = new URLSearchParams();
      if (params.userId) q.set("user_id", String(params.userId));
      if (params.status) q.set("status", params.status);
      if (params.type) q.set("type", params.type);
      return request<{ items: Tx[]; balance: Balance | null }>(`/api/admin/finances?${q}`);
    },
    financeSummary: () => request<{ people: MoneyPerson[]; pending: Tx[]; drafts: Tx[] }>("/api/admin/finances/summary"),
    /** fines in units (ТЗ 27.10 §19), bonuses and deductions in rubles; `customer_amount` — the customer's part of a fine */
    createTx: (user_id: number, type: Exclude<TxType, "payout_offset">, value: { amount?: number; units?: number; product?: Product;
      alice_task_id?: number | null; customer_amount?: number }, reason: string,
               key: string, media_file_id: string | null = null) =>
      post<{ tx: Tx; changed: boolean }>("/api/admin/finances", { user_id, type, ...value, reason, media_file_id, idempotency_key: key }),
    decideTx: (id: number, approve: boolean, comment: string | null, key: string) =>
      post<{ tx: Tx; changed: boolean }>(`/api/admin/finances/${id}/decide`, { approve, comment, idempotency_key: key }),
    /** «Простить» a fine: the reason is optional */
    forgiveTx: (id: number, reason: string | null, key: string) =>
      post<{ tx: Tx; changed: boolean }>(`/api/admin/finances/${id}/forgive`, { reason, idempotency_key: key }),
    cancelTx: (id: number, reason: string, key: string) =>
      post<{ tx: Tx; changed: boolean }>(`/api/admin/finances/${id}/cancel`, { reason, idempotency_key: key }),
    fillTx: (id: number, amount: number, key: string) =>
      post<{ tx: Tx; changed: boolean }>(`/api/admin/finances/${id}/amount`, { amount, idempotency_key: key }),
    payAll: (user_id: number, key: string) =>
      post<{ paid: number; total: number }>("/api/admin/finances/pay-all", { user_id, idempotency_key: key }),
    events: () => request<{ items: LiveEvent[]; pending: PendingEntry[]; prize_types: string[]; hide_after_days: number }>("/api/admin/events"),
    createEvent: (
      body: { title: string; mode: LiveEvent["mode"]; starts_at: string; ends_at: string; description?: string; prize?: string;
        target?: number | null; max_winners: number; max_attempts: number; network_id?: number | null; prize_type?: string | null;
        prize_photo?: string | null; prize_media_kind?: "photo" | "video"; product?: Product | null;
        audience?: number[] | null; raffle_auto_min?: number | null },
      key: string,
    ) => post<{ event: LiveEvent }>("/api/admin/events", { ...body, idempotency_key: key }),
    updateEvent: (id: number, body: EventChanges & { version: number; notify: boolean }, key: string) =>
      patch<{ event: LiveEvent; changed: string[]; critical: string[]; finished: boolean; restarted: boolean }>(
        `/api/admin/events/${id}`, { ...body, idempotency_key: key }),
    eventVisibility: (id: number, hidden: boolean, key: string) =>
      post<{ event: LiveEvent }>(`/api/admin/events/${id}/visibility`, { hidden, idempotency_key: key }),
    deleteEvent: (id: number, key: string) => post<{ deleted: boolean }>(`/api/admin/events/${id}/delete`, { idempotency_key: key }),
    annulEntry: (id: number, reason: string, key: string) =>
      post<{ event: LiveEvent; changed: boolean; reopened: boolean }>(`/api/admin/event-entries/${id}/annul`, { reason, idempotency_key: key }),
    cancelEvent: (id: number, key: string) => post<{ event: LiveEvent }>(`/api/admin/events/${id}/cancel`, { idempotency_key: key }),
    reviewEntry: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ event: LiveEvent; changed: boolean }>(`/api/admin/event-entries/${id}/review`, { approve, reason, idempotency_key: key }),
    /** 10.12: «Колесо удачи» — call the people up, turn the wheel, pay the winner a bonus */
    raffleInvite: (id: number, key: string) =>
      post<{ event: LiveEvent; changed: boolean }>(`/api/admin/events/${id}/raffle/invite`, { idempotency_key: key }),
    raffleSpin: (id: number, excludePrevious: boolean, key: string) =>
      post<{ event: LiveEvent; changed: boolean }>(`/api/admin/events/${id}/raffle/spin`, { exclude_previous: excludePrevious, idempotency_key: key }),
    raffleBonus: (id: number, amount: number, key: string) =>
      post<{ event: LiveEvent; tx: Tx; changed: boolean }>(`/api/admin/events/${id}/raffle/bonus`, { amount, idempotency_key: key }),
    /** 10.12: «Дуэли» — a challenge to two people, the results on check, the stake */
    duels: () => request<{ items: Duel[]; pending: PendingDuelEntry[]; events: DuelEventOption[] }>("/api/admin/duels"),
    createDuel: (body: DuelChanges, key: string) => post<{ duel: Duel }>("/api/admin/duels", { ...body, idempotency_key: key }),
    reviewDuelEntry: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ duel: Duel; changed: boolean }>(`/api/admin/duel-entries/${id}/review`, { approve, reason, idempotency_key: key }),
    cancelDuel: (id: number, reason: string | null, key: string) =>
      post<{ duel: Duel; changed: boolean }>(`/api/admin/duels/${id}/cancel`, { reason, idempotency_key: key }),
    /** the stake by hand — when it couldn't move by itself (the arranger left or lost the right) */
    duelStake: (id: number, key: string) => post<{ duel: Duel; changed: boolean }>(`/api/admin/duels/${id}/stake`, { idempotency_key: key }),
    goals: () => request<{ items: Goal[]; prize_types: string[]; hide_after_days: number }>("/api/admin/goals"),
    createGoal: (
      body: { title: string; kind: Goal["kind"]; mode: Goal["mode"]; target: number; date_from: string; date_to: string;
        description?: string; user_id?: number | null; network_id?: number | null; prize?: string | null; prize_type?: string | null;
        prize_photo?: string | null; user_ids?: number[]; location?: string; reset_time?: string; forever?: boolean;
        product?: Product | null; grant_access?: boolean },
      key: string,
    ) => post<{ goal: Goal }>("/api/admin/goals", { ...body, idempotency_key: key }),
    updateGoal: (id: number, body: GoalChanges & { version: number; notify: boolean }, key: string) =>
      patch<{ goal: Goal; changed: string[]; critical: string[] }>(`/api/admin/goals/${id}`, { ...body, idempotency_key: key }),
    goalVisibility: (id: number, hidden: boolean, key: string) =>
      post<{ goal: Goal }>(`/api/admin/goals/${id}/visibility`, { hidden, idempotency_key: key }),
    deleteGoal: (id: number, key: string) => post<{ deleted: boolean }>(`/api/admin/goals/${id}/delete`, { idempotency_key: key }),
    revokeGoal: (id: number, key: string) => post<{ goal: Goal; revoked: number }>(`/api/admin/goals/${id}/revoke`, { idempotency_key: key }),
    annulGoal: (id: number, user_id: number, reason: string, key: string) =>
      post<{ goal: Goal; changed: boolean }>(`/api/admin/goals/${id}/annul`, { user_id, reason, idempotency_key: key }),
    networks: () => request<{ items: Network[] }>("/api/admin/networks"),
    createNetwork: (name: string, key: string) => post<{ network: Network }>("/api/admin/networks", { name, idempotency_key: key }),
    updateNetwork: (id: number, body: {
      name?: string; trainer_id?: number; clear_trainer?: boolean; archive?: boolean;
      ladder?: LadderStep[]; ladder_period?: "day" | "week";
      ladder_counts_trainer?: boolean;
      instructor_ladder?: LadderStep[]; instructor_ladder_period?: "day" | "week";
    }, key: string) =>
      patch<{ network: Network }>(`/api/admin/networks/${id}`, { ...body, idempotency_key: key }),
    setMemberNetwork: (userId: number, networkId: number | null, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/network`, { network_id: networkId, idempotency_key: key }),
    profileRequests: () => request<{ items: ProfileRequest[] }>("/api/admin/profile-requests"),
    decideProfile: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ items: ProfileRequest[] }>(`/api/admin/profile-requests/${id}/decide`, { approve, reason, idempotency_key: key }),
    userProfile: (userId: number) => request<ProfileView>(`/api/admin/users/${userId}/profile`),
    editUserProfile: (userId: number, body: PersonData, key: string) =>
      request<ProfileView>(`/api/admin/users/${userId}/profile`, { method: "PUT", body: JSON.stringify({ ...body, idempotency_key: key }) }),
    reminderPreview: () => request<{ count: number; names: string[]; text: string }>("/api/admin/profile-reminder"),
    sendReminder: (key: string) => post<{ sent: number; count: number }>("/api/admin/profile-reminder", { idempotency_key: key }),
    userPaymentProfile: (userId: number) =>
      request<{ profile: PaymentProfile | null; full: boolean; banks: string[] }>(`/api/admin/users/${userId}/payment-profile`),
    // 10.12: contacts for calls and «Обзвон»
    userContacts: (userId: number) => request<ContactsView>(`/api/admin/users/${userId}/contacts`),
    saveUserContacts: (userId: number, contacts: ContactInput[], key: string) =>
      request<ContactsView>(`/api/admin/users/${userId}/contacts`, { method: "PUT", body: JSON.stringify({ contacts, idempotency_key: key }) }),
    callList: (day?: string) => request<CallList>(`/api/admin/call-list${day ? `?day=${day}` : ""}`),
    callStart: (userId: number, day: string, contactId: number | null, key: string) =>
      post<{ call: CallLine | null }>(`/api/admin/call-list/${userId}/call`, { day, contact_id: contactId, idempotency_key: key }),
    callResult: (userId: number, day: string, result: CallResult, contactId: number | null, note: string | null, key: string) =>
      post<{ call: CallLine | null; removed: Contact | null; contacts: Contact[] }>(`/api/admin/call-list/${userId}/result`,
        { day, result, contact_id: contactId, note, idempotency_key: key }),
    callSchedule: (userId: number, body: { day: string; start_time: string; end_time: string; volume: number; location?: string | null }, key: string) =>
      post<{ shift: Shift | null; created: boolean }>(`/api/admin/call-list/${userId}/schedule`, { ...body, idempotency_key: key }),
    callHistory: (userId: number) => request<{ items: CallLine[] }>(`/api/admin/call-list/${userId}/history`),
    callAskNumber: (userId: number, key: string) =>
      post<{ sent: boolean }>(`/api/admin/call-list/${userId}/ask-number`, { idempotency_key: key }),
    uploadMedia: (file: Blob) => upload<{ file_id: string }>("/api/admin/media", file),
    payouts: () => request<{ items: { id: number; title: string; period_from: string; period_to: string; total: number; people: number;
      created_at: string; product?: Product | null; status?: "processed" | "annulled"; version?: number; annul_reason?: string | null }[];
      rates: PayoutRates; ocr: boolean; ocr_budget: OcrBudget | null }>("/api/admin/payouts"),
    editPayout: (id: number, body: { choices?: { user_id: number; include: boolean; base_override?: number | null; amount?: number | null }[];
      confirmed?: Record<number, number>; note?: string | null }, key: string) =>
      post<{ batch: PayoutBatch; bank_text: string }>(`/api/admin/payouts/${id}/edit`, { ...body, idempotency_key: key }),
    annulPayout: (id: number, reason: string, moneySent: boolean, key: string) =>
      post<{ batch: PayoutBatch }>(`/api/admin/payouts/${id}/annul`, { reason, money_sent: moneySent, idempotency_key: key }),
    aliceDelete: (id: number, reason: string | null, key: string) =>
      post<{ task: AliceTask }>(`/api/admin/alice/${id}/delete`, { reason, idempotency_key: key }),
    payout: (id: number) => request<{ batch: PayoutBatch; bank_text: string }>(`/api/admin/payouts/${id}`),
    payoutExcel: (id: number) => post<{ ok: boolean }>(`/api/admin/payouts/${id}/excel`, {}),
    // 25.12 (ТЗ «Пешеходы» №15): «Переводы» — отметки «Выплачено», группы по банкам, прогресс
    payoutTransfers: (id: number) => request<PayoutTransfers>(`/api/admin/payouts/${id}/transfers`),
    markPayout: (id: number, body: { item_id: number; amount?: number | null; comment?: string | null }, key: string) =>
      post<PayoutTransfers>(`/api/admin/payouts/${id}/mark`, { ...body, idempotency_key: key }),
    unmarkPayout: (id: number, body: { item_id: number; mark_id?: number | null; comment?: string | null }, key: string) =>
      post<PayoutTransfers>(`/api/admin/payouts/${id}/unmark`, { ...body, idempotency_key: key }),
    // 25.12 (ТЗ №15): черновик мастера на сервере; revision 0 — создать, дальше — номер из ответа
    payoutDraft: () => request<{ draft: PayoutDraft | null }>("/api/admin/payouts/draft"),
    savePayoutDraft: (revision: number, state: Record<string, unknown>) =>
      request<{ revision: number; draft: PayoutDraft }>("/api/admin/payouts/draft",
        { method: "PUT", body: JSON.stringify({ revision, state }) }),
    deletePayoutDraft: () => request<{ deleted: boolean }>("/api/admin/payouts/draft", { method: "DELETE" }),
    uploadDraftPhoto: (file: Blob) => upload<{ id: number; url: string; sha256: string }>("/api/admin/payouts/draft/photo", file),
    previewPayout: (body: { date_from: string; date_to: string; network_id: number | null; rates: PayoutRates;
      /** 18.11: the manual wizard — the entered amounts (user_id → ₽) and the checkbox-included people */
      manual?: boolean; amounts?: Record<number, number>; included?: number[];
      /** 30.11: also list the blocked so their open debts can be settled (off by default) */
      show_blocked?: boolean }) =>
      post<{ rows: PayoutRow[]; rates: PayoutRates; summary: PayoutSummary; lazy_rule: LazyRuleV3 }>(
        "/api/admin/payouts/preview", body),
    /** 12.12: предпросмотр сообщения сотруднику о выплате (редактируемый шаблон payout_paid) */
    payoutNoticePreview: (body: { date_from: string; date_to: string; network_id: number | null; rates: PayoutRates;
      manual?: boolean; amounts?: Record<number, number>; included?: number[]; show_blocked?: boolean }) =>
      post<{ name: string; text: string }>("/api/admin/payouts/notice-preview", body),
    resetLazyPool: (key: string) =>
      post<{ since: string }>("/api/admin/lazy-pool/reset", { idempotency_key: key }),
    resetLazyPoolUser: (userId: number, key: string) =>
      post<{ since: string; user_id: number }>("/api/admin/lazy-pool/reset-user", { user_id: userId, idempotency_key: key }),
    lazyHistory: (userId: number) =>
      request<{ user_id: number; threshold: number; pool: number; days: LazyDay[]; rule_v3: LazyRuleV3 }>(
        `/api/admin/lazy-history?user_id=${userId}`),
    /** 25.12 (№7): предпросмотр конвертации копилки налога на лень в штрафные единицы — только расчёт */
    lazyConvertPreview: (userId: number) =>
      post<LazyConvertPreview>("/api/admin/lazy-pool/convert/preview", { user_id: userId }),
    /** 25.12 (№7): конвертация по подтверждении — отдельная операция, выплата её не откатывает */
    lazyConvert: (userId: number, key: string) =>
      post<{ conversion: LazyConversion }>("/api/admin/lazy-pool/convert", { user_id: userId, idempotency_key: key }),
    lazyConversions: (userId: number) =>
      request<{ items: LazyConversion[] }>(`/api/admin/lazy-conversions?user_id=${userId}`),
    /** 18.12: `confirm` — приложение спросило, прежде чем потратить одно из последних распознаваний
     * (409 ocr_confirm); `fresh` — спросить модель заново, хотя это фото уже распознано минуту назад. */
    parsePayoutPhoto: (photo: Blob, networkId: number | null, opts: { confirm?: boolean; fresh?: boolean } = {}) => {
      const qs = new URLSearchParams();
      if (networkId != null) qs.set("network_id", String(networkId));
      if (opts.confirm) qs.set("confirm", "1");
      if (opts.fresh) qs.set("fresh", "1");
      const query = qs.toString();
      return upload<ParsedReport>(`/api/admin/payouts/parse-photo${query ? `?${query}` : ""}`, photo, TIMEOUT_MS.photo);
    },
    // ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №10): «Замеры»
    /** Скриншот промежуточного результата → черновик-карточка (сомнительное распознавание ждёт подтверждения).
     * Тот же лимит распознаваний, что у фото ведомости; `confirm` — после вопроса приложению. */
    workCheckUpload: (photo: Blob, opts: { user_id?: number; shift_id?: number; measured_at?: string; confirm?: boolean } = {}) => {
      const qs = new URLSearchParams();
      if (opts.user_id != null) qs.set("user_id", String(opts.user_id));
      if (opts.shift_id != null) qs.set("shift_id", String(opts.shift_id));
      if (opts.measured_at) qs.set("measured_at", opts.measured_at);
      if (opts.confirm) qs.set("confirm", "1");
      const query = qs.toString();
      return upload<{ check: WorkCheck; ocr_budget?: OcrBudget | null }>(
        `/api/admin/work-checks${query ? `?${query}` : ""}`, photo, TIMEOUT_MS.photo);
    },
    workChecksDay: (day?: string, userId?: number) =>
      request<WorkCheckDay>(`/api/admin/work-checks?${new URLSearchParams({
        ...(day ? { day } : {}), ...(userId != null ? { user_id: String(userId) } : {})})}`),
    workChecksHistory: (userId: number) => request<{ items: WorkCheck[] }>(`/api/admin/work-checks/${userId}/history`),
    workCheckConfirm: (id: number, body: { user_id?: number; units?: number; kind?: "cumulative" | "increment";
                     note?: string | null }, key: string) =>
      post<{ check: WorkCheck; changed: boolean }>(`/api/admin/work-checks/${id}/confirm`, { ...body, idempotency_key: key }),
    workCheckCorrect: (id: number, body: { units: number; kind?: "cumulative" | "increment"; note?: string | null }, key: string) =>
      post<{ check: WorkCheck; changed: boolean }>(`/api/admin/work-checks/${id}/correct`, { ...body, idempotency_key: key }),
    workCheckDiscard: (id: number, key: string) =>
      post<{ changed: boolean }>(`/api/admin/work-checks/${id}/discard`, { idempotency_key: key }),
    setInstructor: (userId: number, instructorId: number | null, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/instructor`, { instructor_id: instructorId, idempotency_key: key }),
    setUserRates: (userId: number, body: { personal_rate?: number | null; clear_personal_rate?: boolean; lazy_exempt?: boolean;
                     fines_exempt?: boolean; personal_commission?: number | null; clear_personal_commission?: boolean },
                   key: string) =>
      post<{ user: User; cleared?: { violations: number; no_shows: number } | null }>(
        `/api/admin/team/${userId}/rates`, { ...body, idempotency_key: key }),
    pieceDeduction: (body: { user_id: number; day: string; pieces: number; reason: string; media_file_id: string | null },
                     key: string) => post<{ items: Tx[] }>("/api/admin/finances/pieces", { ...body, idempotency_key: key }),
    commitPayout: (
      body: {
        title: string;
        date_from: string;
        date_to: string;
        network_id: number | null;
        rates: PayoutRates;
        choices: { user_id: number; include: boolean; base_override: number | null; amount?: number | null }[];
        proof: string[];
        deduction_proof: string[];
        /** 08.12: уведомление о выплате после фиксации (оба по умолчанию включены) */
        notify?: boolean;
        notify_all?: boolean;
        /** 25.12 (ТЗ №15): итоги последнего подтверждённого предпросмотра; расхождение — 409 calc_changed */
        expected?: Record<string, number>;
      },
      key: string,
    ) => post<{ batch: PayoutBatch; bank_text: string }>("/api/admin/payouts", { ...body, idempotency_key: key }),
    reportCounts: () => request<ReportCounts>("/api/admin/pending"),
    reasons: () => request<{ kinds: ReasonKind[] }>("/api/reasons"),
    aliceRetry: (id: number, key: string) => post<{ task: AliceTask }>(`/api/admin/alice/${id}/retry`, { idempotency_key: key }),
    globalLink: () => request<{ link: { title: string; url: string; active: boolean } | null }>("/api/admin/global-link"),
    saveGlobalLink: (body: { title: string; url: string; active: boolean }) =>
      request<{ link: { title: string; url: string; active: boolean } }>("/api/admin/global-link", { method: "PUT", body: JSON.stringify(body) }),
    headerTitle: () => request<HeaderTitleState>("/api/admin/header-title"),
    saveHeaderTitle: (body: { text: string; visible: boolean }) => put<HeaderTitleState>("/api/admin/header-title", body),
    resetHeaderTitle: () => request<HeaderTitleState>("/api/admin/header-title", { method: "DELETE" }),
    uploadHeaderImage: (file: Blob) => upload<{ image_url: string }>("/api/admin/header-image", file),
    resetHeaderImage: () => request<{ image_url: null }>("/api/admin/header-image", { method: "DELETE" }),
    deleteGlobalLink: () => request<{ link: null }>("/api/admin/global-link", { method: "DELETE" }),
    manuals: () => request<{ items: ManualListItem[] }>("/api/admin/manuals"),
    createManual: (title: string, key: string) =>
      post<{ manual: ManualAdmin; items: ManualListItem[] }>("/api/admin/manuals", { title, idempotency_key: key }),
    manual: (id: number) => request<{ manual: ManualAdmin }>(`/api/admin/manuals/${id}`),
    renameManual: (id: number, title: string, key: string) => patch<{ manual: ManualAdmin }>(`/api/admin/manuals/${id}`, { title, idempotency_key: key }),
    deleteManual: (id: number, key: string) => post<{ items: ManualListItem[] }>(`/api/admin/manuals/${id}/delete`, { idempotency_key: key }),
    saveManual: (id: number, sections: { id?: number; title: string; html: string }[], key: string) =>
      request<{ manual: ManualAdmin }>(`/api/admin/manuals/${id}/sections`, { method: "PUT", body: JSON.stringify({ sections, idempotency_key: key }) }),
    // the file itself, as bytes: the server finds its encoding (ТЗ 29.10 §3)
    uploadManual: (id: number, file: Blob, key: string) =>
      request<{ manual: ManualAdmin }>(`/api/admin/manuals/${id}/upload?idempotency_key=${key}`, { method: "POST", body: file,
        headers: { "Content-Type": "application/octet-stream" } }),
    saveManualDocument: (id: number, html: string, key: string) =>
      request<{ manual: ManualAdmin }>(`/api/admin/manuals/${id}/document`, { method: "PUT", body: JSON.stringify({ html, idempotency_key: key }) }),
    userManuals: (userId: number) => request<{ items: { id: number; title: string; assigned: boolean }[] }>(`/api/admin/users/${userId}/manuals`),
    setUserManual: (userId: number, manualId: number | null, allow: boolean, key: string) =>
      post<{ items: { id: number; title: string; assigned: boolean }[] }>(`/api/admin/users/${userId}/manuals`, { manual_id: manualId, allow, idempotency_key: key }),
    addReason: (kind: string, text: string, key: string) =>
      post<{ kinds: ReasonKind[] }>("/api/admin/reasons", { kind, text, idempotency_key: key }),
    editReason: (id: number, body: { text?: string; delete?: boolean }, key: string) =>
      patch<{ kinds: ReasonKind[] }>(`/api/admin/reasons/${id}`, { ...body, idempotency_key: key }),
    texts: () => request<{ items: MessageText[] }>("/api/admin/texts"),
    saveText: (key: string, text: string | null, idem: string) =>
      put<{ items: MessageText[] }>(`/api/admin/texts/${key}`, { text, idempotency_key: idem }),
    markDay: (day: string, body: { user_id: number; kind: "off" | "shift"; start_time?: string; end_time?: string;
      volume?: number; location?: string }, key: string) =>
      post<{ shift: Shift; changed: boolean }>(`/api/admin/day/${day}/mark`, { ...body, idempotency_key: key }),
    /** 01.12: team-limit exception requests — admin list and decision */
    limitRequests: (status?: string) =>
      request<{ items: AdminLimitRequest[] }>(`/api/admin/limit-requests${status ? `?status=${status}` : ""}`),
    limitDecide: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ request: LimitRequest; changed: boolean }>(`/api/admin/limit-requests/${id}/decide`,
        { approve, ...(reason ? { reason } : {}), idempotency_key: key }),
    // 01.12 LADDER (docs/tz-ladder.md)
    ladder: () => request<{ items: LadderOverviewItem[]; ocr_budget?: OcrBudget | null }>("/api/admin/ladder"),
    instructorRequests: () => request<{ items: InstructorRequest[] }>("/api/admin/instructor-requests"),
    instructorDecide: (id: number, body: { approve: boolean; reason?: string | null; idempotency_key: string }) =>
      post<{ items: InstructorRequest[] }>(`/api/admin/instructor-requests/${id}/decide`, body),
    ladderRecommendations: (status?: string) =>
      request<{ items: LadderRecommendation[] }>(`/api/admin/ladder/recommendations${status ? `?status=${status}` : ""}`),
    ladderDecide: (id: number, approve: boolean, targetStatus: string | null, reason: string | null, key: string) =>
      post<{ recommendation: LadderRecommendation | null; changed: boolean }>(`/api/admin/ladder/recommendations/${id}/decide`,
        { approve, ...(targetStatus ? { target_status: targetStatus } : {}), ...(reason ? { reason } : {}), idempotency_key: key }),
    ladderException: (uid: number, weekStart: string, kind: "excused" | "no_tasks", reason: string, key: string) =>
      post<{ exception: unknown; changed: boolean }>(`/api/admin/ladder/${uid}/exception`,
        { week_start: weekStart, kind, reason, idempotency_key: key }),
    ladderManualStatus: (uid: number, status: LadderStatus, reason: string | null, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/ladder/${uid}/status`,
        { status, ...(reason ? { reason } : {}), idempotency_key: key }),
    ladderManualLp: (uid: number, total: number, reason: string | null, key: string) =>
      post<{ user: User; lp: LpBalance; changed: boolean }>(`/api/admin/ladder/${uid}/lp`,
        { total, ...(reason ? { reason } : {}), idempotency_key: key }),
    lpOp: (uid: number, body: { kind: "award" | "deduct"; template_id?: number | null; category?: string | null;
      amount: number; reason: string; comment?: string | null; recommended?: number | null }, key: string) =>
      post<{ tx: LpTx | null; changed: boolean }>(`/api/admin/ladder/${uid}/lp-op`, { ...body, idempotency_key: key }),
    lpAnnul: (txId: number, reason: string | null, key: string) =>
      post<{ tx: LpTx | null; changed: boolean }>(`/api/admin/lp/${txId}/annul`,
        { ...(reason ? { reason } : {}), idempotency_key: key }),
    lpJournal: (userId?: number, period = "all", kind?: string) =>
      request<LpJournal>(`/api/admin/lp?period=${period}${userId ? `&user_id=${userId}` : ""}${kind ? `&kind=${kind}` : ""}`),
    lpRecommendations: (userId: number, week?: string) =>
      request<LpRecommendations>(`/api/admin/lp-recommendations?user_id=${userId}${week ? `&week=${week}` : ""}`),
    lpTemplates: (kind?: string) =>
      request<{ items: LpTemplate[] }>(`/api/admin/lp-templates${kind ? `?kind=${kind}` : ""}`),
    lpTemplateCreate: (body: Partial<LpTemplate>, key: string) =>
      post<{ template: LpTemplate; changed: boolean }>("/api/admin/lp-templates", { ...body, idempotency_key: key }),
    lpTemplateUpdate: (id: number, body: Partial<LpTemplate>, key: string) =>
      patch<{ template: LpTemplate; changed: boolean }>(`/api/admin/lp-templates/${id}`, { ...body, idempotency_key: key }),
    lpTemplateDelete: (id: number, key: string) =>
      request<{ changed: boolean }>(`/api/admin/lp-templates/${id}?idempotency_key=${key}`, { method: "DELETE" }),
    ladderStatusHistory: (uid: number) => request<{ items: LadderHistoryItem[] }>(`/api/admin/ladder/${uid}/status-history`),
    /** 18.12: скриншоты тратят тот же лимит распознаваний, что и фото ведомости; `confirm` — после вопроса приложению. */
    ladderOcr: (photos: { data: string; mime: string }[], networkId?: number | null, confirm = false) =>
        post<{ rows: CareerOcrRow[]; dropped: string[]; ocr_budget?: OcrBudget | null }>(
          `/api/admin/ladder/ocr-photo${confirm ? "?confirm=1" : ""}`, { photos, network_id: networkId ?? null }),
      ladderWeekSource: (weekStart: string, rows: { user_id: number; published: number; quality_dev: number | null }[], key: string) =>
        post<{ weeks: unknown[]; changed: boolean }>("/api/admin/ladder/week-source", { week_start: weekStart, rows, idempotency_key: key }),

    ladderHideHistory: (uid: number, hid: number, on: boolean, key: string) =>
      post<{ changed: boolean }>(`/api/admin/ladder/${uid}/hide-history/${hid}`, { on, idempotency_key: key }),
    ladderDeleteHistory: (uid: number, hid: number, key: string) =>
      post<{ changed: boolean }>(`/api/admin/ladder/${uid}/delete-history/${hid}`, { idempotency_key: key }),
    achievements: () => request<{ items: Achievement[]; conditions: Record<string, string>; rarities: Rarity[] }>("/api/admin/achievements"),
    achievementCreate: (body: Partial<Achievement>, key: string) =>
      post<{ achievement: Achievement; changed: boolean }>("/api/admin/achievements", { ...body, idempotency_key: key }),
    achievementRevoke: (id: number, key: string) =>
      post<{ claim: AchievementClaim }>(`/api/admin/achievement-claims/${id}/revoke`, { idempotency_key: key }),
    achievementUpdate: (id: number, body: Partial<Achievement>, key: string) =>
      patch<{ achievement: Achievement; changed: boolean }>(`/api/admin/achievements/${id}`, { ...body, idempotency_key: key }),
    achievementDelete: (id: number, key: string) =>
      request<{ changed: boolean }>(`/api/admin/achievements/${id}?idempotency_key=${key}`, { method: "DELETE" }),
    achievementClaims: (status?: string) =>
      request<{ items: AchievementClaim[] }>(`/api/admin/achievement-claims${status ? `?status=${status}` : ""}`),
    achievementManual: (achievementId: number, userId: number, reason: string, key: string) =>
      post<{ claim: { id: number } | null; changed: boolean }>("/api/admin/achievement-claims",
        { achievement_id: achievementId, user_id: userId, reason, idempotency_key: key }),
    achievementDecide: (id: number, approve: boolean, reason: string | null, key: string) =>
      post<{ claim: AchievementClaim; changed: boolean }>(`/api/admin/achievement-claims/${id}/decide`,
        { approve, ...(reason ? { reason } : {}), idempotency_key: key }),
    violations: (status: "pending" | "resolved") =>
      request<{ items: Violation[]; pending: number; quota: number; personal: boolean }>(`/api/admin/violations?status=${status}`),
    scanViolations: () => post<{ created: number }>("/api/admin/violations/scan", {}),
    /** 25.12 (ТЗ «Пешеходы» №14): the repeats by category for the «Дисциплина» block of the person's card */
    violationsSummary: (userId: number) =>
      request<{ summary: { weekly: number; unmarked: number; report: number; underwork: number; total: number; days: number | null };
        window_days: number; titles: Record<string, string> }>(`/api/admin/violations/summary/${userId}`),
    fineUnmarked: (day: string, body: { user_id: number; units: number; comment: string; media_files: string[] }, key: string) =>
      post<{ violation: Violation; changed: boolean }>(`/api/admin/day/${day}/fine`, { ...body, idempotency_key: key }),
    dayRemind: (day: string, body: { user_ids?: number[]; all?: boolean }, key: string) =>
      post<RemindResult>(`/api/admin/day/${day}/remind`, { ...body, idempotency_key: key }),
    fineViolation: (id: number, body: { units: number; comment: string; media_files: string[] }, key: string) =>
      post<{ violation: Violation; changed: boolean }>(`/api/admin/violations/${id}/fine`, { ...body, idempotency_key: key }),
    waiveViolation: (id: number, body: { comment: string; media_files: string[] }, key: string) =>
      post<{ violation: Violation; changed: boolean }>(`/api/admin/violations/${id}/waive`, { ...body, idempotency_key: key }),
    review: (shiftId: number, action: "approve" | "return" | "fine", extra: { units?: number; comment?: string }, key: string) =>
      post<ShiftResponse>(`/api/admin/shifts/${shiftId}/review`, { action, ...extra, idempotency_key: key }),
    /** 08.12: штраф при проверке без закрытия отчёта — «Принять» остаётся доступно */
    reviewFine: (shiftId: number, extra: { units: number; comment: string }, key: string) =>
      post<{ tx: Tx | null; changed: boolean }>(`/api/admin/shifts/${shiftId}/review-fine`, { ...extra, idempotency_key: key }),
    noShow: (shiftId: number, action: "fine" | "excuse", extra: { units?: number; comment?: string }, key: string) =>
      post<ShiftResponse>(`/api/admin/shifts/${shiftId}/no-show`, { action, ...extra, idempotency_key: key }),
    manualResult: (shiftId: number, fact_volume: number, comment: string, photo: Blob | null, key: string) =>
      upload<ShiftResponse>(
        `/api/admin/shifts/${shiftId}/result?fact_volume=${fact_volume}&idempotency_key=${key}&comment=${encodeURIComponent(comment)}`,
        photo,
      ),
    // 19.11: «Распределение по точкам» — the day (only the people this manager may distribute), one
    // assignment, and «Отправить график» (a personal text per person, by the button only)
    assignDay: (day: string) => request<AssignDay>(`/api/admin/assign?day=${day}`),
    assignPoint: (userId: number, day: string, location: string | null, key: string) =>
      post<{ shift_id: number | null; location: string | null; changed: boolean }>("/api/admin/assign",
        { user_id: userId, date: day, location, idempotency_key: key }),
    assignNotice: (day: string, html: string, mode: "all" | "point", signed: boolean, key: string, userIds?: number[]) =>
      post<{ broadcast: Broadcast; repeated: boolean }>("/api/admin/assign/notice",
        { date: day, html, mode, signed, idempotency_key: key, ...(userIds ? { user_ids: userIds } : {}) }),
    team: () => request<{ items: User[]; bot_username: string | null }>("/api/admin/team"),
    setRole: (userId: number, role: Exclude<Role, "owner">, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/role`, { role, idempotency_key: key }),
    setAccess: (userId: number, allow: boolean, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/access`, { allow, idempotency_key: key }),
    setState: (userId: number, state: User["account_state"], reason: string | null, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/state`, { state, reason, idempotency_key: key }),
    // 01.12: «Скрыт из команды» for any approved member — out of the counts, broadcasts and payouts
    hideUser: (userId: number, on: boolean, key: string) =>
      post<{ user: User; changed: boolean }>(`/api/admin/team/${userId}/hide`, { on, idempotency_key: key }),
    deleteUser: (userId: number, key: string) =>
      post<{ deleted: boolean; changed: boolean }>(`/api/admin/team/${userId}/delete`, { idempotency_key: key }),
    raspred: (when: "today" | "tomorrow" = "tomorrow") => request<Raspred>(`/api/admin/raspred/${when}`),
    raspredOn: (date: string) => request<Raspred>(`/api/admin/raspred?date=${date}`),
    setNorm: (userId: number, norm: number | null, key: string) =>
      post<{ user: User }>(`/api/admin/team/${userId}/norm`, { norm, idempotency_key: key }),
    day: (day: string) =>
      request<AdminDay>(`/api/admin/day?day=${day}`),
    stats: (userId: number, from: string, to: string) =>
      request<Stats>(`/api/admin/stats?user_id=${userId}&from=${from}&to=${to}`),
    analyticsPeople: (showBlocked = false) =>
      request<{ items: AnalyticsPersonRow[] }>(`/api/admin/analytics/people?show_blocked=${showBlocked}`),
    analyticsPerson: (userId: number, from: string, to: string) =>
      request<AnalyticsCard>(`/api/admin/analytics/person?user_id=${userId}&from=${from}&to=${to}`),
    analyticsSeries: (userId: number, from: string, to: string, granularity: "day" | "week") =>
      request<AnalyticsSeries>(`/api/admin/analytics/series?user_id=${userId}&from=${from}&to=${to}&granularity=${granularity}`),
    analyticsTeam: (from: string, to: string, showBlocked = false) =>
      request<AnalyticsTeam>(`/api/admin/analytics/team?from=${from}&to=${to}&show_blocked=${showBlocked}`),
    analyticsEfficiency: (from: string, to: string) =>
      request<Efficiency>(`/api/admin/analytics/efficiency?from=${from}&to=${to}`),
    analyticsBounds: () => request<AnalyticsBounds>("/api/admin/analytics/bounds"),
    analyticsRequests: (from: string, to: string) =>
      request<RequestsSummary>(`/api/admin/analytics/requests?from=${from}&to=${to}`),
    saveAnalyticsRequests: (from: string, to: string, issued: number, key: string) =>
      post<RequestsSummary>("/api/admin/analytics/requests", { date_from: from, date_to: to, issued, idempotency_key: key }),
    analyticsExport: (body: { date_from: string; date_to: string; show_blocked?: boolean; user_id?: number;
      compare_from?: string; compare_to?: string }) => post<{ ok: boolean }>("/api/admin/analytics/export", body),
    analyticsTrends: (userId: number, weeks = 8) =>
      request<AnalyticsTrends>(`/api/admin/analytics/trends?user_id=${userId}&weeks=${weeks}`),
    setQuality: (userId: number, weekStart: string, pct: number, comment: string, key: string) =>
      post<{ mark: { id: number; week_start: string; pct: number } | null; changed: boolean }>(
        "/api/admin/analytics/quality",
        { user_id: userId, week_start: weekStart, pct, comment: comment || null, idempotency_key: key }),
    penalties: (params: { userId?: number; from?: string; to?: string }) => {
      const q = new URLSearchParams();
      if (params.userId) q.set("user_id", String(params.userId));
      if (params.from) q.set("from", params.from);
      if (params.to) q.set("to", params.to);
      return request<{ items: PenaltyRow[] }>(`/api/admin/penalties?${q}`);
    },
    editShift: (
      id: number,
      body: Partial<ShiftPayload> & { reason: string; action?: AdminAction; penalty_amount?: number; fact_volume?: number },
      key: string,
    ) => patch<ShiftResponse>(`/api/admin/shifts/${id}`, { ...body, idempotency_key: key }),
    deleteShift: (id: number, reason: string, key: string) =>
      post<{ changed: boolean }>(`/api/admin/shifts/${id}/delete`, { reason, idempotency_key: key }),
  },
};
