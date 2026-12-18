"use client";

import type { Application, Rating } from "@/lib/api";
import { cn } from "@/lib/utils";
import { field } from "./shared";

/** 18.12 (ТЗ онбординга §6): the candidate filters the rating's parts suggest. Any of them is «any / yes / no». */
export type Pick3 = "" | "yes" | "no";

/** The filters of a candidate list at the moment; all empty — nothing is filtered. */
export interface CandidateFilters {
  /** any work experience */
  exp: Pick3;
  /** experience with people */
  people: Pick3;
  /** the direction «Продажи» among the experiences with people */
  sales: Pick3;
  /** how many convenient days (training_days), 0 — any */
  daysFrom: number;
  daysTo: number;
  /** waiting in the onboarding for at least so many days, 0 — any */
  waitDays: number;
}

export const noFilters: CandidateFilters = { exp: "", people: "", sales: "", daysFrom: 0, daysTo: 0, waitDays: 0 };

const isSales = (name: string) => name.trim().toLowerCase() === "продажи";
const withSales = (a: Application) => (a.exp_people ?? []).some(isSales);
const withExp = (a: Application) => !!a.exp_kind && a.exp_kind !== "none";
const withPeople = (a: Application) => a.exp_kind === "people" || a.exp_kind === "both";

/** Whether the questionnaire passes the filters. The availability on the chosen date is not among them: the server's
 *  list of the date already has it on (ТЗ онбординга §6). */
export function fits(a: Application, f: CandidateFilters): boolean {
  const yes = (on: Pick3, value: boolean) => on === "" || (on === "yes") === value;
  const days = a.training_days.length;
  return yes(f.exp, withExp(a)) && yes(f.people, withPeople(a)) && yes(f.sales, withSales(a))
    && days >= f.daysFrom && (!f.daysTo || days <= f.daysTo)
    && (!f.waitDays || (a.rating?.hours ?? 0) >= f.waitDays * 24);
}

export const filtersOn = (f: CandidateFilters) =>
  !!f.exp || !!f.people || !!f.sales || f.daysFrom > 0 || f.daysTo > 0 || f.waitDays > 0;

/** The rating's explanation — only the parts that give points, each with its points: «Опыт с людьми +25 ·
 *  Продажи +10 · Общение 8/10 +16 · 7 дней +25 · Ждёт 6 дней +15». */
export function whyRating(r?: Rating | null): string {
  const plus = (r?.parts ?? []).filter((p) => p.points > 0);
  return plus.length ? plus.map((p) => `${p.title} +${p.points}`).join(" · ") : "Пока без преимуществ";
}

/** The score next to the name — where the list goes by the rating. */
export function RatingChip({ r }: { r?: Rating | null }) {
  if (!r) return null;
  return (
    <span title={whyRating(r)} className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs font-semibold text-foreground tabular">
      рейтинг {r.score}
    </span>
  );
}

// The orders (ТЗ онбординга §6): the ⭐ ones come first — as on every onboarding list — then the chosen one
const score = (a: Application) => a.rating?.score ?? 0;
const waited = (a: Application) => a.rating?.hours ?? 0;
const newest = (a: Application, b: Application) => (b.created_at ?? "").localeCompare(a.created_at ?? "") || b.id - a.id;

/** By the rating; an equal one — the newer questionnaire, as the lists go by default. */
export const byRating = (a: Application, b: Application) => score(b) - score(a) || newest(a, b);
/** Who has waited in the onboarding longer (the rating's hours — on every tab). */
export const byWaited = (a: Application, b: Application) => waited(b) - waited(a) || newest(a, b);
export const byNewest = newest;

// The rows fit a 390 px screen in one line: the label column is as wide as the block's other rows
const label = "w-24 text-muted-foreground";
const box = cn(field, "h-10 w-28");

function PickRow({ name, text, value, onChange }: { name: string; text: string; value: Pick3; onChange: (value: Pick3) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className={label}>{text}</span>
      <select aria-label={name} className={box} value={value} onChange={(e) => onChange(e.target.value as Pick3)}>
        <option value="">любой</option>
        <option value="yes">есть</option>
        <option value="no">нет</option>
      </select>
    </div>
  );
}

const dayInput = (title: string, hint: string, value: number, change: (n: number) => void) => (
  <input inputMode="numeric" aria-label={title} placeholder={hint} className={cn(field, "h-10 w-20")}
         value={value || ""} onChange={(e) => change(Math.min(7, Number(e.target.value.replace(/\D/g, "").slice(0, 1)) || 0))} />
);

/** The filter rows on the questionnaire — the same in «Онбординге» and in the new wave's wizard. `sales` — whether
 *  the filter «опыт в продажах» is offered (the category is in the current list of directions). */
export function CandidateFilterRows({ f, set, sales }: { f: CandidateFilters; set: (f: CandidateFilters) => void; sales: boolean }) {
  return (
    <>
      <PickRow name="Опыт работы" text="Опыт работы" value={f.exp} onChange={(exp) => set({ ...f, exp })} />
      <PickRow name="Опыт с людьми" text="С людьми" value={f.people} onChange={(people) => set({ ...f, people })} />
      {sales && <PickRow name="Опыт в продажах" text="Продажи" value={f.sales} onChange={(v) => set({ ...f, sales: v })} />}
      <div className="flex flex-wrap items-center gap-2">
        <span className={label}>Удобно дней</span>
        {dayInput("Удобных дней от", "от", f.daysFrom, (daysFrom) => set({ ...f, daysFrom }))}
        {dayInput("Удобных дней до", "до", f.daysTo, (daysTo) => set({ ...f, daysTo }))}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className={label}>Ждёт уже</span>
        <select aria-label="Ждёт в онбординге" className={cn(field, "h-10 w-auto min-w-0 max-w-full")} value={f.waitDays}
                onChange={(e) => set({ ...f, waitDays: Number(e.target.value) || 0 })}>
          <option value={0}>любое</option>
          <option value={1}>больше дня</option>
          <option value={3}>больше 3 дней</option>
          <option value={7}>больше недели</option>
        </select>
      </div>
    </>
  );
}
