"use client";

import { DateInput } from "@/components/ui/date-input";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import dynamic from "next/dynamic";
import {
  CalendarDays, Check, CircleCheck, Copy, FileText, GraduationCap, Inbox, LayoutGrid, LoaderCircle,
  Lock, MapPin, Megaphone, PhoneCall, PiggyBank, RefreshCw, Search, Settings, Swords, Target, TrendingUp, TriangleAlert, Trophy, Users, Wallet, X,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ChipStrip } from "@/components/ui/chip-strip";
import { api, ROLE_TITLES, type AdminDay, type AdminShift, type Capability, type Product, type ReportCounts, type StatsItem, type UnmarkedPerson, type User } from "@/lib/api";
import { TONE_CHIP } from "@/lib/tone";
import {
  STATUS_META,
  WEEKDAYS_SHORT,
  addDays,
  dayMonth,
  parseDay,
  planText,
  plural,
  rub,
  timeRange,
  WEEKDAYS,
} from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { haptic, openProfile, tapHaptic } from "@/lib/telegram";
import { CapsContext, ProductsContext, ProductsEnabledContext } from "@/lib/caps";
import { PENDING_LABELS, refreshPending, sectionCount, sectionOf, usePending } from "@/lib/pending";
import { readSession, rememberScroll, scrollTop, useScrollMemory, writeSession } from "@/lib/scroll";
import { Pane, usePaneActive } from "@/lib/panes";
import { cn } from "@/lib/utils";
import { DayLanes, DayTrack, type Lane } from "../day-line";
import { DayVolumeCard } from "../schedule/limits-hero";
import { AdminShiftSheet, type EditableShift } from "./admin-shift-sheet";
import { TeamSection, MemberSheet } from "./team-section";
import { Avatar } from "../avatar";
import { CallListSection } from "./call-list-section";
import { PlanFactBar } from "./shortfall";
import { ReportsSection } from "./reports";
import { AnalyticsSection } from "./analytics-section";
import { DayActualSection } from "./day-actual-section";
import { FinanceSection } from "../finance/finance-section";
import { NetworksSection } from "./networks-section";
import { PayoutsSection } from "../finance/payouts-section";
import { GoalsSection } from "../goals/goals";
import { EventsAdmin } from "../events/events-admin";
import { DuelsAdmin } from "./duels-section";
import { ExportCard, PointsSection } from "./admin-extra";
import { SettingsSection } from "./settings-section";
import { AssignSection } from "./assign-section";
import { LimitsSection } from "./limits-section";
import { LadderSection } from "./ladder-section";
import { LpSection } from "./lp-section";
import { AchievementsSection } from "./achievements-section";
import { InstructorRequestsSection } from "./instructor-requests";
import { BroadcastSection } from "./broadcast-section";
import { UnmarkedFineDrawer, ViolationsSection } from "./violations-section";
import { OnboardingSection } from "./onboarding-section";
import { AccessSection } from "./access-section";
import { GroupsSection } from "./groups-section";
import { AliceAdmin } from "./alice-admin";
import { ManualsAdmin } from "../training/manuals";
// 11.12: «Фонд» is a chunk of its own — the staff panel does not carry the owner's finance screens for everybody
const FundSection = dynamic(() => import("./fund/fund-section").then((m) => m.FundSection), { loading: () => <Skeleton className="h-64 rounded-3xl" /> });
// 11.12 (этап 3–4): «Сборы» и «Подписки» — owner-only screens; «Выдача подписок» — the delivery queue for the
// `subscription_delivery` holders (a plain employee with the toggle gets only this section in the whole panel)
const CollectionsSection = dynamic(() => import("./collections/collections-section").then((m) => m.CollectionsSection), { loading: () => <Skeleton className="h-64 rounded-3xl" /> });
const SubscriptionsSection = dynamic(() => import("./subscriptions/subscriptions-section").then((m) => m.SubscriptionsSection), { loading: () => <Skeleton className="h-64 rounded-3xl" /> });
const SubscriptionDeliverySection = dynamic(() => import("./subscriptions/subscription-delivery").then((m) => m.SubscriptionDeliverySection), { loading: () => <Skeleton className="h-64 rounded-3xl" /> });

type Section = "calllist" | "decisions" | "manuals" | "products" | "groups" | "access" | "onboarding" | "discipline" | "events" | "duels" | "goals" | "payouts" | "fund" | "collections" | "subscriptions" | "subscription-delivery" | "networks" | "assign" | "limits" | "ladder" | "achievements" | "instructors" | "reports" | "analytics" | "day" | "team" | "broadcast" | "settings";
// need: the capability that unlocks the section (trainers get a smaller, network-scoped panel)
const SECTIONS: { id: Section; label: string; need: Capability }[] = [
  { id: "decisions", label: "Решения", need: "review" },
  // 19.12 (ТЗ улучшения §2, объединение A): «Распред» + «Распределение по точкам» + «Точки» → «Распределение» с вкладками
  { id: "assign", label: "Распределение", need: "raspred" },
  // 01.12: team daily limits — the exception requests; 19.12: решают владелец/админ и руководитель сети (schedule)
  { id: "limits", label: "Лимиты", need: "schedule" },
  // 01.12 LADDER; 19.12 (объединение B): «LADDER» (статусы) + «LP» (журнал) → «LADDER» с вкладками по правам
  { id: "ladder", label: "LADDER", need: "ladder" },
  { id: "achievements", label: "Достижения", need: "achievement_confirm" },
  // 16.12 (ТЗ заказчика): заявки на инструкторство решает только владелец (право roles)
  { id: "instructors", label: "Заявки на инструкторство", need: "roles" },
  { id: "onboarding", label: "Онбординг", need: "registrations" },
  { id: "reports", label: "Отчёты", need: "review" },
  // 19.12 (объединение D): «Аналитика» + «Статистика» → «Аналитика» с вкладками
  { id: "analytics", label: "Аналитика", need: "analytics" },
  { id: "discipline", label: "Дисциплина", need: "review" },
  // 19.12 (объединение E): «День» + «Факт дня» → «День» с вкладками (факт — у владельца, право global_actual)
  { id: "day", label: "День", need: "schedule" },
  // 19.12 (объединение F): «Выплаты» + «Финансы» (журнал штрафов) → «Финансы» с вкладками (выплаты — у владельца)
  { id: "payouts", label: "Финансы", need: "money" },
  // 11.12 (ТЗ финансовой системы): «Фонд» — the owner's closed finance section; only the owner holds «finance»
  { id: "fund", label: "Фонд", need: "finance" },
  // 11.12 (этап 3 фонда): «Сборы» — командные сборы и платные мероприятия, только владелец
  { id: "collections", label: "Сборы", need: "finance" },
  // 11.12 (этап 4 фонда): «Подписки» — the subscriptions themselves, again the owner only
  { id: "subscriptions", label: "Подписки", need: "finance" },
  // 11.12 (этап 4 фонда): the delivery queue — the owners, the admins and the people with the personal toggle
  { id: "subscription-delivery", label: "Выдача подписок", need: "subscription_delivery" },
  { id: "team", label: "Команда", need: "pause" },
  // 10.12: «Обзвон» — the team for a day with the numbers to call, the results and «В график»
  { id: "calllist", label: "Обзвон", need: "schedule" },
  { id: "goals", label: "Цели", need: "review" },
  { id: "events", label: "События", need: "review" },
  // 10.12: «Дуэли» — one employee against another by consent; managers for their people, employees by the toggles
  { id: "duels", label: "Дуэли", need: "duels" },
  { id: "networks", label: "Сети", need: "registrations" },
  // 19.12 (ТЗ улучшения §2): «Алиса» и «Яндекс Плюс» объединены в один раздел «Продукты» с переключателем товара
  { id: "products", label: "Продукты", need: "alice" },
  { id: "manuals", label: "Методички", need: "manuals" },
  { id: "groups", label: "Группы", need: "groups" },
  { id: "access", label: "Доступ", need: "access_log" },
  { id: "broadcast", label: "Рассылка", need: "broadcast_network" },
  { id: "settings", label: "Настройки", need: "settings" },
];

