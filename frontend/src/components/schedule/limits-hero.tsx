"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronLeft, ChevronRight, Clock3, Lock, Target, X } from "lucide-react";
import type { Day, LimitDay, Week } from "@/lib/api";
import { WEEKDAYS_SHORT, parseDay, weekRange } from "@/lib/format";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

/** 01.12: the reference palette — scoped to the limits block, the app theme stays untouched. */
const C = {
  header: "#151A2C",
  card: "#1F2540",
  pill: "#232A45",
  accent: "#8A8DF6",
  hint: "#5D60C8",
  mint: "#7CE7A2",
  mintDark: "#123B26",
  amber: "#F5B84C",
  danger: "#F04438",
  dangerSoft: "#FEE2E2",
  track: "#E4E6F2",
  text: "#171C33",
  sub: "#9BA1B4",
  selected: "#ECEEFB",
};

const num = (n: number) => n.toLocaleString("ru-RU");

/** count-up: the numbers spring to their new value on every reload */
function useCountUp(target: number | null | undefined, ms = 450): number | null {
  const [v, setV] = useState(target ?? 0);
  const last = useRef(target ?? 0);
  useEffect(() => {
    if (target == null) return;
    const from = last.current;
    last.current = target;
    if (from === target) { setV(target); return; }
    let raf = 0;
    const t0 = performance.now();
    const tick = (t: number) => {
      const p = Math.min(1, (t - t0) / ms);
      setV(Math.round(from + (target - from) * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [target, ms]);
  return target == null ? null : v;
}

function Bar({ value, max, gradient }: { value: number; max: number; gradient: string }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  return (
    <span className="block h-2.5 overflow-hidden rounded-full" style={{ background: C.track }}>
      <span className="block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
            style={{ width: `${pct}%`, background: gradient }} />
    </span>
  );
}

/** The dark week header of the limits system: the goal card with BOTH metrics and the 7 day pills. */
export function LimitsHero({ week, offset, setOffset, selected, onPick }: {
  week: Week | null;
  offset: number;
  setOffset: (n: number) => void;
  selected: string | null;
  onPick: (d: Day) => void;
}) {
  const info = week?.limits;
  const [hint, setHint] = useState(true);
  const limit = info?.week?.limit ?? 0;
  const done = useCountUp(info?.week?.done);
  const requested = useCountUp(info?.week?.requested);
  const reached = (info?.week?.done ?? 0) >= limit && limit > 0;
  const byDate = new Map((info?.days ?? []).map((d) => [d.date, d]));

  return (
    <section className="overflow-hidden rounded-[28px] p-5 text-white shadow-lift-strong md:p-6" style={{ background: C.header }}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-sm" style={{ color: C.sub }}>{offset === 0 ? "Эта неделя" : "Следующая неделя"}</p>
          <h1 className="mt-1 font-display text-[1.75rem] leading-tight font-bold md:text-[2rem]">
            {week ? weekRange(week.start, week.end) : " "}
          </h1>
        </div>
        <div className="flex gap-1.5">
          <button aria-label="Эта неделя" disabled={offset === 0} onClick={() => setOffset(0)}
                  className="press grid size-10 place-items-center rounded-full bg-white/10 hover:bg-white/15 disabled:opacity-30">
            <ChevronLeft className="size-5" />
          </button>
          <button aria-label="Следующая неделя" disabled={offset === 1} onClick={() => setOffset(1)}
                  className="press grid size-10 place-items-center rounded-full bg-white/10 hover:bg-white/15 disabled:opacity-30">
            <ChevronRight className="size-5" />
          </button>
        </div>
      </div>

      <div className="mt-4 rounded-[20px] p-4" style={{ background: C.card }}>
        <div className="flex items-center gap-2.5">
          <span className="grid size-9 shrink-0 place-items-center rounded-xl" style={{ background: `${C.accent}22` }}>
            <Target className="size-5" style={{ color: C.accent }} />
          </span>
          <span className="flex-1 text-sm font-medium" style={{ color: C.sub }}>Общая цель на неделю</span>
          {reached && (
            <span className="pop grid size-7 place-items-center rounded-full" style={{ background: C.mint }}>
              <Check className="size-4" strokeWidth={3} style={{ color: C.mintDark }} />
            </span>
          )}
        </div>
        <p className="mt-3 font-display text-[26px] leading-none font-bold tabular">
          {requested == null ? "—" : num(requested)} <span style={{ color: C.sub }}>/ {limit ? num(limit) : "—"}</span>
        </p>
        <div className="mt-3 space-y-1.5">
          <Bar value={info?.week?.requested ?? 0} max={limit} gradient={`linear-gradient(90deg, #9FA3FF, #C9CCFF)`} />
          <Bar value={info?.week?.done ?? 0} max={limit} gradient={C.mint} />
        </div>
        <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-[13px]">
          <span className="flex items-center gap-1.5">
            <span className="size-2 rounded-full" style={{ background: C.mint }} />
            <span style={{ color: C.sub }}>Сделано:</span> <b className="tabular">{done == null ? "скрыто" : num(done)}</b>
          </span>
          <span className="flex items-center gap-1.5">
            <span className="size-2 rounded-full" style={{ background: C.accent }} />
            <span style={{ color: C.sub }}>Запросили:</span> <b className="tabular">{requested == null ? "скрыто" : num(requested)}</b>
          </span>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-7 gap-1.5">
        {(week?.days ?? Array.from({ length: 7 }, () => null)).map((day, i) => {
          if (!day) return <span key={i} className="h-[4.25rem] rounded-2xl bg-white/5" />;
          const ld = byDate.get(day.date);
          const isSel = selected === day.date;
          const { d } = parseDay(day.date);
          return (
            <button key={day.date} disabled={day.is_past && !day.my_shift}
                    onClick={() => { tapHaptic(); onPick(day); }}
                    className={cn("press flex h-[4.25rem] flex-col items-center justify-center gap-0.5 rounded-2xl text-xs",
                      day.is_past && "opacity-35")}
                    style={{ background: isSel ? "#FFFFFF" : C.pill, color: isSel ? C.text : "#FFFFFF" }}>
              <span style={{ color: isSel ? C.sub : C.sub }}>{WEEKDAYS_SHORT[i]}</span>
              <span className="font-display text-lg leading-none font-semibold">{d}</span>
              <StatusDot state={ld?.state} />
            </button>
          );
        })}
      </div>

      {hint && (
        <div className="mt-4 flex items-start gap-2 rounded-2xl bg-white px-3.5 py-2.5 text-[15px]" style={{ color: C.hint }}>
          <p className="flex-1">Лимит команды на день считается автоматически: записи и заявки резервируют объём. При нуле — запросите разрешение.</p>
          <button aria-label="Скрыть подсказку" className="rounded-full p-1 hover:bg-black/5" onClick={() => setHint(false)}>
            <X className="size-4" />
          </button>
        </div>
      )}
    </section>
  );
}

function StatusDot({ state }: { state?: LimitDay["state"] }) {
  if (state === "full") return <Lock className="mt-0.5 size-3" style={{ color: C.sub }} />;
  const color = state === "done" || state === "allowed" ? C.mint
    : state === "low" ? C.amber
    : state === "requested" ? C.accent
    : state === "rejected" ? C.danger
    : C.sub;
  return <span className={cn("mt-1 size-1.5 rounded-full", state === "requested" && "animate-pulse")}
               style={{ background: color, opacity: state === "open" || !state ? 0.4 : 1 }} />;
}

/** The day-card chip of the limits system (shared by the week list and the day sheet). */
export function LimitChip({ state }: { state: LimitDay["state"] }) {
  if (state === "full") {
    return (
      <span className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold" style={{ background: C.selected, color: C.text }}>
        <Lock className="size-3" /> Лимит заполнен
      </span>
    );
  }
  if (state === "done" || state === "allowed") {
    return (
      <span className="pop flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold" style={{ background: `${C.mint}33`, color: C.mintDark }}>
        <Check className="size-3" strokeWidth={3} /> {state === "done" ? "Выполнено" : "Разрешено выйти"}
      </span>
    );
  }
  if (state === "requested") {
    return (
      <span className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold" style={{ background: `${C.accent}22`, color: C.hint }}>
        <Clock3 className="size-3" /> Запрос отправлен
      </span>
    );
  }
  if (state === "rejected") {
    return (
      <span className="flex items-center gap-1 rounded-full px-2.5 py-1 text-xs font-semibold" style={{ background: C.dangerSoft, color: C.danger }}>
        Отклонён
      </span>
    );
  }
  return null;
}

/** The limits line inside an existing day card: goal, reserve bar, «Доступно», who goes out. */
export function LimitLine({ limit, going }: { limit: LimitDay; going: number }) {
  const numbers = limit.limit != null;
  const low = limit.state === "low";
  const available = useCountUp(limit.available);
  const reserved = limit.reserved ?? 0;
  return (
    <span className={cn("mt-2 block space-y-1.5 rounded-2xl px-3 py-2.5", limit.state === "full" && "opacity-70")}
          style={{ background: limit.state === "full" ? C.selected : "#F2F3F8" }}>
      <span className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[13px] font-medium" style={{ color: C.text }}>
          <Target className="size-3.5" style={{ color: C.accent }} />
          {numbers ? <>Цель на день: <b className="tabular">{num(limit.limit!)}</b></> : "Лимит команды на день"}
        </span>
        <LimitChip state={limit.state} />
      </span>
      {numbers && (
        <>
          <span className="flex items-center gap-2">
            <span className="h-1.5 flex-1 overflow-hidden rounded-full" style={{ background: C.track }}>
              <span className="block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
                    style={{ width: `${Math.min(100, (reserved / Math.max(limit.limit!, 1)) * 100)}%`,
                             background: low ? C.amber : `linear-gradient(90deg, #9FA3FF, #C9CCFF)` }} />
            </span>
            <span className="text-xs font-semibold tabular" style={{ color: C.sub }}>{num(reserved)} / {num(limit.limit!)}</span>
          </span>
          <span className="flex items-center justify-between gap-2 text-[13px]">
            <span className="font-semibold" style={{ color: low ? C.amber : C.hint }}>
              {limit.state === "full" ? "Свободного объёма нет" : <>Доступно: <span className="tabular">{available == null ? "—" : num(available)}</span></>}
            </span>
            <span style={{ color: C.sub }}>Выходят: {going}</span>
          </span>
        </>
      )}
      {!numbers && going > 0 && (
        <span className="block text-[13px]" style={{ color: C.sub }}>Выходят: {going}</span>
      )}
    </span>
  );
}
