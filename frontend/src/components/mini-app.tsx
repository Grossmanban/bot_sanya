"use client";

import { Snow } from "./festive/snow";
import { Garland } from "./festive/garland";

import { useCallback, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { Briefcase, CalendarDays, Crown, ExternalLink, GraduationCap, ShieldCheck, UserRound } from "lucide-react";
import { Toaster } from "@/components/ui/sonner";
import { Skeleton } from "@/components/ui/skeleton";
import { api, isStaff, onAuthLost, ROLE_TITLES, type Me, type User } from "@/lib/api";
import { getThemePref, initData, openTelegramLinkSafe, refreshTheme, setBotUsername, setThemePref, setupWebApp, tapHaptic, type ThemePref } from "@/lib/telegram";
import { ThemeContext } from "@/lib/theme";
import { usePending } from "@/lib/pending";
import { rememberHeader } from "@/lib/header";
import { Wordmark } from "./wordmark";
import { HeaderBanner } from "./header-banner";
import { cn } from "@/lib/utils";
import { AccessScreen, LoadingScreen } from "./access-screens";
import { ApplicationStatus, Registration } from "./register/register";
import { readSession, rememberScroll, scrollTop, useScrollMemory, writeSession } from "@/lib/scroll";
import { takeLink } from "@/lib/link";
import { Pane } from "@/lib/panes";
import { ScheduleScreen } from "./schedule/schedule-screen";
import { ProfileScreen } from "./profile/profile-screen";
import { Avatar } from "./avatar";
import { ThemeButton, ThemeChoice } from "./theme-toggle";
import { ProfileFallback } from "./profile-fallback";
import { StatusEmblem } from "./ladder/emblem";
import { STATUS_META } from "./ladder/shared";

// 10.12: the heavy tabs are loaded when first opened — an employee never downloads the admin panel, and the
// first load of the app stays small. (Before: every tab's code, ~30 sections of the panel included, was in the
// first bundle whoever opened the app.)
const tabLoading = () => <Skeleton className="h-96 rounded-3xl" />;
const AdminScreen = dynamic(() => import("./admin/admin-screen").then((m) => m.AdminScreen), { loading: tabLoading });
const EventsScreen = dynamic(() => import("./events/live").then((m) => m.EventsScreen), { loading: tabLoading });
const WorkScreen = dynamic(() => import("./work/work-screen").then((m) => m.WorkScreen), { loading: tabLoading });
const TrainingScreen = dynamic(() => import("./training/training-screen").then((m) => m.TrainingScreen), { loading: tabLoading });
// 18.12: «Карьера» is loaded when first opened, like the other heavy tabs — after the 16.12 additions (the instructor
// request, the statuses reference) it took the first load past its limit; the status chip in the header opens the tab
const CareerScreen = dynamic(() => import("./ladder/career-screen").then((m) => m.CareerScreen), { loading: tabLoading });

type Tab = "schedule" | "work" | "training" | "events" | "career" | "profile" | "admin";

// ТЗ 28.10 §8 (В24): Работа, График, (Обучение), События, Профиль, Админ — unavailable ones are hidden
// 18.12 (аудит): `short` — the compact label of a crowded bar (5–6 tabs): a row of nameless icons was unreadable
// 25.12 (решение владельца 6): «События» is not in the bar any more — it is opened by the card in «График» and by
// the bot's buttons (the screen is `Tab` "events"); six tabs fit with their full names, `short` stays for a bar
// that grows crowded again
const TABS: { id: Tab; label: string; short: string; icon: typeof CalendarDays }[] = [
  { id: "work", label: "Работа", short: "Работа", icon: Briefcase },
  { id: "schedule", label: "График", short: "График", icon: CalendarDays },
  { id: "training", label: "Обучение", short: "Учёба", icon: GraduationCap },
  { id: "career", label: "Карьера", short: "Карьера", icon: Crown },
  { id: "profile", label: "Профиль", short: "Профиль", icon: UserRound },
  { id: "admin", label: "Админ", short: "Админ", icon: ShieldCheck },
];

// ТЗ 28.10 §8 (В25): the staff tab is named by the role — a trainer is never shown as «Админ»
const STAFF_TAB: Record<User["role"], string> = { owner: "Админ", admin: "Админ", trainer: "Тренер", instructor: "Инструктор",
  employee: "Админ" };
const STAFF_TAB_SHORT: Record<User["role"], string> = { ...STAFF_TAB, instructor: "Инстр." };

// role colours in the header (ТЗ №1): owner, admin, trainer, employee — the colour of the role chip
const ROLE_INK: Record<User["role"], string> = { owner: "var(--st-final)", admin: "var(--primary)", trainer: "var(--st-wait)",
  instructor: "var(--st-wait)", employee: "var(--st-go)" };
// «Администратор» does not fit a chip beside the status one on a phone — the short name, as on the staff tab
const ROLE_SHORT: Record<User["role"], string> = { ...ROLE_TITLES, admin: "Админ" };
/** 10.12: how wide (in rem) the row of chips must be for the status label to show — the role's own chip, the gap
 * and the widest status chip (HUSTLER: 38 px + 48 px of text), rounded up a little. A shorter role keeps the label
 * on a narrower phone; the class names are written out in full so Tailwind sees them. */
const STATUS_LABEL_AT: Record<User["role"], string> = {
  owner: "@min-[10.625rem]:inline", admin: "@min-[9.625rem]:inline", trainer: "@min-[9.625rem]:inline",
  instructor: "@min-[11.5rem]:inline", employee: "@min-[11.125rem]:inline",
};

/** 10.12: the header's two chips — the role and the career status — are of one family: a pill of one height,
 * tinted and outlined with its own colour, the name in small bold caps. */
const CHIP = "flex h-7 min-w-0 items-center gap-1 rounded-full text-[10px] font-bold tracking-wide uppercase";

/** 10.12: the role as a chip of the same family as the status one. Before it was a line of plain text with a dot
 * and looked unfinished beside the status chip (the customer). */
function RoleChip({ role, className }: { role: User["role"]; className?: string }) {
  const ink = ROLE_INK[role];
  return (
    <span className={cn(CHIP, "shrink px-2.5", className)}
          style={{ color: ink, background: `color-mix(in oklab, ${ink} 9%, transparent)`,
                   boxShadow: `inset 0 0 0 1px color-mix(in oklab, ${ink} 33%, transparent)` }}>
      <span className="truncate">{ROLE_SHORT[role]}</span>
    </span>
  );
}

/** ТЗ 28.10 §10: the one button to another bot or Mini App, next to the role; a long title is cut, never wraps,
 * and when the row is full the chips keep their names — the link gives way. */
function GlobalLink({ link, className }: { link: { title: string; url: string }; className?: string }) {
  return (
    <button type="button" onClick={(e) => { e.stopPropagation(); tapHaptic(); openTelegramLinkSafe(link.url); }}
            className={cn("press inline-flex h-7 min-w-0 max-w-full shrink-[50] items-center gap-1 overflow-hidden rounded-full bg-primary px-2.5 text-[11px] font-semibold text-primary-foreground", className)}>
      <span className="min-w-0 truncate">{link.title}</span><ExternalLink className="size-3 shrink-0" />
    </button>
  );
}

/** 08.12: the career status in the top bar — a compact emblem chip that opens the «Карьера» tab.
 * 09.12 (BUG-8): no square brackets and never a second line — the chip keeps one row, and on a narrow screen
 * the label gives way to the emblem alone. 10.12: by the room there really is, not by the screen width — the
 * row of chips is a CSS container; when it is narrower than `labelAt` (the two full chips), the label hides. */
function CareerChip({ status, onClick, labelAt, className }: {
  status?: User["ladder_status"]; onClick: () => void; labelAt: string; className?: string;
}) {
  const s = status ?? "BROKE";
  const m = STATUS_META[s];
  return (
    <button type="button" aria-label={`Статус ${s}`} onClick={() => { tapHaptic(); onClick(); }}
            className={cn(CHIP, "press max-w-full shrink-0 pr-2 pl-1", className)}
            style={{ color: m.fg, background: m.bg, boxShadow: `inset 0 0 0 1px ${m.ring}55` }}>
      <StatusEmblem status={s} size={22} animated={false} />
      <span className={cn("hidden", labelAt)}>{s}</span>
    </button>
  );
}

export function MiniApp() {
  const [scheme, setScheme] = useState<"light" | "dark">("light");
  const [pref, setPrefState] = useState<ThemePref>("auto");
  const setPref = useCallback((p: ThemePref) => {
    setThemePref(p);
    setPrefState(p);
  }, []);
  const [me, setMe] = useState<Me | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  // 18.12 (ТЗ онбординга §8): «Обновить анкету» in the bot's message opens straight into the questionnaire; the link's
  // target is read once for the whole start-up (takeLink() gives it away only the first time)
  const [startLink] = useState(() => takeLink());
  const [editForm, setEditForm] = useState(startLink?.open === "application");
  // 18.12 (ТЗ онбординга §8): «Обновить анкету» — the questionnaire with the saved values, saved into the same
  // application; off again when it is saved (the status screen then says the questionnaire was updated)
  // the open tab survives a reload of the app (Telegram «Обновить страницу»)
  // a button in the bot may open a place: «🏁 Проверить в приложении» → Админ → События (a non-staff falls back below)
  const [shown, setTabState] = useState<Tab>(() => {
    const link = startLink;
    if (link?.open === "events" || link?.open === "duels" || link?.open === "fund" || link?.open === "subscription-delivery") {
      // 10.12: «Проверить в приложении» — Админ → Дуэли too; 11.12: «Пополнение фонда» — Админ → Фонд (its task opens by
      // itself); «Открыть очередь выдачи» — Админ → Подписки → Выдача (its period is highlighted). 25.12: the id is
      // stored as it is — where it lives now (a section, a tab) is decided by the panel's map (lib/admin-nav.ts)
      writeSession("admin-section", link.open);
      writeSession("tab", "admin");
      return "admin";
    }
    if (link?.open === "collections") {
      // 11.12 (этап 3 фонда): «Открыть сбор» — сотруднику в Профиль (владельца useEffect ниже переведёт в Админ → Сборы)
      writeSession("tab", "profile");
      return "profile";
    }
    if (link?.open === "subscriptions") {
      // 11.12 (этап 4 фонда): «Открыть подписку» — Профиль → Мои подписки, the very subscription opens by itself
      writeSession("tab", "profile");
      return "profile";
    }
    if (link?.open === "contacts") {
      // 25.12 (ТЗ «Пешеходы» №16): «Указать новый номер» — straight into Профиль → Контакты для связи
      writeSession("tab", "profile");
      return "profile";
    }
    if (link?.open === "schedule") {
      writeSession("tab", "schedule");
      return "schedule";
    }
    if (link?.open === "event" || link?.open === "duel" || link?.open === "poll") {
      // 10.12: «Смотреть розыгрыш» — the event itself opens in «События»; «Вас вызывают на дуэль» — the duel in its second half
      // 11.12: «📊 Пройти опрос» — the poll opens in the third half of «События»
      writeSession("tab", "events");
      return "events";
    }
    if (link?.open === "career") {
      writeSession("tab", "career");
      return "career";
    }
    return (readSession("tab") as Tab | null) ?? "schedule";
  });
  const setTab = useCallback((t: Tab) => {
    rememberScroll();
    setTabState(t);
    writeSession("tab", t);
  }, []);

  const loadMe = useCallback(async () => {
    try {
      const loaded = await api.me();
      setBotUsername(loaded.bot_username);
      rememberHeader(loaded.header);
      setMe(loaded);
      setFatal(null);
      if (startLink?.open === "collections" && (loaded.user?.is_owner || loaded.capabilities?.includes("finance"))) {
        writeSession("admin-section", "collections");
        writeSession("tab", "admin");
        setTabState("admin");
      }
    } catch (e) {
      setFatal(e instanceof Error ? e.message : "Не удалось загрузить данные");
    }
  }, [startLink]);

  useEffect(() => {
    // the SDK script is loaded synchronously in <head>, so WebApp is ready here
    setPrefState(getThemePref());
    const cleanup = setupWebApp(setScheme);
    if (!initData()) {
      setFatal("outside");
      return cleanup;
    }
    void loadMe();
    return cleanup;
  }, [loadMe]);

  // 09.12: a stale Telegram signature (the app was left open for over a day) — the whole app gives way to the screen
  useEffect(() => {
    onAuthLost(() => setFatal("expired"));
    return () => onAuthLost(null);
  }, []);

  // 19.12: the New Year theme — the `festive` class on <html> repaints every section at once (the palette lives in
  // globals.css); Telegram's own header and background follow the new --background. The settings apply it right
  // after saving (the event below), no need to reopen the app.
  const festive = !!me?.festive_theme;
  useEffect(() => {
    document.documentElement.classList.toggle("festive", festive);
    refreshTheme();
    return () => document.documentElement.classList.remove("festive");
  }, [festive]);
  useEffect(() => {
    // the settings apply the theme and the snow right after saving — a patch of `me`, no need to reopen the app
    const onApplied = (e: Event) => {
      const patch = (e as CustomEvent<Partial<Pick<Me, "festive_theme" | "snow_enabled">>>).detail;
      setMe((m) => (m ? { ...m, ...patch } : m));
    };
    window.addEventListener("vykhod:settings-applied", onApplied);
    return () => window.removeEventListener("vykhod:settings-applied", onApplied);
  }, []);

  // 10.12: a manager opens the panel on nearly every visit — its code is fetched quietly a moment after the
  // app is up, so the first tap on the tab does not show the skeleton
  const staffMember = !!me?.user && isStaff(me.user);
  useEffect(() => {
    if (!staffMember) return;
    const id = window.setTimeout(() => void import("./admin/admin-screen"), 1500);
    return () => window.clearTimeout(id);
  }, [staffMember]);
  // 18.12: «Карьера» is on nearly every visit too (the status chip in the header opens it) — fetched quietly as well
  const careerOn = !!me?.ladder_enabled;
  useEffect(() => {
    if (!careerOn) return;
    const id = window.setTimeout(() => void import("./ladder/career-screen"), 1500);
    return () => window.clearTimeout(id);
  }, [careerOn]);

  // iOS ignores user-scalable=no: block pinch zoom so the app never ends up zoomed in and cut off
  useEffect(() => {
    const stop = (e: Event) => e.preventDefault();
    document.addEventListener("gesturestart", stop);
    return () => document.removeEventListener("gesturestart", stop);
  }, []);

  // each tab keeps its scroll position (the admin tab — per section, in AdminScreen)
  useScrollMemory(`tab:${shown}`, !!me?.user && shown !== "admin");

  const updateUser = useCallback((user: User) => setMe((m) => (m ? { ...m, user } : m)), []);
  // ТЗ 28.10 §14: the sum of open requests on the staff tab (only what this person may decide)
  const pending = usePending(!!me?.user && isStaff(me.user) && me.user.status === "approved");
  const pendingTotal = pending?.total ?? 0;
  // 10.12: counts the second taps on the open staff tab — each is the way back to «Решения» (AdminScreen)
  const [home, setHome] = useState(0);

  let body: React.ReactNode;
  if (fatal === "outside") {
    body = <AccessScreen kind="outside" />;
  } else if (fatal === "expired") {
    body = <AccessScreen kind="expired" />;
  } else if (fatal) {
    body = <AccessScreen kind="error" message={fatal} onRetry={loadMe} />;
  } else if (!me) {
    body = <LoadingScreen />;
  } else if (!me.registered && me.entry !== "ref") {
    // ТЗ 27.10 §5–7: no live invitation — nothing here; an owner's invitation — the request is in the chat
    body = <AccessScreen kind={me.entry === "owner" ? "invited" : me.stale_link ? "stale" : "unregistered"} botUsername={me.bot_username} />;
  } else if (!me.registered || !me.user || (me.user.status === "pending" && !me.application)) {
    // the questionnaire (the customer's module 3): a new person, or one returned to the reserve
    body = <Registration key="new" onSent={loadMe} botUsername={me.bot_username} directions={me.experience_directions} />;
  } else if (me.user.status === "pending" && me.application) {
    body = editForm
      ? <Registration key="edit" edit initial={me.application.form} applicationId={me.application.id}
                      directions={me.experience_directions} botUsername={me.bot_username}
                      onSent={() => { setEditForm(false); loadMe(); }} />
      : <ApplicationStatus application={me.application} onEdit={() => { tapHaptic(); setEditForm(true); }} />;
  } else if (me.user.status !== "approved") {
    // 18.12 (ТЗ онбординга §8): the one who refused the onboarding is told so — the account is whole
    body = <AccessScreen kind={me.application?.reject_side === "candidate" ? "declined" : me.user.status} botUsername={me.bot_username} />;
  } else if (me.user.account_state === "blocked") {
    body = <AccessScreen kind="blocked" message={me.user.state_reason ? `Причина: ${me.user.state_reason}. Обратитесь к администратору.` : undefined} />;
  } else {
    const user = me.user;
    const staff = isStaff(user);
    // the events screen stands in the page while there is an active (or just finished) event for this person — or a
    // duel (10.12), or a poll; it has no tab of its own in the bar (25.12)
    // «Работа» appears with access to at least one product (ТЗ 27.10 §28)
    const liveEvents = (me.events ?? 0) > 0 || (me.duels ?? 0) > 0 || (me.polls ?? 0) > 0;
    const tabs = TABS.filter((t) => (t.id !== "admin" || staff)
      && (t.id !== "career" || !!me.ladder_enabled)
      && (t.id !== "work" || (me.products?.length ?? 0) > 0) && (t.id !== "training" || !!me.training || (me.manuals ?? 0) > 0))
      .map((t) => (t.id === "admin" ? { ...t, label: STAFF_TAB[user.role], short: STAFF_TAB_SHORT[user.role] } : t));
    const working = user.work_status === "working";
    const badge = (id: Tab) => (id === "admin" ? pendingTotal : 0);
    // a remembered tab that is gone now (no events any more, no admin rights) falls back to the schedule
    const tab: Tab = shown === "events" && liveEvents ? "events" : tabs.some((t) => t.id === shown) ? shown : "schedule";
    // while the events are open «График» stays lit in the bar — a tap on it is the way back
    const lit = (id: Tab) => tab === id || (tab === "events" && id === "schedule");
    const screens: Tab[] = liveEvents ? [...tabs.map((t) => t.id), "events"] : tabs.map((t) => t.id);
    const activeIndex = tabs.findIndex((t) => lit(t.id));
    const tight = tabs.length >= 6;
    // 10.12: a second tap on the open tab is the way back to its start — the top of the screen, and in the staff
    // tab «Решения» too (the customer: from a far section there was no short way home). What is filled in on
    // the way — a mailing, a master — is not lost: the tabs and the sections stay in the page (lib/panes).
    const go = (id: Tab) => {
      tapHaptic();
      if (id === tab) {
        scrollTop();
        if (id === "admin") setHome((n) => n + 1);
        return;
      }
      setTab(id);
    };

    body = (
      <div className="lg:grid lg:min-h-dvh lg:grid-cols-[15.5rem_minmax(0,1fr)]">
        {/* iPad landscape / desktop: side rail */}
        <aside className="sticky top-0 hidden h-dvh flex-col border-r bg-card/50 px-5 pt-8 pb-6 lg:flex">
          {me.header_image_url
            ? <HeaderBanner url={me.header_image_url} alt={me.header ?? ""} className="mx-3 w-[calc(100%-24px)]" />
            : <Wordmark className="block px-3 text-2xl" text={me.header} />}
          {me.global_link && <GlobalLink link={me.global_link} className="mx-3 mt-3 max-w-full self-start" />}
          {me.festive_theme && <Garland className="mx-3 mt-4" />}
          <nav className={cn("space-y-1", me.festive_theme ? "mt-6" : "mt-10")}>
            {tabs.map(({ id, label, icon: Icon }) => (
              <button
                key={id}
                onClick={() => go(id)}
                className={cn(
                  "press flex w-full items-center gap-3 rounded-2xl px-3 py-2.5 text-[15px] font-medium",
                  lit(id) ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <Icon className="size-5" strokeWidth={1.9} />
                {label}
                {badge(id) > 0 && (
                  <span className={cn("ml-auto inline-grid min-w-5 place-items-center rounded-full px-1.5 text-[11px] leading-5 tabular",
                    lit(id) ? "bg-white/20" : "bg-cancel text-white")}>{badge(id)}</span>
                )}
              </button>
            ))}
          </nav>
          <p className="mt-auto mb-1.5 px-3 text-xs font-medium text-muted-foreground">Тема: как в Telegram, светлая, тёмная</p>
          <ThemeChoice compact className="mb-3" />
          <button
            onClick={() => go("profile")}
            className="press flex items-center gap-3 rounded-2xl p-3 text-left hover:bg-muted"
          >
            <Avatar user={user} className="size-10 rounded-xl text-sm" />
            <span className="min-w-0">
              <span className="block truncate font-semibold">{user.short_name ?? user.name}</span>
              <span className={cn("flex items-center gap-1.5 text-xs", working ? "text-go" : "text-muted-foreground")}>
                <span className={cn("size-1.5 rounded-full", working ? "bg-go" : "bg-idle")} />
                {user.account_state === "paused" ? "На паузе" : working ? "Работаю" : "Не работаю"}
              </span>
              {me.network && <span className="block truncate text-xs text-muted-foreground">{me.network}</span>}
            </span>
          </button>
          <div className="@container mt-2 flex flex-wrap gap-1.5 px-3">
            <RoleChip role={user.role} />
            {me.ladder_enabled && <CareerChip status={user.ladder_status} onClick={() => go("career")} labelAt={STATUS_LABEL_AT[user.role]} />}
          </div>
        </aside>

        <div className="flex min-h-dvh min-w-0 flex-col">
          {/* phone / iPad portrait: compact top bar under Telegram's controls. 10.12: two even rows — the wordmark
              (or the owner's picture) with the network, and under it one line for the role chip, the status chip,
              the theme and «Работаю». Before, the left block was two lines tall and the right buttons centred
              against it, so the status chip hung lower than «Работаю» (the customer: crooked). The insets are the
              cards' own (px-4). */}
          <header className="pt-safe px-4 pb-3 lg:hidden">
            {(me.header || me.network || me.header_image_url) && (
              <div className="flex items-baseline justify-between gap-3">
                {/* 10.12: the owner's picture stands in for the wordmark; it takes the room the network leaves.
                    19.12: the picture is never cropped — the banner grows to its proportion, capped at 96 px */}
                {me.header_image_url
                  ? <HeaderBanner url={me.header_image_url} alt={me.header ?? ""} className="flex-1 self-center" />
                  : <Wordmark className="block min-w-0 truncate text-xl leading-tight" text={me.header} />}
                {/* the network used to stand after the role; the chips took the row — it has its place here and
                    gives way first when the wordmark is long */}
                {me.network && (
                  <span className={cn("min-w-0 max-w-[45%] truncate text-[11px] font-medium text-muted-foreground",
                                     me.header_image_url ? "self-center" : "shrink-[999]")}>{me.network}</span>
                )}
              </div>
            )}
            <div className="mt-1.5 flex items-center justify-between gap-2">
              {/* the row of chips is a container: the status label shows only when both chips fit whole */}
              <div className="@container flex min-w-0 flex-1 items-center gap-1.5">
                <RoleChip role={user.role} />
                {me.ladder_enabled && <CareerChip status={user.ladder_status} onClick={() => go("career")} labelAt={STATUS_LABEL_AT[user.role]} />}
                {me.global_link && <GlobalLink link={me.global_link} />}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <ThemeButton />
                <button
                  onClick={() => go("profile")}
                  className={cn(
                    "press flex items-center gap-2 rounded-full py-1 pr-1 pl-3 text-xs font-semibold",
                    working ? "bg-go-soft text-go" : "bg-muted text-muted-foreground",
                  )}
                >
                  {user.account_state === "paused" ? "На паузе" : working ? "Работаю" : "Не работаю"}
                  <Avatar user={user} className="size-7 rounded-full text-[11px]" />
                </button>
              </div>
            </div>
            {/* 19.12: the New Year garland hangs under the header while the owner's theme is on */}
            {me.festive_theme && <Garland className="mt-2.5" />}
          </header>

          {/* 09.12/19.12: snow over the screens while the owner's snow switch is on (its own toggle, independent of
              the New Year theme); above the content, under the tab bar and the sheets, and never in the way of a touch */}
          {me.snow_enabled && <Snow />}

          {/* 10.12: every tab opened once stays here — the open one shown, the others hidden (lib/panes) */}
          {/* 18.12 (аудит): pb-40 — the floating nav capsule used to touch the last card's edge at the bottom */}
          <main className="mx-auto w-full max-w-2xl flex-1 px-4 pb-40 md:px-6 lg:max-w-6xl lg:px-10 lg:pt-10 lg:pb-12">
            {screens.map((id) => (
              <Pane key={id} active={id === tab}>
                {id === tab && tab === "schedule" && (
                  <ScheduleScreen user={user} pricing={me.pricing!} onOpenProfile={() => go("profile")} onUserChange={updateUser}
                                  internship={me.internship}
                                  events={{ events: me.events ?? 0, duels: me.duels ?? 0, polls: me.polls ?? 0 }}
                                  onOpenEvents={liveEvents ? () => setTab("events") : undefined} />
                )}
                {/* 25.12: the events screen has no tab of its own — its title and the way back to «График» are drawn by it */}
                {id === tab && tab === "events" && <EventsScreen onBack={() => go("schedule")} />}
                {id === tab && tab === "career" && <CareerScreen />}
                {id === tab && tab === "training" && <TrainingScreen trainer={!!me.training} manuals={me.manuals ?? 0} />}
                {id === tab && tab === "work" && <WorkScreen products={me.products ?? []} working={working} onOpenProfile={() => go("profile")} />}
                {id === tab && tab === "profile" && <ProfileScreen user={user} pricing={me.pricing!} onUserChange={updateUser} botUsername={me.bot_username} openContacts={startLink?.open === "contacts"} />}
                {id === tab && tab === "admin" && staff && (
                  <AdminScreen me={user} caps={me.capabilities ?? []} network={me.network} manageable={me.manageable_products ?? []}
                               productsEnabled={!!me.products_enabled} home={home} tabLabel={STAFF_TAB[user.role]} />
                )}
              </Pane>
            ))}
          </main>
        </div>

        {/* bottom bar with a sliding selection */}
        <nav className="pb-safe fixed inset-x-0 bottom-0 z-40 px-4 lg:hidden">
          <div className="relative mx-auto flex max-w-md rounded-[1.6rem] border bg-card/80 p-1.5 shadow-lift-strong backdrop-blur-xl backdrop-saturate-150">
            <span
              aria-hidden
              className="absolute inset-y-1.5 left-1.5 rounded-[1.2rem] bg-primary transition-transform duration-300 ease-[cubic-bezier(.2,.8,.2,1)]"
              style={{ width: `calc((100% - 0.75rem) / ${tabs.length})`, transform: `translateX(${Math.max(activeIndex, 0) * 100}%)` }}
            />
            {tabs.map(({ id, label, short, icon: Icon }) => (
              <button
                key={id}
                onClick={() => go(id)}
                aria-label={label}
                className={cn(
                  "relative z-10 flex min-w-0 flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[11px] font-semibold transition-colors duration-300",
                  lit(id) ? "text-primary-foreground" : "text-muted-foreground",
                )}
              >
                <span className="relative">
                  <Icon className="size-[22px]" strokeWidth={lit(id) ? 2.1 : 1.8} />
                  {badge(id) > 0 && (
                    /* 18.12 (аудит): in a tight bar the badge sits inside the tab's own left edge — at 360 px
                       «78» on «Админ» used to overlap the neighbouring «Профиль» */
                    <span className={cn("absolute -top-1.5 inline-grid h-4 min-w-4 place-items-center rounded-full bg-cancel px-1 text-[10px] leading-4 font-bold text-white tabular",
                                        tight ? "-left-2" : "left-3.5")}>
                      {badge(id) > 99 ? "99+" : badge(id)}
                    </span>
                  )}
                </span>
                {/* 18.12 (аудит): every tab keeps a label — a row of 5–6 nameless icons was unreadable;
                    in a tight bar the labels are compact (9.5 px, short names) so they fit 360 px */}
                <span className={cn("max-w-full truncate px-0.5 leading-tight", tight && "text-[9.5px]")}>{tight ? short : label}</span>
              </button>
            ))}
          </div>
        </nav>
      </div>
    );
  }

  return (
    <ThemeContext.Provider value={{ pref, scheme, setPref }}>
      <div className="min-h-dvh">
        {body}
        <ProfileFallback />
        {/* phones (≤600px) use mobileOffset, not offset: both must clear the notch and Telegram's buttons */}
        <Toaster position="top-center" theme={scheme} offset={{ top: "calc(var(--safe-top) + 8px)" }}
                 mobileOffset={{ top: "calc(var(--safe-top) + 8px)", left: "16px", right: "16px" }} />
      </div>
    </ThemeContext.Provider>
  );
}
