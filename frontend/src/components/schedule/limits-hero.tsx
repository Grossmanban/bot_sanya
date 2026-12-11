"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Clock3, Lock, Target } from "lucide-react";
import type { LimitDay } from "@/lib/api";
import { cn } from "@/lib/utils";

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

/** 09.12: the reserved volume on the day bar — by the day state. */
const FILL: Record<LimitDay["state"], string> = {
  open: LIMITS.accent,
  low: LIMITS.amber,
  full: LIMITS.danger,
  done: LIMITS.mint,
  allowed: LIMITS.mint,
  requested: LIMITS.accent,
  rejected: LIMITS.danger,
};

/** The chip colours in both themes: on the dark screen the accents themselves are the text. */
const CHIP = {
  neutral: "bg-foreground/[0.07] text-foreground",
  go: "bg-[#7CE7A2]/35 text-[#123B26] dark:bg-[#7CE7A2]/15 dark:text-[#7CE7A2]",
  wait: "bg-[#8A8DF6]/15 text-[#5D60C8] dark:bg-[#8A8DF6]/20 dark:text-[#B4B6FF]",
  danger: "bg-cancel-soft text-cancel",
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

/** 09.12: the thin remainder bar of the week list — the reserved volume against the day limit, right under the
 * day line. Numbers appear only when they matter: «Осталось …» when the day is nearly full, a lock with the
 * request's state when it is full. Past days carry no limit block unless the personal «объём прошлых дней»
 * toggle (11.12) is on for the viewer — then they show the accepted fact against the ceiling («Сделано 430 из 400»). */
export function LimitBar({ limit, past, history }: { limit: LimitDay; past: boolean; history?: boolean }) {
  const available = useCountUp(limit.available);
  const done = useCountUp(limit.done);
  if (past && !history) return null;
  const figures = limit.limit != null && limit.done != null;
  if (past) {
    if (!figures) return null;
    const pct = Math.min(100, ((limit.done ?? 0) / Math.max(limit.limit ?? 1, 1)) * 100);
    const reached = (limit.done ?? 0) >= (limit.limit ?? 0);
    return (
      <span className="mt-1.5 flex items-center gap-2">
        <span className="h-[3px] flex-1 overflow-hidden rounded-full bg-foreground/[0.08]">
          <span className="block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
                style={{ width: `${Math.max(pct, 4)}%`, background: reached ? LIMITS.mint : LIMITS.accent }} />
        </span>
        <span className={cn("flex shrink-0 items-center gap-1 text-xs tabular", reached ? "font-semibold text-go" : "text-muted-foreground")}>
          {reached && <Check className="size-3" strokeWidth={3} />}
          Сделано {num(done ?? 0)} из {num(limit.limit!)}
        </span>
      </span>
    );
  }
  const numbers = limit.limit != null && limit.reserved != null;
  const pct = numbers ? Math.min(100, ((limit.reserved ?? 0) / Math.max(limit.limit ?? 1, 1)) * 100) : 0;
  const state = limit.state;
  const reached = figures && (limit.done ?? 0) >= (limit.limit ?? 0);
  // 11.12: у заполненного/выполненного дня личный тумблер показывает факт отдельной строкой НАД полоской —
  // «Сделано 430 из 400», чтобы цифры не терялись за замком «Лимит заполнен».
  const doneAbove = history && figures && (state === "full" || state === "done");
  const note = state === "full"
    ? { text: limit.my_request ? "Запрос отправлен" : "Лимит заполнен", cls: "text-muted-foreground", icon: <Lock className="size-3" /> }
    : state === "low" && available != null
      ? { text: `Осталось ${num(available)}`, cls: "text-wait font-semibold", icon: null }
      : state === "allowed" ? { text: "Разрешено выйти", cls: "text-go", icon: null }
      : state === "done" ? { text: "Выполнено", cls: "text-go", icon: <Check className="size-3" strokeWidth={3} /> }
      : state === "rejected" ? { text: "Запрос отклонён", cls: "text-cancel", icon: null }
      : state === "requested" ? { text: "Запрос отправлен", cls: "text-foreground", icon: null }
      : null;
  const bar = (
    <span className="flex items-center gap-2">
      {numbers ? (
        <span className="h-[3px] flex-1 overflow-hidden rounded-full bg-foreground/[0.08]">
          <span
            className={cn("block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]",
                          state === "requested" && "animate-pulse")}
            style={{ width: `${Math.max(pct, 4)}%`, background: FILL[state] }}
          />
        </span>
      ) : <span className="flex-1" />}
      {note && (
        <span className={cn("flex shrink-0 items-center gap-1 text-xs tabular", note.cls)}>
          {note.icon}
          {note.text}
        </span>
      )}
    </span>
  );
  if (!doneAbove) return <span className="mt-1.5 block">{bar}</span>;
  return (
    <span className="mt-1.5 block space-y-1">
      <span className={cn("flex items-center gap-1 text-xs font-semibold tabular", reached ? "text-go" : "text-muted-foreground")}>
        {reached && <Check className="size-3" strokeWidth={3} />}
        Сделано {num(done ?? 0)} из {num(limit.limit!)}
      </span>
      {bar}
    </span>
  );
}

/** The limit card of the day sheet: goal, reserve bar, «Доступно», who goes out. */
export function LimitLine({ limit, going }: { limit: LimitDay; going: number }) {
  const numbers = limit.limit != null;
  const low = limit.state === "low";
  const available = useCountUp(limit.available);
  const reserved = limit.reserved ?? 0;
  return (
    <span className={cn("mt-1 block space-y-1.5 rounded-2xl bg-muted px-3.5 py-3", limit.state === "full" && "opacity-80")}>
      <span className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[13px] font-medium text-foreground">
          <Target className="size-3.5" style={{ color: LIMITS.accent }} />
          {numbers ? <>Цель на день: <b className="tabular">{num(limit.limit!)}</b></> : "Лимит команды на день"}
        </span>
        <LimitChip state={limit.state} />
      </span>
      {numbers && (
        <>
          <span className="flex items-center gap-2">
            <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-foreground/[0.08]">
              <span className="block h-full rounded-full transition-[width] duration-700 [transition-timing-function:cubic-bezier(.34,1.56,.64,1)]"
                    style={{ width: `${Math.min(100, (reserved / Math.max(limit.limit!, 1)) * 100)}%`,
                             background: low ? LIMITS.amber : LIMITS.accent }} />
            </span>
            <span className="text-xs font-semibold text-muted-foreground tabular">{num(reserved)} / {num(limit.limit!)}</span>
          </span>
          <span className="flex items-center justify-between gap-2 text-[13px]">
            <span className={cn("font-semibold", low ? "text-wait" : "text-foreground")}>
              {limit.state === "full" ? "Свободного объёма нет" : <>Доступно: <span className="tabular">{available == null ? "—" : num(available)}</span></>}
            </span>
            <span className="text-muted-foreground">Выходят: {going}</span>
          </span>
        </>
      )}
      {!numbers && going > 0 && (
        <span className="block text-[13px] text-muted-foreground">Выходят: {going}</span>
      )}
    </span>
  );
}
