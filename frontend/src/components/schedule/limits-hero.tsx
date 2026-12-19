"use client";

import { Check, Clock3, Lock, Target } from "lucide-react";
import type { DayVolumeSummary, LimitDay } from "@/lib/api";
import { addDays, dayMonth, plural } from "@/lib/format";
import { moscowToday } from "@/lib/hooks";
import { cn } from "@/lib/utils";

const LOW_SHARE = 0.15  // «мало остатка» — янтарь (как LOW_SHARE в backend/app/limits.py)

/** 01.12: the reference palette of the limits system — the accent colours of its data. The surfaces take the app
 * theme (09.12): before, the limit cards stayed light on the dark screen. */
export const LIMITS = {
  accent: "#8A8DF6",
  hint: "#5D60C8",
  mint: "#7CE7A2",
  mintDark: "#123B26",
  amber: "#F5B84C",
  danger: "#F04438",
  track: "#E4E6F2",
};


/** The chip colours in both themes: on the dark screen the accents themselves are the text. */
const CHIP = {
  neutral: "bg-foreground/[0.07] text-foreground",
  go: "bg-[#7CE7A2]/35 text-[#123B26] dark:bg-[#7CE7A2]/15 dark:text-[#7CE7A2]",
  wait: "bg-[#8A8DF6]/15 text-[#5D60C8] dark:bg-[#8A8DF6]/20 dark:text-[#B4B6FF]",
  danger: "bg-cancel-soft text-cancel",
};

const num = (n: number) => n.toLocaleString("ru-RU");

/** The day-card chip of the limits system (the day sheet). */
export function LimitChip({ state }: { state: LimitDay["state"] }) {
  if (state === "full") {
    return (
      <span className={cn("flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold", CHIP.neutral)}>
        <Lock className="size-3" /> Лимит заполнен
      </span>
    );
  }
  if (state === "done" || state === "allowed") {
    return (
      <span className={cn("pop flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold", CHIP.go)}>
        <Check className="size-3" strokeWidth={3} /> {state === "done" ? "Выполнено" : "Разрешено выйти"}
      </span>
    );
  }
  if (state === "requested") {
    return (
      <span className={cn("flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold", CHIP.wait)}>
        <Clock3 className="size-3" /> Запрос отправлен
      </span>
    );
  }
  if (state === "rejected") {
    return (
      <span className={cn("flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold", CHIP.danger)}>
        Отклонён
      </span>
    );
  }
  return null;
}

/** 19.12 (ТЗ индикации объёма дня): единая шкала цвета «Сделано» и бейджа % (§4.2 ТЗ) — одна для обеих тем. */
type Tone = "go" | "wait" | "cancel" | "neutral";
function doneTone(pct: number | null, past: boolean): Tone {
  if (pct == null) return "neutral";
  if (pct >= 95) return "go";
  if (pct >= 80) return "wait";
  return past ? "cancel" : "neutral";
}
const TONE_BAR: Record<Tone, string> = { go: LIMITS.mint, wait: LIMITS.amber, cancel: LIMITS.danger, neutral: LIMITS.accent };
const TONE_CHIP: Record<Tone, string> = {
  go: "bg-go-soft text-go", wait: "bg-wait-soft text-wait", cancel: "bg-cancel-soft text-cancel",
  neutral: "bg-foreground/[0.07] text-muted-foreground",
};

/** The two-layer day bar (§5.1 ТЗ): bottom — requested (accent, translucent), top — done (scale colour);
 * a vertical notch marks the team limit when the day is over it. Future days: one layer requested/limit. */
function VolumeBar({ requested, done, limit, past, future }: {
  requested: number; done: number; limit: number | null; past: boolean; future: boolean;
}) {
  const track = Math.max(requested, limit ?? 0, 1);
  const over = limit != null && requested > limit;
  const tone = doneTone(requested > 0 ? Math.round((done * 100) / requested) : null, past);
  const fillPct = limit ? Math.min(100, (requested / Math.max(limit, 1)) * 100) : 0;
  const fillColor = over ? LIMITS.danger : (limit && limit - requested <= limit * LOW_SHARE) ? LIMITS.amber : LIMITS.accent;
  return (
    <span className="relative block h-1.5 flex-1 overflow-hidden rounded-full bg-foreground/[0.08]">
      {future ? (
        limit != null && (
          <span className="block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
                style={{ width: `${Math.max(fillPct, requested > 0 ? 4 : 0)}%`, background: fillColor }} />
        )
      ) : (
        <>
          <span className="absolute inset-y-0 left-0 rounded-full" style={{ width: `${(requested / track) * 100}%`, background: LIMITS.accent, opacity: 0.45 }} />
          <span className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
                style={{ width: `${Math.min(100, (done / track) * 100)}%`, background: TONE_BAR[tone] }} />
        </>
      )}
      {over && (
        <span aria-hidden className="absolute inset-y-0 w-[2px] bg-foreground/70" style={{ left: `${((limit ?? 0) / track) * 100}%` }} />
      )}
    </span>
  );
}

