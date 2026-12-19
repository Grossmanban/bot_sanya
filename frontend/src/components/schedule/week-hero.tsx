"use client";

import { useRef } from "react";
import { Camera, Check, ChevronLeft, ChevronRight, Info, Lock, RotateCcw } from "lucide-react";
import type { Day, LimitDay, NormProgress, Week } from "@/lib/api";
import { STATUS_META, WEEKDAYS_SHORT, accepted, dayMonth, dayState, earnedPay, isGoing, parseDay, planText, plural, rub, timeRange, weekRange } from "@/lib/format";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { LIMITS } from "./limits-hero";
import { deadlineText } from "../report/report-block";

const num = (n: number) => n.toLocaleString("ru-RU");
const PLANNED = "linear-gradient(90deg, #9FA3FF, #C9CCFF)";

/** 10.12: the colours of the «Норма выходов» indicator by its state — shared with the cheat sheet (`norm-sheet.tsx`) */
export const NORM_COLOR = { ok: LIMITS.mint, progress: LIMITS.amber, risk: LIMITS.danger } as const;
export const days = (n: number) => plural(n, "день", "дня", "дней");
export const exits = (n: number) => plural(n, "выход", "выхода", "выходов");

/** 10.12: the line under the indicator's segments — how much is left to book this week */
export function normStatus(n: NormProgress): string {
  if (n.state === "ok") return n.done > n.required ? `закрыта · +${n.done - n.required} сверх нормы` : "закрыта";
  if (n.state === "risk") {
    return n.days_left ? `ещё ${n.left} ${exits(n.left)}, а дней — ${n.days_left}` : "неделя прошла — норма не закрыта";
  }
  return `осталось записаться на ${n.left} ${days(n.left)}`;
}

/** 10.12 (просьба заказчика): «Норма выходов» — how many of the week's exits are booked against the norm. Amber
 * while there is still time, red when the days left can't cover what is missing, mint with a check once it is met.
 * The rule is the Monday check's (`violations.norm_of`); a tap opens the cheat sheet. Null — the person has no
 * norm («без штрафов», «не требовать график», «Не работаю», a manager), and there is nothing to show. */
function NormRow({ norm, onOpen, className }: { norm: NormProgress; onOpen: () => void; className?: string }) {
  const color = NORM_COLOR[norm.state];
  const filled = Math.min(norm.done, norm.required);
  return (
    <button type="button" onClick={onOpen}
            className={cn("press -mx-2 flex w-[calc(100%+1rem)] items-center gap-3 rounded-2xl px-2 py-1.5 text-left", className)}>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline justify-between gap-3">
          <span className="text-[13px] font-medium text-hero-muted">Норма выходов</span>
          <span className="flex items-center gap-1 text-sm font-semibold tabular" style={{ color }}>
            {norm.state === "ok" && <Check className="size-4" strokeWidth={3} />}
            {filled} из {norm.required}
          </span>
        </span>
        <span className="mt-2 flex items-center gap-2.5">
          {norm.required <= 7 && (
            <span className="flex min-w-0 flex-1 gap-1" aria-hidden>
              {Array.from({ length: norm.required }, (_, i) => (
                <span key={i} className="h-1.5 flex-1 rounded-full"
                      style={{ background: i < filled ? color : "rgba(255, 255, 255, 0.16)" }} />
              ))}
            </span>
          )}
          <span className="shrink-0 text-xs font-medium" style={{ color }}>{normStatus(norm)}</span>
        </span>
      </span>
      <Info className="size-4 shrink-0 text-hero-muted" />
    </button>
  );
}

/** 09.12: the one header of the «График» tab — the week, its limit in a single line, seven days and, when a shift
 * day has come, the report button. Before, the limit card and two hints filled the whole first screen and the day
 * list began below the fold. A horizontal stroke turns the week over (left — the next one, right — this one). */
