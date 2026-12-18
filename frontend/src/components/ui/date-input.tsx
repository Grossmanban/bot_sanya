"use client";

import { forwardRef, type InputHTMLAttributes } from "react";
import { CalendarDays } from "lucide-react";
import { cn } from "@/lib/utils";

/** 18.12 (аудит): a date field that reads ДД.ММ.ГГГГ in any WebView locale — the native input showed
 * MM/DD/YYYY where the system locale is not Russian. The real input stays on top, transparent: the tap,
 * the keyboard and the picker are the system's; the formatted date with a calendar icon is what shows. */
export const DateInput = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function DateInput({ className, value, disabled, ...props }, ref) {
    const text = typeof value === "string" && value ? value.split("-").reverse().join(".") : "ДД.ММ.ГГГГ";
    return (
      <span className="relative block min-w-0">
        <span aria-hidden className={cn(className, "pointer-events-none flex items-center justify-between gap-2", disabled && "opacity-50")}>
          <span className={cn("truncate tabular", !value && "text-muted-foreground")}>{text}</span>
          <CalendarDays className="size-4 shrink-0 text-muted-foreground" />
        </span>
        <input ref={ref} type="date" value={value} disabled={disabled} {...props}
               className="absolute inset-0 h-full w-full cursor-pointer opacity-0" />
      </span>
    );
  },
);
