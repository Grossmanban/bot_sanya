"use client";

import { useEffect, useMemo, useState, type CSSProperties } from "react";
import dynamic from "next/dynamic";
import { Check, ChevronDown, Info, Pause, Trophy } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type Day, type LimitDay, type Pricing, type StageProgress, type User } from "@/lib/api";
import { STATUS_META, WEEKDAYS_SHORT, dayState, isGoing, parseDay, planText, plural, timeRange } from "@/lib/format";
import { moscowTime, moscowToday, readLocal, useAction, useLoad, writeLocal } from "@/lib/hooks";
import { linkedDate } from "@/lib/link";
import { tapHaptic } from "@/lib/telegram";
import { useWide } from "@/lib/use-media";
import { usePaneActive } from "@/lib/panes";
import { cn } from "@/lib/utils";
import { MyGoals } from "../goals/goals";
import { DayTrack, HourAxis } from "../day-line";
import { DayDetail, DaySheet } from "./day-sheet";
import { DayVolumeBar } from "./limits-hero";
import { WeekHero } from "./week-hero";
import { fineShort } from "../finance/money";

/** 10.12: the «Норма выходов» cheat sheet is loaded when first opened — the week card carries the indicator alone */
const NormSheet = dynamic(() => import("./norm-sheet").then((m) => m.NormSheet));
/** 25.12: the card is loaded only when there is something to show (events/entry-card.tsx) — the first load stays as it was */
const EventsEntry = dynamic(() => import("../events/entry-card").then((m) => m.EventsEntry));

/** 09.12: a new key — the one line of the new hint is shown once to everybody, «Понятно» hides it for good */
const HINT_KEY = "hint-09.12";