export function WeekHero({ week, offset, setOffset, selected, onPick, due, onReport, onNorm }: {
  week: Week | null;
  offset: number;
  setOffset: (n: number) => void;
  selected: string | null;
  onPick: (d: Day) => void;
  /** the days whose report can be sent right now */
  due: Day[];
  onReport: (d: Day) => void;
  /** 10.12: the «Норма выходов» indicator is tapped */
  onNorm: () => void;
}) {
  const info = week?.limits?.enabled ? week.limits : null;
  const touch = useRef<{ x: number; y: number } | null>(null);

  const going = week?.days.filter((d) => isGoing(d.my_shift)) ?? [];
  const volume = going.reduce((s, d) => s + (d.my_shift?.volume ?? 0), 0);
  const pay = going.reduce((s, d) => s + (d.my_shift?.expected_pay ?? 0), 0);
  const summary = !week
    ? "\u00a0"
    : going.length
      ? `${going.length} ${plural(going.length, "смена", "смены", "смен")} · ${volume} шт.${pay ? ` · ≈ ${rub(pay)}` : ""}`
      : offset === 0 ? "Выходов на этой неделе нет" : "Выходов на следующей неделе нет";

  // 10.12: «Сколько я заработал на этой неделе» (решение заказчика 09.12) — the pay of the week's accepted reports,
  // one line under the summary. Only on the current week, and only when there is a shift to earn on or one already
  // paid: a week without shifts says so in the summary, and the next one can't have been paid yet
  const earned = week?.days.reduce((s, d) => s + earnedPay(d.my_shift), 0) ?? 0;
  const showEarned = offset === 0 && !!week?.days.some((d) => isGoing(d.my_shift) || accepted(d.my_shift));
  const norm = week?.norm ?? null;

  const limit = info?.week?.limit ?? null;
  const requested = info?.week?.requested ?? null;
  const done = info?.week?.done ?? null;
  const share = (v: number | null) => (limit && v != null ? Math.min(100, (v / limit) * 100) : 0);
  const byDate = new Map((info?.days ?? []).map((d) => [d.date, d]));

  return (
    <section
      className="relative overflow-hidden rounded-[28px] bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6"
      onTouchStart={(e) => {
        const t = e.touches[0];
        touch.current = t ? { x: t.clientX, y: t.clientY } : null;
      }}
      onTouchEnd={(e) => {
        const start = touch.current;
        touch.current = null;
        const t = e.changedTouches[0];
        if (!start || !t) return;
        const dx = t.clientX - start.x;
        const dy = t.clientY - start.y;
        // a confident horizontal stroke, away from the iOS back edge
        if (start.x > 28 && Math.abs(dx) >= 56 && Math.abs(dx) > Math.abs(dy) * 1.6) setOffset(dx < 0 ? 1 : 0);
      }}
    >
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <p className="flex items-center gap-2 text-sm text-hero-muted">
            {offset === 0 ? "Эта неделя" : "Следующая неделя"}
            <span className="flex gap-1" aria-hidden>
              <span className={cn("size-1 rounded-full", offset === 0 ? "bg-hero-foreground" : "bg-hero-foreground/30")} />
              <span className={cn("size-1 rounded-full", offset === 1 ? "bg-hero-foreground" : "bg-hero-foreground/30")} />
            </span>
          </p>
          <h1 className="mt-1 font-display text-[1.75rem] leading-tight font-semibold md:text-[2rem]">
            {week ? weekRange(week.start, week.end) : "\u00a0"}
          </h1>
          <p className="mt-1.5 text-[13px] text-hero-muted">{summary}</p>
        </div>
        <div className="flex shrink-0 gap-1.5">
          <HeroButton label="Эта неделя" disabled={offset === 0} onClick={() => setOffset(0)}>
            <ChevronLeft className="size-5" />
          </HeroButton>
          <HeroButton label="Следующая неделя" disabled={offset === 1} onClick={() => setOffset(1)}>
            <ChevronRight className="size-5" />
          </HeroButton>
        </div>
      </div>

      {showEarned && (
        <div className="mt-4 flex items-baseline justify-between gap-3">
          <span className="text-[13px] font-medium text-hero-muted">Заработано по отчётам</span>
          <span className={cn("text-sm font-semibold tabular", !earned && "text-hero-muted")}>{rub(earned)}</span>
        </div>
      )}

      {norm && <NormRow norm={norm} onOpen={onNorm} className={showEarned ? "mt-2.5" : "mt-3"} />}

      {info && (
        <div className={cn("mt-4", showEarned && "mt-3", norm && "mt-2.5")}>
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-[13px] font-medium text-hero-muted">Лимит недели</span>
            <span className="text-sm font-semibold tabular">
              {requested == null
                ? "числа скрыты"
                : <>
                    {num(requested)}
                    <span className="text-hero-muted"> из {limit != null ? `${num(limit)} шт.` : "—"}</span>
                  </>}
            </span>
          </div>
          <div className="relative mt-2 h-1.5 overflow-hidden rounded-full bg-white/12">
            <span
              className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
              style={{ width: `${share(requested)}%`, background: PLANNED }}
            />
            <span
              className="absolute inset-y-0 left-0 rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
              style={{ width: `${share(done)}%`, background: LIMITS.mint }}
            />
          </div>
          {/* 19.12: плотнее — на 390 px легенда и процент помещаются одной строкой, список дней начинается выше */}
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-hero-muted">
            <span className="flex items-center gap-1.5">
              <span className="size-2 shrink-0 rounded-full" style={{ background: "#B4B6FF" }} />
              Запланировано <b className="font-semibold text-hero-foreground tabular">{requested == null ? "скрыто" : num(requested)}</b>
            </span>
            <span className="flex items-center gap-1.5">
              <span className="size-2 shrink-0 rounded-full" style={{ background: LIMITS.mint }} />
              Сделано <b className="font-semibold text-hero-foreground tabular">{done == null ? "скрыто" : num(done)}</b>
            </span>
            {/* 19.12 (ТЗ индикации, §5.3): процент выполнения недели рядом с лимитом, тем же цветовым правилом */}
            {info?.week?.pct_done != null && (
              <span className="flex items-center gap-1 font-semibold tabular"
                    style={{ color: info.week.pct_done >= 95 ? LIMITS.mint : info.week.pct_done >= 80 ? LIMITS.amber : undefined }}>
                {info.week.pct_done >= 95 && <Check className="size-3.5" strokeWidth={3} />}
                Выполнено {info.week.pct_done}%
              </span>
            )}
            {limit != null && limit > 0 && (done ?? 0) >= limit && (
              <span className="pop ml-auto flex items-center gap-1 font-semibold" style={{ color: LIMITS.mint }}>
                <Check className="size-3.5" strokeWidth={3} /> Неделя выполнена
              </span>
            )}
          </p>
        </div>
      )}

      <div className="mt-4 grid grid-cols-7 gap-1.5">
        {(week?.days ?? Array.from({ length: 7 }, () => null)).map((day, i) => {
          if (!day) return <span key={i} className="h-[3.4rem] rounded-2xl bg-white/5" />;
          const isSel = selected === day.date;
          const disabled = day.is_past && !day.my_shift;
          return (
            <button
              key={day.date}
              disabled={disabled}
              onClick={() => { tapHaptic(); onPick(day); }}
              className={cn(
                "press relative flex h-[3.4rem] flex-col items-center justify-center gap-1 rounded-2xl",
                day.is_today ? "bg-white text-hero shadow-[0_8px_20px_-8px_rgba(0,0,0,0.55)]" : "bg-white/[0.07] hover:bg-white/[0.12]",
                isSel && !day.is_today && "ring-2 ring-white/50",
                isSel && day.is_today && "ring-2 ring-white/50 ring-offset-2 ring-offset-hero",
                disabled && "opacity-35",
              )}
            >
              <span className={cn("text-[11px] leading-none", day.is_today ? "text-hero/55" : "text-hero-muted")}>{WEEKDAYS_SHORT[i]}</span>
              <span className="font-display text-[17px] leading-none font-semibold">{parseDay(day.date).d}</span>
              <DayMark day={day} limit={byDate.get(day.date)} />
            </button>
          );
        })}
      </div>

      {due.slice(0, 2).map((d) => {
        const shift = d.my_shift!;
        const back = shift.report!.state === "needs_fix";
        // «до 00:00» is the usual deadline — it takes no room; another time is worth showing
        const deadline = deadlineText(shift.report!.deadline, d.date);
        // 10.12: the same room above the button as the card has under it (20 px); before — 12 px over the day numbers
        return (
          <button
            key={d.date}
            onClick={() => { tapHaptic(); onReport(d); }}
            className="press mt-5 flex w-full items-center gap-3 rounded-2xl bg-white p-3 text-left text-hero shadow-lift"
          >
            <span className="grid size-10 shrink-0 place-items-center rounded-xl" style={{ background: "rgba(124,231,162,0.3)", color: LIMITS.mintDark }}>
              {back ? <RotateCcw className="size-5" /> : <Camera className="size-5" />}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[15px] leading-tight font-semibold">
                {back ? "Отчёт вернули — сдай заново" : d.is_today ? "Сдать отчёт за сегодня" : `Сдать отчёт за ${dayMonth(d.date)}`}
              </span>
              <span className="mt-0.5 block truncate text-xs text-hero/60">
                {timeRange(shift)} · {planText(shift)}{deadline === "до 00:00" ? "" : ` · ${deadline}`}
              </span>
            </span>
            <ChevronRight className="size-5 shrink-0 opacity-60" />
          </button>
        );
      })}
      {due.length > 2 && (
        <p className="mt-2 text-xs text-hero-muted">Ещё отчёта: {due.length - 2} — эти дни отмечены в списке ниже</p>
      )}
    </section>
  );
}

