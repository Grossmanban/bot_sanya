"use client";

import { Minus, Plus } from "lucide-react";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

const STEP = 5;
const field = "w-full rounded-2xl border-0 bg-muted px-4 outline-none transition-shadow focus:ring-2 focus:ring-ring/25";

/** 01.12: the volume picker shared by the shift form and the limit-exception request — −/+ by 5, numeric input. */
export function VolumeStepper({ value, onChange, disabled }: {
  value: string; onChange: (v: string) => void; disabled?: boolean;
}) {
  const volume = Number(value) || 0;
  const step = (delta: number) => {
    tapHaptic();
    onChange(String(Math.max(0, volume + delta) || ""));
  };
  return (
    <div className="flex items-center gap-2">
      <button type="button" aria-label={`Минус ${STEP}`} disabled={disabled} onClick={() => step(-STEP)}
              className="press grid size-14 shrink-0 place-items-center rounded-2xl bg-muted hover:bg-secondary disabled:opacity-50">
        <Minus className="size-5" />
      </button>
      <input inputMode="numeric" pattern="[0-9]*" aria-label="Объём" placeholder="0" disabled={disabled}
             className={cn(field, "h-14 text-center font-display text-2xl font-semibold tabular")}
             value={value} onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 5))} />
      <button type="button" aria-label={`Плюс ${STEP}`} disabled={disabled} onClick={() => step(STEP)}
              className="press grid size-14 shrink-0 place-items-center rounded-2xl bg-muted hover:bg-secondary disabled:opacity-50">
        <Plus className="size-5" />
      </button>
    </div>
  );
}