// ТЗ 28.10 §27 (согласовано 29.10): the 20+ sections are grouped; «Решения» stands first, on its own
type Group = "decisions" | "people" | "shifts" | "money" | "career" | "products" | "comms";
const GROUPS: { id: Group; label: string; sections: Section[] }[] = [
  { id: "decisions", label: "Решения", sections: ["decisions"] },
  { id: "people", label: "Люди", sections: ["team", "calllist", "onboarding", "groups", "access", "instructors"] },
  { id: "shifts", label: "Смены", sections: ["assign", "limits", "day", "reports", "discipline", "analytics"] },
  { id: "money", label: "Деньги", sections: ["payouts", "fund", "collections", "subscriptions", "subscription-delivery"] },
  { id: "career", label: "Карьера", sections: ["ladder", "achievements"] },
  { id: "products", label: "Продукты", sections: ["products", "manuals", "goals", "events", "duels"] },
  { id: "comms", label: "Связь и настройки", sections: ["broadcast", "networks", "settings"] },
];
// 18.12 (ТЗ онбординга §16): any of the five onboarding rights opens «Онбординг» (what is inside depends on the right)
const ONBOARDING: Capability[] = ["registrations", "candidates_view", "training_assign", "training_waves", "training_confirm"];
// «Решения» is shown to whoever decides anything at all (the same capabilities pending.counts looks at)
const DECIDES: Capability[] = ["review", "schedule", "global_actual", "approve_fines", "fine_direct",
  "profiles", "money", "alice", "settings", "ladder", "achievement_confirm", "duels", ...ONBOARDING];
const RED: Section[] = ["reports", "discipline"];
const groupOf = (s: Section): Group => GROUPS.find((g) => g.sections.includes(s))!.id;

const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25";

/** 19.12 (ТЗ улучшения §2, объединение C): «Алиса» и «Яндекс Плюс» — один раздел «Продукты» с переключателем
 * товара вместо двух кнопок в ленте. Оба товара рисует `AliceAdmin`, различие только в `product`. */
function ProductsSection() {
  const [product, setProduct] = useState<"alice" | "plus">("alice");
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1">
        {(["alice", "plus"] as const).map((p) => (
          <button key={p} type="button" onClick={() => { tapHaptic(); setProduct(p); }}
                  aria-pressed={product === p}
                  className={cn("press h-10 rounded-xl text-sm font-semibold transition-colors duration-200",
                    product === p ? "bg-card text-foreground shadow-lift" : "text-muted-foreground hover:text-foreground")}>
            {p === "alice" ? "Алиса" : "Яндекс Плюс"}
          </button>
        ))}
      </div>
      <AliceAdmin product={product} />
    </div>
  );
}

/** 19.12 (ТЗ улучшения §2): единая полоса вкладок объединённого раздела — один стиль с переключателем «Продукты». */
function TabStrip<T extends string>({ tabs, active, onPick }: {
  tabs: readonly (readonly [T, string])[]; active: T; onPick: (t: T) => void;
}) {
  if (tabs.length <= 1) return null;
  return (
    <div className="flex flex-wrap gap-1 rounded-2xl bg-muted p-1">
      {tabs.map(([id, label]) => (
        <button key={id} type="button" onClick={() => { tapHaptic(); onPick(id); }} aria-pressed={active === id}
                className={cn("press h-9 flex-1 rounded-xl px-3 text-sm font-semibold transition-colors duration-200",
                  active === id ? "bg-card text-foreground shadow-lift" : "text-muted-foreground hover:text-foreground")}>
          {label}
        </button>
      ))}
    </div>
  );
}

/** Объединение A: «Распред» + «Распределение по точкам» + «Точки» → «Распределение» с вкладками по правам. */
function DistributionSection({ version, me, onEdit, caps }: { version: number; me: User; onEdit: EditFn; caps: Capability[] }) {
  const tabs = [
    ...(caps.includes("raspred") ? [["days", "По дням"] as const] : []),
    ...(caps.includes("assign_points") ? [["assign", "По точкам"] as const] : []),
    ...(caps.includes("points") ? [["catalog", "Точки"] as const] : []),
  ];
  const [tab, setTab] = useState<string>("days");
  const active = tabs.some((t) => t[0] === tab) ? tab : (tabs[0]?.[0] ?? "days");
  return (
    <div className="space-y-4">
      <TabStrip tabs={tabs} active={active} onPick={setTab} />
      {active === "days" && <RaspredSection version={version} onEdit={onEdit} />}
      {active === "assign" && <AssignSection version={version} me={me} onEdit={onEdit} />}
      {active === "catalog" && <PointsSection />}
    </div>
  );
}

/** Объединение B: «LADDER» (статусы) + «LP» (журнал) → «LADDER» с вкладками по правам (тренер видит только LP). */
function CareerSection({ me, caps, onChanged }: { me: User; caps: Capability[]; onChanged: () => void }) {
  const canLadder = caps.includes("ladder");
  const canLp = caps.includes("lp") || !!me.grants?.includes("lp_manage");
  const tabs = [
    ...(canLadder ? [["status", "Статусы"] as const] : []),
    ...(canLp ? [["lp", "LP"] as const] : []),
  ];
  const [tab, setTab] = useState<string>(canLadder ? "status" : "lp");
  const active = tabs.some((t) => t[0] === tab) ? tab : (tabs[0]?.[0] ?? "status");
  return (
    <div className="space-y-4">
      <TabStrip tabs={tabs} active={active} onPick={setTab} />
      {active === "status" && <LadderSection isOwner={!!me.is_owner} onChanged={onChanged} />}
      {active === "lp" && <LpSection me={me} isOwner={!!me.is_owner} onChanged={onChanged} />}
    </div>
  );
}

/** Объединение D: «Аналитика» + «Статистика» → «Аналитика» с вкладками (обе — у персонала). */
function AnalyticsTabs({ version, onEdit, caps }: { version: number; onEdit: EditFn; caps: Capability[] }) {
  const tabs = [
    ...(caps.includes("analytics") ? [["analytics", "Аналитика"] as const] : []),
    ...(caps.includes("review") ? [["stats", "Статистика"] as const] : []),
  ];
  const [tab, setTab] = useState<string>("analytics");
  const active = tabs.some((t) => t[0] === tab) ? tab : (tabs[0]?.[0] ?? "analytics");
  return (
    <div className="space-y-4">
      <TabStrip tabs={tabs} active={active} onPick={setTab} />
      {active === "analytics" && <AnalyticsSection />}
      {active === "stats" && <StatsSection version={version} onEdit={onEdit} />}
    </div>
  );
}

/** Объединение E: «День» + «Факт дня» → «День» с вкладками План/Факт (факт — у владельца, право global_actual). */
function DayTabs({ version, onEdit, caps, onChanged }: { version: number; onEdit: EditFn; caps: Capability[]; onChanged: () => void }) {
  const tabs = [
    ["day", "День"] as const,
    ...(caps.includes("global_actual") ? [["actual", "Факт дня"] as const] : []),
  ];
  const [tab, setTab] = useState<string>("day");
  const active = tabs.some((t) => t[0] === tab) ? tab : "day";
  return (
    <div className="space-y-4">
      <TabStrip tabs={tabs} active={active} onPick={setTab} />
      {active === "day" && <DaySection version={version} onEdit={onEdit} />}
      {active === "actual" && <DayActualSection onChanged={onChanged} />}
    </div>
  );
}

/** Объединение F: «Выплаты» + «Финансы» (журнал штрафов) → «Финансы» с вкладками (выплаты — у владельца, право money). */
function MoneyTabs({ caps, onChanged }: { caps: Capability[]; onChanged: () => void }) {
  const tabs = [
    ...(caps.includes("money") ? [["payouts", "Выплаты"] as const] : []),
    ...(caps.includes("review") ? [["penalties", "Штрафы"] as const] : []),
  ];
  const [tab, setTab] = useState<string>(caps.includes("money") ? "payouts" : "penalties");
  const active = tabs.some((t) => t[0] === tab) ? tab : (tabs[0]?.[0] ?? "penalties");
  return (
    <div className="space-y-4">
      <TabStrip tabs={tabs} active={active} onPick={setTab} />
      {active === "payouts" && <PayoutsSection />}
      {active === "penalties" && <FinanceSection onChanged={onChanged} />}
    </div>
  );
}

