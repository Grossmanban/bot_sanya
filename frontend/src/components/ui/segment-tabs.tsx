"use client";

import { cn } from "@/lib/utils";
import { tapHaptic } from "@/lib/telegram";
import { ChipStrip } from "@/components/ui/chip-strip";

export type SegmentTab<T extends string> = { id: T; label: string; n?: number; red?: boolean };

/** 25.12 (ТЗ «Меньше кнопок»): the one tab bar of a section — segments in a tray, the waiting counter on the tab
 * that holds it. Before, every section drew its own (a tray, a row of pills, a segment) — the same thing looked
 * different from screen to screen.
 *
 * Always one line. When the names fit, the segments share the width equally; when they do not («Анкеты · Приглашения ·
 * Обучающие · Актуализация» on a phone), the line scrolls — with a fade at the edge and the open tab brought into
 * view, like the chat folders in Telegram. Never a second line: one strip of sections and one line of tabs is
 * the whole navigation of a screen. Two to five tabs; four and five take a smaller type. */
export function SegmentTabs<T extends string>({ tabs, active, onPick, className }: {
  tabs: readonly SegmentTab<T>[]; active: T; onPick: (t: T) => void; className?: string;
}) {
  if (tabs.length <= 1) return null;
  const size = tabs.length >= 5 ? "text-xs" : tabs.length === 4 ? "text-[13px]" : "text-sm";
  return (
    <div role="tablist" className={cn("rounded-2xl bg-muted p-1", className)}>
      <ChipStrip active={active} tone="muted" whole className="mx-0" innerClassName="px-0">
        <div className="flex min-w-full gap-1">
          {tabs.map((t) => {
            const on = t.id === active;
            return (
              <button key={t.id} type="button" role="tab" aria-selected={on} data-active={on || undefined}
                      onClick={() => { if (!on) { tapHaptic(); onPick(t.id); } }}
                      className={cn("press flex h-9 min-w-max flex-1 basis-0 items-center justify-center gap-1.5 rounded-xl px-2 font-semibold whitespace-nowrap transition-colors duration-200",
                                    size, on ? "bg-card text-foreground shadow-lift" : "text-muted-foreground hover:text-foreground")}>
                {t.label}
                {!!t.n && <Count n={t.n} red={!!t.red} />}
              </button>
            );
          })}
        </div>
      </ChipStrip>
    </div>
  );
}

/** The waiting counter of a chip or a tab (the same one in the panel strip, on the home tiles and in the menu). */
export function Count({ n, active, red }: { n: number; active?: boolean; red?: boolean }) {
  if (n <= 0) return null;
  return (
    <span className={cn("ml-1.5 inline-grid min-w-5 place-items-center rounded-full px-1.5 text-[11px] leading-5 tabular",
                       red ? "bg-cancel text-white" : active ? "bg-white/20" : "bg-wait text-white")}>
      {n > 99 ? "99+" : n}
    </span>
  );
}
