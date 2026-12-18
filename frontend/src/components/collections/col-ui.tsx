"use client";

import type { ReactNode } from "react";
import { ChevronLeft, ImageOff, LoaderCircle } from "lucide-react";
import { rub } from "@/lib/format";
import { initData } from "@/lib/telegram";
import { TONE_CHIP, type Tone } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { ChipStrip } from "@/components/ui/chip-strip";
import { useEffect, useState } from "react";
import type { CollectionKind, CollectionMode, CollectionStatus, CollectionTotals, ParticipantStatus } from "@/lib/collections-api";

/** Общие мелкие примитивы сборов (владелец + сотрудник) — в том же визуальном языке, что `sub-ui.tsx` и `fund-ui.tsx`. */

export const FIELD = "h-12 w-full rounded-2xl border-0 bg-muted px-4 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";
export const FIELD_AREA = "w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

export const MODE_TITLE: Record<CollectionMode, string> = {
  voluntary: "Добровольный сбор",
  paid_event: "Платное мероприятие",
};

export const KIND_TITLE: Record<CollectionKind, string> = {
  target: "Целевой сбор",
  fixed: "Фиксированный взнос",
  free: "Свободный взнос",
};

export const COL_TITLE: Record<CollectionStatus, string> = {
  open: "Идёт",
  paused: "На паузе",
  closed: "Закрыт",
  cancelled: "Отменён",
};
const COL_TONE: Record<CollectionStatus, Tone> = {
  open: "ok",
  paused: "wait",
  closed: "archive",
  cancelled: "bad",
};
export const ColChip = ({ status, className }: { status: CollectionStatus; className?: string }) => (
  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[COL_TONE[status]], className)}>
    {COL_TITLE[status]}
  </span>
);

export const PART_TITLE: Record<ParticipantStatus, string> = {
  invited: "Приглашён",
  requested: "Ждёт одобрения",
  joined: "Участвует",
  declined: "Отказался",
  left: "Вышел",
  removed: "Исключён",
};
const PART_TONE: Record<ParticipantStatus, Tone> = {
  invited: "wait",
  requested: "wait",
  joined: "ok",
  declined: "archive",
  left: "archive",
  removed: "bad",
};
export const PartChip = ({ status, className }: { status: ParticipantStatus; className?: string }) => (
  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[PART_TONE[status]], className)}>
    {PART_TITLE[status]}
  </span>
);

export const CATEGORY_TITLE = {
  ops: "Операционный",
  team: "Команда",
  reserve: "Резерв",
} as const;

export function when(iso: string | null | undefined, time = false): string {
  if (!iso) return "—";
  const [date, stamp] = iso.split("T");
  const [y, m, d] = date.split("-").map(Number);
  const months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const sameYear = new Date().getFullYear() === y;
  const text = `${d} ${months[m - 1]}${sameYear ? "" : ` ${y}`}`;
  return time && stamp ? `${text}, ${stamp.slice(0, 5)}` : text;
}

export function toDatetimeLocal(iso: string | null | undefined): string {
  if (!iso) return "";
  const [date, stamp] = iso.split("T");
  return stamp ? `${date}T${stamp.slice(0, 5)}` : date;
}

export function fromDatetimeLocal(v: string): string | null {
  const s = v.trim();
  if (!s) return null;
  return s.length === 16 ? `${s}:00+03:00` : s;
}

export const digits = (v: string) => v.replace(/\D/g, "").slice(0, 9);
export const group = (v: string) => v.replace(/\B(?=(\d{3})+(?!\d))/g, " ");

export function toTop() {
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: still ? "auto" : "smooth" });
}

/** Короткая сводка взноса по типу сбора (для списков и карточек). */
export function contributionSummary(c: {
  kind: CollectionKind; goal: number | null; amount: number | null; recommended: number; allow_more: number;
  min_amount: number | null; max_amount: number | null;
}): string {
  if (c.kind === "free") return "Свободный взнос";
  if (c.kind === "target") return c.goal ? `Цель ${rub(c.goal)}` : "Целевой сбор";
  const base = c.amount ? rub(c.amount) : "—";
  if (c.recommended) return `Рекомендуется ${base}`;
  return c.allow_more ? `От ${base}` : `Взнос ${base}`;
}