function HeroButton({ label, disabled, onClick, children }: {
  label: string; disabled: boolean; onClick: () => void; children: React.ReactNode;
}) {
  return (
    <button
      aria-label={label}
      disabled={disabled}
      onClick={onClick}
      className="press grid size-10 place-items-center rounded-full bg-white/10 hover:bg-white/15 disabled:opacity-30"
    >
      {children}
    </button>
  );
}

/** The mark under the day number: the day's limit state when the limits are on (a lock when it is full), else the
 * state of the person's own shift. An open day with a shift keeps the shift's colour. */
function DayMark({ day, limit }: { day: Day; limit?: LimitDay }) {
  const shiftDot = () => {
    const state = dayState(day.my_shift);
    return <span className={cn("mt-0 size-1.5 rounded-full", state === "none" ? "bg-current opacity-30" : STATUS_META[state].dot)} />;
  };
  if (!limit || limit.state === "open") return shiftDot();
  if (limit.state === "full") return <Lock className={cn("mt-0 size-3", day.is_today ? "text-hero/50" : "text-hero-muted")} />;
  const color = limit.state === "done" || limit.state === "allowed" ? LIMITS.mint
    : limit.state === "low" ? LIMITS.amber
    : limit.state === "requested" ? LIMITS.accent
    : LIMITS.danger;
  return (
    <span
      className={cn("mt-0 size-1.5 rounded-full", limit.state === "requested" && "animate-pulse")}
      style={{ background: color }}
    />
  );
}
