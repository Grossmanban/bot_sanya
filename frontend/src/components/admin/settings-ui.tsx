"use client";

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, Search, X } from "lucide-react";
import { readLocal, writeLocal } from "@/lib/hooks";
import { GROUPS, parseList, type GroupId, type Hit } from "@/lib/settings-groups";
import { cn } from "@/lib/utils";
import { Switch } from "@/components/ui/switch";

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

/** One theme inside a group: a subtitle with what the switches below are for. */
export function Block({ title, children }: { title?: ReactNode; children: ReactNode }) {
  return (
    <div className="space-y-4">
      {title && <h3 className="font-medium">{title}</h3>}
      {children}
    </div>
  );
}

/** The rarely changed part of a group — folded until the person opens it. */
export function Extra({ open, onToggle, children }: { open: boolean; onToggle: () => void; children: ReactNode }) {
  return (
    <div className="rounded-2xl border border-dashed border-border p-4">
      <button type="button" aria-expanded={open} onClick={onToggle}
              className="press flex min-h-9 w-full items-center gap-2 text-sm font-semibold text-muted-foreground">
        <ChevronDown className={cn("size-4 transition-transform duration-200", open && "rotate-180")} />
        Дополнительно
      </button>
      {open && <div className="mt-4 space-y-4">{children}</div>}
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
