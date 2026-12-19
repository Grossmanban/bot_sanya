"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight, Clock3, Search, X } from "lucide-react";
import { readLocal, writeLocal } from "@/lib/hooks";
import { GROUPS, parseList, type GroupId, type Hit } from "@/lib/settings-groups";
import { cn } from "@/lib/utils";
import { Switch } from "@/components/ui/switch";

/** 19.12 (ТЗ редизайна настроек): единые примитивы контролов — одна высота h-11, один focus-ring,
 * одна стрелка у селектов, время всегда 24 ч (никаких AM/PM в русской локали WebView). */
export const FIELD = "h-11 w-full rounded-xl border-0 bg-muted px-3.5 text-[15px] tabular outline-none focus:ring-2 focus:ring-ring/25";

/** 24-hour time: the visible label is the server's «ЧЧ:ММ», the native picker sits on top transparent. */
export function TimeField({ value, onChange, ariaLabel, className }: {
  value: string; onChange: (v: string) => void; ariaLabel?: string; className?: string;
}) {
  return (
    <span className={cn("relative block min-w-0", className)}>
      <span aria-hidden className={cn(FIELD, "pointer-events-none flex items-center gap-2")}>
        <Clock3 className="size-4 shrink-0 text-muted-foreground" />
        <span className="truncate">{value || "—"}</span>
      </span>
      <input type="time" aria-label={ariaLabel} value={value}
             onChange={(e) => e.target.value && onChange(e.target.value)}
             className="absolute inset-0 h-full w-full cursor-pointer opacity-0" />
    </span>
  );
}

/** A select with the single chevron and focus ring. */
export function SelectField({ value, onChange, ariaLabel, className, children }: {
  value: string | number; onChange: (v: string) => void; ariaLabel?: string; className?: string; children: ReactNode;
}) {
  return (
    <span className={cn("relative block min-w-0", className)}>
      <select aria-label={ariaLabel} value={value} onChange={(e) => onChange(e.target.value)}
              className={cn(FIELD, "appearance-none pr-9")}>
        {children}
      </select>
      <ChevronDown aria-hidden className="pointer-events-none absolute top-1/2 right-3 size-4 -translate-y-1/2 text-muted-foreground" />
    </span>
  );
}

/** A number with its unit inside the field, on the right. */
export function NumberUnit({ value, onChange, unit, ariaLabel, max = 100000, className }: {
  value: number | string; onChange: (v: number) => void; unit: string; ariaLabel?: string; max?: number; className?: string;
}) {
  return (
    <span className={cn("relative block min-w-0", className)}>
      <input inputMode="numeric" aria-label={ariaLabel} value={String(value)}
             onChange={(e) => onChange(Math.min(max, Number(e.target.value.replace(/\D/g, "") || 0)))}
             className={cn(FIELD, "pr-14 text-right")} />
      <span aria-hidden className="pointer-events-none absolute top-1/2 right-3.5 -translate-y-1/2 text-sm text-muted-foreground">{unit}</span>
    </span>
  );
}

/** The calm chip of the cards that save by themselves — not by the bottom «Сохранить». */
export function AutoSaveBadge() {
  return <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-[11px] font-medium text-muted-foreground">сохраняется сразу</span>;
}

/** A nested surface inside a group: a self-saving card or a sub-block with its own heading. */
export function SettingsSubcard({ title, badge, children, className }: {
  title?: ReactNode; badge?: boolean; children: ReactNode; className?: string;
}) {
  return (
    <div className={cn("rounded-2xl bg-muted/35 p-4", className)}>
      {(title || badge) && (
        <div className="mb-3 flex items-center justify-between gap-2">
          {title && <h3 className="text-[15px] font-semibold text-foreground">{title}</h3>}
          {badge && <AutoSaveBadge />}
        </div>
      )}
      {children}
    </div>
  );
}

/** Rows of a block separated by hairlines, with an even rhythm. */
export function Rows({ children }: { children: ReactNode }) {
  return <div className="divide-y divide-border/60 [&>*]:py-3.5 [&>*:first-child]:pt-0 [&>*:last-child]:pb-0">{children}</div>;
}

/** A full-width card button that leads to a neighbour section. */
export function NavButton({ label, onClick }: { label: string; onClick?: () => void }) {
  return (
    <button type="button" onClick={onClick} disabled={!onClick}
            className="press flex h-11 w-full items-center justify-between gap-2 rounded-2xl bg-muted/50 px-4 text-sm font-semibold text-foreground hover:bg-muted disabled:opacity-60">
      {label} <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
    </button>
  );
}

/** 11.12 (ТЗ финансовой системы, §18): the parts the settings are folded with — a group that opens and closes,
 * a nested «Дополнительно», the search line and the anchor a found setting is lit up by. */

export const OPEN_KEY = "settings-groups-v1";
export const EXTRA_KEY = "settings-extra-v1";

/** A list kept between visits (localStorage): what is open. `fallback` — until the person has opened or closed
 * something (nothing is written before that); unknown names (a group that is gone) are dropped. */
