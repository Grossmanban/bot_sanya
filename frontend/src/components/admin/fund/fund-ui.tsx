"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ChevronLeft, ImageOff, LoaderCircle } from "lucide-react";
import { cn } from "@/lib/utils";
import { ChipStrip } from "@/components/ui/chip-strip";
import { TONE_CHIP, type Tone } from "@/lib/tone";
import { initData } from "@/lib/telegram";
import { rub } from "@/lib/format";
import type { FundCategory, FundOp } from "@/lib/fund-api";

/** Small shared pieces of «Фонд»: the same field, card, chip and bar everywhere in the section. */

export const FIELD = "h-12 w-full rounded-2xl border-0 bg-muted px-4 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";
export const FIELD_AREA = "w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

export const CATEGORY_TITLE: Record<FundCategory, string> = { ops: "Операционные", team: "Команда", reserve: "Резерв" };
export const CATEGORY_HINT: Record<FundCategory, string> = {
  ops: "Счета, аренда, сервисы, оборудование, премии",
  team: "Корпоративы, поездки, подарки, помощь",
  reserve: "Непредвиденные ситуации и подушка",
};
/** The three budgets keep their colours on every screen: ink for operations, amber for the team, green for the reserve. */
export const CATEGORY_DOT: Record<FundCategory, string> = { ops: "bg-foreground", team: "bg-wait", reserve: "bg-go" };
const CATEGORY_DOT_ON_DARK: Record<FundCategory, string> = { ops: "bg-white", team: "bg-wait", reserve: "bg-go" };
export const CATEGORY_TEXT: Record<FundCategory, string> = { ops: "text-foreground", team: "text-wait", reserve: "text-go" };

export const TASK_OPEN = ["pending", "partial", "check"];
export const TASK_TITLE: Record<string, string> = {
  pending: "Ждёт взноса", partial: "Внесено частично", full: "Пополнена", check: "Требует проверки",
  adjusted: "Скорректирована", annulled: "Аннулирована",
};
const TASK_TONE: Record<string, Tone> = {
  pending: "wait", partial: "wait", full: "ok", check: "bad", adjusted: "archive", annulled: "archive",
};
export const ACCRUAL_TITLE: Record<string, string> = {
  queued: "В очереди", in_task: "В задаче", filled: "Внесено", void: "Аннулировано",
};
const ACCRUAL_TONE: Record<string, Tone> = { queued: "wait", in_task: "wait", filled: "ok", void: "archive" };
export const EXPENSE_TITLE: Record<string, string> = {
  draft: "Черновик", planned: "Запланирован", posted: "Проведён", annulled: "Аннулирован",
  partial_refund: "Возвращён частично", refunded: "Возвращён",
};
const EXPENSE_TONE: Record<string, Tone> = {
  draft: "archive", planned: "wait", posted: "ok", annulled: "archive", partial_refund: "wait", refunded: "archive",
};
export const OP_TITLE: Record<string, string> = {
  inflow: "Поступление", expense: "Расход", refund: "Возврат", correction: "Корректировка", annul: "Аннулирование",
};

/** One line of the journal everywhere: what it is about, then its kind, budget and time. */
export function opLine(op: FundOp): { title: string; note: string } {
  const title = op.expense_title ?? op.source ?? op.comment ?? (op.task_id ? `Задача №${op.task_id}` : OP_TITLE[op.kind]);
  return { title, note: `${OP_TITLE[op.kind]} · ${CATEGORY_TITLE[op.category]} · ${when(op.created_at, true)}` };
}

export const digits = (v: string) => v.replace(/\D/g, "").slice(0, 9);
/** «150 000» — the typed digits with a space every three: the state keeps the digits, the person sees the order. */
export const group = (v: string) => v.replace(/\B(?=(\d{3})+(?!\d))/g, " ");

