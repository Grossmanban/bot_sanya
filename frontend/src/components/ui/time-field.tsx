"use client";

import { useState } from "react";
import { Clock3 } from "lucide-react";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Button } from "@/components/ui/button";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

/** 19.12 (ТЗ улучшения §1.1): своё поле времени вместо нативного `input[type="time"]`. Нативное поле в WebView
 * Telegram (iOS/Android) рисует внутреннюю разметку по своим метрикам: широкий шрифт раздувал плашку, циферки
 * стояли не по центру, на iOS поле не сжималось и вылезало за экран. Здесь плашка с центрированным значением
 * (Onest, табличные цифры) и нижняя шторка с сеткой часов/минут — одинаково на любом устройстве. */

const pad = (n: number) => String(n).padStart(2, "0");
const HOURS = Array.from({ length: 24 }, (_, i) => i);
const MINUTES = Array.from({ length: 12 }, (_, i) => i * 5);

function split(value: string): { h: number; m: number } {
  const [h, m] = value.split(":").map(Number);
  return { h: Number.isFinite(h) ? h : 16, m: Number.isFinite(m) ? m : 0 };
}

export function TimeField({
  label,
  value,
  onChange,
  invalid,
  disabled,
  className,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  invalid?: boolean;
  disabled?: boolean;
  /** высота плашки: по умолчанию h-14 (форма смены); в админ-листе h-12 */
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [{ h, m }, setDraft] = useState(() => split(value));

  const show = value || "—:—";
  const minuteOptions = MINUTES.includes(m) ? MINUTES : [...MINUTES, m].sort((a, b) => a - b);

  const openPicker = () => {
    if (disabled) return;
    tapHaptic();
    setDraft(split(value));
    setOpen(true);
  };

  const confirm = () => {
    tapHaptic();
    onChange(`${pad(h)}:${pad(m)}`);
    setOpen(false);
  };

  const chip = (active: boolean) =>
    cn(
      "press grid h-10 place-items-center rounded-xl text-sm font-semibold tabular transition-colors duration-200",
      active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground hover:text-foreground",
    );

  return (
    <div className="space-y-1.5">
      <span className="text-sm text-muted-foreground">{label}</span>
      <button
        type="button"
        disabled={disabled}
        onClick={openPicker}
        aria-label={`${label}: ${show}`}
        className={cn(
          "flex h-14 w-full items-center justify-center gap-2 rounded-2xl bg-muted px-4 outline-none transition-shadow focus-visible:ring-2 focus-visible:ring-ring/25 disabled:opacity-50",
          invalid && "ring-2 ring-cancel/50",
          className,
        )}
      >
        <span className="text-lg font-semibold tabular">{show}</span>
        <Clock3 className="size-4 shrink-0 text-muted-foreground" />
      </button>

      <Drawer open={open} onOpenChange={setOpen} repositionInputs={false}>
        <DrawerContent className="mx-auto max-h-[85dvh] max-w-md rounded-t-[1.75rem] border-0 bg-card">
          <div className="pb-safe overflow-y-auto px-5 pt-2">
            <DrawerTitle className="font-display text-xl font-semibold">{label}</DrawerTitle>
            <DrawerDescription className="sr-only">Выберите час и минуты</DrawerDescription>

            <p className="mt-3 text-center font-display text-4xl font-semibold tabular leading-none">
              {pad(h)}:{pad(m)}
            </p>

            <p className="mt-5 text-sm text-muted-foreground">Час</p>
            <div className="mt-2 grid grid-cols-6 gap-1.5">
              {HOURS.map((hour) => (
                <button key={hour} type="button" aria-pressed={h === hour} onClick={() => { tapHaptic(); setDraft((d) => ({ ...d, h: hour })); }}
                        className={chip(h === hour)}>
                  {pad(hour)}
                </button>
              ))}
            </div>

            <p className="mt-4 text-sm text-muted-foreground">Минуты</p>
            <div className="mt-2 grid grid-cols-6 gap-1.5">
              {minuteOptions.map((minute) => (
                <button key={minute} type="button" aria-pressed={m === minute} onClick={() => { tapHaptic(); setDraft((d) => ({ ...d, m: minute })); }}
                        className={chip(m === minute)}>
                  {pad(minute)}
                </button>
              ))}
            </div>

            <Button size="lg" className="press mt-5 h-12 w-full rounded-2xl text-base font-semibold" onClick={confirm}>
              Готово
            </Button>
          </div>
        </DrawerContent>
      </Drawer>
    </div>
  );
}