export function useStoredList(key: string, known: readonly string[], fallback: string[]):
  [string[], (next: string[] | ((prev: string[]) => string[])) => void] {
  const [list, setList] = useState<string[]>(() => parseList(readLocal(key), known) ?? fallback);
  const touched = useRef(false);
  useEffect(() => {
    if (touched.current) writeLocal(key, JSON.stringify(list));
  }, [key, list]);
  const set = (next: string[] | ((prev: string[]) => string[])) => {
    touched.current = true;
    setList(next);
  };
  return [list, set];
}

export function SettingsGroup({ id, title, hint, changed, open, onToggle, children }: {
  id: GroupId; title: string; hint: string; changed?: boolean; open: boolean; onToggle: () => void; children: ReactNode;
}) {
  return (
    <section data-group={id} className="overflow-hidden rounded-3xl bg-card shadow-lift">
      <button type="button" aria-expanded={open} onClick={onToggle} className="flex w-full items-center gap-3 px-5 py-4 text-left md:px-6">
        <span className="min-w-0 flex-1">
          <span className="block font-semibold">{title}</span>
          <span className="block text-sm text-muted-foreground">{hint}</span>
        </span>
        {changed && <span className="shrink-0 rounded-full bg-wait-soft px-2.5 py-1 text-xs font-semibold text-wait">изменено</span>}
        <ChevronDown className={cn("size-5 shrink-0 text-muted-foreground transition-transform duration-200", open && "rotate-180")} />
      </button>
      {open && <div className="space-y-5 border-t border-border/60 p-5 md:p-6">{children}</div>}
    </section>
  );
}

/** One theme inside a group: a subtitle with what the switches below are for.
 * 19.12: one heading style in all nine groups — h3 15px semibold. */
export function Block({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-4">
      {title && <h3 className="text-[15px] font-semibold text-foreground">{title}</h3>}
      {children}
    </div>
  );
}

/** The rarely changed part of a group — folded until the person opens it.
 * 19.12: a calm solid surface instead of the only dashed block in the app; the chevron stands on the right. */
export function Extra({ open, onToggle, children }: { open: boolean; onToggle: () => void; children: ReactNode }) {
  return (
    <div className="rounded-2xl bg-muted/35 px-4 py-2.5">
      <button type="button" aria-expanded={open} onClick={onToggle}
              className="press flex min-h-9 w-full items-center justify-between gap-2 text-sm font-medium text-foreground">
        Дополнительно
        <ChevronDown className={cn("size-4 text-muted-foreground transition-transform duration-200", open && "rotate-180")} />
      </button>
      {open && <div className="mt-3 space-y-4 pb-2">{children}</div>}
    </div>
  );
}

/* amber, like «изменено»: the ink outline was invisible on a dark card */
const FLASH = "rounded-2xl bg-wait-soft ring-2 ring-wait/60 transition-colors duration-300";

/** The setting the search has just led to; `A` lights up while its name is here. */
export const FlashContext = createContext<string | null>(null);

/** The anchor of a setting: the search scrolls to it and lights it up for a couple of seconds. */
export function A({ k, className, children }: { k: string; className?: string; children: ReactNode }) {
  const flash = useContext(FlashContext);
  return (
    <div id={`setting-${k}`} className={cn(className, flash === k && FLASH)}>
      {children}
    </div>
  );
}

/** One switch with its name and an explanation under it; `k` is the anchor the search leads to. */
export function Toggle({ k, label, text, checked, onChange }: {
  k: string; label: ReactNode; text?: ReactNode; checked: boolean; onChange: (v: boolean) => void;
}) {
  return (
    <A k={k}>
      <label className={cn("flex cursor-pointer", text ? "items-start gap-4" : "items-center gap-3")}>
        <span className="min-w-0 flex-1">
          <span className="block font-medium">{label}</span>
          {text && <span className="block text-sm text-muted-foreground">{text}</span>}
        </span>
        <Switch checked={checked} onCheckedChange={onChange} />
      </label>
    </A>
  );
}

export function SettingsSearch({ hits, query, onQuery, onPick }: {
  hits: Hit[]; query: string; onQuery: (q: string) => void; onPick: (h: Hit) => void;
}) {
  const asked = query.trim().length >= 2;
  return (
    <section className="rounded-3xl bg-card p-4 shadow-lift">
      <label className="flex h-12 items-center gap-2 rounded-2xl bg-muted px-4">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
               placeholder="Найти настройку" value={query} onChange={(e) => onQuery(e.target.value)} />
        {query && (
          <button type="button" aria-label="Очистить" onClick={() => onQuery("")}
                  className="press grid size-8 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-card">
            <X className="size-4" />
          </button>
        )}
      </label>
      {hits.length > 0 && (
        <ul className="mt-2 divide-y divide-border/60">
          {hits.map((h) => (
            <li key={`${h.group}:${h.anchor}:${h.title}`}>
              {/* the name keeps its width; the group stands beside it while it fits, otherwise under it */}
              <button type="button" onClick={() => onPick(h)}
                      className="press flex w-full flex-wrap items-baseline gap-x-1.5 py-2.5 text-left">
                <span className="min-w-0 text-[15px]">{h.title}</span>
                <span className="whitespace-nowrap text-xs text-muted-foreground">
                  · {GROUPS.find((g) => g.id === h.group)?.title}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {asked && hits.length === 0 && (
        <p className="mt-2 px-1 text-sm text-muted-foreground">Ничего не нашлось — попробуйте другое слово.</p>
      )}
    </section>
  );
}
