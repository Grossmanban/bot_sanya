"use client";

import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { CalendarDays, Check, TriangleAlert } from "lucide-react";
import type { NormProgress } from "@/lib/api";
import { cn } from "@/lib/utils";
import { NORM_COLOR, days, exits } from "./week-hero";

/** 10.12: the «Норма выходов» indicator's cheat sheet (`week-hero.tsx`) — what the norm is, how much is left and
 * what happens if the week ends short of it. Loaded when first opened: the week card carries the indicator alone. */
export function NormSheet({ norm, next, open, onClose }: {
  norm: NormProgress | null;
  /** the sheet is about the next week */
  next: boolean;
  open: boolean;
  onClose: () => void;
}) {
  const color = norm ? NORM_COLOR[norm.state] : NORM_COLOR.progress;
  const tone = norm?.state === "ok" ? "bg-go-soft text-go" : norm?.state === "risk" ? "bg-cancel-soft text-cancel" : "bg-wait-soft text-wait";
  return (
    <Drawer open={open && !!norm} onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[1.75rem] border-0 bg-card">
        {open && norm && (
          <>
            <DrawerTitle className="sr-only">Норма выходов</DrawerTitle>
            <DrawerDescription className="sr-only">Сколько выходов записано на неделю и что будет, если выйти меньше</DrawerDescription>
            <div className="pb-safe overflow-y-auto px-5 pt-2">
              <div className={cn("pop flex items-center gap-4 rounded-[1.75rem] p-4", tone)}>
                <span className="grid size-12 shrink-0 place-items-center rounded-2xl bg-card" style={{ color }}>
                  {norm.state === "ok" ? <Check className="size-6" strokeWidth={3} />
                    : norm.state === "risk" ? <TriangleAlert className="size-6" /> : <CalendarDays className="size-6" />}
                </span>
                <span className="min-w-0">
                  <span className="block text-xs font-medium">Норма выходов</span>
                  <span className="flex items-baseline gap-1.5 font-display text-2xl leading-tight font-semibold tabular">
                    {Math.min(norm.done, norm.required)}
                    <span className="text-base font-medium opacity-80">из</span>
                    {norm.required}
                  </span>
                </span>
              </div>

              <div className="mt-6 space-y-3 text-[15px] leading-relaxed">
                <p>
                  {norm.personal && <>У вас личная норма — {norm.required} {exits(norm.required)} в неделю. </>}
                  <b className="font-semibold">Норма</b> — минимум {norm.required} {exits(norm.required)} за неделю
                  с понедельника по воскресенье. {normSentence(norm, next)}
                </p>
                <p className={cn("rounded-2xl px-4 py-3 text-sm", tone)}>
                  Если к концу недели выходов меньше нормы, в понедельник появится нарушение:
                  оштрафовать или оправдать решает руководитель.
                </p>
                {norm.state === "risk" && norm.days_left > 0 && (
                  <p className="rounded-2xl bg-cancel-soft px-4 py-3 text-sm text-cancel">
                    До конца недели {norm.days_left} {days(norm.days_left)}, а записаться нужно ещё на {norm.left} {days(norm.left)}.
                    Норму уже не закрыть — напишите руководителю.
                  </p>
                )}
                <p>
                  <b className="font-semibold">Больше</b> нормы выходить можно — каждый дополнительный выход идёт в плюс
                  к заработку и рейтингу. <b className="font-semibold">Меньше</b> — нельзя.
                </p>
                <p>Если не получается выйти по уважительной причине, предупредите руководителя заранее.</p>
              </div>

              <Button size="lg" className="press mt-6 h-12 w-full rounded-2xl font-semibold" onClick={onClose}>Понятно</Button>
            </div>
          </>
        )}
      </DrawerContent>
    </Drawer>
  );
}

/** the state of the norm in one sentence: nothing booked yet, how much is left, or met */
function normSentence(n: NormProgress, next: boolean): string {
  const where = next ? "На следующую неделю вы записаны" : "Вы записаны";
  if (!n.done) return `На ${next ? "следующую неделю" : "этой неделе"} вы пока не записаны.`;
  const booked = `${where} на ${n.done} ${days(n.done)} из ${n.required}`;
  if (n.done < n.required) return `${booked} — осталось записаться ещё на ${n.left} ${days(n.left)}.`;
  return `${booked} — норма закрыта.`;
}