export function ScheduleScreen({
  user,
  pricing,
  onOpenProfile,
  onUserChange,
  internship,
  events,
  onOpenEvents,
}: {
  user: User;
  pricing: Pricing;
  onOpenProfile: () => void;
  onUserChange: (u: User) => void;
  /** a trainee: the internship's progress (the customer's module 3) */
  internship?: StageProgress | null;
  /** 25.12 (решение владельца 6): what waits for the person in «События» — live events, duels and polls; the card
      under the week is the way there now that the bottom menu has no tab of its own */
  events?: { events: number; duels: number; polls: number };
  onOpenEvents?: () => void;
}) {
  const wide = useWide();
  // 01.12: «Перейти в график» from an approved exception opens its day (this week or the next one)
  const [linked] = useState(() => linkedDate("schedule"));
  const [offset, setOffset] = useState(() => {
    if (!linked) return 0;
    const today = new Date(`${moscowToday()}T00:00:00`);
    const monday = new Date(today);
    monday.setDate(today.getDate() - ((today.getDay() + 6) % 7));
    const nextMonday = new Date(monday);
    nextMonday.setDate(monday.getDate() + 7);
    return linked >= nextMonday.toISOString().slice(0, 10) ? 1 : 0;
  });
  const { data: week, loading, error, reload } = useLoad(() => api.week(offset), [offset]);
  const pointsList = useLoad(() => api.points(), []);
  const [openDate, setOpenDate] = useState<string | null>(linked);
  const [showHint, setShowHint] = useState(false);
  // 10.12: the «Норма выходов» cheat sheet under the week's indicator
  const [normOpen, setNormOpen] = useState(false);

  useEffect(() => setShowHint(readLocal(HINT_KEY) !== "1"), []);

  // urgent requests wait for an admin decision in the bot: poll while one is pending. 10.12: only while the
  // schedule is the open tab — it stays in the page when another one is open (lib/panes) and asks nothing then
  const waiting = week?.days.some((d) => d.my_shift?.status === "awaiting_approval");
  const active = usePaneActive();
  useEffect(() => {
    if (!waiting || !active) return;
    const t = setInterval(reload, 15000);
    return () => clearInterval(t);
  }, [waiting, reload, active]);

  useEffect(() => {
    const onVisible = () => active && document.visibilityState === "visible" && reload();
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [reload, active]);

  // on wide screens a day is always selected in the side panel
  const firstOpen = week?.days.find((d) => !d.is_past || d.my_shift?.report?.can_submit)?.date ?? null;
  const selected = week?.days.find((d) => d.date === openDate) ?? null;
  useEffect(() => {
    if (wide && week && (!openDate || !week.days.some((d) => d.date === openDate))) setOpenDate(firstOpen);
  }, [wide, week, openDate, firstOpen]);

  const locations = useMemo(() => {
    const set = new Set<string>();
    const last = readLocal("last-location");
    if (last) set.add(last);
    week?.days.forEach((d) => {
      if (d.my_shift?.location) set.add(d.my_shift.location);
      d.colleagues.forEach((c) => c.location && set.add(c.location));
    });
    return [...set].slice(0, 6);
  }, [week]);

  const open = (day: Day) => {
    if (day.is_past && !day.my_shift) return;
    tapHaptic();
    setOpenDate(day.date);
  };

  const limitByDate = new Map((week?.limits?.days ?? []).map((d) => [d.date, d]));
  // the shift day has come — the report can be sent right away, from the week card
  const due = (week?.days ?? []).filter((d) => {
    const r = d.my_shift?.report;
    return r?.can_submit && (r.state === null || r.state === "needs_fix");
  });
  const detailProps = {
    user,
    pricing,
    locations,
    points: pointsList.data?.items ?? [],
    onChanged: reload,
    onOpenProfile,
    lastShift: week?.last_shift,
  };

  return (
    <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_26rem] lg:items-start lg:gap-8 xl:grid-cols-[minmax(0,1fr)_28rem]">
      <div className="space-y-4">
        <WeekHero week={week} offset={offset} setOffset={setOffset} selected={wide ? openDate : null} onPick={open}
                  due={due} onReport={open} onNorm={() => { tapHaptic(); setNormOpen(true); }} />

        {user.account_state === "paused" ? (
          <div className="row-in flex items-start gap-3 rounded-3xl bg-wait-soft p-5 text-wait">
            <Pause className="mt-0.5 size-5 shrink-0" />
            <div>
              <p className="font-semibold">Аккаунт на паузе</p>
              <p className="mt-0.5 text-sm text-foreground/75">
                {user.state_reason ? `${user.state_reason}. ` : ""}Новые смены пока недоступны — снимет администратор.
              </p>
            </div>
          </div>
        ) : (
          user.work_status !== "working" && <WorkToggle onUserChange={onUserChange} />
        )}

        {onOpenEvents && events && (events.events > 0 || events.duels > 0 || events.polls > 0) && (
          <EventsEntry events={events} onOpen={onOpenEvents} />
        )}

        {internship && <Internship p={internship} />}

        <MyGoals />

        {showHint && user.account_state !== "paused" && (
          <HintRow limits={!!week?.limits?.enabled}
                   onDismiss={() => { writeLocal(HINT_KEY, "1"); setShowHint(false); }} />
        )}

        {error && !week && (
          <div className="rounded-3xl bg-card p-5 text-sm shadow-lift">
            {error.message}{" "}
            <button className="font-semibold underline" onClick={reload}>
              Повторить
            </button>
          </div>
        )}

        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <div className="grid grid-cols-[3rem_1fr] gap-4 px-4 pt-4 pb-1 md:px-5">
            <span />
            <HourAxis />
          </div>
          <div className="divide-y divide-border/70">
            {!week && loading
              ? Array.from({ length: 7 }, (_, i) => (
                  <div key={i} className="px-4 py-4">
                    <Skeleton className="h-12 rounded-xl" />
                  </div>
                ))
              : week?.days.map((day, i) => (
                  <DayRow key={`${week.start}-${day.date}`} day={day} index={i} selected={wide && openDate === day.date}
                          limit={limitByDate.get(day.date) ?? null} staff={!!week?.limits?.is_staff}
                          onOpen={() => open(day)} />
                ))}
          </div>
        </section>
      </div>

      {wide ? (
        <aside className="sticky top-10 hidden max-h-[calc(100dvh-5rem)] overflow-y-auto rounded-3xl bg-card p-6 shadow-lift lg:block">
          {selected ? (
            <DayDetail key={selected.date} day={selected} limit={limitByDate.get(selected.date) ?? null} {...detailProps} />
          ) : (
            <p className="text-sm text-muted-foreground">Выберите день слева.</p>
          )}
        </aside>
      ) : (
        <DaySheet day={selected} limit={selected ? limitByDate.get(selected.date) ?? null : null}
                  onClose={() => setOpenDate(null)} {...detailProps} />
      )}
      <NormSheet norm={week?.norm ?? null} next={offset === 1} open={normOpen} onClose={() => setNormOpen(false)} />
    </div>
  );
}

/** 09.12: the one hint of the schedule — a single line that unfolds; «✓» hides it for good. Before, the limit
 * card carried its own hint and came back with it at every opening. */
