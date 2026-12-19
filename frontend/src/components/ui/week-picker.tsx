"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { addDays, parseDay, weekRange } from "@/lib/format";
import { cn } from "@/lib/utils";

/** 19.12 (ТЗ улучшения §7.5): выбор ПЕРИОДА-НЕДЕЛИ, а не одного дня. Значение — понедельник ISO;
 * показываем диапазон пн–вс («7–13 дек.») и шагаем неделями. Любой выбранный день нормализуется к понедельнику,
 * чтобы неделя не смещалась относительно остальных расчётов LADDER. */
export function WeekPicker({ value, onChange, className }: {
  value: string;
  onChange: (mondayIso: string) => void;
  className?: string;
}) {
  const monday = addDays(value, -parseDay(value).weekday);
  const sunday = addDays(monday, 6);
  const step = (days: number) => onChange(addDays(monday, days));
  const btn = "press grid size-9 shrink-0 place-items-center rounded-lg text-muted-foreground transition-colors duration-200 hover:text-foreground";
  return (
    <div className={cn("flex h-11 items-center gap-1 rounded-xl bg-muted px-1", className)}>
      <button type="button" aria-label="Предыдущая неделя" className={btn} onClick={() => step(-7)}>
        <ChevronLeft className="size-4" />
      </button>
      <span className="min-w-0 flex-1 text-center text-sm font-semibold tabular">{weekRange(monday, sunday)}</span>
      <button type="button" aria-label="Следующая неделя" className={btn} onClick={() => step(7)}>
        <ChevronRight className="size-4" />
      </button>
    </div>
  );
}