/** Четыре раздельные цифры сбора (ТЗ §13): подтверждено, получено, ожидается, возвраты. */
export function TotalsGrid({ totals, goal, onDark = false }: { totals: CollectionTotals; goal: number | null; onDark?: boolean }) {
  const pct = goal && goal > 0 ? Math.min(100, Math.round((totals.progress ?? 0) * 100)) : null;
  const tile = onDark ? "rounded-2xl bg-white/10 px-3.5 py-2.5" : "rounded-2xl bg-muted/60 px-3.5 py-2.5";
  const sub = onDark ? "text-xs text-hero-muted" : "text-xs text-muted-foreground";
  return (
    <div className="space-y-3">
      {goal != null && goal > 0 && (
        <div className="space-y-1.5">
          <div className="flex items-baseline justify-between gap-2 text-sm">
            <span className={sub}>Цель сбора</span>
            <span className="font-semibold tabular">
              {rub(totals.received)} из {rub(goal)} ({pct ?? 0} %)
            </span>
          </div>
          <div className={cn("h-2 overflow-hidden rounded-full", onDark ? "bg-white/15" : "bg-muted")}>
            <div className={cn("h-full rounded-full transition-all", onDark ? "bg-emerald-400" : "bg-go")} style={{ width: `${pct ?? 0}%` }} />
          </div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-2">
        <div className={tile}>
          <p className={sub}>Подтверждено</p>
          <p className="font-display text-lg font-semibold tabular">{rub(totals.confirmed)}</p>
        </div>
        <div className={tile}>
          <p className={sub}>Получено</p>
          <p className={cn("font-display text-lg font-semibold tabular", onDark ? "text-emerald-300" : "text-go")}>{rub(totals.received)}</p>
        </div>
        <div className={tile}>
          <p className={sub}>Ожидается</p>
          <p className={cn("font-display text-lg font-semibold tabular", onDark ? "text-amber-300" : "text-wait")}>{rub(totals.expected)}</p>
        </div>
        <div className={tile}>
          <p className={sub}>Возвраты</p>
          <p className="font-display text-lg font-semibold tabular">{rub(totals.refunds)}</p>
        </div>
      </div>
      {totals.free_count > 0 && (
        <p className={sub}>Участников без взноса: {totals.free_count}</p>
      )}
    </div>
  );
}

export function Card({ title, aside, children, className, flush }: {
  title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; flush?: boolean;
}) {
  return (
    <section className={cn("rounded-3xl bg-card shadow-lift", className)}>
      {(title || aside) && (
        <div className="flex items-center justify-between gap-3 px-5 pt-4 pb-2 md:px-6">
          <h3 className="font-semibold">{title}</h3>
          {aside}
        </div>
      )}
      <div className={flush ? undefined : "px-5 pb-5 md:px-6"}>{children}</div>
    </section>
  );
}

export function Line({ label, children, strong }: { label: ReactNode; children: ReactNode; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <span className="text-sm text-muted-foreground">{label}</span>
      <span className={cn("text-right tabular", strong ? "font-semibold" : "text-sm")}>{children}</span>
    </div>
  );
}

export function Loading() {
  return (
    <div className="grid place-items-center rounded-3xl bg-card py-14 shadow-lift">
      <LoaderCircle className="size-7 animate-spin text-muted-foreground" />
    </div>
  );
}

export function Back({ onBack, label }: { onBack: () => void; label: string }) {
  return (
    <button onClick={onBack} className="press -ml-2 flex h-9 items-center gap-1 rounded-xl px-2 text-sm font-semibold text-muted-foreground hover:bg-muted/60">
      <ChevronLeft className="size-4" /> {label}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">{children}</p>;
}

export function FilterStrip<T extends string>({ value, options, onChange }: {
  value: T; options: readonly { id: T; label: string }[]; onChange: (v: T) => void;
}) {
  return (
    <ChipStrip active={value} innerClassName="flex gap-1.5 py-1">
      {options.map((o) => {
        const on = value === o.id;
        return (
          <button key={o.id} onClick={() => onChange(o.id)} data-active={on || undefined}
                  className={cn("press h-9 shrink-0 rounded-full px-3.5 text-sm font-semibold",
                                on ? "bg-primary text-primary-foreground" : "bg-card text-muted-foreground shadow-lift")}>
            {o.label}
          </button>
        );
      })}
    </ChipStrip>
  );
}

export function useAuthImage(url: string | null | undefined) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    setSrc(null);
    if (!url) return;
    (async () => {
      try {
        const res = await fetch(url, { headers: { "X-Telegram-Init-Data": initData() } });
        if (!res.ok) return;
        const blob = await res.blob();
        if (!alive) return;
        made = URL.createObjectURL(blob);
        setSrc(made);
      } catch {
        /* placeholder stays */
      }
    })();
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [url]);
  return src;
}

export function ColImage({ url, label = "Фото сбора", className }: { url: string; label?: string; className?: string }) {
  const src = useAuthImage(url);
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => src && setOpen(true)} aria-label={label}
              className={cn("press relative overflow-hidden rounded-xl bg-muted", className)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {src ? <img src={src} alt={label} className="size-full object-cover" />
          : <span className="grid size-full place-items-center text-muted-foreground"><ImageOff className="size-5" /></span>}
      </button>
      {open && (
        <div className="fixed inset-0 z-[70] grid place-items-center bg-black/92 p-3" onClick={() => setOpen(false)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src ?? undefined} alt={label} className="max-h-full max-w-full rounded-xl object-contain" />
          <span className="absolute inset-x-0 bottom-6 text-center text-sm text-white/70">Нажмите, чтобы закрыть</span>
        </div>
      )}
    </>
  );
}
