"use client";

import type { ComponentType, ReactNode } from "react";
import { Inbox, type LucideProps } from "lucide-react";
import { cn } from "@/lib/utils";

/** 25.12 (ТЗ «Меньше кнопок»): the one «nothing here» of the app — an icon, one line, an optional action.
 * `ok` — the green card for «nothing waits for you»; `neutral` — a plain empty list. Before, the queues each
 * said it their own way: a green card, a line with a tick, grey text in a card, «сейчас нет». */
export function EmptyState({ icon: Icon = Inbox, title, text, action, tone = "neutral", className }: {
  icon?: ComponentType<LucideProps>; title: string; text?: ReactNode; action?: ReactNode;
  tone?: "ok" | "neutral"; className?: string;
}) {
  const ok = tone === "ok";
  return (
    <div className={cn("row-in flex items-start gap-4 rounded-3xl p-5 shadow-lift md:p-6", ok ? "bg-go-soft" : "bg-card", className)}>
      <span className={cn("grid size-12 shrink-0 place-items-center rounded-2xl", ok ? "bg-go text-white" : "bg-muted text-muted-foreground")}>
        <Icon className="size-6" strokeWidth={ok ? 2.5 : 2} />
      </span>
      <div className="min-w-0 flex-1">
        <p className="font-semibold">{title}</p>
        {text && <p className="mt-0.5 text-sm text-muted-foreground">{text}</p>}
        {action && <div className="mt-3">{action}</div>}
      </div>
    </div>
  );
}
