import type { Capability, ReportCounts } from "./api";

/** 25.12 (ТЗ «Меньше кнопок», этап 2): the map of the manager's panel — six groups, the sections and the tabs
 * inside each, with the counts that belong to them. One place for the strip, the «Все разделы» menu, the home
 * tiles and the links from the bot. The old ids («limits», «networks», «goals»…) stay valid as targets:
 * `resolveTarget` brings any of them to the section and the tab it lives in now. */

export type AdminTab = {
  id: string;
  label: string;
  /** the section opens the tab for the holder of any of these rights */
  need?: Capability[];
  /** …or of this personal grant (`lp_manage`) */
  grant?: string;
  /** the decisions that wait on this tab */
  count?: (keyof ReportCounts)[];
};
export type AdminSection = {
  id: string;
  label: string;
  /** for a section without tabs: the holder of any of these rights opens it */
  need?: Capability[];
  grant?: string;
  tabs?: AdminTab[];
  count?: (keyof ReportCounts)[];
  /** decided here, but quietly — the tab badge does not count them (the home tiles do) */
  also?: (keyof ReportCounts)[];
  /** extra words the «Все разделы» search understands */
  keys?: string;
  /** only while the products («Алиса» / «Яндекс Плюс») are switched on */
  withProducts?: boolean;
};
export type AdminGroup = { id: string; label: string; sections: string[] };

export const DECIDES: Capability[] = ["review", "schedule", "global_actual", "approve_fines", "fine_direct",
  "profiles", "money", "alice", "settings", "ladder", "achievement_confirm", "duels",
  "registrations", "candidates_view", "training_assign", "training_waves", "training_confirm"];
export const ONBOARDING: Capability[] = ["registrations", "candidates_view", "training_assign", "training_waves", "training_confirm"];

export const ADMIN_SECTIONS: AdminSection[] = [
  { id: "decisions", label: "Решения", need: DECIDES },

  // «Люди»
  { id: "team", label: "Команда", keys: "сети группы инструкторы people networks", tabs: [
    { id: "people", label: "Люди", need: ["pause"], count: ["registrations", "profile_changes", "contact_changes", "payment_changes"] },
    { id: "networks", label: "Сети", need: ["registrations"], count: ["no_network"] },
    { id: "groups", label: "Группы", need: ["groups"] },
    { id: "instructors", label: "Инструкторы", need: ["roles"], count: ["instructor_requests"] },
  ] },
  { id: "onboarding", label: "Онбординг", need: ONBOARDING, keys: "анкеты кандидаты приглашения обучающие актуализация", also: ["internship_review", "training_requests"], tabs: [
    { id: "forms", label: "Анкеты", count: ["onboarding_new"] },
    { id: "waves", label: "Приглашения" },
    { id: "day", label: "Обучающие" },
    { id: "refresh", label: "Актуализация" },
  ] },
  { id: "calllist", label: "Обзвон", need: ["schedule"] },
  { id: "access", label: "Доступ", need: ["access_log"], keys: "ссылки приглашения qr попытки входа" },

  // «Смены»
  { id: "assign", label: "Распределение", keys: "распред точки", tabs: [
    { id: "days", label: "По дням", need: ["raspred"] },
    { id: "assign", label: "По точкам", need: ["assign_points"] },
    { id: "catalog", label: "Точки", need: ["points"] },
  ] },
  { id: "day", label: "День", keys: "график смены факт дня лимиты заявки", tabs: [
    { id: "day", label: "Смены", need: ["schedule"], count: ["urgent", "unmarked"] },
    { id: "actual", label: "Факт дня", need: ["global_actual"], count: ["actual_missing", "actual_overdue"] },
    { id: "limits", label: "Заявки", need: ["schedule"], count: ["limit_requests"] },
  ] },
  { id: "reports", label: "Отчёты", need: ["review"], count: ["review", "no_show"] },
  { id: "discipline", label: "Дисциплина", need: ["review"], count: ["violations"] },
  { id: "analytics", label: "Аналитика", keys: "статистика stats эффективность оценка", tabs: [
    { id: "person", label: "Сотрудник", need: ["analytics"] },
    { id: "team", label: "Команда", need: ["analytics"] },
    { id: "eff", label: "Эффективность", need: ["analytics"] },
    { id: "stats", label: "Статистика", need: ["review"] },
  ] },

  // «Деньги»
  { id: "payouts", label: "Финансы", keys: "выплаты штрафы бонусы вычеты балансы согласование журнал", tabs: [
    { id: "payouts", label: "Выплаты", need: ["money"] },
    { id: "people", label: "Балансы", need: ["review"] },
    { id: "approvals", label: "Согласование", need: ["review"], count: ["fines_pending", "fines_draft"] },
    { id: "journal", label: "Журнал", need: ["review"] },
  ] },
  { id: "fund", label: "Фонд", need: ["finance"], keys: "пополнения расходы аудит сверка резерв", tabs: [
    { id: "home", label: "Главная" }, { id: "tasks", label: "Пополнения" }, { id: "expenses", label: "Расходы" },
    { id: "analytics", label: "Аналитика" }, { id: "ops", label: "Журнал" },
  ] },
  { id: "collections", label: "Сборы", need: ["finance"], keys: "сбор мероприятия взносы" },
  { id: "subscriptions", label: "Подписки", need: ["finance", "subscription_delivery"], keys: "выдача подписок услуги магазин единицы начисление", tabs: [
    { id: "catalog", label: "Каталог", need: ["finance"] },
    { id: "accrual", label: "Начислить", need: ["money"] },
    { id: "accruals", label: "История", need: ["money"] },
    { id: "delivery", label: "Выдача", need: ["subscription_delivery"] },
  ] },

  // «Мотивация»
  { id: "ladder", label: "LADDER", keys: "статусы lp карьера лестница", tabs: [
    { id: "status", label: "Статусы", need: ["ladder"], count: ["ladder_promotions", "ladder_demotions"] },
    { id: "lp", label: "LP — журнал", need: ["lp"], grant: "lp_manage" },
  ] },
  { id: "achievements", label: "Достижения", need: ["achievement_confirm"], count: ["achievement_claims"] },
  { id: "events", label: "События", keys: "дуэли цели гонка колесо опросы", tabs: [
    { id: "events", label: "События", need: ["review"], count: ["events_pending"] },
    { id: "duels", label: "Дуэли", need: ["duels"], count: ["duels_pending"] },
    { id: "goals", label: "Цели", need: ["review"] },
  ] },

  // «Общее»
  { id: "broadcast", label: "Рассылка", need: ["broadcast_network"], keys: "сообщения опрос" },
  { id: "manuals", label: "Методички", need: ["manuals"], keys: "материалы инструкции" },
  { id: "settings", label: "Настройки", need: ["settings"], keys: "фонд финансовая система ставки лимиты" },
  { id: "products", label: "Продукты", need: ["alice"], withProducts: true, tabs: [
    { id: "alice", label: "Алиса", count: ["alice_moderation", "alice_failed"] },
    { id: "plus", label: "Яндекс Плюс", count: ["plus_moderation", "plus_failed"] },
  ] },
];