/** 19.12 (ТЗ индикации): the day line of the week list — one visual language everywhere: «Запрошено / Сделано /
 * Лимит / %». Staff always see the figures (even with the limits system off); an employee sees them with the
 * visibility toggle or the personal history toggle, otherwise the compact statuses stay. No blind locks. */
export function DayVolumeBar({ limit, past, today, staff }: {
  limit: LimitDay; past: boolean; today: boolean; staff?: boolean;
}) {
  const figures = !!staff || limit.reserved != null || limit.done != null || limit.limit != null;
  const state = limit.state;
  if (!figures) {
    // цифры скрыты настройкой — осмысленная шкала объёма (§7.3, 19.12): личные статусы отдельно,
    // заполненность дня — «мало/средний/много объёма» / «лимит заполнен» по fill_level (без раскрытия цифр).
    const personal = state === "allowed" ? { text: "Разрешено выйти", cls: "text-go", icon: null }
      : state === "done" ? { text: "Выполнено", cls: "text-go", icon: <Check className="size-3" strokeWidth={3} /> }
      : state === "rejected" ? { text: "Запрос отклонён", cls: "text-cancel", icon: null }
      : state === "requested" ? { text: "Запрос отправлен", cls: "text-foreground", icon: null }
      : null;
    const fill = limit.fill_level;
    const volume = (state === "full" || fill === "full")
      ? { text: limit.my_request ? "Запрос отправлен" : "Лимит заполнен", cls: "text-muted-foreground", icon: <Lock className="size-3" /> }
      : fill === "high" ? { text: "Много объёма", cls: "text-wait font-semibold", icon: null }
      : fill === "mid" ? { text: "Средний объём", cls: "text-muted-foreground", icon: null }
      : fill === "low" ? { text: "Мало объёма", cls: "text-go", icon: null }
      : null;
    const note = personal ?? volume;
    if (!note || (past && !today)) return null;
    return (
      <span className="mt-1.5 flex items-center gap-2">
        <span className="flex-1" />
        <span className={cn("flex shrink-0 items-center gap-1 text-xs tabular", note.cls)}>{note.icon}{note.text}</span>
      </span>
    );
  }
  const requested = limit.reserved ?? 0;
  const done = limit.done ?? 0;
  const lim = limit.limit;
  const over = limit.over ?? (lim != null ? Math.max(0, requested - lim) : 0);
  const available = limit.available ?? (lim != null ? Math.max(0, lim - requested) : null);
  const pct = limit.pct_done ?? (requested > 0 ? Math.round((done * 100) / requested) : null);
  const future = !past && !today;
  const tone = doneTone(pct, past);

  if (future) {
    return (
      <span className="mt-1.5 flex items-center gap-2">
        {lim != null ? <VolumeBar requested={requested} done={done} limit={lim} past={past} future /> : <span className="flex-1" />}
        <span className="flex shrink-0 items-center gap-1.5 text-xs tabular text-muted-foreground">
          <span>Запрошено <b className="text-foreground">{num(requested)}</b>{lim != null && <> / {num(lim)}</>}</span>
          {lim != null && (over > 0
            ? <b className="text-cancel">+{num(over)} сверх</b>
            : available != null && <span className={cn(available <= lim * LOW_SHARE && "font-semibold text-wait")}>ост. {num(available)}</span>)}
        </span>
      </span>
    );
  }
  if (requested === 0 && done === 0) {
    return <span className="mt-1.5 block text-xs text-muted-foreground tabular">Запрошено 0 шт.</span>;
  }
  return (
    <span className="mt-1.5 flex items-center gap-2">
      <VolumeBar requested={requested} done={done} limit={lim} past={past} future={false} />
      <span className="flex shrink-0 items-center gap-1.5 text-xs tabular text-muted-foreground">
        <span>Сделано <b className="text-foreground">{num(done)}</b> / {num(requested)}</span>
        {pct != null && (
          <span className={cn("flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-bold", TONE_CHIP[tone])}>
            {pct >= 95 && <Check className="size-2.5" strokeWidth={3} />}{pct}%
          </span>
        )}
        {lim != null && (over > 0
          ? <b className="text-cancel">+{num(over)} сверх лим.</b>
          : state === "full" ? <span>Полон · {num(requested)}/{num(lim)}</span>
          : <span>лим. {num(lim)}</span>)}
        {(state === "requested" || state === "rejected" || state === "allowed") && <LimitChip state={state} />}
      </span>
    </span>
  );
}