export function AdminScreen({ me, caps, network, manageable = [], productsEnabled = false, home = 0, tabLabel = "Админ" }: {
  me: User; caps: Capability[]; network?: string | null; manageable?: Product[]; productsEnabled?: boolean;
  /** 10.12: counts the second taps on the open staff tab; `tabLabel` — its name in the bottom menu («Админ», «Тренер») */
  home?: number; tabLabel?: string;
}) {
  // 18.11: «Продукты» (Алиса/Яндекс Плюс) выключены — раздел исчезает (сервер всё равно откажет)
  const sections = SECTIONS.filter((s) => (s.id === "products" && !productsEnabled) ? false
    : (s.id === "decisions" ? DECIDES.some((c) => caps.includes(c))
      : s.id === "onboarding" ? ONBOARDING.some((c) => caps.includes(c))
      // 19.12 (объединения A/B/D/F): раздел виден, если есть право хотя бы одной вкладки
      : s.id === "ladder" ? (caps.includes("ladder") || caps.includes("lp") || !!me.grants?.includes("lp_manage"))
      : s.id === "assign" ? (caps.includes("raspred") || caps.includes("assign_points") || caps.includes("points"))
      : s.id === "analytics" ? (caps.includes("analytics") || caps.includes("review"))
      : s.id === "payouts" ? (caps.includes("money") || caps.includes("review"))
      : caps.includes(s.need)));
  const visible = new Set(sections.map((s) => s.id));
  const groups = GROUPS.map((g) => ({ ...g, sections: g.sections.filter((s) => visible.has(s)) }))
    // 09.12: «Алиса» and «Плюс» are off — the group «Продукты» would promise what is not there
    .map((g) => (g.id === "products" && !productsEnabled ? { ...g, label: "Материалы и события" } : g))
    .filter((g) => g.sections.length > 0);
  // the open section and its scroll survive a reload and switching tabs
  const [picked, setPicked] = useState<Section | null>(() => readSession("admin-section") as Section | null);
  const section: Section = sections.some((s) => s.id === picked) ? picked! : sections[0]?.id ?? "day";
  const setSection = (s: Section) => {
    rememberScroll();
    setPicked(s);
    writeSession("admin-section", s);
    writeSession(`admin-group:${groupOf(s)}`, s);
  };
  // a group opens on the section last used in it
  const openGroup = (g: (typeof groups)[number]) => {
    const last = readSession(`admin-group:${g.id}`) as Section | null;
    setSection(last && g.sections.includes(last) ? last : g.sections[0]);
  };
  const group = groups.find((g) => g.sections.includes(section));
  // the staff tab itself may be hidden now (another bottom tab is open) — then no section is the open screen
  const tabActive = usePaneActive();
  // 10.12: while the tab is hidden the section does not follow anybody's scrolling — it comes back with its own
  // place when the tab is shown again (the panes keep the sections in the page)
  useScrollMemory(`admin:${section}`, tabActive);
  // 10.12: a second tap on the open staff tab — back to «Решения» (or the first section there is) and to the top.
  // The customer: a tile carries far away (to «Настройки»), and the way back was a long one. The section left
  // stays in the page with all it was filled with. The scroll to the top waits for the section to change and
  // comes after useScrollMemory on purpose: the position it starts bringing back for «Решения» ends at once.
  const afterHome = useRef(false);
  const target: Section = visible.has("decisions") ? "decisions" : sections[0].id;
  useEffect(() => {
    if (!home) return;
    if (section === target) {
      scrollTop();
      return;
    }
    afterHome.current = true;
    setSection(target);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [home]);
  useEffect(() => {
    if (!afterHome.current) return;
    afterHome.current = false;
    scrollTop();
  }, [section]);
  const [editing, setEditing] = useState<EditableShift | null>(null);
  const [version, setVersion] = useState(0);
  // ТЗ 28.10 §14: one shared, auto-refreshing set of counts (the bottom tab shows their sum)
  const counts = usePending(true);
  useEffect(() => {
    void refreshPending();
  }, [version, section]);
  // 18.12 (аудит): three rows of chips ate ~31 % of the phone screen — the top group row folds away while
  // the person scrolls down and comes back on the way up (the section row stays: it is the local navigation).
  // The active pill of each strip is brought into view by ChipStrip itself (the old revealInStrip lived here).
  const [groupsHidden, setGroupsHidden] = useState(false);
  useEffect(() => {
    if (!tabActive) return;
    let last = window.scrollY;
    const onScroll = () => {
      const y = window.scrollY;
      if (y < 80) setGroupsHidden(false);
      else if (y > last + 4) setGroupsHidden(true);
      else if (y < last - 4) setGroupsHidden(false);
      last = y;
    };
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [tabActive]);

  /** The content of one section (asked for the open one only; the pane keeps it for the next time). */
  function screen(id: Section) {
    switch (id) {
      case "decisions": return <DecisionsSection counts={counts} visible={visible} onOpen={setSection} tabLabel={tabLabel}
                                                 me={me} caps={caps} onChanged={() => setVersion((v) => v + 1)} />;
      case "assign": return <DistributionSection version={version} me={me} onEdit={setEditing} caps={caps} />;
      case "limits": return <LimitsSection onChanged={() => setVersion((v) => v + 1)} />;
      case "ladder": return <CareerSection me={me} caps={caps} onChanged={() => setVersion((v) => v + 1)} />;
      case "achievements": return <AchievementsSection isOwner={!!me.is_owner} onChanged={() => setVersion((v) => v + 1)} />;
      case "instructors": return <InstructorRequestsSection onChanged={() => setVersion((v) => v + 1)} />;
      case "onboarding": return <OnboardingSection me={me} />;
      case "reports": return <ReportsSection onChanged={() => setVersion((v) => v + 1)} />;
      case "analytics": return <AnalyticsTabs version={version} onEdit={setEditing} caps={caps} />;
      case "discipline": return <ViolationsSection onChanged={() => setVersion((v) => v + 1)} />;
      case "day": return <DayTabs version={version} onEdit={setEditing} caps={caps} onChanged={() => setVersion((v) => v + 1)} />;
      case "team": return <TeamSection me={me} caps={caps} network={network} />;
      case "calllist": return <CallListSection me={me} caps={caps} onChanged={() => setVersion((v) => v + 1)} />;
      case "networks": return <NetworksSection />;
      case "payouts": return <MoneyTabs caps={caps} onChanged={() => setVersion((v) => v + 1)} />;
      case "fund": return <FundSection />;
      case "collections": return <CollectionsSection onOpenFund={() => setSection("fund")} />;
      case "subscriptions": return <SubscriptionsSection productsEnabled={productsEnabled} />;
      case "subscription-delivery": return <SubscriptionDeliverySection />;
      case "goals": return <GoalsSection me={me} />;
      case "events": return <EventsAdmin me={me} />;
      case "duels": return <DuelsAdmin me={me} />;
      case "access": return <AccessSection />;
      case "groups": return <GroupsSection />;
      case "products": return <ProductsSection />;
      case "manuals": return <ManualsAdmin />;
      case "broadcast": return <BroadcastSection me={me} />;
      case "settings": return <SettingsSection onOpenFund={() => setSection("fund")}
                                               onNavigate={(s) => setSection(s)} roleTitle={ROLE_TITLES[me.role]} />;
    }
  }

  return (
    <CapsContext.Provider value={caps}>
    <ProductsContext.Provider value={manageable}>
    <ProductsEnabledContext.Provider value={productsEnabled}>
    <div className="mx-auto max-w-3xl space-y-5">
      <nav className="space-y-2">
        <div className={cn("transition-all duration-300", groupsHidden ? "max-h-0 overflow-hidden opacity-0" : "max-h-24 opacity-100")}
             inert={groupsHidden}>
        <ChipStrip active={group?.id}>
          <div className="flex w-max gap-1 rounded-2xl bg-card p-1 shadow-lift lg:w-full lg:flex-wrap">
            {groups.map((g) => {
              const active = group?.id === g.id;
              const n = g.id === "decisions" ? counts?.total ?? 0 : g.sections.reduce((sum, s) => sum + sectionCount(counts, s), 0);
              const red = (g.id === "decisions" ? RED : g.sections).some((s) => RED.includes(s) && sectionCount(counts, s) > 0);
              return (
                <button
                  key={g.id}
                  data-active={active || undefined}
                  onClick={() => {
                    tapHaptic();
                    openGroup(g);
                  }}
                  className={cn(
                    "press inline-flex h-10 shrink-0 items-center justify-center rounded-xl px-4 text-sm font-semibold whitespace-nowrap transition-colors duration-200",
                    active ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {g.label}
                  <Count n={n} active={active} red={red} />
                </button>
              );
            })}
          </div>
        </ChipStrip>
        </div>
        {group && group.sections.length > 1 && (
          <ChipStrip active={section}>
            <div className="flex w-max gap-1.5">
              {group.sections.map((id) => (
                <button
                  key={id}
                  data-active={section === id || undefined}
                  onClick={() => {
                    tapHaptic();
                    setSection(id);
                  }}
                  className={cn(
                    "press inline-flex h-9 shrink-0 items-center rounded-full px-3.5 text-sm font-semibold whitespace-nowrap transition-colors duration-200",
                    section === id ? "bg-foreground text-background" : "bg-muted text-muted-foreground hover:text-foreground",
                  )}
                >
                  {SECTIONS.find((s) => s.id === id)!.label}
                  <Count n={sectionCount(counts, id)} active={section === id} red={RED.includes(id)} />
                </button>
              ))}
            </div>
          </ChipStrip>
        )}
      </nav>

      {/* 10.12: a section opened once stays mounted — hidden while another one is open (lib/panes): a mailing
          half written, a master in its third step are as they were left. On opening again the section fetches
          its data afresh (useLoad). */}
      <div>
        {sections.map(({ id }) => (
          <Pane key={id} active={section === id && tabActive}>
            {section === id && screen(id)}
          </Pane>
        ))}

        <AdminShiftSheet
          shift={editing}
          onClose={() => setEditing(null)}
          onChanged={() => {
            setEditing(null);
            setVersion((v) => v + 1);
          }}
        />
      </div>
    </div>
    </ProductsEnabledContext.Provider>
    </ProductsContext.Provider>
    </CapsContext.Provider>
  );
}


function Count({ n, active, red }: { n: number; active: boolean; red: boolean }) {
  if (n <= 0) return null;
  return (
    <span className={cn("ml-1.5 inline-grid min-w-5 place-items-center rounded-full px-1.5 text-[11px] leading-5 tabular",
      active ? "bg-white/20" : red ? "bg-cancel text-white" : "bg-wait text-white")}>
      {n > 99 ? "99+" : n}
    </span>
  );
}

// 09.12: the icons of the sections on the manager's home — the waiting decisions and the short way to the main ones
const SECTION_ICON: Partial<Record<Section, LucideIcon>> = {
  team: Users, calllist: PhoneCall, onboarding: GraduationCap, reports: FileText, discipline: TriangleAlert, day: CalendarDays,
  limits: Lock, payouts: Wallet, events: Trophy, goals: Target, duels: Swords,
  assign: MapPin, analytics: TrendingUp, broadcast: Megaphone, settings: Settings, fund: PiggyBank,
};
const SHORT: Partial<Record<Section, string>> = { assign: "Распред", analytics: "Аналитика", broadcast: "Рассылка", settings: "Настройки" };
/** 11.12: «Фонд» — the owner's money; the tile shows only to the owner (the section is closed to the rest) */
const HOME: Section[] = ["team", "calllist", "assign", "day", "reports", "payouts", "fund", "analytics", "broadcast", "settings"];
const EMOJI = /^[\p{Extended_Pictographic}\u{FE0F}\u{200D}]+\s*/u;

/** 10.12 (этап 4 дорожной карты): поиск на главной руководителя — раздел по названию, человек по имени или
 * @username; карточка человека открывается прямо отсюда. Список людей грузится при первом обращении к полю. */
function HomeSearch({ visible, onOpen, me, caps, onChanged }: {
  visible: Set<Section>; onOpen: (s: Section) => void; me: User; caps: Capability[]; onChanged: () => void;
}) {
  const [q, setQ] = useState("");
  const [touched, setTouched] = useState(false);
  const [selected, setSelected] = useState<User | null>(null);
  const needle = q.trim().toLowerCase();
  const sections = !needle ? [] : SECTIONS.filter((s) => visible.has(s.id) && s.id !== "decisions"
    && (s.label.toLowerCase().includes(needle) || (SHORT[s.id] ?? "").toLowerCase().includes(needle))).slice(0, 5);
  return (
    <section className="rounded-3xl bg-card p-4 shadow-lift">
      <label className="flex h-12 items-center gap-2 rounded-2xl bg-muted px-4">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
               placeholder="Найти раздел или сотрудника" value={q} onChange={(e) => setQ(e.target.value)}
               onFocus={() => setTouched(true)} />
        {q && (
          <button type="button" aria-label="Очистить" onClick={() => setQ("")}
                  className="press grid size-8 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-card">
            <X className="size-4" />
          </button>
        )}
      </label>
      {needle && (
        <div className="mt-2 space-y-1">
          {sections.map((s) => {
            const Icon = SECTION_ICON[s.id] ?? LayoutGrid;
            return (
              <button key={s.id} type="button" onClick={() => { tapHaptic(); setQ(""); onOpen(s.id); }}
                      className="press flex w-full items-center gap-3 rounded-2xl p-2 text-left hover:bg-muted/60">
                <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-primary/10 text-foreground">
                  <Icon className="size-4" />
                </span>
                <span className="min-w-0 flex-1 truncate text-[15px] font-semibold">{s.label}</span>
                <span className="text-xs text-muted-foreground">раздел</span>
              </button>
            );
          })}
          {touched && <People needle={needle} onPick={(u) => { setSelected(u); setQ(""); }} />}
        </div>
      )}
      {selected && (
        <MemberSheet user={selected} me={me} caps={caps} onClose={() => setSelected(null)}
                     onChanged={() => { setSelected(null); onChanged(); }} onUpdated={() => undefined} />
      )}
    </section>
  );
}

/** The people matching the letters typed — the first eight. */
function People({ needle, onPick }: { needle: string; onPick: (u: User) => void }) {
  const { data, loading, error } = useLoad(() => api.admin.team(), []);
  const found = useMemo(() => (data?.items ?? []).filter((u) =>
    u.name.toLowerCase().includes(needle) || (u.username ?? "").toLowerCase().includes(needle)), [data, needle]);
  if (error) return <p className="px-2 py-2 text-sm text-muted-foreground">Список людей сейчас недоступен.</p>;
  if (loading && !data) return <p className="px-2 py-2 text-sm text-muted-foreground">Ищем…</p>;
  if (found.length === 0) return <p className="px-2 py-2 text-sm text-muted-foreground">Сотрудника с таким именем нет.</p>;
  return (
    <>
      {found.slice(0, 8).map((u) => (
        <button key={u.id} type="button" onClick={() => { tapHaptic(); onPick(u); }}
                className="press flex w-full items-center gap-3 rounded-2xl p-2 text-left hover:bg-muted/60">
          <Avatar user={u} className="size-9 shrink-0 rounded-xl text-xs" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[15px] font-semibold">{u.name}</span>
            <span className="block truncate text-xs text-muted-foreground">
              {[u.network, u.username ? `@${u.username}` : null].filter(Boolean).join(" · ")}
            </span>
          </span>
        </button>
      ))}
    </>
  );
}

/** §27 «Решения»: everything that waits for this person's decision (the same counts and words as the bot's /pending).
 * 09.12 — the manager's home: what waits as tiles with the number large, under them the short way to the main
 * sections. Before it was a list of lines with small numbers. A tile opens the section where it is decided. */
function DecisionsSection({ counts, visible, onOpen, tabLabel, me, caps, onChanged }: {
  counts: ReportCounts | null; visible: Set<Section>; onOpen: (s: Section) => void; tabLabel: string;
  me: User; caps: Capability[]; onChanged: () => void;
}) {
  if (!counts) return <Skeleton className="h-48 rounded-3xl" />;
  const rows = PENDING_LABELS.filter(([k]) => (Number(counts[k]) || 0) > 0);
  const quick = HOME.filter((id) => visible.has(id));
  return (
    <div className="space-y-5">
      <HomeSearch visible={visible} onOpen={onOpen} me={me} caps={caps} onChanged={onChanged} />
      <section className="space-y-3">
        <div>
          <h2 className="font-display text-xl font-semibold">Ждут решения</h2>
          {/* 19.12: one compact line instead of two paragraphs — the tiles themselves say what waits;
              10.12: the short way back from a far section is a second tap on the staff tab itself */}
          <p className="mt-1 text-xs text-muted-foreground">
            {rows.length ? "Плитка открывает раздел, где это решается. " : "Счётчики обновляются сами. "}
            Ещё раз «{tabLabel}»<span className="lg:hidden"> внизу</span> — вернуться сюда.
          </p>
        </div>
        {rows.length === 0 ? (
          <div className="row-in flex items-center gap-4 rounded-3xl bg-go-soft p-5 shadow-lift">
            <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-go text-white">
              <CircleCheck className="size-6" strokeWidth={2.5} />
            </span>
            <p className="font-semibold">Ничего не ждёт вашего решения</p>
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-2">
            {rows.map(([k, label], i) => {
              const target = sectionOf(k) as Section | null;
              const can = !!target && visible.has(target);
              const danger = !!target && RED.includes(target);
              const Icon = (target && SECTION_ICON[target]) || Inbox;
              return (
                <button key={k} disabled={!can} style={{ "--i": i } as CSSProperties}
                        onClick={() => { if (target) { tapHaptic(); onOpen(target); } }}
                        className={cn("press row-in flex min-h-30 flex-col items-stretch justify-between gap-3 rounded-3xl p-4 text-left shadow-lift hover:bg-muted/60 disabled:opacity-100",
                                      danger ? "bg-cancel-soft" : "bg-card")}>
                  <span className="flex items-start justify-between gap-2">
                    <span className={cn("grid size-10 shrink-0 place-items-center rounded-2xl text-white", danger ? "bg-cancel" : "bg-wait")}>
                      <Icon className="size-5" />
                    </span>
                    <span className="font-display text-[2rem] leading-none font-semibold tabular">{counts[k]}</span>
                  </span>
                  {/* 10.12: three lines — «Лимиты: запросы на дополнительный выход» did not fit in two and was cut */}
                  <span className="line-clamp-3 text-sm leading-snug font-semibold">{label.replace(EMOJI, "")}</span>
                </button>
              );
            })}
          </div>
        )}
      </section>

      {quick.length > 0 && (
        <section className="space-y-3">
          <h2 className="font-display text-xl font-semibold">Перейти</h2>
          {/* 10.12: nine tiles (with «Обзвон») make three even rows of three; eight — two rows of four. 11.12: with
              «Фонд» the owner has ten — the last tile takes the row's remaining width instead of hanging alone */}
          <div className={cn("grid gap-2", quick.length % 4 === 0 ? "grid-cols-4" : "grid-cols-3")}>
            {quick.map((id, i) => {
              const Icon = SECTION_ICON[id] ?? LayoutGrid;
              const n = sectionCount(counts, id);
              const alone = i === quick.length - 1 && quick.length % (quick.length % 4 === 0 ? 4 : 3) === 1;
              return (
                <button key={id} onClick={() => { tapHaptic(); onOpen(id); }}
                        className={cn("press flex flex-col items-center gap-1.5 rounded-2xl bg-card px-1 py-3 shadow-lift hover:bg-muted/60",
                                      alone && (quick.length % 4 === 0 ? "col-span-4" : "col-span-3"))}>
                  <span className="relative grid size-11 place-items-center rounded-2xl bg-primary/10 text-foreground">
                    <Icon className="size-5" />
                    {n > 0 && (
                      <span className="absolute -top-1.5 -right-1.5 grid min-w-5 place-items-center rounded-full bg-wait px-1 text-[11px] leading-[1.15] font-bold text-white tabular">
                        {n > 99 ? "99+" : n}
                      </span>
                    )}
                  </span>
                  <span className="w-full truncate text-center text-xs font-medium">{SHORT[id] ?? SECTIONS.find((s) => s.id === id)!.label}</span>
                </button>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}

type EditFn = (s: EditableShift) => void;

const lanesFrom = (rows: { name: string; start_time: string | null; end_time: string | null; location?: string | null; status?: AdminShift["status"] }[]): Lane[] =>
  rows.map((r, i) => ({
    key: String(i),
    name: r.name.split(" ")[0],
    start_time: r.start_time,
    end_time: r.end_time,
    state: r.status ?? "active",
    highlight: true,
    caption: r.location ?? undefined,
  }));

function RaspredSection({ version, onEdit }: { version: number; onEdit: EditFn }) {
  const today = moscowToday();
  const tomorrow = addDays(today, 1);
  // ТЗ №21: «На сегодня», «На завтра» or any day from the calendar
  const [day, setDay] = useState(tomorrow);
  const { data, loading, reload } = useLoad(() => api.admin.raspredOn(day), [version, day]);
  const [copied, setCopied] = useState(false);
  const other = day !== today && day !== tomorrow;

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
    }
    haptic("success");
    setCopied(true);
    toast.success("Распред скопирован");
    setTimeout(() => setCopied(false), 1800);
  }

  const tab = (active: boolean) =>
    cn("press relative h-10 flex-1 rounded-xl text-sm font-semibold transition-colors",
      active ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:text-foreground");
  const tabs = (
    <div className="flex gap-1 rounded-2xl bg-card p-1 shadow-lift">
      {[today, tomorrow].map((d) => (
        <button key={d} onClick={() => { tapHaptic(); setDay(d); }} className={tab(day === d)}>
          {d === today ? "На сегодня" : "На завтра"}
        </button>
      ))}
      <label className={cn(tab(other), "grid cursor-pointer place-items-center")}>
        <span className="pointer-events-none flex items-center gap-1.5 px-2"><CalendarDays className="size-4 shrink-0" />{other ? dayMonth(day) : "Дата"}</span>
        <input type="date" aria-label="Распред на другую дату" value={day}
               onChange={(e) => { if (e.target.value) { tapHaptic(); setDay(e.target.value); } }}
               className="absolute inset-0 cursor-pointer opacity-0" />
      </label>
    </div>
  );
  const caption = day === today ? "Сегодня" : day === tomorrow ? "Завтра"
    : `${WEEKDAYS[parseDay(day).weekday]}${day < today ? " · прошедший день" : ""}`;
  if (!data || data.date !== day)
    return <div className="space-y-4">{tabs}<Skeleton className="h-72 rounded-3xl" /></div>;
  return (
    <div className="space-y-4">
      {tabs}
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-sm text-muted-foreground">{caption}</p>
            <h2 className="font-display text-2xl font-semibold">{dayMonth(data.date)}</h2>
            <p className="mt-1 text-[15px] text-muted-foreground">
              {data.total_count
                ? `${data.total_count} ${plural(data.total_count, "человек", "человека", "человек")}, ${data.total_volume} шт.`
                : "Пока никто не выходит"}
            </p>
          </div>
          <button onClick={reload} aria-label="Обновить" className="press grid size-10 place-items-center rounded-full bg-muted">
            <RefreshCw className={cn("size-4", loading && "animate-spin")} />
          </button>
        </div>
        {/* 19.12 (ТЗ индикации): единая карточка объёма дня; у тренера — его сферы с командным лимитом */}
        {data.volume_summary && (
          <DayVolumeCard v={data.volume_summary} dateIso={data.date} className="mt-4"
                         mode={data.date < today ? "past" : data.date === today ? "today" : "future"}
                         scope={data.volume_summary.team_requested != null ? "network" : "team"} />
        )}
        {data.rows.length > 0 && (
          <div className="mt-5">
            <DayLanes lanes={lanesFrom(data.rows)} />
          </div>
        )}
        {data.rows.length > 0 && (
          <ul className="mt-5 divide-y border-t">
            {data.rows.map((r) => (
              <li key={r.shift_id}>
                <button
                  className="press flex w-full items-center justify-between gap-3 py-3 text-left"
                  onClick={async () => {
                    const day = await api.admin.day(data.date);
                    const s = day.items.find((x) => x.id === r.shift_id);
                    if (s) onEdit({ ...s });
                  }}
                >
                  <span className="min-w-0">
                    <span className="block truncate font-medium">
                      {r.name}
                      {r.username && <span className="font-normal text-muted-foreground"> @{r.username}</span>}
                      {r.trainee && <span className="ml-1.5 rounded-md bg-wait-soft px-1.5 py-0.5 text-xs font-semibold text-wait">стажёр</span>}
                    </span>
                    <span className="text-sm text-muted-foreground">{r.location}</span>
                  </span>
                  <span className="shrink-0 text-right">
                    {/* 19.11: a shift may be assigned by its point alone — «время уточняется», no volume yet */}
                    <span className="block text-sm font-semibold tabular">{timeRange(r)}</span>
                    <span className="text-sm text-muted-foreground">{r.volume != null ? `${r.volume} шт.` : "объём уточняется"}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Сообщение для рабочего чата</h3>
        <div className="mt-3 max-w-md rounded-3xl rounded-bl-lg bg-muted px-4 py-3 text-[15px] leading-relaxed whitespace-pre-wrap">
          {data.text}
        </div>
        <Button className="press mt-4 h-12 w-full rounded-2xl text-[15px] font-semibold md:w-auto md:px-6" onClick={() => copy(data.text)}>
          {copied ? <Check key="ok" className="pop" /> : <Copy />}
          {copied ? "Скопировано" : "Скопировать"}
        </Button>
        {day === tomorrow && <p className="mt-3 text-sm text-muted-foreground">В боте тот же текст по команде /raspred_zavtra.</p>}
      </section>
    </div>
  );
}

function DaySection({ version, onEdit }: { version: number; onEdit: EditFn }) {
  const today = moscowToday();
  const [day, setDay] = useState(() => addDays(today, 1));
  const { data, loading, reload } = useLoad(() => api.admin.day(day), [day, version]);
  // ТЗ 29.10 §5: today and tomorrow — the project's own dates from the server — each with its own list of the unmarked
  const [tick, setTick] = useState(0);
  const near = useLoad(async () => {
    // 10.12: today and tomorrow go in one parallel pair; only past midnight (the server's date differs from the
    // device's) costs a second request — before, the three came one after another
    const [first, tomorrow] = await Promise.all([api.admin.day(today), api.admin.day(addDays(today, 1))]);
    const t = first.today && first.today !== first.date ? await api.admin.day(first.today) : first;
    const want = t.tomorrow ?? addDays(t.date, 1);
    const second = tomorrow.date !== want ? await api.admin.day(want) : tomorrow;
    return [t, second] as const;
  }, [version, tick]);
  const refresh = () => {
    setTick((n) => n + 1);
    void reload();
  };
  const serverToday = near.data?.[0].date ?? today;
  // ТЗ «Яндекс Плюс» §12.5: past midnight «today» and «tomorrow» move on — the lists and the countdown follow
  useEffect(() => {
    const id = window.setInterval(() => {
      if (near.data && moscowToday() !== near.data[0].date) setTick((n) => n + 1);
    }, 60_000);
    return () => window.clearInterval(id);
  }, [near.data]);
  const chips = [
    { label: "Сегодня", value: serverToday },
    { label: "Завтра", value: addDays(serverToday, 1) },
    { label: "Послезавтра", value: addDays(serverToday, 2) },
  ];
  const { weekday } = parseDay(day);
  const going = data?.items.filter((s) => s.status === "active" || s.status === "restored") ?? [];
  const isNear = day === serverToday || day === addDays(serverToday, 1);

  return (
    <div className="space-y-4">
      <UnmarkedPanel days={near.data ?? null} onDone={refresh} />
      {/* ТЗ 30.10 §1: nothing here may be wider than the card — everything wraps or shrinks, any screen width */}
      <section className="min-w-0 rounded-3xl bg-card p-4 shadow-lift sm:p-5 md:p-6">
        <div className="flex flex-wrap gap-2">
          {chips.map((c) => (
            <button key={c.label} onClick={() => setDay(c.value)}
                    className={cn("press rounded-full px-3.5 py-2 text-sm font-semibold whitespace-nowrap sm:px-4", day === c.value ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {c.label}
            </button>
          ))}
          <DateInput aria-label="Другая дата" className="h-9 min-w-0 max-w-full rounded-full border-0 bg-muted px-4 text-sm outline-none"
                 value={day} onChange={(e) => e.target.value && setDay(e.target.value)} />
        </div>
        <h2 className="mt-5 font-display text-xl font-semibold break-words sm:text-2xl">{WEEKDAYS[weekday]}, {dayMonth(day)}</h2>
        <p className="mt-1 text-[15px] text-muted-foreground">
          {data ? `Выходят ${data.total_count} ${plural(data.total_count, "человек", "человека", "человек")}, ${data.total_volume} шт.` : " "}
        </p>
        {/* 19.12 (ТЗ индикации): единая карточка объёма дня под заголовком даты */}
        {data?.volume_summary && data.date === day && (
          <DayVolumeCard v={data.volume_summary} dateIso={day} className="mt-4"
                         mode={day < serverToday ? "past" : day === serverToday ? "today" : "future"}
                         scope={data.volume_summary.team_requested != null ? "network" : "team"} />
        )}
        {/* today and tomorrow are in the panel above; any other day — its own list here */}
        {data && data.date === day && !isNear && data.unmarked.length > 0 && (
          <div className="mt-5"><UnmarkedList data={data} onDone={refresh} /></div>
        )}

        {loading && !data ? (
          <Skeleton className="mt-5 h-32 rounded-2xl" />
        ) : data && data.items.length === 0 ? (
          <p className="mt-5 rounded-2xl bg-muted p-4 text-sm text-muted-foreground">На эту дату записей нет.</p>
        ) : (
          <>
            {going.length > 0 && (
              <div className="mt-5">
                <DayLanes lanes={lanesFrom(going)} />
              </div>
            )}
            <ul className="mt-5 divide-y border-t">
              {data?.items.map((s) => {
                const meta = STATUS_META[s.status];
                return (
                  <li key={s.id}>
                    <button onClick={() => onEdit({ ...s })} className="press flex w-full items-start justify-between gap-3 py-3 text-left">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{s.name}</span>
                        <span className={cn("flex min-w-0 items-center gap-1.5 text-sm", meta.text)}>
                          <span className={cn("size-1.5 shrink-0 rounded-full", meta.dot)} />
                          <span className="truncate">{meta.label}</span>
                        </span>
                      </span>
                      {/* a long place name wraps inside its column instead of pushing the row off the screen */}
                      <span className="min-w-0 max-w-[55%] text-right text-sm">
                        <span className="block font-semibold whitespace-nowrap tabular">{s.start_time ? timeRange(s) : ""}</span>
                        <span className="block break-words text-muted-foreground">{s.location || s.volume != null ? planText(s) : ""}</span>
                        {s.fact_volume != null && (
                          <span className={cn("block text-xs font-semibold", s.shortfall ? "text-cancel" : "text-go")}>
                            факт {s.fact_volume}{s.shortfall ? ` (−${s.shortfall})` : ""}
                          </span>
                        )}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </section>
    </div>
  );
}

/** ТЗ 29.10 §5: «Не отметили» for today and for tomorrow, side by side as two tabs — nobody gets lost because they
 * have no shift and no day-off record. */
function UnmarkedPanel({ days, onDone }: { days: readonly [AdminDay, AdminDay] | null; onDone: () => void }) {
  const [which, setWhich] = useState<0 | 1>(0);
  if (!days) return <Skeleton className="h-24 rounded-3xl" />;
  const [t, m] = days;
  if (t.unmarked.length === 0 && m.unmarked.length === 0) {
    return (
      <div className="space-y-1 rounded-3xl bg-card px-5 py-4 text-sm text-muted-foreground shadow-lift">
        <p className="flex items-start gap-2"><Check className="mt-0.5 size-4 shrink-0 text-go" /> Сегодня и завтра все, кто работает, отметили день — смену или выходной.</p>
        {m.deadline && <Countdown deadline={m.deadline} day={m.date} />}
      </div>
    );
  }
  const d = days[which];
  return (
    <section className="min-w-0 space-y-3 rounded-3xl bg-wait-soft p-3 sm:p-4 md:p-5">
      <div className="flex gap-1 rounded-2xl bg-card p-1">
        {([0, 1] as const).map((i) => (
          <button key={i} onClick={() => { tapHaptic(); setWhich(i); }}
                  className={cn("press inline-flex min-h-10 min-w-0 flex-1 flex-wrap items-center justify-center gap-x-1.5 rounded-xl px-2 py-1 text-center text-sm leading-tight font-semibold",
                    which === i ? "bg-primary text-primary-foreground" : "text-muted-foreground")}>
            {i === 0 ? "Сегодня" : "Завтра"}{" "}
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
              · {dayMonth(days[i].date)}
              {days[i].unmarked.length > 0 && (
                <span className={cn("rounded-full px-1.5 text-xs tabular", which === i ? "bg-white/20" : "bg-wait text-white")}>{days[i].unmarked.length}</span>
              )}
            </span>
          </button>
        ))}
      </div>
      <UnmarkedList key={d.date} data={d} onDone={onDone} bare />
    </section>
  );
}

function left(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  if (h > 0) return `${h} ч ${m} мин`;
  return m > 0 ? `${m} мин` : "меньше минуты";
}

/** ТЗ «Яндекс Плюс» §12.5: time left to mark the day — counted from the server's figure (not the phone's clock), ticking
 * without a reload; at zero it says the deadline has come (a marked person is never shown as late because of it). */
function Countdown({ deadline, day, onPassed }: { deadline: NonNullable<AdminDay["deadline"]>; day: string; onPassed?: () => void }) {
  const [end] = useState(() => Date.now() + deadline.seconds_left * 1000);
  const [now, setNow] = useState(() => Date.now());
  const passedRef = useRef(deadline.passed);
  useEffect(() => {
    if (deadline.passed) return;
    const id = window.setInterval(() => setNow(Date.now()), 10_000);
    return () => window.clearInterval(id);
  }, [deadline.passed]);
  const rest = Math.max(0, Math.round((end - now) / 1000));
  const passed = deadline.passed || rest <= 0;
  useEffect(() => {
    if (passed && !passedRef.current) {
      passedRef.current = true;
      onPassed?.();
    }
  }, [passed, onPassed]);
  return (
    <p className={cn("text-sm font-semibold tabular", passed ? "text-cancel" : rest < 3600 ? "text-wait" : "text-foreground")}>
      ⏳ {passed ? `Дедлайн наступил (отметить ${dayMonth(day)} нужно было до ${deadline.time} накануне)`
        : `До дедлайна: ${left(rest)} — отметить ${dayMonth(day)} до ${deadline.time}`}
    </p>
  );
}

function remindToast(res: { sent: number; failed: { name: string; error: string | null }[]; skipped: { name: string; why: string }[];
  repeat: boolean }) {
  const parts = [res.repeat ? `Уже отправлено: ${res.sent}` : `Напоминание отправлено: ${res.sent}`];
  if (res.skipped.length) parts.push(`пропущено ${res.skipped.length} (${res.skipped.map((x) => `${x.name} — ${x.why}`).join("; ")})`);
  if (res.failed.length) {
    toast.warning([...parts, `не доставлено ${res.failed.length}: ${res.failed.map((x) => `${x.name} — ${x.error ?? "ошибка"}`).join("; ")}`]
      .join(", "));
  } else {
    toast.success(parts.join(", "));
  }
}

/** Customer 28.10, ТЗ 29.10 §5–6: who hasn't marked the day (no shift, no day off) — a manager marks it for them right
 * here, or fines them through the same violation and fine as «Дисциплина»; ТЗ «Яндекс Плюс» §12 — or reminds them
 * (one person or everyone still unmarked, only within the manager's network). */
function UnmarkedList({ data, onDone, bare }: { data: AdminDay; onDone: () => void; bare?: boolean }) {
  const day = data.date;
  const people = data.unmarked;
  const canMark = data.can_mark;
  const [form, setForm] = useState<{ user: UnmarkedPerson; start: string; end: string; volume: string; location: string } | null>(null);
  const [fining, setFining] = useState<UnmarkedPerson | null>(null);
  const { busy, run } = useAction();
  // 01.12: the point is picked from the existing catalog, not typed — the same source as «Настройки → Точки»
  const { data: pointsData } = useLoad(() => api.admin.points(), []);
  const points = pointsData?.items;
  const remind = async (ids: number[] | "all") => {
    try {
      const res = await run(ids === "all" ? "remind-all" : `remind-${ids[0]}`,
        (k) => api.admin.dayRemind(day, ids === "all" ? { all: true } : { user_ids: ids }, k));
      if (res) remindToast(res);
    } catch {
      /* toast shown */
    }
  };
  const mark = async (person: UnmarkedPerson, kind: "off" | "shift") => {
    try {
      await run(`${kind}-${person.user_id}`, (k) => api.admin.markDay(day, kind === "off" ? { user_id: person.user_id, kind } : {
        user_id: person.user_id, kind, start_time: form!.start, end_time: form!.end, volume: Number(form!.volume), location: form!.location,
      }, k), kind === "off" ? "Отмечен выходной" : "Записан в график");
      setForm(null);
      onDone();
    } catch {
      /* toast shown */
    }
  };
  if (people.length === 0) {
    return <p className="flex items-center gap-2 rounded-xl bg-card p-3 text-sm text-muted-foreground"><Check className="size-4 shrink-0 text-go" /> {dayMonth(day)}: все отметили день.</p>;
  }
  return (
    <div className={cn("min-w-0", !bare && "rounded-2xl bg-wait-soft p-3 sm:p-4")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="min-w-0 font-semibold break-words text-wait">Не отметили {dayMonth(day)}: {people.length}</p>
        {data.can_remind && (
          <Button size="sm" variant="secondary" className="press h-9 rounded-lg" disabled={!!busy} onClick={() => remind("all")}>
            {busy === "remind-all" ? <LoaderCircle className="animate-spin" /> : <Megaphone className="size-4" />} Напомнить всем
          </Button>
        )}
      </div>
      {data.deadline && canMark && <Countdown key={data.deadline.at} deadline={data.deadline} day={day} onPassed={onDone} />}
      <p className="mt-0.5 text-sm text-muted-foreground">
        Ни смены, ни выходного. {canMark ? "Можно отметить за человека — он получит сообщение." : "День прошёл."}
        {data.can_fine === false && data.fine_note && people.some((p) => !p.violation || p.violation.status === "pending") ? ` ${data.fine_note}.` : ""}
      </p>
      <ul className="mt-3 space-y-2">
        {people.map((p) => {
          const v = p.violation;
          const decided = !!v && v.status !== "pending";
          return (
            <li key={p.user_id} className="min-w-0 rounded-xl bg-card p-3">
              {/* ТЗ 30.10 §1: on a phone the name takes the whole line and the buttons wrap below it — the button group
                  used to keep its one-line width (shrink-0) and pushed the card past the screen edge */}
              <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
                <span className="min-w-0 sm:flex-1">
                  <button className="block max-w-full truncate text-left font-medium underline-offset-2 hover:underline"
                          onClick={() => openProfile(p.username, p.telegram_id, p.name)}>
                    {p.name}{p.network && <span className="font-normal text-muted-foreground"> · {p.network}</span>}
                  </button>
                  <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs">
                    <span className={cn("max-w-full rounded-full px-2 py-0.5 font-semibold break-words", TONE_CHIP.wait)}>
                      {dayMonth(day)} · Не в графике и не на выходном
                    </span>
                    {v && (
                      <span className={cn("rounded-full px-2 py-0.5 font-semibold",
                        TONE_CHIP[v.status === "waived" ? "archive" : v.status === "pending" ? "wait" : v.fine?.status === "rejected" ? "bad" : "ok"])}>
                        {v.state}{v.fine?.units ? ` · ${v.fine.units} ед.` : ""}
                      </span>
                    )}
                  </span>
                </span>
                {(canMark || data.can_remind) && (
                  <span className="flex min-w-0 flex-wrap gap-1.5">
                    {canMark && (
                      <>
                        <Button size="sm" variant="secondary" className="press h-9 rounded-lg" disabled={!!busy}
                                onClick={() => mark(p, "off")}>Выходной</Button>
                        <Button size="sm" className="press h-9 rounded-lg" disabled={!!busy}
                                onClick={() => setForm(form?.user.user_id === p.user_id ? null
                                  : { user: p, start: "10:00", end: "18:00", volume: "", location: "" })}>В график</Button>
                        {data.can_fine && !decided && (
                          <Button size="sm" variant="ghost" className="press h-9 rounded-lg text-cancel hover:bg-cancel-soft hover:text-cancel"
                                  disabled={!!busy} onClick={() => setFining(p)}>Оштрафовать</Button>
                        )}
                      </>
                    )}
                    {data.can_remind && (
                      <Button size="sm" variant="ghost" className="press h-9 rounded-lg" disabled={!!busy}
                              onClick={() => remind([p.user_id])}>
                        {busy === `remind-${p.user_id}` && <LoaderCircle className="animate-spin" />} Напомнить
                      </Button>
                    )}
                  </span>
                )}
              </div>
              {form?.user.user_id === p.user_id && (
                <div className="row-in mt-3 grid grid-cols-2 gap-2">
                  <input type="time" aria-label="С" className={cn(field, "h-10 min-w-0 px-3")} value={form.start}
                         onChange={(e) => setForm({ ...form, start: e.target.value })} />
                  <input type="time" aria-label="До" className={cn(field, "h-10 min-w-0 px-3")} value={form.end}
                         onChange={(e) => setForm({ ...form, end: e.target.value })} />
                  <input inputMode="numeric" placeholder="Объём, шт." className={cn(field, "h-10 min-w-0 px-3")} value={form.volume}
                         onChange={(e) => setForm({ ...form, volume: e.target.value.replace(/\D/g, "").slice(0, 5) })} />
                  {points === undefined ? (
                    <div className={cn(field, "h-10 min-w-0 animate-pulse px-3")} aria-hidden />
                  ) : points.length > 0 ? (
                    <select aria-label="Точка" className={cn(field, "h-10 min-w-0 px-3")} value={form.location}
                            onChange={(e) => setForm({ ...form, location: e.target.value })}>
                      <option value="" disabled>Точка</option>
                      {points.map((p) => <option key={p.id} value={p.name}>{p.name}</option>)}
                    </select>
                  ) : (
                    <p className="col-span-2 rounded-xl bg-muted px-3 py-2 text-sm text-muted-foreground">
                      Точки не созданы — добавьте их в «Настройки → Точки», чтобы записать смену.
                    </p>
                  )}
                  <Button className="press col-span-2 h-10 rounded-xl" disabled={!!busy || !form.volume || !form.location.trim()}
                          onClick={() => mark(p, "shift")}>
                    {busy === `shift-${p.user_id}` && <LoaderCircle className="animate-spin" />} Записать
                  </Button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
      <UnmarkedFineDrawer
        open={fining ? { day, userId: fining.user_id, name: fining.name, suggestedUnits: data.suggested_units ?? 3,
          defaultComment: data.default_comment ?? "", unitRate: fining.unit_rate ?? 0 } : null}
        onClose={() => setFining(null)}
        onDone={() => { setFining(null); onDone(); }} />
    </div>
  );
}

function UserPicker({ users, value, onChange }: { users: User[]; value: User | null; onChange: (u: User | null) => void }) {
  const [q, setQ] = useState("");
  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase().replace(/^@/, "");
    if (!s) return users;
    return users.filter((u) => `${u.name ?? ""} ${u.first_name} ${u.last_name} ${u.username ?? ""}`.toLowerCase().includes(s));
  }, [q, users]);

  if (value) {
    return (
      <div className="flex items-center justify-between rounded-2xl bg-muted px-4 py-3">
        <div className="min-w-0">
          <p className="truncate font-semibold">{value.name}</p>
          {value.username && <p className="text-sm text-muted-foreground">@{value.username}</p>}
        </div>
        <button className="text-sm font-semibold" onClick={() => onChange(null)}>Сменить</button>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <div className="relative">
        <Search className="absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
        <input className={cn(field, "pl-11")} placeholder="Имя, фамилия или @username" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <ul className="max-h-60 divide-y overflow-y-auto rounded-2xl border">
        {filtered.map((u) => (
          <li key={u.id}>
            <button className="flex w-full items-center justify-between px-4 py-3 text-left hover:bg-muted/60" onClick={() => onChange(u)}>
              <span className="font-medium">{u.name}</span>
              <span className="text-sm text-muted-foreground">{u.username ? `@${u.username}` : ""}</span>
            </button>
          </li>
        ))}
        {filtered.length === 0 && <li className="px-4 py-3 text-sm text-muted-foreground">Никого не нашли</li>}
      </ul>
    </div>
  );
}

function presets(today: string) {
  const { weekday, y, m } = parseDay(today);
  const monday = addDays(today, -weekday);
  const monthStart = `${y}-${String(m).padStart(2, "0")}-01`;
  const nextMonth = m === 12 ? `${y + 1}-01-01` : `${y}-${String(m + 1).padStart(2, "0")}-01`;
  const prevMonth = m === 1 ? `${y - 1}-12-01` : `${y}-${String(m - 1).padStart(2, "0")}-01`;
  return [
    { label: "Сегодня", from: today, to: today },
    { label: "Эта неделя", from: monday, to: addDays(monday, 6) },
    { label: "Прошлая неделя", from: addDays(monday, -7), to: addDays(monday, -1) },
    { label: "Этот месяц", from: monthStart, to: addDays(nextMonth, -1) },
    { label: "Прошлый месяц", from: prevMonth, to: addDays(monthStart, -1) },
  ];
}

function StatsSection({ version, onEdit }: { version: number; onEdit: EditFn }) {
  const users = useLoad(() => api.admin.users(), [version]);
  const [user, setUser] = useState<User | null>(null);
  const ranges = useMemo(() => presets(moscowToday()), []);
  const [range, setRange] = useState(ranges[1]);
  const stats = useLoad(
    () => (user ? api.admin.stats(user.id, range.from, range.to) : Promise.resolve(null)),
    [user?.id, range.from, range.to, version],
  );
  const t = stats.data?.totals;

  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        {users.data ? <UserPicker users={users.data.items} value={user} onChange={setUser} /> : <Skeleton className="h-12 rounded-2xl" />}
        <div className="flex flex-wrap gap-2">
          {ranges.map((r) => (
            <button key={r.label} onClick={() => setRange(r)}
                    className={cn("press rounded-full px-4 py-2 text-sm font-semibold", range.label === r.label ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {r.label}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1.5">
            <span className="text-sm text-muted-foreground">С</span>
            <DateInput className={field} value={range.from} onChange={(e) => e.target.value && setRange({ label: "", from: e.target.value, to: range.to })} />
          </label>
          <label className="space-y-1.5">
            <span className="text-sm text-muted-foreground">По</span>
            <DateInput className={field} value={range.to} onChange={(e) => e.target.value && setRange({ label: "", from: range.from, to: e.target.value })} />
          </label>
        </div>
      </section>

      <ExportCard from={range.from} to={range.to} user={user} />

      {stats.error && <p className="text-sm text-destructive">{stats.error.message}</p>}
      {user && t && stats.data && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <div className="p-5 md:p-6">
            <p className="text-sm text-muted-foreground">План за период</p>
            <p className="font-display text-3xl font-semibold">{t.active_volume} шт.</p>
            <dl className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 text-[15px] md:grid-cols-4">
              <Fact label="Факт">
                {t.fact_volume} шт.
                {t.fact_missing > 0 && <span className="block text-xs font-normal text-wait">без факта: {t.fact_missing}</span>}
              </Fact>
              <Fact label="Выходов">{t.active_shifts} из {t.shifts}</Fact>
              <Fact label="Заработок, план">{rub(t.expected_pay)}</Fact>
              <Fact label="Заработок, факт">{rub(t.fact_pay)}</Fact>
              <Fact label="Отменено">{t.cancelled_volume} шт.</Fact>
              <Fact label="Штрафы">{rub(t.penalties)}</Fact>
              <Fact label="Не по норме">
                <span className={t.shortfall_shifts ? "text-cancel" : ""}>
                  {t.shortfall_shifts ? `${t.shortfall_shifts} ${plural(t.shortfall_shifts, "смена", "смены", "смен")}, −${t.shortfall_volume} шт.` : "нет"}
                </span>
                {t.shortfall_pending > 0 && <span className="block text-xs font-normal text-wait">ждут решения: {t.shortfall_pending}</span>}
              </Fact>
            </dl>
          </div>
          {stats.data.items.length === 0 ? (
            <p className="border-t px-5 py-4 text-sm text-muted-foreground md:px-6">За этот период записей нет.</p>
          ) : (
            <div className="divide-y border-t">
              {stats.data.items.map((i, idx) => (
                <StatsRow key={i.id} item={i} index={idx}
                          onClick={() => onEdit({ ...i, name: stats.data!.user.name, username: stats.data!.user.username })} />
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function StatsRow({ item, index, onClick }: { item: StatsItem; index: number; onClick: () => void }) {
  const meta = STATUS_META[item.status];
  const { d, weekday } = parseDay(item.date);
  return (
    <button onClick={onClick} style={{ "--i": index } as CSSProperties}
            className="row-in grid w-full grid-cols-[3rem_1fr] gap-4 px-4 py-3.5 text-left hover:bg-muted/60 md:px-5">
      <span className="flex flex-col items-center">
        <span className="text-xs text-muted-foreground">{WEEKDAYS_SHORT[weekday]}</span>
        <span className="font-display text-lg font-semibold">{d}</span>
      </span>
      <span className="min-w-0">
        <span className="flex items-baseline justify-between gap-3">
          <span className={cn("flex items-center gap-2 text-sm font-semibold", meta.text)}>
            <span className={cn("size-2 rounded-full", meta.dot)} />
            {meta.label}
          </span>
          {item.start_time && <span className="text-sm font-semibold tabular">{timeRange(item)}</span>}
        </span>
        {item.shortfall > 0 && item.volume && item.fact_volume != null ? (
          <PlanFactBar className="mt-2.5" plan={item.volume} fact={item.fact_volume} />
        ) : (
          <DayTrack className="mt-2.5" state={item.status} mine={item.start_time ? item : null} others={[]} index={index} />
        )}
        <span className="mt-2 block truncate text-xs text-muted-foreground">
          {[
            item.location && planText(item),
            item.fact_volume != null && `факт ${item.fact_volume} шт.`,
            item.notes.toLowerCase(),
          ]
            .filter(Boolean)
            .join(", ")}
        </span>
      </span>
    </button>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 font-semibold">{children}</dd>
    </div>
  );
}