function HintRow({ limits, onDismiss }: { limits: boolean; onDismiss: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="row-in rounded-3xl bg-card px-4 py-3 shadow-lift">
      <div className="flex items-center gap-3">
        <Info className="size-4 shrink-0 text-muted-foreground" />
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="min-w-0 flex-1 text-left">
          {/* 18.12 (аудит): the shorter title fits 360 px whole — «Как пользоваться графиком» cut mid-word */}
          <span className="block truncate text-sm font-semibold">Подсказка по графику</span>
          <span className="block truncate text-xs text-muted-foreground">{open ? "Свернуть" : "Нажми на день — запишешься"}</span>
        </button>
        <button type="button" aria-label="Подробнее" onClick={() => setOpen(!open)}
                className="press grid size-8 place-items-center rounded-full text-muted-foreground hover:bg-muted">
          <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} />
        </button>
        <button type="button" aria-label="Понятно, больше не показывать" onClick={onDismiss}
                className="press grid size-8 place-items-center rounded-full text-go hover:bg-go-soft">
          <Check className="size-4" strokeWidth={2.5} />
        </button>
      </div>
      {open && (
        <ul className="mt-3 space-y-1.5 border-t border-border/70 pt-3 text-sm text-muted-foreground">
          <li>В дне — время, точка и объём. Не выходишь — отметь выходной, а не просто сотри смену.</li>
          {limits && (
            <li>Полоска под линией дня — лимит команды: жёлтая — осталось мало, с замком — день заполнен. Тогда запроси разрешение.</li>
          )}
          <li>После смены сдай отчёт — кнопка появляется в карточке недели.</li>
        </ul>
      )}
    </div>
  );
}

function WorkToggle({ onUserChange }: { onUserChange: (u: User) => void }) {
  const { busy, run } = useAction();
  return (
    <label className="flex cursor-pointer items-center gap-4 rounded-3xl bg-card p-4 shadow-lift md:px-5">
      <span className="flex-1">
        <span className="block font-semibold">Сейчас стоит «Не работаю»</span>
        <span className="block text-sm text-muted-foreground">Включи, чтобы записываться на выходы</span>
      </span>
      <Switch
        checked={false}
        disabled={!!busy}
        aria-label="Работаю"
        onCheckedChange={async () => {
          try {
            const res = await run("work", () => api.setWorkStatus("working"), "Статус: работаю");
            if (res) onUserChange(res.user);
          } catch {
            /* toast shown */
          }
        }}
      />
    </label>
  );
}

const REPORT_FLAG: Record<string, { label: string; tone: "wait" | "cancel" }> = {
  pending_review: { label: "Отчёт на проверке", tone: "wait" },
  needs_fix: { label: "Исправить отчёт", tone: "wait" },
  rejected: { label: "Отчёт отклонён", tone: "cancel" },
  no_show: { label: "Неявка", tone: "cancel" },
};

const FLAG_TONE = {
  wait: { text: "text-wait", dot: "bg-wait" },
  cancel: { text: "text-cancel", dot: "bg-cancel" },
};

