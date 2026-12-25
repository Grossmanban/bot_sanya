"use client";

import { DateInput } from "@/components/ui/date-input";

import { Fragment, useEffect, useMemo, useState } from "react";
import { AlertTriangle, CalendarPlus, CalendarX, Check, ChevronDown, Eye, EyeOff, GraduationCap, LoaderCircle, MessageCircle, Minus, MoreHorizontal, Play, Plus, RotateCcw, Search, Send, ShieldCheck, Star, Timer, UserCog, UserX, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { Switch } from "@/components/ui/switch";
import { ApiError, api, type Application, type Placement, type PlacementNetwork, type Role, type StageProgress, type TrainingDay, type TrainingRequest, type User } from "@/lib/api";
import { useCan } from "@/lib/caps";
import { ddmm, plural } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { usePaneActive } from "@/lib/panes";
import { openProfile } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { readSession, writeSession } from "@/lib/scroll";
import { FilterChips } from "@/components/ui/filter-chips";
import { SegmentTabs } from "@/components/ui/segment-tabs";
import { AgreementMark, AttemptsHistory, CancelCounter, CancelWarning, ContactTimer, LoadLine, PriorityBadge, ReasonForm, RefreshBadge, StageBadge, Submitted,
  TrainingLine, WaitingBadge, agreedCard, mskShort, overLoad, requestLines, useLoadOn } from "../training/shared";
import { byRating, byWaited, CandidateFilterRows, filtersOn, fits, noFilters, whyRating, type CandidateFilters } from "../training/candidate-filters";
import { InvitationsLine, WavesPanel } from "./waves-panel";

/** 25.12 (ТЗ «Меньше кнопок», решение владельца 8): the section's four tabs — the questionnaires (the stages
 * are the switch inside), the invitations, the trainers of a date and the actualisation. Before — eight in one
 * strip: the stages and the tools side by side. The bar is the panel's (`tab` / `onTab`). */
export type OnboardingTab = "forms" | "waves" | "day" | "refresh" | "archived";
/** The stage of a questionnaire — the switch inside «Анкеты». */
type Tab = "new" | "scheduled" | "internship" | "done" | "rejected";
const TABS: { id: Tab; label: string }[] = [
  { id: "new", label: "Ожидают рассмотрения" },
  { id: "scheduled", label: "На обучении" },
  { id: "internship", label: "Стажировка" },
  { id: "done", label: "Завершённые" },
  { id: "rejected", label: "Отклонённые" },
];
const TOP: { id: OnboardingTab; label: string }[] = [
  { id: "forms", label: "Анкеты" },
  // 18.12 (ТЗ онбординга §5): the invitations on a date; the pill counts those who said «могу» and are not chosen yet
  { id: "waves", label: "Приглашения" },
  // 18.12 (ТЗ онбординга §4): who is ready to teach on the date and how loaded they are
  { id: "day", label: "Обучающие" },
  // 18.12 (ТЗ онбординга §8–9): the request to actualize old questionnaires; the pill counts those past the time limit
  { id: "refresh", label: "Актуализация" },
  // 25.12 (ТЗ «Пешеходы» №3): the archive instead of deletion — with the reasons kept and «Вернуть»
  { id: "archived", label: "Архив" },
];
const DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"];
const field = "h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";
type Trainer = { id: number; name: string; username: string | null; role?: Role };
type Sort = "new" | "rating" | "age" | "skill" | "days" | "wait";
type Dir = "desc" | "asc";

/** The questionnaire's moment — newer first; the id keeps the order stable. */
const byNewest = (a: Application, b: Application) => (b.created_at ?? "").localeCompare(a.created_at ?? "") || b.id - a.id;

/** ТЗ 30.10 §6: «Количество дней в неделю» from the questionnaire; no value — always at the end. */
const byDays = (dir: Dir) => (a: Application, b: Application) => {
  const x = a.min_days || null;
  const y = b.min_days || null;
  if (x === null || y === null) return x === y ? 0 : x === null ? 1 : -1;
  return dir === "desc" ? y - x : x - y;
};

/** «Онбординг» (the customer's module 3): candidates from the questionnaire → training → internship → bonuses. */
export function OnboardingSection({ me, tab: top, onTab }: { me: User; tab: OnboardingTab; onTab: (t: OnboardingTab) => void }) {
  const canAssign = useCan("training_assign");
  const canConfirm = useCan("training_confirm");
  const canFull = useCan("registrations");
  // 25.12: the stage inside «Анкеты» — kept for the session
  const [tab, setTab] = useState<Tab>(() => {
    const s = readSession("onboarding-stage");
    return TABS.some((t) => t.id === s) ? (s as Tab) : "new";
  });
  const pickStage = (t: Tab) => { setTab(t); writeSession("onboarding-stage", t); };
  // «Актуализация», «Обучающие», «Приглашения» and «Архив» have their own requests; the tab's data still carries the pills and the trainers
  const { data, reload } = useLoad(() => api.admin.onboarding(top === "forms" ? tab : top === "archived" ? "archived" : "new"), [tab, top]);
  const [age, setAge] = useState<[string, string]>(["", ""]);
  const [skill, setSkill] = useState<[number, number]>([1, 10]);
  const [days, setDays] = useState<number[]>([]);
  const [metro, setMetro] = useState("");
  const [minDays, setMinDays] = useState("");
  // 19.11: search by the person's name (or @username) — the first thing to reach for on a long list
  const [q, setQ] = useState("");
  // 19.11: quick chips — «конкретный вид людей»: the ⭐ ones, or without cancelled trainings and no-shows
  const [prioOnly, setPrioOnly] = useState(false);
  const [respOnly, setRespOnly] = useState(false);
  // 18.12 (ТЗ онбординга §6): the questionnaire's filters the rating's parts suggest — experience, people, sales, days, waiting
  const [cf, setCf] = useState<CandidateFilters>(noFilters);
  const [sort, setSort] = useState<Sort>("new");
  const [dir, setDir] = useState<Dir>("desc");
  // ТЗ 30.10 §4: the order follows the confirmations made elsewhere (the bot, the trainer) without a manual reload
  // (10.12: only while the section is the open screen — kept in the page, it asks nothing)
  const active = usePaneActive();
  useEffect(() => {
    const id = window.setInterval(() => {
      if (active && document.visibilityState === "visible") void reload();
    }, 30_000);
    return () => window.clearInterval(id);
  }, [reload, active]);

  const items = useMemo(() => {
    const metroQ = metro.trim().toLowerCase();
    const qQ = q.trim().toLowerCase();
    const list = (data?.items ?? []).filter((a) =>
      (!qQ || a.full_name.toLowerCase().includes(qQ) || `@${a.username ?? ""}`.includes(qQ))
      && (!age[0] || a.age >= Number(age[0])) && (!age[1] || a.age <= Number(age[1]))
      && a.communication >= skill[0] && a.communication <= skill[1]
      && days.every((d) => a.training_days.includes(d))
      && (!metroQ || a.metro.toLowerCase().includes(metroQ))
      && (!minDays || a.min_days >= Number(minDays))
      && (!prioOnly || a.priority) && (!respOnly || !(a.cancel_count ?? 0)) && fits(a, cf));
    const chosen = sort === "age" ? (a: Application, b: Application) => a.age - b.age
      : sort === "skill" ? (a: Application, b: Application) => b.communication - a.communication
      // 18.12 (ТЗ онбординга §6): by the rating — an equal one, who has waited longer
      : sort === "rating" ? byRating
      // «кто дольше ждёт» — by the server's hours since the questionnaire (those out of the onboarding — 0, they go last)
      : sort === "wait" ? byWaited
      : sort === "days" ? byDays(dir) : () => 0;
    // «На обучении» (§4): both confirmed first, then the rest by their progress; inside — the chosen sort, then the questionnaire
    const agreement = (a: Application) => (tab === "scheduled" ? a.agreement_rank ?? 9 : 0);
    // 19.11: the priority questionnaires (⭐) come right after the agreement (§4) — before the chosen sort, on every tab
    const prio = (a: Application) => Number(!!a.priority);
    return list.sort((a, b) => agreement(a) - agreement(b) || prio(b) - prio(a) || chosen(a, b) || byNewest(a, b));
  }, [data, age, skill, days, metro, minDays, prioOnly, respOnly, cf, q, sort, dir, tab]);
  const filtered = !!(age[0] || age[1]) || skill[0] > 1 || skill[1] < 10 || days.length > 0
    || !!metro.trim() || !!minDays || prioOnly || respOnly || filtersOn(cf) || !!q.trim();
  // the chip counts the ⭐ ones in the current tab (before the other filters)
  const prioCount = (data?.items ?? []).filter((a) => a.priority).length;
  // 19.11: hidden finished cards sit under «Скрытые» below the list — out of sight until brought back
  const shown = tab === "done" ? items.filter((a) => !a.hidden) : items;
  const hiddenItems = tab === "done" ? items.filter((a) => a.hidden) : [];
  // 18.11: in all the pickers the owners and the trainers/instructors come first (the inviter tops it on the card)
  const trainersSorted = useMemo(() => sortedTrainers(data?.trainers ?? []), [data]);

  // 25.12: the section's bar is the panel's (four tabs); the stages of «Анкеты» are the light switch under it.
  // The pill of «Анкеты» counts only the new questionnaires (19.11) — as the section's chip does.
  const counts = data?.counts as Record<string, number> | undefined;
  const tabs = (
    <>
      <SegmentTabs tabs={TOP.map((t) => ({ id: t.id, label: t.label, n: t.id === "forms" ? (counts?.new ?? 0) : (counts?.[t.id] ?? 0) }))}
                   active={top} onPick={onTab} />
      {top === "forms" && (
        <FilterChips chips={TABS.map((t) => ({ id: t.id, label: t.label, n: counts?.[t.id] ?? 0 }))} active={tab} onPick={pickStage} />
      )}
    </>
  );
  // 18.12 (ТЗ онбординга §8–9): «Актуализация» — its own screen under the same tabs
  if (top === "refresh") {
    return <div className="space-y-4">{tabs}<RefreshPanel onDone={reload} canSend={canFull} /></div>;
  }
  if (top === "archived") {
    return <div className="space-y-4">{tabs}<ArchivePanel canFull={canFull} onChanged={reload} /></div>;
  }
  if (top === "day") {
    return <div className="space-y-4">{tabs}<TrainingDayPanel canAssign={canAssign} /></div>;
  }
  if (top === "waves") {
    return <div className="space-y-4">{tabs}<WavesPanel onDone={reload} /></div>;
  }

  return (
    <div className="space-y-4">
      {tabs}

      {/* 19.11: quick kind-of-person chips, always in sight; combined with the filters below */}
      <div className="flex flex-wrap items-center gap-1.5">
        <label className="relative min-w-full flex-1 sm:min-w-0">
          <Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <input aria-label="Поиск по имени" placeholder="Поиск по имени или @username" value={q}
                 onChange={(e) => setQ(e.target.value.slice(0, 40))}
                 className={cn(field, "pl-9 pr-8")} />
          {q && (
            <button type="button" aria-label="Очистить поиск" onClick={() => setQ("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-1 text-muted-foreground hover:text-foreground">
              <RotateCcw className="size-3.5" />
            </button>
          )}
        </label>
        <button type="button" aria-pressed={prioOnly} onClick={() => setPrioOnly(!prioOnly)}
                title="Только приоритетные анкеты — обучение в первую очередь"
                className={cn("press inline-flex h-9 items-center gap-1.5 rounded-xl px-3.5 text-sm font-semibold", prioOnly ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
          <Star className={cn("size-4", prioOnly && "fill-current")} /> Приоритетные
          {prioCount > 0 && (
            <span className={cn("rounded-full px-1.5 text-xs tabular", prioOnly ? "bg-white/20" : "bg-card")}>{prioCount}</span>
          )}
        </button>
        <button type="button" aria-pressed={respOnly} onClick={() => setRespOnly(!respOnly)}
                title="Без отмен обучения и неявок — кто уже показал ответственность"
                className={cn("press inline-flex h-9 items-center gap-1.5 rounded-xl px-3.5 text-sm font-semibold", respOnly ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
          <ShieldCheck className="size-4" /> Ответственные
        </button>
      </div>

      <details className="group rounded-3xl bg-card p-5 shadow-lift md:p-6" open={filtered || undefined}>
        <summary className="cursor-pointer font-semibold">Фильтры и сортировка{filtered ? " · включены" : ""}</summary>
        <div className="mt-4 space-y-4 text-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-24 text-muted-foreground">Возраст</span>
            <input inputMode="numeric" aria-label="Возраст от" placeholder="от" className={cn(field, "h-10 w-20")} value={age[0]}
                   onChange={(e) => setAge([e.target.value.replace(/\D/g, "").slice(0, 2), age[1]])} />
            <input inputMode="numeric" aria-label="Возраст до" placeholder="до" className={cn(field, "h-10 w-20")} value={age[1]}
                   onChange={(e) => setAge([age[0], e.target.value.replace(/\D/g, "").slice(0, 2)])} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-24 text-muted-foreground">Навыки</span>
            <select aria-label="Навыки от" className={cn(field, "h-10 w-20")} value={skill[0]} onChange={(e) => setSkill([Number(e.target.value), skill[1]])}>
              {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
            <span className="text-muted-foreground">—</span>
            <select aria-label="Навыки до" className={cn(field, "h-10 w-20")} value={skill[1]} onChange={(e) => setSkill([skill[0], Number(e.target.value)])}>
              {Array.from({ length: 10 }, (_, i) => i + 1).map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-24 text-muted-foreground">Метро</span>
            <input aria-label="Метро содержит" placeholder="станция" className={cn(field, "h-10 w-40")} value={metro}
                   onChange={(e) => setMetro(e.target.value.slice(0, 30))} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-24 text-muted-foreground">Дней в неделю</span>
            <input inputMode="numeric" aria-label="Дней в неделю не меньше" placeholder="от" className={cn(field, "h-10 w-20")} value={minDays}
                   onChange={(e) => setMinDays(e.target.value.replace(/\D/g, "").slice(0, 1))} />
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="w-24 text-muted-foreground">Свободен в</span>
            {DAYS.map((d, i) => (
              <button key={d} onClick={() => setDays(days.includes(i) ? days.filter((x) => x !== i) : [...days, i])}
                      className={cn("press h-9 w-10 rounded-xl text-sm font-semibold", days.includes(i) ? "bg-primary text-primary-foreground" : "bg-muted")}>
                {d}
              </button>
            ))}
          </div>
          {/* 18.12 (ТЗ онбординга §6): the questionnaire's filters; «опыт в продажах» — while the category is in the list */}
          <CandidateFilterRows f={cf} set={setCf} sales={data?.sales ?? false} />
          <div className="flex flex-wrap items-center gap-2">
            <span className="w-24 text-muted-foreground">Сортировка</span>
            <select aria-label="Сортировка" className={cn(field, "h-10 w-auto min-w-0 max-w-full")} value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
              <option value="new">сначала новые</option>
              <option value="rating">по рейтингу</option>
              <option value="wait">кто дольше ждёт</option>
              <option value="age">по возрасту</option>
              <option value="skill">по навыкам</option>
              <option value="days">количество дней в неделю</option>
            </select>
            {sort === "days" && (
              <div className="flex rounded-xl bg-muted p-0.5" role="group" aria-label="Направление сортировки">
                {([["desc", "по убыванию"], ["asc", "по возрастанию"]] as const).map(([d, label]) => (
                  <button key={d} type="button" onClick={() => setDir(d)} aria-pressed={dir === d}
                          className={cn("press h-9 rounded-lg px-3 text-sm font-semibold whitespace-nowrap", dir === d ? "bg-card shadow-lift" : "text-muted-foreground")}>
                    {label}
                  </button>
                ))}
              </div>
            )}
            {filtered && (
              <Button variant="ghost" size="sm" className="rounded-lg" onClick={() => { setAge(["", ""]); setSkill([1, 10]); setDays([]); setMetro(""); setMinDays(""); setPrioOnly(false); setRespOnly(false); setCf(noFilters); setQ(""); }}>
                Сбросить
              </Button>
            )}
          </div>
        </div>
      </details>

      {data && data.requests.length > 0 && (
        <Requests items={data.requests} trainers={trainersSorted} points={data.points} canDecide={canConfirm} onDone={reload} />
      )}

      {!data ? <Skeleton className="h-48 rounded-3xl" /> : (
        <>
          {shown.length === 0 ? (
            <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
              {q.trim() ? `Никого не нашлось по «${q.trim()}».` : filtered ? "Под фильтры никто не подходит." : "Здесь пока пусто."}
            </p>
          ) : (
            <ul className="space-y-3">
              {tab === "scheduled" && shown.some((a) => a.agreement === "agreed") && (
                <li className="px-1 text-xs text-muted-foreground">Сверху — кандидаты, у которых дату и время подтвердили и кандидат, и тренер.</li>
              )}
              {sort === "rating" && (
                <li className="px-1 text-xs text-muted-foreground">
                  Сверху — приоритетные анкеты, дальше по рейтингу: опыт работы, общение, удобные дни и время ожидания.
                </li>
              )}
              {shown.map((a) => (
                <Candidate key={a.id} a={a} me={me} trainers={trainersSorted} points={data.points} networks={data.networks}
                           canAssign={canAssign} canConfirm={canConfirm} canFull={canFull} onDone={reload} />
              ))}
            </ul>
          )}
          {hiddenItems.length > 0 && (
            <details className="rounded-3xl bg-card shadow-lift">
              <summary className="flex cursor-pointer items-center gap-2 px-5 py-4 font-semibold text-muted-foreground md:px-6">
                Скрытые
                <span className="rounded-full bg-muted px-2 text-xs tabular">{hiddenItems.length}</span>
              </summary>
              <ul className="space-y-3 border-t p-4 md:p-5">
                {hiddenItems.map((a) => (
                  <Candidate key={a.id} a={a} me={me} trainers={trainersSorted} points={data.points} networks={data.networks}
                             canAssign={canAssign} canConfirm={canConfirm} canFull={canFull} onDone={reload} />
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </div>
  );
}

type Panel = "trainer" | "training" | "reject" | "contact" | "stage" | "cancel" | "access" | "history" | "archive" | null;

/** The statuses of the «Актуализация» chips (25.12, хотфикс по слову владельца): a chip filters the list below. */
type RefreshFilter = "pending" | "overdue" | "undelivered" | "done" | "declined";
const REFRESH_TITLES: Record<RefreshFilter, string> = {
  pending: "Ждут ответа", overdue: "Просрочено", undelivered: "Не доставлено", done: "Обновили", declined: "Отказались",
};
const REFRESH_FILTERS: Record<RefreshFilter, (a: Application) => boolean> = {
  pending: (a) => a.refresh?.state === "pending",
  overdue: (a) => a.refresh?.state === "overdue",
  undelivered: (a) => a.refresh?.delivered === 0 && (a.refresh.state === "pending" || a.refresh.state === "overdue"),
  done: (a) => a.refresh?.state === "done",
  declined: (a) => a.refresh?.state === "declined",
};

/** 18.12 (ТЗ онбординга §8–9): «Актуализация» — old questionnaires without the experience block. The request to
 * update goes to everyone who can still be asked, or to the chosen ones; under it — how each sent one stands:
 * when it went and how long ago, the reminder, «Просрочено», and the answer (updated / refused). */
function RefreshPanel({ onDone, canSend }: { onDone: () => void; canSend: boolean }) {
  const { data, reload } = useLoad(() => api.admin.onboardingRefresh(), []);
  const { busy, run } = useAction();
  // 25.12 (хотфикс по слову владельца): the status chips filter the list, like the chips of a wave; null — everything
  const [filter, setFilter] = useState<RefreshFilter | null>(null);
  const active = usePaneActive();
  useEffect(() => {
    const id = window.setInterval(() => {
      if (active && document.visibilityState === "visible") void reload();
    }, 30_000);
    return () => window.clearInterval(id);
  }, [reload, active]);
  const send = async (ids: number[] | null) => {
    try {
      const n = ids ? ids.length : (data?.counts.pool ?? 0);
      if (await run("send", (k) => api.admin.sendRefresh(ids, k), `Просьба обновить анкету отправлена: ${n}`)) {
        reload();
        onDone();
      }
    } catch {
      /* toast shown */
    }
  };
  /** «Напомнить всем просрочившим» — one request; each of them waits for the answer again (the timer starts afresh). */
  const remindOverdue = async () => {
    try {
      const res = await run("remind-overdue", (k) => api.admin.refreshRemindOverdue(k));
      if (!res) return;
      toast.success(res.sent === 1 ? "Напоминание отправлено" : `Напоминание отправлено: ${res.sent}`);
      reload();
      onDone();
    } catch {
      /* toast shown */
    }
  };
  if (!data) return <Skeleton className="h-48 rounded-3xl" />;
  const c = data.counts;
  const asked = data.items.filter((a) => a.refresh);
  // a person can be both overdue and undivered — each chip shows them from its own side
  const shown = asked.filter((a) => !filter || REFRESH_FILTERS[filter](a));
  const waiting = shown.filter((a) => a.refresh?.state === "pending" || a.refresh?.state === "overdue");
  const answered = shown.filter((a) => a.refresh?.state === "done" || a.refresh?.state === "declined");
  const pick = (f: RefreshFilter) => setFilter(filter === f ? null : f);
  const chip = "press min-h-7 rounded-full px-2.5 py-1 text-xs font-semibold";
  const picked = (f: RefreshFilter) => cn(chip, filter === f && "ring-2 ring-primary");
  return (
    <div className="space-y-3">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Анкеты без опыта работы</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Кандидаты заполнили анкету до того, как в ней появился раздел «Предыдущий опыт работы». Просьба обновить приходит
          в бот с кнопками «Обновить анкету» и «Отказаться»; прежние ответы уже подставлены.
        </p>
        {canSend ? (
          <div className="mt-3 flex flex-wrap gap-2">
            <Button className="h-11 rounded-xl" disabled={!!busy || c.pool === 0} onClick={() => send(null)}>
              {busy === "send" ? <LoaderCircle className="animate-spin" /> : <Send />} Разослать всем · {c.pool}
            </Button>
            {/* 25.12 (хотфикс по слову владельца): просрочившим — одним нажатием, а не по одному */}
            {c.overdue > 0 && (
              <Button variant="secondary" className="h-11 rounded-xl" disabled={!!busy} onClick={remindOverdue}>
                {busy === "remind-overdue" ? <LoaderCircle className="animate-spin" /> : <Timer />} Напомнить просрочившим · {c.overdue}
              </Button>
            )}
          </div>
        ) : (
          <p className="mt-3 text-xs text-muted-foreground">
            Отправлять просьбы обновить анкету могут те, у кого есть полный «Онбординг».
          </p>
        )}
        <div className="mt-3 flex flex-wrap gap-1.5">
          <button type="button" aria-pressed={filter === "pending"} onClick={() => pick("pending")}
                  className={cn(picked("pending"), "bg-wait-soft text-wait")}>Ждут ответа · {c.pending}</button>
          <button type="button" aria-pressed={filter === "overdue"} onClick={() => pick("overdue")}
                  className={cn(picked("overdue"), c.overdue ? "bg-cancel-soft text-cancel" : "bg-muted text-muted-foreground")}>
            Просрочено · {c.overdue}
          </button>
          {/* 25.12 (ТЗ «Пешеходы» №3): Telegram не сообщил о доставке — показываем ровно «Не доставлено» */}
          <button type="button" aria-pressed={filter === "undelivered"} onClick={() => pick("undelivered")}
                  className={cn(picked("undelivered"), c.undelivered ? "bg-cancel-soft text-cancel" : "bg-muted text-muted-foreground")}>
            Не доставлено · {c.undelivered}
          </button>
          <button type="button" aria-pressed={filter === "done"} onClick={() => pick("done")}
                  className={cn(picked("done"), "bg-go-soft text-go")}>Обновили · {c.done}</button>
          <button type="button" aria-pressed={filter === "declined"} onClick={() => pick("declined")}
                  className={cn(picked("declined"), "bg-muted text-muted-foreground")}>Отказались · {c.declined}</button>
          {filter && (
            <button type="button" onClick={() => setFilter(null)}
                    className={cn(chip, "text-muted-foreground underline underline-offset-2")}>Показать всех</button>
          )}
        </div>
        {canSend && c.undelivered > 0 && (
          <div className="mt-3 flex flex-col gap-2 rounded-2xl bg-cancel-soft px-4 py-3 text-sm text-cancel sm:flex-row sm:items-center sm:gap-3">
            <AlertTriangle className="size-4 shrink-0" />
            <span className="min-w-0 flex-1">
              Бот не смог написать {c.undelivered} {plural(c.undelivered, "кандидату", "кандидатам", "кандидатам")} — возможно,
              они заблокировали бота. Таймер ответа не сбрасывается.
            </span>
            <Button size="sm" className="h-9 w-full shrink-0 rounded-xl whitespace-nowrap sm:w-auto"
                    disabled={!!busy}
                    onClick={async () => {
                      try {
                        if (await run("resend", (k) => api.admin.resendRefresh(k), "Просьба отправлена ещё раз")) {
                          reload(); onDone();
                        }
                      } catch { /* toast shown */ }
                    }}>
              {busy === "resend" ? <LoaderCircle className="animate-spin" /> : <RotateCcw />} Повторить недоставленным
            </Button>
          </div>
        )}
        {c.pool > 0 && (
          <ul className="mt-4 space-y-3 border-t pt-4">
            {data.pool.map((a) => (
              <li key={a.id} className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <button type="button" className="block max-w-full truncate text-left font-semibold underline-offset-2 hover:underline"
                          onClick={() => openProfile(a.username, a.telegram_id, a.full_name)}>{a.full_name}</button>
                  <p className="text-xs text-muted-foreground">
                    {a.age} {plural(a.age, "год", "года", "лет")} · м. {a.metro} · анкета от {ddmm(a.created_at.slice(0, 10))}
                  </p>
                </div>
                {canSend && (
                  <Button size="sm" variant="secondary" className="h-9 shrink-0 rounded-xl" disabled={!!busy}
                          onClick={() => send([a.id])}>Отправить</Button>
                )}
              </li>
            ))}
          </ul>
        )}
        {c.pool === 0 && asked.length === 0 && (
          <p className="mt-3 text-sm text-muted-foreground">У всех активных кандидатов опыт работы заполнен — рассылать некому.</p>
        )}
      </section>
      {filter && shown.length === 0 && (
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h3 className="font-semibold">{REFRESH_TITLES[filter]} · 0</h3>
          <p className="mt-2 text-sm text-muted-foreground">В этом статусе сейчас никого нет.</p>
        </section>
      )}
      {waiting.length > 0 && (
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h3 className="font-semibold">{filter ? REFRESH_TITLES[filter] : "Ждут ответа"} · {waiting.length}</h3>
          <ul className="mt-3 space-y-2">
            {waiting.map((a) => <RefreshRow key={a.id} a={a} canRemind={canSend} onReminded={() => { reload(); onDone(); }} />)}
          </ul>
        </section>
      )}
      {answered.length > 0 && (
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h3 className="font-semibold">{filter ? REFRESH_TITLES[filter] : "Ответили"} · {answered.length}</h3>
          <ul className="mt-3 space-y-2">
            {answered.map((a) => <RefreshRow key={a.id} a={a} canRemind={canSend} onReminded={() => { reload(); onDone(); }} />)}
          </ul>
        </section>
      )}
    </div>
  );
}

/** 25.12 (ТЗ «Пешеходы» №3, решение §23 п. 6): «Архив» — the stale questionnaires, out of every list, with who and
 * why kept; «Вернуть из архива» puts the card back to its own tab. Nothing is deleted, the story stays. */
function ArchivePanel({ canFull, onChanged }: { canFull: boolean; onChanged: () => void }) {
  const { data, reload } = useLoad(() => api.admin.onboarding("archived"), []);
  const { busy, run } = useAction();
  const [open, setOpen] = useState<number | null>(null);
  const restore = async (a: Application) => {
    try {
      if (await run(`restore-${a.id}`, (k) => api.admin.restoreApplication(a.id, k),
        "Анкета возвращена из архива — она снова в своём списке")) {
        reload();
        onChanged();
      }
    } catch {
      /* toast shown */
    }
  };
  if (!data) return <Skeleton className="h-48 rounded-3xl" />;
  const items = data.items;
  const label = { new: "Ждал рассмотрения", scheduled: "Обучение", internship: "Стажировка", done: "Завершён",
    rejected: "Отклонён", returned: "В резерве" } as const;
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Архив анкет · {items.length}</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Вместо удаления — архив: история, обучение и выплаты остаются целыми. Вернуть можно в любой момент.
      </p>
      {items.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">Архив пуст.</p>
      ) : (
        <ul className="mt-4 space-y-2">
          {items.map((a) => (
            <li key={a.id} className="rounded-2xl bg-muted/50 px-4 py-3">
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <button type="button" className="min-w-0 truncate text-left font-semibold underline-offset-2 hover:underline"
                        onClick={() => setOpen(open === a.id ? null : a.id)}>{a.full_name}</button>
                <div className="flex shrink-0 items-center gap-2">
                  <span className="rounded-full bg-muted px-2.5 py-1 text-xs font-semibold text-muted-foreground">
                    {label[a.status] ?? a.status}
                  </span>
                  {canFull && (
                    <Button size="sm" variant="secondary" className="h-9 rounded-xl" disabled={!!busy}
                            onClick={() => restore(a)}>Вернуть из архива</Button>
                  )}
                </div>
              </div>
              <p className="mt-0.5 text-xs text-muted-foreground">
                В архиве с {a.archived_at ? mskShort(a.archived_at) : "—"} · причина: {a.archive_reason ?? "—"}
              </p>
              {open === a.id && <div className="mt-3 border-t pt-3"><CandidateHistory id={a.id} /></div>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/** 18.12 (ТЗ онбординга §4): «Обучающие» — who is ready to teach on the date and how many candidates each one is
 * recommended (1 by default); under it — who is already assigned on the date. The load is the training already
 * assigned: past the recommended number the assignment warns («Всё равно назначить»), it never blocks. */
function TrainingDayPanel({ canAssign }: { canAssign: boolean }) {
  const [day, setDay] = useState(moscowToday());
  const { data, reload } = useLoad(() => api.trainingDay(day), [day]);
  const { busy, run } = useAction();
  // every switch saves the whole list of the date at once — the named ones are the ready ones
  const save = async (list: { id: number; recommended: number }[]) => {
    try {
      if (await run("day", (k) => api.admin.setTrainingDay(day, list, k))) reload();
    } catch {
      /* toast shown */
    }
  };
  const ready = (data?.trainers ?? []).filter((t) => t.ready);
  const others = (id: number) => ready.filter((t) => t.id !== id).map((t) => ({ id: t.id, recommended: t.recommended }));
  const toggle = (t: TrainingDay["trainers"][number]) =>
    save(t.ready ? others(t.id) : [...others(t.id), { id: t.id, recommended: 1 }]);
  const step = (t: TrainingDay["trainers"][number], by: number) =>
    save([...others(t.id), { id: t.id, recommended: Math.min(20, Math.max(1, t.recommended + by)) }]);
  if (!data) return <Skeleton className="h-64 rounded-3xl" />;
  const over = data.recommended > 0 && data.current > data.recommended;
  const chip = "rounded-full px-2.5 py-1 text-xs font-semibold";
  const stepButton = "press grid size-9 shrink-0 place-items-center rounded-xl bg-card hover:bg-secondary disabled:opacity-50";
  return (
    <div className="space-y-3">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Обучающие на дату</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Отметьте, кто готов обучать в этот день, и скольким кандидатам каждый готов помочь — по умолчанию одному.
          Нагрузка — кандидаты, уже записанные на эту дату. Когда их больше рекомендуемого, при назначении появится
          предупреждение; назначить всё равно можно.
        </p>
        <label className="mt-3 block space-y-1"><span className="text-xs text-muted-foreground">Дата</span>
          <DateInput aria-label="Дата" className={field} value={day} onChange={(e) => e.target.value && setDay(e.target.value)} /></label>
        <div className="mt-3 flex flex-wrap gap-1.5">
          <span className={cn(chip, "bg-primary text-primary-foreground")}>Готовы · {ready.length}</span>
          <span className={cn(chip, "bg-muted text-muted-foreground")}>Рекомендуется · {data.recommended}</span>
          <span className={cn(chip, over ? "bg-wait-soft text-wait" : "bg-muted text-muted-foreground")}>Записаны · {data.current}</span>
        </div>
        {over && (
          <p className="mt-2 flex items-start gap-1.5 text-xs font-semibold text-wait">
            <AlertTriangle className="mt-px size-3.5 shrink-0" /> На эту дату записано больше рекомендуемого.
          </p>
        )}
        {!canAssign && (
          <p className="mt-2 text-xs text-muted-foreground">
            Менять список обучающих на дату могут те, у кого есть право «Назначение обучения».
          </p>
        )}
        <ul className="mt-4 space-y-2 border-t pt-4">
          {data.trainers.map((t) => (
            <li key={t.id} className={cn("rounded-2xl bg-muted/50 px-4 py-3", t.ready && "bg-go-soft")}>
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <button type="button" className="block max-w-full truncate py-0.5 text-left font-semibold underline-offset-2 hover:underline"
                          onClick={() => openProfile(t.username, t.telegram_id, t.name)}>{t.name}</button>
                  <p className="text-xs text-muted-foreground">{DAY_ROLE[t.role]} · записано: {t.current}</p>
                </div>
                {canAssign ? (
                  <label className="flex shrink-0 items-center gap-2 text-sm font-semibold">
                    <Switch checked={t.ready} disabled={!!busy} onCheckedChange={() => toggle(t)} />
                    Готов
                  </label>
                ) : (
                  <span className="shrink-0 text-xs font-semibold text-muted-foreground">
                    {t.ready ? `Готов · до ${t.recommended}` : "Не отмечен"}
                  </span>
                )}
              </div>
              {t.ready && canAssign && (
                <div className="mt-2 flex items-center justify-between gap-3">
                  <span className="text-sm text-muted-foreground">Рекомендуется</span>
                  <div className="flex items-center gap-1" role="group" aria-label="Рекомендуемое число кандидатов">
                    <button type="button" aria-label="Меньше" className={stepButton} disabled={!!busy || t.recommended <= 1} onClick={() => step(t, -1)}>
                      <Minus className="size-4" />
                    </button>
                    <span className="w-8 text-center font-semibold tabular">{t.recommended}</span>
                    <button type="button" aria-label="Больше" className={stepButton} disabled={!!busy || t.recommended >= 20} onClick={() => step(t, 1)}>
                      <Plus className="size-4" />
                    </button>
                  </div>
                </div>
              )}
              {t.current > t.recommended && (
                <p className="mt-1 text-xs font-semibold text-wait">Записано больше рекомендуемого: {t.current} из {t.recommended}</p>
              )}
            </li>
          ))}
        </ul>
      </section>
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Записаны на эту дату · {data.assigned.length}</h3>
        {data.assigned.length === 0 ? (
          <p className="mt-2 text-sm text-muted-foreground">На эту дату обучение ещё никому не назначено.</p>
        ) : (
          <ul className="mt-3 space-y-2">
            {data.assigned.map((a) => (
              <li key={a.id} className="rounded-2xl bg-muted/50 px-4 py-3">
                <p className="font-semibold">
                  {a.full_name}
                  {a.confirmed && <span className="ml-2 text-xs font-semibold text-go">✓ дата согласована</span>}
                </p>
                <p className="text-xs text-muted-foreground">
                  {a.time ? `в ${a.time}` : "время не указано"}{a.location ? `, ${a.location}` : ""} · обучающий: {a.trainer_name ?? "—"}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function RefreshRow({ a, canRemind, onReminded }: { a: Application; canRemind?: boolean; onReminded?: () => void }) {
  const r = a.refresh;
  const { busy, run } = useAction();
  if (!r) return null;
  const overdue = r.state === "overdue";
  const tone = overdue ? "bg-cancel-soft text-cancel" : r.state === "done" ? "bg-go-soft text-go"
    : r.state === "declined" ? "bg-muted text-muted-foreground" : "bg-wait-soft text-wait";
  const label = overdue ? `Просрочено ${r.overdue_wait}` : r.state === "done" ? "Анкета актуализирована"
    : r.state === "declined" ? "Отказался от онбординга" : "Ждёт ответа";
  // what the time control asks to show: when the request went and how long ago, the reminders (how many — №8),
  // when «Просрочено» came and how long it has lasted (ТЗ онбординга §9)
  const lines = r.state === "done" ? [`Обновил(а) анкету ${r.refreshed_text}`]
    : r.state === "declined" ? [a.decided_at ? `Отказ ${ddmm(a.decided_at.slice(0, 10))}` : "Отказ"]
    : [`Отправлено ${r.sent_text} · ${r.wait} назад`,
       ...(r.delivered === 0 ? ["Не доставлено: бот не смог написать"] : []),
       ...(r.reminded ? [r.remind_count > 1 ? `Напоминания: ${r.remind_count}, последнее отправлено`
         : "Напоминание отправлено"] : []),
       ...(overdue && r.overdue_text ? [`Просрочено с ${r.overdue_text} · ${r.overdue_wait}`] : [])];
  const remind = async () => {
    try {
      if (await run(`remind-${a.id}`, (k) => api.admin.refreshRemind(a.id, k), "Напоминание отправлено")) {
        onReminded?.();
      }
    } catch {
      /* toast shown */
    }
  };
  return (
    <li className="rounded-2xl bg-muted/50 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <button type="button" className="max-w-full truncate text-left font-semibold underline-offset-2 hover:underline"
                onClick={() => openProfile(a.username, a.telegram_id, a.full_name)}>{a.full_name}</button>
        <span className={cn("rounded-full px-2.5 py-1 text-xs font-semibold", tone)}>{label}</span>
      </div>
      {lines.map((text) => <p key={text} className="mt-0.5 text-xs text-muted-foreground">{text}</p>)}
      {canRemind && (r.state === "pending" || overdue) && (
        <div className="mt-2">
          <Button size="sm" variant="secondary" className="press h-9 rounded-xl" disabled={!!busy} onClick={remind}>
            {busy === `remind-${a.id}` ? <LoaderCircle className="animate-spin" /> : <Timer />} Напомнить ещё
          </Button>
        </div>
      )}
    </li>
  );
}

function Candidate({ a, me, trainers, points, networks, canAssign, canConfirm, canFull, onDone }: {
  a: Application; me: User; trainers: Trainer[]; points: string[]; networks: PlacementNetwork[];
  canAssign: boolean; canConfirm: boolean; canFull: boolean; onDone: () => void;
}) {
  const [panel, setPanel] = useState<Panel>(null);
  const [broken, setBroken] = useState(false);
  const { busy, run } = useAction();
  const p = a.progress;
  // 18.12 (ТЗ онбординга §12, решение 3 — вариант А): the network and the manager on the way to the team are chosen by
  // who holds the right «Сети», and only for a person who is in no network yet; the rest are placed by the owner later
  const canPlace = useCan("networks");
  const place = canPlace && networks.length > 0 && !a.network_id;
  const openTg = () => openProfile(a.username, a.telegram_id, a.full_name);
  // 18.12 (аудит): min-h-9 — the profile links were 20 px tall, below the WCAG 24 px minimum
  const link = "press -mx-2 inline-flex min-h-9 items-center rounded-lg px-2 font-semibold text-foreground underline decoration-muted-foreground/40 underline-offset-2 hover:decoration-foreground";
  /** Returns the error's code when the action failed (the toast is already shown) — the form decides what to do with it. */
  const act = async (name: string, fn: (k: string) => Promise<unknown>, ok: string): Promise<string | null> => {
    try {
      if (await run(name, fn, ok)) {
        setPanel(null);
        onDone();
      }
      return null;
    } catch (e) {
      return e instanceof ApiError ? e.code : "error";
    }
  };
  const toggle = (x: Panel) => setPanel(panel === x ? null : x);
  const open = a.status === "new" || a.status === "scheduled";
  const scheduled = a.status === "scheduled";
  const [more, setMore] = useState(false);

  // §27 (согласовано 29.10): all the card's actions, in order; 2–3 main ones for the stage stay in sight, the rest — «Ещё…»
  // 18.12 (ТЗ онбординга §16): each button follows the right it needs on the server
  const all: { id: string; el: React.ReactNode }[] = [];
  const add = (show: unknown, id: string, el: React.ReactNode) => { if (show) all.push({ id, el }); };
  add(canAssign && open, "trainer",
    <Button size="sm" className="h-9 rounded-xl" onClick={() => toggle("trainer")}>
      <UserCog /> {a.trainer ? "Сменить тренера" : "Назначить тренера"}
    </Button>);
  add(canAssign && scheduled, "training",
    <Button size="sm" variant="secondary" className="h-9 rounded-xl" onClick={() => toggle("training")}>
      <CalendarPlus /> {a.training_date ? "Изменить обучение" : "Назначить дату"}
    </Button>);
  add(canConfirm && scheduled && a.trainer && !a.training_started_at, "start",
    <Button size="sm" variant="secondary" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => (place ? toggle("access")
              : act("start", (k) => api.admin.startTraining(a.id, null, k), "Доступ открыт, стажировка началась"))}>
      {busy === "start" ? <LoaderCircle className="animate-spin" /> : <Play />} Выдать доступ к приложению
    </Button>);
  // 10.12: доступ к приложению сам начинает стажировку; кнопка осталась только для тех, кому доступ выдали раньше
  add(canConfirm && scheduled && a.trainer && a.training_started_at, "intern",
    <Button size="sm" className="h-9 rounded-xl bg-go text-white hover:bg-go/90" disabled={!!busy}
            onClick={() => act("intern", (k) => api.admin.startInternship(a.id, k), "Стажировка началась: у кандидата цель по стажировке")}>
      {busy === "intern" ? <LoaderCircle className="animate-spin" /> : <GraduationCap />} Начать стажировку
    </Button>);
  add(canConfirm && (a.status === "internship" || (a.status === "done" && !a.stage2_at)), "stage",
    <Button size="sm" className={cn("h-9 rounded-xl", (p?.review || a.finish_requested_at) && "bg-go text-white hover:bg-go/90")}
            onClick={() => toggle("stage")}>
      <Check /> {a.status === "internship" ? "Принять в команду" : "Проверить второй этап"}
    </Button>);
  // 19.11: a finished card can be hidden — out of «Завершённые», and back from «Скрытые»
  add(canFull && a.status === "done" && !a.hidden, "hide",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("hide", (k) => api.admin.hideApplication(a.id, true, k), "Скрыто: карточка внизу списка, в «Скрытых»")}>
      <EyeOff /> Скрыть из списка
    </Button>);
  add(canFull && a.status === "done" && !!a.hidden, "unhide",
    <Button variant="secondary" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("unhide", (k) => api.admin.hideApplication(a.id, false, k), "Возвращено в «Завершённые»")}>
      <Eye /> Вернуть в список
    </Button>);
  add(canFull && a.status === "rejected", "return",
    <Button variant="secondary" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("return", (k) => api.admin.returnApplication(a.id, k), a.reject_side === "candidate"
              ? "Возвращён в резерв: бот попросит заполнить анкету заново"
              : "Возвращён в резерв: блокировка снята, бот попросит заполнить анкету заново")}>
      {busy === "return" ? <LoaderCircle className="animate-spin" /> : <RotateCcw />} Вернуть в резерв
    </Button>);
  add(canAssign && scheduled && a.trainer, "resend",
    <Button variant="secondary" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("resend", (k) => api.admin.trainerMessage(a.id, k), "Сообщение отправлено ещё раз, отсчёт заново")}>
      <Send /> Написать о тренере ещё раз
    </Button>);
  add(canAssign && scheduled && a.trainer && a.contact_timer_at, "reset",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("reset", (k) => api.admin.timerReset(a.id, k), "Таймер сброшен")}>
      <Timer /> Сбросить таймер
    </Button>);
  add(canAssign && scheduled && a.trainer && a.referrer, "ref",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("ref", (k) => api.admin.remindReferrer(a.id, k), "Пригласивший получил просьбу помочь")}>
      <Users /> Напомнить пригласившему
    </Button>);
  // 19.11: the training priority — the candidate's own mark or this switch, on any questionnaire
  add(canAssign, "priority",
    <Button variant={a.priority ? "secondary" : "ghost"} size="sm" className="h-9 rounded-xl" disabled={!!busy}
            onClick={() => act("priority", (k) => api.admin.setPriority(a.id, !a.priority, k),
              a.priority ? "Приоритет снят" : "Приоритет включён: анкета наверху списка, в сообщениях тренеру — ⭐")}>
      {busy === "priority" ? <LoaderCircle className="animate-spin" /> : <Star className={cn("size-4", a.priority && "fill-current text-primary")} />}
      {a.priority ? "Снять приоритет" : "Сделать приоритетной"}
    </Button>);
  add(canAssign && open, "contact",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={() => toggle("contact")}>
      <MessageCircle /> Контакт вручную
    </Button>);
  add(canAssign && scheduled, "cancel",
    <Button variant="secondary" size="sm" className="h-9 rounded-xl" onClick={() => toggle("cancel")}>
      <CalendarX /> Отменить обучение
    </Button>);
  add(canFull && (open || a.status === "internship"), "reject",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl text-cancel hover:bg-cancel-soft hover:text-cancel" onClick={() => toggle("reject")}>
      <UserX /> {scheduled ? "Отказать в обучении" : "Отказать"}
    </Button>);
  // 25.12 (ТЗ «Пешеходы» №3): «В архив» вместо удаления — завершённым, отклонённым, в резерве и зависшим новым;
  // идущая стажировка не архивируется, причину спрашивает форма
  add(canFull && !open && a.status !== "internship", "archive",
    <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={() => toggle("archive")}>
      <EyeOff /> В архив
    </Button>);
  // the next step of the candidate's path is what stays in sight
  const primary: string[] = a.status === "new" ? ["trainer", "reject"]
    : scheduled ? (!a.trainer ? ["trainer"] : !a.training_date ? ["training"]
      : !a.training_started_at ? ["start", "training"] : ["intern"])
    : a.status === "internship" ? ["stage"]
    : a.status === "done" ? (a.hidden ? ["unhide"] : ["stage", "hide"])
    : a.status === "rejected" ? ["return"] : [];
  let main = all.filter((x) => primary.includes(x.id));
  let rest = all.filter((x) => !primary.includes(x.id));
  if (main.length === 0) [main, rest] = [rest, []];

  return (
    <li className={cn("row-in space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6", agreedCard(a))}>
      <div className="flex items-start gap-3">
        {broken ? (
          <span className="grid size-14 shrink-0 place-items-center rounded-2xl bg-muted font-display text-lg font-semibold">
            {a.full_name.split(" ").slice(0, 2).map((w) => w[0]).join("")}
          </span>
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={a.avatar_url} alt="" onError={() => setBroken(true)} className="size-14 shrink-0 rounded-2xl bg-muted object-cover" />
        )}
        <div className="min-w-0 flex-1">
          <button type="button" className="text-left font-semibold underline-offset-2 hover:underline" onClick={openTg}>{a.full_name}</button>
          <p className="text-sm text-muted-foreground">
            {a.age} {plural(a.age, "год", "года", "лет")} · м. {a.metro}{a.username ? ` · @${a.username}` : ""}
          </p>
          <p className="mt-1 text-xs text-muted-foreground">
            Навыки {a.communication}/10 · от {a.min_days} {plural(a.min_days, "дня", "дней", "дней")} в неделю
            {a.earlier ? ` · анкет раньше: ${a.earlier}` : ""}
          </p>
          {/* 18.12: «Предыдущий опыт работы»; an old questionnaire without it says so — the candidate fills it by «Обновить анкету» */}
          <p className="mt-0.5 text-xs text-muted-foreground">
            Опыт: {a.experience ?? "не заполнено"}{a.updated_at && a.updated_at > a.created_at ? " · анкета обновлена" : ""}
          </p>
          {/* 18.12 (ТЗ онбординга §6): the rating and where its points come from — on the cards of those still in the onboarding */}
          {open && a.rating && (
            <p className="mt-0.5 text-xs text-muted-foreground">
              <b className="font-semibold text-foreground">Рейтинг {a.rating.score}</b> · {whyRating(a.rating)}
            </p>
          )}
          <Submitted a={a} className="mt-0.5" />
          <div className="mt-2 flex flex-wrap items-center gap-1">
            <PriorityBadge a={a} />
            <StageBadge a={a} />
            <RefreshBadge a={a} />
            {a.waiting && <WaitingBadge a={a} />}
            {a.training_days.map((d) => <span key={d} className="rounded-lg bg-muted px-2 py-0.5 text-xs font-semibold">{DAYS[d]}</span>)}
          </div>
        </div>
      </div>

      {/* §2: the inviter and the trainer are different people */}
      <div className="grid gap-1 text-sm">
        <p className="text-muted-foreground">
          Пригласил(а):{" "}
          {a.referrer ? (a.referrer_tg
            ? <button type="button" className={link} onClick={() => openProfile(a.referrer_tg!.username, a.referrer_tg!.telegram_id, a.referrer)}>{a.referrer}</button>
            : <b className="text-foreground">{a.referrer}</b>) : "—"}
        </p>
        {a.trainer && (
          <p className="text-muted-foreground">
            Тренер:{" "}
            <button type="button" className={link} onClick={() => openProfile(a.trainer!.username, a.trainer_tg?.telegram_id, a.trainer!.name)}>{a.trainer.name}</button>
          </p>
        )}
        {/* 18.12 (ТЗ онбординга §11–12): the network and the manager are a third and a fourth link — not the trainer */}
        {(a.status === "internship" || a.status === "done") && (
          <p className="text-muted-foreground">
            Сеть: <b className="text-foreground">{a.network ?? "не распределён"}</b>
            {a.network && <> · Руководитель:{" "}
              {a.manager_tg
                ? <button type="button" className={link} onClick={() => openProfile(a.manager_tg!.username, a.manager_tg!.telegram_id, a.manager ?? "")}>{a.manager}</button>
                : <b className="text-foreground">{a.manager ?? "не назначен"}</b>}</>}
          </p>
        )}
        {a.contact_timer_at && <ContactTimer since={a.contact_timer_at} />}
        {a.contact_answer && scheduled && a.trainer && (
          <p className="text-xs">{a.contact_answer === "wrote" ? <b className="text-go">Кандидат написал тренеру</b>
            : <b className="text-wait">Кандидат просит написать ему первым</b>}</p>
        )}
        {(scheduled || (a.cancel_count ?? 0) > 0) && <CancelCounter a={a} />}
        <InvitationsLine a={a} />
        <AttemptsHistory a={a} />
        {/* 18.12 (ТЗ онбординга §15): the whole path of the candidate — from the questionnaire to the team */}
        <button type="button" aria-expanded={panel === "history"} onClick={() => toggle("history")}
                className="-my-1 inline-flex items-center gap-1 py-1 text-xs font-semibold text-muted-foreground underline-offset-2 hover:underline">
          История кандидата
          <ChevronDown className={cn("size-3.5 transition-transform", panel === "history" && "rotate-180")} />
        </button>
        {panel === "history" && <CandidateHistory id={a.id} />}
      </div>

      {scheduled && <TrainingLine a={a} />}
      {scheduled && a.trainer && !a.training_started_at && !a.network_id && !place && canConfirm && (
        <p className="text-xs text-muted-foreground">
          {canPlace ? "Активных сетей нет — человек останется без сети, назначить можно позже в «Команде»" : "Сеть и руководителя назначит владелец"}
        </p>
      )}
      {((scheduled && a.trainer && !a.training_started_at) || a.status === "internship") && !canConfirm && (
        <p className="text-xs text-muted-foreground">
          {a.status === "internship"
            ? "Принять в команду могут те, у кого есть право «Подтверждение обучения и выхода»."
            : "Выдать доступ к приложению могут те, у кого есть право «Подтверждение обучения и выхода»."}
        </p>
      )}
      <AgreementMark a={a} />
      {(a.requests?.length ?? 0) > 0 && (
        <p className="rounded-2xl bg-wait-soft px-4 py-2.5 text-sm text-wait">
          Ожидает согласования: {a.requests!.map((r) => r.title).join(", ")} — решение выше, в списке запросов.
        </p>
      )}
      <CancelWarning a={a}>
        {(canAssign || canFull) && (
          <div className="flex flex-wrap gap-2">
            {canAssign && (
              <Button size="sm" className="h-9 rounded-xl" disabled={!!busy}
                      onClick={() => act("ack", (k) => api.admin.cancelAck(a.id, k), "Обучение продолжается")}>Продолжить обучение</Button>
            )}
            {canFull && (
              <Button size="sm" variant="ghost" className="h-9 rounded-xl text-cancel" onClick={() => setPanel("reject")}>Отказать</Button>
            )}
          </div>
        )}
      </CancelWarning>
      {a.contacted_at && a.status !== "rejected" && (
        <p className="text-xs text-muted-foreground">
          Написали через{" "}
          <button type="button" className={link} onClick={() => openProfile(a.contact_manager)}>@{a.contact_manager}</button>{" "}
          {ddmm(a.contacted_at.slice(0, 10))}:{" "}
          {a.contact_answer === "wrote" ? <b className="text-go">кандидат написал менеджеру</b>
            : a.contact_answer === "cant_write" ? <b className="text-wait">просит написать ему первым</b> : "ответа пока нет"}
        </p>
      )}
      {a.status === "rejected" && (a.reject_side === "candidate"
        ? <p className="text-sm text-muted-foreground">Отказался от онбординга сам{a.decided_at ? `, ${ddmm(a.decided_at.slice(0, 10))}` : ""} · аккаунт не блокировался</p>
        : <p className="text-sm text-cancel">Отказ{a.reject_reason ? `: ${a.reject_reason}` : ""}{a.decided_at ? `, ${ddmm(a.decided_at.slice(0, 10))}` : ""} · аккаунт заблокирован</p>)}
      {p && (
        <div className="space-y-1.5">
          <div className="relative h-2 overflow-hidden rounded-full bg-muted">
            <span className={cn("absolute inset-y-0 left-0 rounded-full", p.review ? "bg-go" : "bg-primary")}
                  style={{ width: `${Math.min(100, (p.units / Math.max(p.target, 1)) * 100)}%` }} />
          </div>
          <p className="text-xs text-muted-foreground">
            {p.stage === 1 ? "Стажировка (зачёт по оплаченным выплатам)" : "Работа после стажировки"}:{" "}
            <b className="text-foreground">{p.units} из {p.target}</b>
            {p.stage === 1 && !!p.paid && p.fact != null && p.fact !== p.units ? ` · сделано по факту ${p.fact}` : ""}
            {p.pending ? `, ещё ${p.pending} на проверке` : ""}{p.review ? " · ждёт проверки" : ""}
            {a.finish_requested_at ? " · тренер отметил завершение" : ""}
            {a.stage1_counted != null ? ` · стажировка засчитана: ${a.stage1_counted}` : ""}
          </p>
          {/* 18.11: the owner corrects the paid counter by hand; the target closes the internship */}
          {canConfirm && p.stage === 1 && a.status === "internship" && <PaidUnits a={a} p={p} onDone={onDone} />}
        </div>
      )}

      {all.length > 0 && (
        <>
          <div className="-mx-1 flex flex-wrap gap-1.5">
            {main.map((x) => <Fragment key={x.id}>{x.el}</Fragment>)}
            {rest.length > 0 && (
              <Button variant="ghost" size="sm" className="h-9 rounded-xl" aria-expanded={more} onClick={() => setMore(!more)}>
                <MoreHorizontal /> {more ? "Скрыть" : "Ещё…"}
              </Button>
            )}
          </div>
          {more && rest.length > 0 && (
            <div className="row-in -mx-1 flex flex-wrap gap-1.5 border-t pt-3">
              {rest.map((x) => <Fragment key={x.id}>{x.el}</Fragment>)}
            </div>
          )}
        </>
      )}
      {panel === "trainer" && <TrainerForm a={a} trainers={trainers} busy={!!busy}
                                           onSave={(id, send) => act("trainer", (k) => api.admin.assignTrainer(a.id, id, send, k),
                                             send ? "Тренер назначен, кандидат получил сообщение" : "Тренер назначен")} />}
      {panel === "training" && <TrainingForm a={a} trainers={trainers} points={points} busy={!!busy}
                                             onSave={(body) => act("train", (k) => api.admin.assignTraining(a.id, body, k),
                                               "Кандидат и тренер получили сообщение и подтвердят")} />}
      {panel === "contact" && <ContactForm me={me} busy={!!busy}
                                           onSave={(manager) => act("contact", () => api.admin.contactApplication(a.id, manager), "Сообщение отправлено кандидату")} />}
      {panel === "cancel" && <CancelForm busy={!!busy} hasDate={!!a.training_date}
                                         onSave={(reason, kind) => act("cancel", (k) => api.admin.cancelTraining(a.id, reason, kind, k),
                                           "Обучение отменено: кандидат вернулся в «Ожидают рассмотрения»")} />}
      {panel === "reject" && (
        <ReasonForm kind="reject_candidate" tone="cancel" busy={!!busy} confirm="Да, отказать"
                    note="Кандидат получит отказ, аккаунт будет заблокирован, бот исключит его из «Предзакрепа». Если отказали по ошибке — «Вернуть в резерв» в «Отклонённых»."
                    onSave={(reason) => act("reject", (k) => api.admin.rejectApplication(a.id, reason, k), "Кандидату отказано")} />
      )}
      {panel === "archive" && (
        <ReasonForm kind="archive" busy={!!busy} confirm="Да, в архив"
                    note="Анкета уйдёт из всех списков в «Архив» — история, обучение и выплаты останутся. Вернуть можно там же. Новую анкету архивируют, только если она ждёт решения дольше 30 дней."
                    onSave={(reason) => act("archive", (k) => api.admin.archiveApplication(a.id, reason, k),
                      "Анкета в архиве: она скрыта из списков, вернуть можно во вкладке «Архив»")} />
      )}
      {panel === "access" && <AccessForm networks={networks} busy={!!busy}
                                         onSave={(placement) => act("start", (k) => api.admin.startTraining(a.id, placement, k),
                                           "Доступ открыт, стажировка началась")} />}
      {panel === "stage" && p && <StageForm a={a} networks={place ? networks : []} busy={!!busy}
                                            onSave={(counted, bonus, placement) =>
                                              act("stage", (k) => api.admin.confirmStage(a.id, p.stage, counted, bonus, k, placement),
                                                p.stage === 1 ? "Принят в команду: приглашение в основную группу отправлено" : "Засчитано")} />}
    </li>
  );
}

/** 18.12 (ТЗ онбординга §12): the network and the manager chosen for one action. One network — it is taken at once;
 *  the manager by default is the trainer of the network, null `instructor` means exactly that. */
function usePlacement(networks: PlacementNetwork[]) {
  const [network, setNetwork] = useState<number | null>(networks.length === 1 ? networks[0].id : null);
  const [instructor, setInstructor] = useState<number | null>(null);
  const pick = (id: number | null) => {
    setNetwork(id);
    setInstructor(null);
  };
  const current = networks.find((n) => n.id === network) ?? null;
  const value: Placement = { network_id: network, instructor_id: instructor };
  return { network, instructor, current, pick, setInstructor, value };
}
type PlacementState = ReturnType<typeof usePlacement>;

/** The two selects of the placement: the network and who the person stands under — the trainer of the network (without
 *  an instructor) or one of its instructors. */
function PlacementFields({ networks, s }: { networks: PlacementNetwork[]; s: PlacementState }) {
  const options = [
    ...(s.current?.trainer ? [{ id: null as number | null, tag: "Тренер сети", name: s.current.trainer.name }] : []),
    ...(s.current?.instructors ?? []).map((x) => ({ id: x.id as number | null, tag: "Инструктор", name: x.name })),
  ];
  return (
    <>
      <select className={field} aria-label="Сеть" value={s.network ?? ""} onChange={(e) => s.pick(e.target.value ? Number(e.target.value) : null)}>
        <option value="">Пока без сети</option>
        {networks.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
      </select>
      {s.current && (options.length > 0 ? (
        <select className={field} aria-label="Непосредственный руководитель" value={s.instructor ?? ""}
                onChange={(e) => s.setInstructor(e.target.value ? Number(e.target.value) : null)}>
          {options.map((o) => <option key={o.id ?? "trainer"} value={o.id ?? ""}>{o.tag} — {o.name}</option>)}
        </select>
      ) : (
        <p className="text-xs text-muted-foreground">В этой сети нет ни тренера, ни инструкторов — руководителя выбрать нельзя.</p>
      ))}
      <p className="text-xs text-muted-foreground">
        Без инструктора человек встаёт прямо под тренера сети. Сеть и руководителя можно сменить позже — в «Команде».
      </p>
    </>
  );
}

/** 18.12 (ТЗ онбординга §12): «Выдать доступ» and at once into the network under a manager — for who holds the right «Сети» */
function AccessForm({ networks, busy, onSave }: { networks: PlacementNetwork[]; busy: boolean; onSave: (placement: Placement) => void }) {
  const place = usePlacement(networks);
  return (
    <div className="row-in space-y-2 rounded-2xl bg-muted/50 p-3">
      <p className="text-xs font-semibold">Сеть и руководитель</p>
      <PlacementFields networks={networks} s={place} />
      <Button className="press h-auto min-h-11 w-full whitespace-normal rounded-xl" disabled={busy} onClick={() => onSave(place.value)}>
        {busy && <LoaderCircle className="animate-spin" />} <Play /> Выдать доступ{place.network ? " и добавить в сеть" : ""}
      </Button>
    </div>
  );
}

/** 18.12 (ТЗ онбординга §15): the candidate's whole path in one list, newest first — what happened, when and who did it;
 *  the past is never rewritten, a later change of the network or the manager does not touch the old lines. */
function CandidateHistory({ id }: { id: number }) {
  const { data, error } = useLoad(() => api.admin.onboardingHistory(id), [id], false);
  if (error) return <p className="row-in text-xs text-cancel">История не загрузилась — попробуйте ещё раз.</p>;
  if (!data) return <Skeleton className="h-24 rounded-2xl" />;
  return (
    <div className="row-in text-xs">
      {data.items.length === 0 ? (
        <p className="mt-1 text-muted-foreground">Событий пока нет.</p>
      ) : (
        <ol className="mt-1.5 space-y-2 border-l-2 border-border pl-3">
          {data.items.map((x, i) => (
            <li key={i} className="space-y-0.5">
              <p className="font-semibold text-foreground">{x.title}</p>
              {x.text && <p className="break-words text-muted-foreground">{x.text}</p>}
              <p className="text-muted-foreground"><span className="tabular">{mskShort(x.at)}</span>{x.by ? ` · ${x.by}` : ""}</p>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** 18.11: the picker's order — the inviter first, then the owners, the trainers and the instructors (marked),
 * then the rest of the employees. */
const TRAINER_RANK: Record<string, number> = { owner: 1, trainer: 2, instructor: 3, admin: 4, employee: 5 };
const TRAINER_TAG: Record<string, string> = { owner: "владелец · ", trainer: "тренер · ", instructor: "инструктор · ", admin: "админ · " };
const DAY_ROLE: Record<Role, string> = { owner: "владелец", admin: "админ", trainer: "тренер", instructor: "инструктор", employee: "сотрудник" };

function sortedTrainers(trainers: Trainer[], referrerId: number | null = null): Trainer[] {
  return [...trainers].sort((x, y) =>
    (Number(y.id === referrerId) - Number(x.id === referrerId))
    || ((TRAINER_RANK[x.role ?? "employee"] ?? 5) - (TRAINER_RANK[y.role ?? "employee"] ?? 5))
    || x.name.localeCompare(y.name));
}

function TrainerForm({ a, trainers, busy, onSave }: { a: Application; trainers: Trainer[]; busy: boolean;
  onSave: (trainerId: number, send: boolean) => void }) {
  // §2 + 18.11: the inviter first, marked; the owners and the trainers/instructors next; any employee may train
  const sorted = sortedTrainers(trainers, a.referrer_id ?? null);
  const [trainer, setTrainer] = useState<number | null>(a.trainer?.id ?? (a.referrer_id && trainers.some((t) => t.id === a.referrer_id) ? a.referrer_id : null));
  const [preview, setPreview] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const pick = async (id: number | null) => {
    setTrainer(id);
    setPreview(null);
  };
  const show = async () => {
    if (!trainer) return;
    setLoading(true);
    try {
      setPreview((await api.admin.trainerPreview(a.id, trainer)).text);
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="row-in space-y-2 rounded-2xl bg-muted/50 p-3">
      <select className={field} aria-label="Тренер" value={trainer ?? ""} onChange={(e) => pick(e.target.value ? Number(e.target.value) : null)}>
        <option value="">Тренер — любой сотрудник</option>
        {sorted.map((t) => (
          <option key={t.id} value={t.id}>{t.id === a.referrer_id ? "★ " : ""}{TRAINER_TAG[t.role ?? "employee"] ?? ""}{t.name}{t.username ? ` @${t.username}` : ""}{t.id === a.referrer_id ? " — пригласил(а)" : ""}</option>
        ))}
      </select>
      {!preview ? (
        <Button variant="secondary" className="press h-11 w-full rounded-xl" disabled={!trainer || loading} onClick={show}>
          {loading && <LoaderCircle className="animate-spin" />} Посмотреть сообщение кандидату
        </Button>
      ) : (
        <>
          <div className="rounded-xl bg-card p-3 text-sm whitespace-pre-wrap break-words [&_a]:font-semibold [&_a]:underline"
               dangerouslySetInnerHTML={{ __html: preview }} />
          <div className="grid gap-2 sm:grid-cols-2">
            <Button className="press h-11 rounded-xl" disabled={busy} onClick={() => onSave(trainer!, true)}>
              {busy && <LoaderCircle className="animate-spin" />} <Send /> Отправить кандидату
            </Button>
            <Button variant="secondary" className="press h-11 rounded-xl" disabled={busy} onClick={() => onSave(trainer!, false)}>
              Назначить без сообщения
            </Button>
          </div>
        </>
      )}
      <p className="text-xs text-muted-foreground">
        Сообщение уходит только после «Отправить». С этого момента идёт отсчёт 48 ч; тренеру откроется раздел «Обучение». Текст меняется в «Настройки → Тексты сообщений».
      </p>
    </div>
  );
}

function CancelForm({ busy, hasDate, onSave }: { busy: boolean; hasDate: boolean; onSave: (reason: string, kind: "cancel" | "no_show") => void }) {
  const [kind, setKind] = useState<"cancel" | "no_show">("cancel");
  return (
    <ReasonForm kind="cancel_training" busy={busy} confirm={kind === "no_show" ? "Отметить неявку и отменить" : "Да, отменить обучение"}
                note="Это не отказ: попытка обучения получит статус «Отменено», закрепление за тренером завершится, кандидат вернётся в «Ожидают рассмотрения» — его можно назначить тому же или другому тренеру. Отмена увеличит счётчик «Отмены обучения»; перенос даты — не отмена."
                onSave={(reason) => onSave(reason, kind)}>
      {hasDate && (
        <div className="flex gap-1.5">
          {([["cancel", "Отмена"], ["no_show", "Кандидат не пришёл"]] as const).map(([k, label]) => (
            <button key={k} type="button" onClick={() => setKind(k)}
                    className={cn("press h-9 rounded-full px-3.5 text-sm font-medium", kind === k ? "bg-primary text-primary-foreground" : "bg-card")}>{label}</button>
          ))}
        </div>
      )}
    </ReasonForm>
  );
}

/** «Ожидает согласования» (§3–§4): the trainers' and candidates' requests — the same list the bot's /pending counts. */
function Requests({ items, trainers, points, canDecide, onDone }: {
  items: TrainingRequest[]; trainers: Trainer[]; points: string[]; canDecide: boolean; onDone: () => void;
}) {
  return (
    <section className="space-y-3 rounded-3xl bg-wait-soft p-4 md:p-5">
      <h3 className="font-semibold text-wait">Ожидает согласования: {items.length}</h3>
      <ul className="space-y-2">
        {items.map((r) => <RequestCard key={r.id} r={r} trainers={trainers} points={points} canDecide={canDecide} onDone={onDone} />)}
      </ul>
    </section>
  );
}

function RequestCard({ r, trainers, points, canDecide, onDone }: {
  r: TrainingRequest; trainers: Trainer[]; points: string[]; canDecide: boolean; onDone: () => void;
}) {
  const [mode, setMode] = useState<null | "reject" | "schedule">(null);
  // 18.12 (ТЗ онбординга §4): after the server's warning about the trainer's load the same button approves anyway
  const [forced, setForced] = useState(false);
  const { busy, run } = useAction();
  const decide = async (body: Parameters<typeof api.admin.decideRequest>[1], ok: string): Promise<string | null> => {
    try {
      if (await run("decide", (k) => api.admin.decideRequest(r.id, body, k), ok)) onDone();
      return null;
    } catch (e) {
      return e instanceof ApiError ? e.code : "error";  // toast shown
    }
  };
  const approve = async () => {
    if (await decide({ approve: true, ...(forced ? { force: true } : {}) }, "Одобрено, участники получили сообщение") === "trainer_overloaded") setForced(true);
  };
  const needsDate = r.kind === "change" && !r.payload.date && !r.payload.time && !r.payload.location && !r.payload.trainer_id;
  return (
    <li className="space-y-2 rounded-2xl bg-card p-3">
      <p className="flex items-center gap-1.5 font-semibold">
        {r.priority && <Star className="size-4 shrink-0 fill-current text-primary" aria-label="Приоритетная анкета" />}
        {r.title} · {r.candidate}
      </p>
      <p className="text-xs text-muted-foreground">
        {r.initiator_role === "trainer" ? "Тренер" : "Кандидат"}{" "}
        {r.initiator_tg ? (
          <button type="button" className="font-semibold text-foreground underline-offset-2 hover:underline"
                  onClick={() => openProfile(r.initiator_tg!.username, r.initiator_tg!.telegram_id, r.initiator)}>{r.initiator}</button>
        ) : r.initiator} · {ddmm(r.created_at.slice(0, 10))}
      </p>
      {requestLines(r).map((l) => <p key={l} className="text-sm">{l}</p>)}
      {r.reason && <p className="text-sm">Причина: {r.reason}</p>}
      {canDecide ? (
        <div className="flex flex-wrap gap-2">
          {needsDate ? (
            <Button size="sm" className="h-9 rounded-xl" onClick={() => setMode(mode === "schedule" ? null : "schedule")}>
              <CalendarPlus /> Назначить новую дату
            </Button>
          ) : (
            <Button size="sm" className="h-9 rounded-xl" disabled={!!busy} onClick={approve}>
              {busy === "decide" ? <LoaderCircle className="animate-spin" /> : <Check />} {forced ? "Одобрить всё равно" : "Одобрить"}
            </Button>
          )}
          <Button size="sm" variant="secondary" className="h-9 rounded-xl" onClick={() => setMode(mode === "reject" ? null : "reject")}>Отклонить</Button>
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          Решение по запросу принимают те, у кого есть право «Подтверждение обучения и выхода».
        </p>
      )}
      {mode === "reject" && (
        <ReasonForm kind="reject_request" busy={!!busy} confirm="Отклонить запрос"
                    onSave={(reason) => decide({ approve: false, reason }, "Запрос отклонён")} />
      )}
      {mode === "schedule" && (
        <ScheduleOnly r={r} points={points} busy={!!busy} trainers={trainers}
                      onSave={(body) => decide({ approve: true, ...body }, "Новая дата назначена, кандидат и тренер подтвердят")} />
      )}
    </li>
  );
}

function ScheduleOnly({ r, points, trainers, busy, onSave }: { r: TrainingRequest; points: string[]; trainers: Trainer[]; busy: boolean;
  onSave: (body: { date: string; time: string; location: string; trainer_id?: number; force?: boolean }) => Promise<string | null> }) {
  const [date, setDate] = useState(moscowToday());
  const [time, setTime] = useState("11:00");
  const [location, setLocation] = useState(points[0] ?? "");
  const [trainer, setTrainer] = useState<number | null>(null);
  // 18.12 (ТЗ онбординга §4): the load on the new date — of the chosen trainer, or of the current one when the trainer
  // stays; past the recommended number the button says «… всё равно» (it stays so after the server's 409)
  const [forced, setForced] = useState(false);
  const trainerId = trainer ?? r.old.trainer_id ?? null;
  const load = useLoadOn(date, trainerId, r.application_id);
  const over = overLoad(load, forced);
  const save = async () => {
    const code = await onSave({ date, time, location: location.trim(), ...(trainer ? { trainer_id: trainer } : {}), ...(over ? { force: true } : {}) });
    if (code === "trainer_overloaded") setForced(true);
  };
  return (
    <div className="row-in space-y-2 rounded-2xl bg-muted/50 p-3">
      <div className="grid grid-cols-2 gap-2">
        <DateInput className={field} min={moscowToday()} value={date} onChange={(e) => { setDate(e.target.value); setForced(false); }} />
        <input type="time" className={field} value={time} onChange={(e) => e.target.value && setTime(e.target.value)} />
      </div>
      {points.length > 0 ? (
        <select className={field} aria-label="Место" value={location} onChange={(e) => setLocation(e.target.value)}>
          {points.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      ) : <input className={field} placeholder="Место" value={location} onChange={(e) => setLocation(e.target.value.slice(0, 100))} />}
      <select className={field} aria-label="Тренер" value={trainer ?? ""}
              onChange={(e) => { setTrainer(e.target.value ? Number(e.target.value) : null); setForced(false); }}>
        <option value="">Тренер — без изменений</option>
        {trainers.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
      </select>
      <LoadLine day={date} load={load} name={trainers.find((t) => t.id === trainerId)?.name ?? null} forced={forced} />
      <Button className="press h-11 w-full rounded-xl" disabled={busy || !location.trim()} onClick={save}>
        {busy && <LoaderCircle className="animate-spin" />} {over ? "Одобрить с новой датой всё равно" : "Одобрить с новой датой"}
      </Button>
    </div>
  );
}

function TrainingForm({ a, trainers, points, busy, onSave }: {
  a: Application; trainers: Trainer[]; points: string[]; busy: boolean;
  onSave: (body: { date: string; time: string; location: string; trainer_id: number | null; force?: boolean }) => Promise<string | null>;
}) {
  const [date, setDate] = useState(a.training_date ?? moscowToday());
  const [time, setTime] = useState(a.training_time ?? "11:00");
  const [location, setLocation] = useState(a.training_location ?? points[0] ?? "");
  const [trainer, setTrainer] = useState<number | null>(a.trainer?.id ?? null);
  // 18.12 (ТЗ онбординга §4): the trainer's load on the date — past the recommended number the button says
  // «Всё равно назначить»; the forced state stays after the server's 409 until the date or the trainer changes
  const [forced, setForced] = useState(false);
  const load = useLoadOn(date, trainer, a.id);
  const over = overLoad(load, forced);
  const name = trainers.find((t) => t.id === trainer)?.name ?? a.trainer?.name ?? null;
  const save = async () => {
    const code = await onSave({ date, time, location: location.trim(), trainer_id: trainer, ...(over ? { force: true } : {}) });
    if (code === "trainer_overloaded") setForced(true);
  };
  return (
    <div className="row-in space-y-2 rounded-2xl bg-muted/50 p-3">
      <div className="grid grid-cols-2 gap-2">
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Дата</span>
          <DateInput className={field} min={moscowToday()} value={date} onChange={(e) => { setDate(e.target.value); setForced(false); }} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Время</span>
          <input type="time" className={field} value={time} onChange={(e) => e.target.value && setTime(e.target.value)} /></label>
      </div>
      {points.length > 0 ? (
        <select className={field} aria-label="Место" value={location} onChange={(e) => setLocation(e.target.value)}>
          {points.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
      ) : (
        <input className={field} placeholder="Место" value={location} onChange={(e) => setLocation(e.target.value.slice(0, 100))} />
      )}
      <select className={field} aria-label="Тренер" value={trainer ?? ""}
              onChange={(e) => { setTrainer(e.target.value ? Number(e.target.value) : null); setForced(false); }}>
        {trainers.map((t) => <option key={t.id} value={t.id}>{t.name}{t.username ? ` @${t.username}` : ""}</option>)}
      </select>
      <LoadLine day={date} load={load} name={name} forced={forced} />
      <Button className="press h-11 w-full rounded-xl" disabled={busy || !location.trim() || !trainer} onClick={save}>
        {busy && <LoaderCircle className="animate-spin" />} {over ? "Всё равно назначить" : "Отправить кандидату и тренеру"}
      </Button>
      <p className="text-xs text-muted-foreground">Кандидат и тренер получат сообщение и подтвердят его кнопкой. Перенос — не отмена. Напоминания кандидату — накануне вечером и утром.</p>
    </div>
  );
}

function ContactForm({ me, busy, onSave }: { me: User; busy: boolean; onSave: (manager: string) => void }) {
  const [manager, setManager] = useState(me.username ?? "");
  return (
    <div className="row-in space-y-2 rounded-2xl bg-muted/50 p-3">
      <p className="text-sm">Кандидат получит: «Хорошие новости! Мы готовы вас рассмотреть… Свяжитесь с нашим представителем: @{manager || "…"}» и кнопки «Я написал менеджеру» / «Не могу написать первым».</p>
      <input className={field} placeholder="@username менеджера" value={manager}
             onChange={(e) => setManager(e.target.value.replace(/[^A-Za-z0-9_@]/g, "").slice(0, 33))} />
      <Button className="press h-11 w-full rounded-xl" disabled={busy || !manager.replace("@", "")} onClick={() => onSave(manager)}>
        {busy && <LoaderCircle className="animate-spin" />} Написать кандидату
      </Button>
    </div>
  );
}

/** 18.11: the owner corrects the internship's paid counter by hand — reaching the target closes the
 * internship («Принять в команду» happens by itself, without the referrer's bonus). */
function PaidUnits({ a, p, onDone }: { a: Application; p: StageProgress; onDone: () => void }) {
  const [value, setValue] = useState<string | null>(null);
  const { busy, run } = useAction();
  const paid = p.paid ?? p.units;
  const save = async () => {
    const n = Number(value);
    if (!value || Number.isNaN(n)) return;
    try {
      const res = await run("paid", (k) => api.admin.setInternshipUnits(a.id, Math.min(Math.max(0, Math.round(n)), p.target), k),
        n >= p.target ? "Цель закрыта — стажировка завершена, кандидат в команде" : "Зачёт стажировки обновлён");
      if (res) onDone();
      setValue(null);
    } catch {
      /* toast shown */
    }
  };
  return (
    <div className="flex items-center gap-2">
      {value === null ? (
        <button className="press -mx-2 inline-flex min-h-9 items-center rounded-lg px-2 text-xs font-semibold text-primary" onClick={() => setValue(String(Math.round(paid)))}>
          Править зачёт ({Math.round(paid)}/{p.target})
        </button>
      ) : (
        <>
          <input inputMode="numeric" aria-label="Зачтено выплатами, шт." value={value} autoFocus
                 onChange={(e) => setValue(e.target.value.replace(/\D/g, "").slice(0, 3))}
                 className="h-8 w-16 rounded-lg border-0 bg-card px-2 text-sm font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
          <Button size="sm" className="press h-8 rounded-lg px-2" disabled={!!busy} onClick={save}>Сохранить</Button>
          <Button size="sm" variant="ghost" className="h-8 rounded-lg px-2" onClick={() => setValue(null)}>Отмена</Button>
        </>
      )}
    </div>
  );
}

function StageForm({ a, networks, busy, onSave }: { a: Application; networks: PlacementNetwork[]; busy: boolean;
  onSave: (counted: number, bonus: number, placement: Placement | null) => void }) {
  const p = a.progress!;
  const [counted, setCounted] = useState(String(Math.min(p.units, p.target) || p.units));
  const [bonus, setBonus] = useState<number | "custom">(p.stage === 1 ? 500 : 1000);
  const [custom, setCustom] = useState("");
  const amount = bonus === "custom" ? Number(custom) || 0 : bonus;
  // 18.12 (ТЗ онбординга §12): «Принять в команду» — the network and the manager in the same request
  const picking = p.stage === 1 && networks.length > 0;
  const place = usePlacement(networks);
  return (
    <div className="row-in space-y-3 rounded-2xl bg-muted/50 p-3">
      {picking && (
        <div className="space-y-2 border-b border-border pb-3">
          <p className="text-xs font-semibold">Сеть и руководитель</p>
          <PlacementFields networks={networks} s={place} />
        </div>
      )}
      <label className="block space-y-1">
        <span className="text-xs text-muted-foreground">
          Засчитать, шт. — сделано {p.units}{p.stage === 1 ? " (можно меньше: ошибки, брак)" : ""}
        </span>
        <input inputMode="numeric" className={cn(field, "tabular")} value={counted} onChange={(e) => setCounted(e.target.value.replace(/\D/g, "").slice(0, 6))} />
      </label>
      {a.referrer ? (
        <div className="space-y-1.5">
          <p className="text-xs text-muted-foreground">Бонус пригласившему ({a.referrer})</p>
          <div className="flex flex-wrap gap-1.5">
            {([0, 500, 1000, "custom"] as const).map((b) => (
              <button key={b} type="button" onClick={() => setBonus(b)}
                      className={cn("press h-9 rounded-full px-3.5 text-sm font-medium", bonus === b ? "bg-primary text-primary-foreground" : "bg-card")}>
                {b === 0 ? "Без бонуса" : b === "custom" ? "Своя сумма" : `${b} ₽`}
              </button>
            ))}
          </div>
          {bonus === "custom" && (
            <input inputMode="numeric" className={field} placeholder="Сумма, ₽" value={custom}
                   onChange={(e) => setCustom(e.target.value.replace(/\D/g, "").slice(0, 6))} />
          )}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">Кандидат пришёл без приглашения — бонус начислять некому.</p>
      )}
      <Button className={cn("press w-full rounded-xl", picking && place.network ? "h-auto min-h-11 whitespace-normal py-2" : "h-11")}
              disabled={busy || counted === ""}
              onClick={() => onSave(Number(counted), a.referrer ? amount : 0, picking ? place.value : null)}>
        {busy && <LoaderCircle className="animate-spin" />}
        {p.stage === 1 ? "Принять в команду" : "Засчитать второй этап"}{a.referrer && amount ? ` и начислить ${amount} ₽` : ""}
        {picking && place.network ? " и добавить в сеть" : ""}
      </Button>
    </div>
  );
}