export const ADMIN_GROUPS: AdminGroup[] = [
  { id: "decisions", label: "Решения", sections: ["decisions"] },
  { id: "people", label: "Люди", sections: ["team", "onboarding", "calllist", "access"] },
  { id: "shifts", label: "Смены", sections: ["assign", "day", "reports", "discipline", "analytics"] },
  { id: "money", label: "Деньги", sections: ["payouts", "fund", "collections", "subscriptions"] },
  { id: "career", label: "Мотивация", sections: ["ladder", "achievements", "events"] },
  { id: "comms", label: "Общее", sections: ["broadcast", "manuals", "settings", "products"] },
];

/** The sections that draw their own tab bar (the counters on it come from their own data, not from the shared counts). */
export const OWN_TABS: ReadonlySet<string> = new Set(["fund", "onboarding"]);

const BY_ID = new Map(ADMIN_SECTIONS.map((s) => [s.id, s]));
export const sectionDef = (id: string): AdminSection | undefined => BY_ID.get(id);
export const groupOf = (id: string): string => ADMIN_GROUPS.find((g) => g.sections.includes(id))?.id ?? "decisions";

const holds = (need: Capability[] | undefined, grant: string | undefined, caps: Capability[], grants: string[]) =>
  (!!need && need.some((c) => caps.includes(c))) || (!!grant && grants.includes(grant));

/** May this person open the section at all — by a right of its own or of at least one of its tabs
 * (a tab without a right of its own — every tab of «Фонда», «Онбординга», «Продуктов» — says nothing here:
 * it is open to everyone who sees the section; otherwise those sections vanished even for the owner). */
export function canOpen(s: AdminSection, caps: Capability[], grants: string[]): boolean {
  if (holds(s.need, s.grant, caps, grants)) return true;
  return (s.tabs ?? []).some((t) => (t.need || t.grant) && holds(t.need, t.grant, caps, grants));
}

/** The tabs this person may open inside the section (none for a section without tabs). */
export function openTabs(s: AdminSection, caps: Capability[], grants: string[]): AdminTab[] {
  return (s.tabs ?? []).filter((t) => (!t.need && !t.grant) || holds(t.need, t.grant, caps, grants));
}