/** 19.12: LimitDay of the week → the card's summary (the day sheet has no admin volume_summary). */
export function summaryOfDay(d: LimitDay): DayVolumeSummary {
  return {
    requested: d.reserved ?? 0, done: d.done ?? 0, pending_fact: d.pending_fact ?? 0, people: d.people ?? 0,
    limit: d.limit, available: d.available, over: d.over ?? 0,
    pct_done: d.pct_done ?? null, pct_fill: d.pct_fill ?? null,
  };
}

/** 19.12 (ТЗ индикации, §5.2): the single day-volume card — the day sheet (ALWAYS, even when the viewer is
 * booked on the day or the day is full) and the admin «День / Распред / Распределение». Three cells, a % badge,
 * the two-layer bar with the limit notch. `scope="network"` — a trainer's sphere with the team limit for reference. */
export function DayVolumeCard({ v, mode, dateIso, scope = "team", compact, className }: {
  v: DayVolumeSummary; mode: "past" | "today" | "future"; dateIso: string;
  scope?: "team" | "network"; compact?: boolean; className?: string;
}) {
  const future = mode === "future";
  const tone = doneTone(v.pct_done, mode === "past");
  const badge = v.over > 0
    ? { text: `+${num(v.over)} сверх лим.`, cls: TONE_CHIP.cancel }
    : future
      ? (v.pct_fill != null ? { text: `Заполнен ${v.pct_fill}%`, cls: TONE_CHIP.neutral } : null)
      : v.pct_done != null
        ? { text: `${v.pct_done}% выполнено`, cls: TONE_CHIP[tone] }
        : null;
  const cell = "min-w-0 rounded-xl bg-muted/60 px-2.5 py-2";
  const label = "text-[11px] text-muted-foreground";
  const value = cn("font-display font-semibold tabular", compact ? "text-base" : "text-lg");
  const sub = "mt-0.5 block text-[11px] text-muted-foreground";
  const dayLabel = dateIso === moscowToday() ? "сегодня" : dateIso === addDays(moscowToday(), 1) ? "завтра" : null;
  return (
    <section className={cn("rounded-2xl bg-muted/50", compact ? "space-y-2 p-3" : "space-y-3 p-3.5", className)}>
      <span className="flex items-center justify-between gap-2">
        <span className={cn("flex min-w-0 items-center gap-1.5 font-medium text-foreground", compact ? "text-[13px]" : "text-sm")}>
          <Target className="size-3.5 shrink-0" style={{ color: LIMITS.accent }} />
          <span className="truncate">
            {scope === "network" ? "Объём вашей сети" : "Объём дня"} · {dayMonth(dateIso)}
            {dayLabel && <span className="text-muted-foreground"> ({dayLabel})</span>}
          </span>
        </span>
        {badge && (
          <span className={cn("flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-bold tabular", badge.cls)}>
            {!future && v.over === 0 && (v.pct_done ?? 0) >= 95 && <Check className="size-3" strokeWidth={3} />}
            {badge.text}
          </span>
        )}
      </span>
      <span className="grid grid-cols-3 gap-2">
        <span className={cell}>
          <span className={label}>Запрошено</span>
          <span className={cn(value, "block")}>{num(v.requested)} <span className="text-xs font-normal text-muted-foreground">шт.</span></span>
          <span className={sub}>{v.people} {plural(v.people, "человек", "человека", "человек")}</span>
        </span>
        <span className={cell}>
          <span className={label}>{future ? "Доступно" : "Сделано"}</span>
          <span className={cn(value, "block", !future && v.pct_done != null && (v.pct_done >= 95 ? "text-go" : v.pct_done < 80 && mode === "past" ? "text-cancel" : ""))}>
            {num(future ? (v.available ?? 0) : v.done)} <span className="text-xs font-normal text-muted-foreground">шт.</span>
          </span>
          <span className={sub}>
            {future
              ? (v.over > 0 ? `перебор +${num(v.over)} шт.` : "свободный остаток")
              : v.pending_fact > 0 ? `ещё ${num(v.pending_fact)} на пров.` : "принято по отчётам"}
          </span>
        </span>
        <span className={cell}>
          <span className={label}>Лимит команды</span>
          <span className={cn(value, "block")}>{v.limit != null ? num(v.limit) : "—"} {v.limit != null && <span className="text-xs font-normal text-muted-foreground">шт.</span>}</span>
          <span className={sub}>
            {v.limit == null ? "выключен"
              : v.over > 0 ? `перебор +${num(v.over)} шт.`
              : scope === "network" && v.team_requested != null ? `вся команда: ${num(v.team_requested)} / ${num(v.limit)}`
              : v.available != null ? `ост. ${num(v.available)} шт.` : "для всей команды"}
          </span>
        </span>
      </span>
      <VolumeBar requested={v.requested} done={v.done} limit={v.limit} past={mode === "past"} future={future} />
    </section>
  );
}
