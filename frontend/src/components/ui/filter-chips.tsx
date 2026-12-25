"use client";

import { cn } from "@/lib/utils";
import { ChipStrip } from "@/components/ui/chip-strip";
import { tapHaptic } from "@/lib/telegram";

export type FilterChip<T extends string> = { id: T; label: string; n?: number };

/** 25.12 (ТЗ «Меньше кнопок»): a filter inside a list («Все / Штрафы / Бонусы», the stage of a questionnaire) —
 * flat text chips, lighter than the tabs: the tray of segments is the section's own division, these only narrow
 * the list under it. */
export function FilterChips<T extends string>({ chips, active, onPick, className }: {
  chips: readonly FilterChip<T>[]; active: T | null; onPick: (t: T) => void; className?: string;
}) {
  return (
    <ChipStrip active={active} className={className}>
      <div className="flex w-max gap-1">
        {chips.map((c) => {
          const on = c.id === active;
          return (
            <button key={c.id} type="button" aria-pressed={on} data-active={on || undefined}
                    onClick={() => { if (!on) { tapHaptic(); onPick(c.id); } }}
                    className={cn("press inline-flex h-8 items-center gap-1.5 rounded-full px-3 text-[13px] font-semibold whitespace-nowrap transition-colors duration-200",
                                  on ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground")}>
              {c.label}
              {!!c.n && <span className={cn("rounded-full px-1.5 text-xs tabular", on ? "bg-card" : "bg-muted")}>{c.n}</span>}
            </button>
          );
        })}
      </div>
    </ChipStrip>
  );
}