function DayRow({ day, index, selected, limit, staff, onOpen }: {
  day: Day; index: number; selected: boolean; limit?: LimitDay | null; staff?: boolean; onOpen: () => void;
}) {
  const state = dayState(day.my_shift);
  const meta = STATUS_META[state];
  const mine = day.my_shift;
  const { d, weekday } = parseDay(day.date);
  const withTime = mine?.start_time && state !== "pre_declared_off";
  const names = day.colleagues.map((c) => c.first_name);
  const report = mine?.report;
  const needsReport =
    !!report?.can_submit && (report.state === "needs_fix" ||
      (report.state === null && (day.is_past || (day.is_today && !!mine?.end_time && mine.end_time <= moscowTime()))));
  const flag = REPORT_FLAG[report?.state ?? ""];
  const short = (mine?.shortfall ?? 0) > 0 || flag?.tone === "cancel";

  return (
    <button
      type="button"
      disabled={day.is_past && !mine}
      onClick={onOpen}
      style={{ "--i": index } as CSSProperties}
      className={cn(
        "row-in grid w-full grid-cols-[3rem_1fr] gap-4 px-4 py-3.5 text-left transition-colors md:px-5",
        (!day.is_past || mine) && "hover:bg-muted/60 active:bg-muted",
        selected && "bg-muted",
        day.is_past && !needsReport && !short && !flag && "opacity-45",
      )}
    >
      <span className="flex flex-col items-center gap-0.5 pt-0.5">
        <span className="text-xs text-muted-foreground">{WEEKDAYS_SHORT[weekday]}</span>
        <span
          className={cn(
            "grid size-9 place-items-center rounded-xl font-display text-lg leading-none font-semibold",
            day.is_today && "bg-primary text-primary-foreground",
          )}
        >
          {d}
        </span>
      </span>

      <span className="min-w-0">
        <span className="flex items-baseline justify-between gap-3">
          <span className={cn("flex items-center gap-2 text-sm font-semibold",
            flag ? FLAG_TONE[flag.tone].text : short ? "text-cancel" : meta.text)}>
            <span className={cn("size-2 rounded-full", flag ? FLAG_TONE[flag.tone].dot : short ? "bg-cancel" : meta.dot)} />
            {flag ? flag.label : short ? "Не по норме" : meta.label}
          </span>
          {withTime && (
            <span className={cn("text-sm font-semibold tabular", state === "cancelled" || state === "finally_cancelled" ? "text-muted-foreground line-through" : "")}>
              {timeRange(mine)}
            </span>
          )}
        </span>
        <DayTrack
          className="mt-2.5"
          state={state}
          mine={withTime ? mine : null}
          others={day.colleagues}
          index={index}
        />
        {limit && <DayVolumeBar limit={limit} past={day.is_past} today={day.is_today} staff={staff} />}
        <span className="mt-2 flex justify-between gap-3 text-xs text-muted-foreground">
          <span className="truncate">
            {needsReport ? (
              <span className="font-semibold text-wait">Сдай отчёт</span>
            ) : mine?.fact_volume != null ? (
              mine.shortfall > 0 ? (
                <span className="font-semibold text-cancel">
                  {mine.fact_volume} из {mine.volume} шт. (−{mine.shortfall})
                  {mine.shortfall_status === "fined" ? `, штраф ${fineShort(mine.shortfall_units, mine.shortfall_penalty)}` : ""}
                </span>
              ) : mine.volume != null && mine.fact_volume > mine.volume ? (
                /* 09.12: short — «24 из 20 шт. — +20%»; the long «перевыполнение на …» was cut off next to «ещё N» */
                <span className="font-semibold text-go">
                  <Trophy className="mb-0.5 inline size-3.5" /> {mine.fact_volume} из {mine.volume} шт. — +{Math.round((mine.fact_volume / Math.max(mine.volume, 1)) * 100) - 100}%
                </span>
              ) : (
                `${mine.location || "точка не назначена"} · ${mine.fact_volume} из ${mine.volume ?? "—"} шт.`
              )
            ) : isGoing(mine) || state === "awaiting_approval"
              ? planText(mine!)
              : names.length
                ? day.names_hidden
                  ? `Выходят: ${names.length} ${plural(names.length, "человек", "человека", "человек")}`
                  : `Выходят: ${names.join(", ")}`
                : day.is_past
                  ? ""
                  : "Пока никто не выходит"}
          </span>
          {(isGoing(mine) || state === "awaiting_approval") && !short && names.length > 0 && (
            <span className="shrink-0">
              ещё {names.length} {plural(names.length, "человек", "человека", "человек")}
            </span>
          )}
        </span>
      </span>
    </button>
  );
}

/** «Стажировка: 7 из 20» — training units are not paid; at the target it waits for the curators' check. */
function Internship({ p }: { p: StageProgress }) {
  const pct = Math.min(100, Math.round((p.units / Math.max(p.target, 1)) * 100));
  return (
    <section className="row-in space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-semibold">🎓 Стажировка</h2>
        <span className={cn("text-sm font-semibold", p.review ? "text-wait" : "text-muted-foreground")}>
          {p.review ? "на проверке" : `${p.units} из ${p.target}`}
        </span>
      </div>
      <div className="relative h-2.5 overflow-hidden rounded-full bg-muted">
        <span className={cn("bar-draw absolute inset-y-0 left-0 rounded-full", p.review ? "bg-go" : "bg-primary")} style={{ width: `${pct}%` }} />
      </div>
      <p className="text-sm text-muted-foreground">
        {p.review
          ? "Цель стажировки набрана — кураторы проверят результат и сообщат в боте."
          : "Зачёт идёт по тому, что тебе оплатили выплатой: наберёшь цель — стажировка закроется сама."
            + ` Всё сверх цели оплачивается как обычно.${p.pending ? ` Ещё ${p.pending} шт. на проверке.` : ""}`}
      </p>
    </section>
  );
}
