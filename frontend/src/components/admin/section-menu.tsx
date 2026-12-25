"use client";

import { useMemo, useState, type ComponentType } from "react";
import { Search, X, type LucideProps } from "lucide-react";
import { Drawer, DrawerContent, DrawerDescription, DrawerHeader, DrawerTitle } from "@/components/ui/drawer";
import { sectionDef } from "@/lib/admin-nav";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { Count } from "@/components/ui/segment-tabs";

export type MenuSection = { id: string; label: string; icon: ComponentType<LucideProps>; n: number; red: boolean };
export type MenuGroup = { id: string; label: string; sections: MenuSection[] };

/** 25.12 (ТЗ «Меньше кнопок»): «Все разделы» — the whole panel in one bottom sheet: six groups, every section
 * with its icon and waiting counter, search by name and by the old names. The strip above the content shows
 * the sections of one group only; here nothing is cut off. */
export function SectionMenu({ open, onOpenChange, groups, current, onPick }: {
  open: boolean; onOpenChange: (o: boolean) => void; groups: MenuGroup[]; current: string; onPick: (id: string) => void;
}) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const shown = useMemo(() => groups
    .map((g) => ({
      ...g,
      sections: g.sections.filter((s) => !needle
        || s.label.toLowerCase().includes(needle)
        || (sectionDef(s.id)?.keys ?? "").includes(needle)),
    }))
    .filter((g) => g.sections.length > 0), [groups, needle]);
  const pick = (id: string) => {
    tapHaptic();
    onOpenChange(false);
    onPick(id);
  };
  return (
    <Drawer open={open} onOpenChange={onOpenChange}>
      <DrawerContent className="mx-auto max-w-3xl bg-card">
        <DrawerHeader className="text-left">
          <DrawerTitle className="font-display text-xl">Все разделы</DrawerTitle>
          <DrawerDescription className="sr-only">Группы и разделы панели руководителя</DrawerDescription>
          <label className="mt-2 flex h-12 items-center gap-2 rounded-2xl bg-muted px-4">
            <Search className="size-4 shrink-0 text-muted-foreground" />
            <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
                   placeholder="Найти раздел" value={q} onChange={(e) => setQ(e.target.value)} />
            {q && (
              <button type="button" aria-label="Очистить" onClick={() => setQ("")}
                      className="press grid size-8 shrink-0 place-items-center rounded-full text-muted-foreground hover:bg-card">
                <X className="size-4" />
              </button>
            )}
          </label>
        </DrawerHeader>
        <div className="max-h-[60vh] space-y-5 overflow-y-auto px-4 pt-2 pb-8">
          {shown.length === 0 && <p className="py-6 text-center text-sm text-muted-foreground">Раздела с таким названием нет.</p>}
          {shown.map((g) => (
            <section key={g.id}>
              <h3 className="mb-2 px-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{g.label}</h3>
              <div className="grid grid-cols-2 gap-1.5 lg:grid-cols-3">
                {g.sections.map((s) => {
                  const on = s.id === current;
                  const Icon = s.icon;
                  return (
                    // the icon above the name (25.12, 360 px): side by side «Распределение» and «Онбординг» with a
                    // counter did not fit in a column and were cut. The name goes first in the DOM — the row of the
                    // icon is drawn above it
                    <button key={s.id} type="button" onClick={() => pick(s.id)} aria-current={on || undefined}
                            className={cn("press flex min-h-20 min-w-0 flex-col-reverse justify-end gap-2 rounded-2xl p-2.5 text-left transition-colors duration-200",
                                          on ? "bg-primary text-primary-foreground" : "bg-muted/60 hover:bg-muted")}>
                      <span className="w-full truncate text-sm font-semibold leading-tight">{s.label}</span>
                      <span className="flex items-center justify-between">
                        <span className={cn("grid size-8 shrink-0 place-items-center rounded-xl", on ? "bg-white/15" : "bg-primary/10 text-foreground")}>
                          <Icon className="size-4" />
                        </span>
                        <Count n={s.n} active={on} red={s.red} />
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      </DrawerContent>
    </Drawer>
  );
}