/** A signed sum: «+1 500 ₽» in green, «−700 ₽» in red, zero is plain. */
export function Money({ n, className }: { n: number; className?: string }) {
  if (!n) return <span className={cn("tabular", className)}>{rub(0)}</span>;
  return (
    <span className={cn("tabular", n > 0 ? "text-go" : "text-cancel", className)}>
      {n > 0 ? "+" : "−"}{rub(Math.abs(n))}
    </span>
  );
}

/** «11 декабря» from an ISO date or stamp. */
export function when(iso: string | null | undefined, time = false): string {
  if (!iso) return "—";
  const [date, stamp] = iso.split("T");
  const [y, m, d] = date.split("-").map(Number);
  const months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const now = new Date();
  const sameYear = now.getFullYear() === y;
  const text = `${d} ${months[m - 1]}${sameYear ? "" : ` ${y}`}`;
  return time && stamp ? `${text}, ${stamp.slice(0, 5)}` : text;
}

export function toTop() {
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: still ? "auto" : "smooth" });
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

export function Chip({ tone = "archive", className, children }: { tone?: Tone; className?: string; children: ReactNode }) {
  return (
    <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[tone], className)}>
      {children}
    </span>
  );
}

export const TaskChip = ({ status, className }: { status: string; className?: string }) =>
  <Chip tone={TASK_TONE[status] ?? "archive"} className={className}>{TASK_TITLE[status] ?? status}</Chip>;
export const AccrualChip = ({ status, className }: { status: string; className?: string }) =>
  <Chip tone={ACCRUAL_TONE[status] ?? "archive"} className={className}>{ACCRUAL_TITLE[status] ?? status}</Chip>;
export const ExpenseChip = ({ status, className }: { status: string; className?: string }) =>
  <Chip tone={EXPENSE_TONE[status] ?? "archive"} className={className}>{EXPENSE_TITLE[status] ?? status}</Chip>;

/** A pill strip to choose one of a few options. From 380 px the shares are equal; on a narrower phone a share is
 * at least as wide as its label («Запланирован» does not run into «Проведён»). */
export function Segmented<T extends string>({ value, options, onChange, className }: {
  value: T; options: readonly { id: T; label: string; n?: number }[]; onChange: (v: T) => void; className?: string;
}) {
  return (
    <div className={cn("flex gap-1 rounded-2xl bg-card p-1 shadow-lift", className)}>
      {options.map((o) => (
        <button key={o.id} onClick={() => onChange(o.id)}
                className={cn("press h-10 min-w-0 flex-auto rounded-xl px-1.5 text-[13px] font-semibold min-[380px]:flex-1 min-[380px]:px-2 min-[380px]:text-sm",
                              value === o.id ? "bg-primary text-primary-foreground" : "text-muted-foreground")}>
          {o.label}{o.n != null && <span className={cn("ml-1.5 tabular", value === o.id ? "opacity-70" : "opacity-60")}>{o.n}</span>}
        </button>
      ))}
    </div>
  );
}

/** A strip of filters that scrolls sideways when it does not fit. */
export function FilterStrip<T extends string>({ value, options, onChange }: {
  value: T; options: readonly { id: T; label: string; n?: number }[]; onChange: (v: T) => void;
}) {
  return (
    <ChipStrip active={value} innerClassName="flex gap-1.5 py-1">
      {options.map((o) => {
        const on = value === o.id;
        return (
          <button key={o.id} onClick={() => onChange(o.id)} data-active={on || undefined}
                  className={cn("press h-9 shrink-0 rounded-full px-3.5 text-sm font-semibold",
                                on ? "bg-primary text-primary-foreground" : "bg-card text-muted-foreground shadow-lift")}>
            {o.label}{o.n != null && <span className={cn("ml-1 tabular", on ? "opacity-70" : "opacity-60")}>{o.n}</span>}
          </button>
        );
      })}
    </ChipStrip>
  );
}