/** Where the old ids live now: the section and the tab it became. */
const LEGACY_TAB: Record<string, [string, string]> = {
  limits: ["day", "limits"], networks: ["team", "networks"], groups: ["team", "groups"], instructors: ["team", "instructors"],
  "subscription-delivery": ["subscriptions", "delivery"], goals: ["events", "goals"], duels: ["events", "duels"],
};

/** Any id — a section, an old one or a tab — comes to the section and the tab to open: the tab asked for,
 * else the tab the old id turned into, else the tab opened there last time. */
export function resolveTarget(id: string, tab?: string | null, remembered?: string | null): { section: string; tab: string | null } {
  const legacy = LEGACY_TAB[id];
  return { section: legacy?.[0] ?? id, tab: tab ?? legacy?.[1] ?? remembered ?? null };
}

// The counts by section and tab live here, not in lib/pending.ts: this file is loaded with the staff panel only,
// and the first load of the app (an employee's too) does not carry the map.
/** What a section's chip counts — the decisions waiting on it or on its tabs. `also` counts are decided there
 * quietly: the home tiles show them, the chip does not — a finished internship is decided without nagging (19.11). */
export function sectionCount(c: ReportCounts | null | undefined, section: string): number {
  const def = sectionDef(resolveTarget(section).section);
  if (!def) return 0;
  const keys = def.tabs ? def.tabs.flatMap((t) => t.count ?? []) : (def.count ?? []);
  return keys.reduce((n, k) => n + (Number(c?.[k]) || 0), 0);
}

/** The decisions waiting on one tab of a section. */
export function tabCount(c: ReportCounts | null | undefined, section: string, tab: string): number {
  return (sectionDef(section)?.tabs?.find((t) => t.id === tab)?.count ?? [])
    .reduce((n, k) => n + (Number(c?.[k]) || 0), 0);
}

/** Where a waiting decision is decided: the section and the tab — the home tile opens both (25.12). */
export function targetOf(key: keyof ReportCounts): { section: string; tab: string | null } | null {
  for (const s of ADMIN_SECTIONS) {
    if (s.tabs) {
      const t = s.tabs.find((x) => x.count?.includes(key));
      if (t) return { section: s.id, tab: t.id };
      if (s.also?.includes(key)) return { section: s.id, tab: s.tabs[0].id };
    } else if (s.count?.includes(key)) return { section: s.id, tab: null };
  }
  return null;
}

/** §27 «Решения»: the same words as the bot's /pending (backend pending.LABELS), in the same order. */
export const PENDING_LABELS: [keyof ReportCounts, string][] = [
  ["review", "📝 Отчёты на проверке"], ["no_show", "🚫 Неявки без решения"], ["actual_missing", "📊 Дни без общего факта"],
  ["actual_overdue", "📊 Просрочено без общего факта"], ["fines_pending", "🧾 Штрафы тренеров на согласовании"],
  ["fines_draft", "💸 Штрафы без суммы"], ["violations", "⚖️ Дисциплина"], ["registrations", "👤 Заявки на доступ"],
  ["onboarding_new", "🧑‍🎓 Новые анкеты"], ["internship_review", "🎯 Стажировки на проверку"],
  ["training_requests", "⏳ Обучение: ожидает согласования"], ["profile_changes", "🪪 Изменения профилей"],
  ["contact_changes", "📞 Изменения контактов"],
  ["payment_changes", "💳 Изменения реквизитов"], ["urgent", "⚡ Срочные заявки на сегодня"],
  ["unmarked", "🗓 Не отметили день (сегодня, завтра)"], ["events_pending", "🏁 Заявки в событиях"],
  ["duels_pending", "⚔️ Заявки в дуэлях"],
  // 18.12 (аудит): «по сети» неразрывно — на 360 px предлог «по» повисал в конце первой строки плитки
  ["no_network", "🌐 Не распределены по сети"], ["limit_requests", "🔓 Лимиты: запросы на дополнительный выход"],
  ["ladder_promotions", "🪜 LADDER: повышения на подтверждение"], ["ladder_demotions", "🪜 LADDER: понижения на пересмотр"],
  ["achievement_claims", "🏅 LADDER: достижения на выдачу"],
  ["instructor_requests", "🎓 Заявки на инструкторство"],
  ["alice_moderation", "📸 «Алиса»: на модерации"], ["alice_failed", "📸 «Алиса»: не отправлено"],
  ["plus_moderation", "📸 «Яндекс Плюс»: на модерации"], ["plus_failed", "📸 «Яндекс Плюс»: не отправлено"],
];