/** A strip of shares (the three budgets side by side). */
export function Bar({ parts, className }: { parts: { value: number; className: string }[]; className?: string }) {
  const total = parts.reduce((s, p) => s + Math.max(0, p.value), 0);
  return (
    <div className={cn("flex h-2.5 overflow-hidden rounded-full bg-foreground/10", className)}>
      {total > 0 && parts.filter((p) => p.value > 0).map((p, i) => (
        <span key={i} className={cn("h-full", p.className, i > 0 && "border-l-2 border-transparent")} style={{ width: `${(p.value / total) * 100}%` }} />
      ))}
    </div>
  );
}

/** How much of a sum is done: «внесено 5 000 из 7 500». */
export function Progress({ value, max, className, bar }: { value: number; max: number; className?: string; bar?: string }) {
  const pct = max > 0 ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className={cn("h-2.5 overflow-hidden rounded-full bg-foreground/10", className)}>
      <span className={cn("block h-full rounded-full", bar ?? "bg-go")} style={{ width: `${pct}%` }} />
    </div>
  );
}

/** The three budgets as one block: a bar and a line per budget. `split` adds the share of future income to each
 * line; `onDark` — the block sits on the ink hero. */
export function Budgets({ balances, split, onDark, className }: {
  balances: { ops: number; team: number; reserve: number };
  split?: { ops_pct: number; team_pct: number; reserve_pct: number }; onDark?: boolean; className?: string;
}) {
  const rows: [FundCategory, number][] = [["ops", balances.ops], ["team", balances.team], ["reserve", balances.reserve]];
  const dots = onDark ? CATEGORY_DOT_ON_DARK : CATEGORY_DOT;
  return (
    <div className={cn("space-y-2.5", className)}>
      <Bar parts={rows.map(([c, v]) => ({ value: v, className: dots[c] }))} className={onDark ? "bg-white/15" : undefined} />
      {rows.map(([c, v]) => (
        <div key={c} className="flex items-center gap-2 text-sm">
          <span className={cn("size-2 shrink-0 rounded-full", dots[c])} />
          <span className={onDark ? "text-hero-muted" : "text-muted-foreground"}>{CATEGORY_TITLE[c]}{split ? ` · ${split[`${c}_pct`]} %` : ""}</span>
          <span className={cn("ml-auto font-semibold tabular", onDark && "text-hero-foreground")}>{rub(v)}</span>
        </div>
      ))}
    </div>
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

export function Back({ onBack, label }: { onBack: () => void; label: string }) {
  return (
    <button onClick={onBack} className="press -ml-2 flex h-9 items-center gap-1 rounded-xl px-2 text-sm font-semibold text-muted-foreground hover:bg-muted/60">
      <ChevronLeft className="size-4" /> {label}
    </button>
  );
}

export function Loading() {
  return (
    <div className="grid place-items-center rounded-3xl bg-card py-14 shadow-lift">
      <LoaderCircle className="size-7 animate-spin text-muted-foreground" />
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">{children}</p>;
}


/** A receipt's photo. The route asks for the Telegram signature, which an <img> never sends — so the picture is
 * fetched like any other call and shown from a local copy. `null` until it arrives. */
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
        /* the placeholder stays */
      }
    })();
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [url]);
  return src;
}

/** A square thumbnail of a receipt; a tap opens it full-screen. */
export function Receipt({ url, className }: { url: string; className?: string }) {
  const src = useAuthImage(url);
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => src && setOpen(true)} aria-label="Чек" className={cn("press relative overflow-hidden rounded-xl bg-muted", className)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {src ? <img src={src} alt="Чек" className="size-full object-cover" />
          : <span className="grid size-full place-items-center text-muted-foreground"><ImageOff className="size-5" /></span>}
      </button>
      {open && (
        <div className="fixed inset-0 z-[70] grid place-items-center bg-black/92 p-3" onClick={() => setOpen(false)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src ?? undefined} alt="Чек" className="max-h-full max-w-full rounded-xl object-contain" />
          <span className="absolute inset-x-0 bottom-6 text-center text-sm text-white/70">Нажмите, чтобы закрыть</span>
        </div>
      )}
    </>
  );
}
