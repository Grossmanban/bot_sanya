"use client";

/* 11.12: точки — оценка по дням недели, лимит людей по дням и статистика точки (этап 4 плана 10.12, просьба
   заказчика: «как давно точка создана, сколько раз на неё выходили, кто чаще всего работает, статистика с понедельника
   по воскресенье, тир-лист хорошая / средняя / плохая, лимиты по дням недели»). Оценку ставит руководитель, а с
   тумблером «Автоматическая оценка точек» (в «Настройках») — система по последним 90 дням; ручные оценки в это время
   ждут и возвращаются, когда тумблер выключают. */

import { useEffect, useState } from "react";
import { BarChart3, LoaderCircle } from "lucide-react";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type AdminPoint, type Point, type PointRating, type PointStats } from "@/lib/api";
import { WEEKDAYS, WEEKDAYS_SHORT, plural } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";

const DAYS = [0, 1, 2, 3, 4, 5, 6];
/** «хорошая» is the manager's word; on the chips the short form fits seven of them in a row; `dot` — the colour alone */
export const RATING: Record<PointRating, { label: string; short: string; chip: string; text: string; dot: string }> = {
  good: { label: "хорошая", short: "хор.", chip: "bg-go-soft text-go", text: "text-go", dot: "bg-go" },
  avg: { label: "средняя", short: "сред.", chip: "bg-wait-soft text-wait", text: "text-wait", dot: "bg-wait" },
  bad: { label: "плохая", short: "плох.", chip: "bg-cancel/10 text-cancel", text: "text-cancel", dot: "bg-cancel" },
  none: { label: "нет оценки", short: "—", chip: "bg-muted text-muted-foreground", text: "text-muted-foreground", dot: "" },
};
const CHOICES: PointRating[] = ["good", "avg", "bad"];

type Save = (body: Parameters<typeof api.admin.updatePoint>[1], success: string) => Promise<void>;

const rating = (byDay: Record<string, PointRating> | undefined, day: number): PointRating => byDay?.[day] ?? "none";

/** Seven chips — one per weekday, coloured by the rating; with `onPick` they choose the day to rate */
export function RatingChips({ byDay, picked, onPick }: {
  byDay: Record<string, PointRating>; picked?: number; onPick?: (day: number) => void;
}) {
  return (
    <div className="grid grid-cols-7 gap-1.5" role={onPick ? "group" : undefined} aria-label="Оценка по дням недели">
      {DAYS.map((d) => {
        const meta = RATING[rating(byDay, d)];
        const on = picked === d;
        return (
          <button key={d} type="button" disabled={!onPick} aria-pressed={on} aria-label={`${WEEKDAYS[d]}: ${meta.label}`}
                  onClick={() => onPick?.(d)}
                  className={cn("min-w-0 rounded-2xl px-1 py-2 text-center transition-transform", onPick && "press", meta.chip,
                                on && "ring-2 ring-ring/40", !onPick && "cursor-default")}>
            <span className="block text-[11px] font-semibold opacity-80">{WEEKDAYS_SHORT[d]}</span>
            <span className="block text-xs font-semibold">{meta.short}</span>
          </button>
        );
      })}
    </div>
  );
}

/** The line under the point's name: how old it is, the month's outings and people, its place among the points */
export function PointFacts({ point }: { point: AdminPoint }) {
  const bits: string[] = [];
  if (point.created_days != null) {
    bits.push(point.created_days === 0 ? "создана сегодня"
      : `создана ${point.created_days} ${plural(point.created_days, "день", "дня", "дней")} назад`);
  }
  if (point.outings_30 > 0) {
    bits.push(`за месяц ${point.outings_30} ${plural(point.outings_30, "выход", "выхода", "выходов")} · `
              + `${point.people_30} ${plural(point.people_30, "человек", "человека", "человек")}`);
    if (point.rank_30) bits.push(`${point.rank_30.place}-я по популярности из ${point.rank_30.of}`);
  } else {
    bits.push("за месяц выходов не было");
  }
  return <p className="text-xs text-muted-foreground">{bits.join(" · ")}</p>;
}

/** The ratings of the weekdays: the manager's own (a day is picked, then rated) or — while the setting is on —
   the system's, read-only, with what the last 90 days say about every day */
export function RatingEditor({ point, auto, busy, onSave }: { point: AdminPoint; auto: boolean; busy: string | null; onSave: Save }) {
  const [picked, setPicked] = useState(0);
  const [draft, setDraft] = useState<Record<string, PointRating>>(() => ({ ...point.rating }));
  // the saved ratings come back from the server — show them as they are stored
  useEffect(() => setDraft({ ...point.rating }), [point.rating]);
  if (auto) {
    return (
      <div className="space-y-3">
        <RatingChips byDay={point.auto} />
        <ul className="space-y-1">
          {DAYS.map((d) => (
            <li key={d} className="text-xs text-muted-foreground">
              <span className={cn("font-semibold", RATING[rating(point.auto, d)].text)}>{WEEKDAYS_SHORT[d]}</span>
              {" · "}{point.facts[d]}
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">
          Оценку ставит система по последним 90 дням: план на 90 % и выше — «хорошая», от 70 % — «средняя», ниже —
          «плохая»; меньше трёх выходов за день недели — мало данных. Свои оценки сохранены и вернутся, когда
          выключите «Автоматическую оценку точек» в «Настройках».
        </p>
      </div>
    );
  }
  const current = rating(draft, picked);
  const dirty = JSON.stringify(draft) !== JSON.stringify(point.rating);
  return (
    <div className="space-y-3">
      <RatingChips byDay={draft} picked={picked} onPick={setPicked} />
      <p className="text-xs text-muted-foreground">
        <span className="font-semibold text-foreground">{WEEKDAYS[picked]}.</span> {point.hints[picked]}
      </p>
      <div className="flex flex-wrap gap-2" role="radiogroup" aria-label={`Оценка: ${WEEKDAYS[picked]}`}>
        {CHOICES.map((r) => (
          <button key={r} type="button" role="radio" aria-checked={current === r}
                  onClick={() => setDraft({ ...draft, [picked]: r })}
                  className={cn("press h-10 rounded-2xl px-4 text-sm font-semibold", RATING[r].chip,
                                current === r ? "ring-2 ring-ring/40" : "opacity-60")}>
            {RATING[r].label}
          </button>
        ))}
        {current !== "none" && (
          <button type="button" onClick={() => setDraft({ ...draft, [picked]: "none" })}
                  className="press h-10 rounded-2xl px-3 text-sm font-semibold text-muted-foreground hover:bg-muted">
            Снять оценку
          </button>
        )}
      </div>
      {dirty && (
        <Button size="sm" className="press h-9 rounded-xl px-4" disabled={!!busy}
                onClick={() => onSave({ rating: Object.fromEntries(DAYS.map((d) => [d, draft[d] === "none" ? null : draft[d]])) },
                                      "Оценки сохранены")}>
          {busy === "rating" && <LoaderCircle className="animate-spin" />} Сохранить оценки
        </Button>
      )}
    </div>
  );
}

const sameLimits = (draft: Record<string, string>, saved: Record<string, number> | undefined) =>
  DAYS.every((d) => (draft[d] || "") === (saved?.[d] != null ? String(saved[d]) : ""));

/** «Лимит по дням недели»: a number per weekday; empty — the general limit of the point */
export function WeekdayLimits({ point, busy, onSave }: { point: AdminPoint; busy: string | null; onSave: Save }) {
  const [draft, setDraft] = useState<Record<string, string>>(() =>
    Object.fromEntries(DAYS.map((d) => [d, point.capacity_days?.[d] != null ? String(point.capacity_days[d]) : ""])));
  useEffect(() => setDraft(Object.fromEntries(DAYS.map((d) => [d, point.capacity_days?.[d] != null ? String(point.capacity_days[d]) : ""]))),
           [point.capacity_days]);
  const own = DAYS.filter((d) => draft[d]).length;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-7 gap-1.5">
        {DAYS.map((d) => (
          <label key={d} className="min-w-0 text-center">
            <span className="block pb-1 text-[11px] font-semibold text-muted-foreground">{WEEKDAYS_SHORT[d]}</span>
            <input inputMode="numeric" aria-label={`Лимит на ${WEEKDAYS[d]}`} value={draft[d]}
                   placeholder={point.capacity ? String(point.capacity) : "∞"}
                   onChange={(e) => setDraft({ ...draft, [d]: e.target.value.replace(/\D/g, "").slice(0, 3) })}
                   className={cn("h-11 w-full min-w-0 rounded-2xl border-0 bg-muted px-1 text-center tabular outline-none focus:ring-2 focus:ring-ring/25",
                                 draft[d] && "font-semibold")} />
          </label>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        {own
          ? `Свои лимиты — ${own} ${plural(own, "день", "дня", "дней")} недели; остальные живут по общему`
            + (point.capacity ? ` (${point.capacity}).` : " — без лимита.")
          : `Пусто — общий лимит${point.capacity ? ` (${point.capacity})` : " не задан"}. «Распределение» и запись в график считают лимит именно этого дня.`}
      </p>
      {!sameLimits(draft, point.capacity_days) && (
        <Button size="sm" className="press h-9 rounded-xl px-4" disabled={!!busy}
                onClick={() => onSave({ capacity_days: Object.fromEntries(DAYS.map((d) => [d, draft[d] ? Number(draft[d]) : null])) },
                                      "Лимиты по дням сохранены")}>
          {busy === "limits" && <LoaderCircle className="animate-spin" />} Сохранить лимиты по дням
        </Button>
      )}
    </div>
  );
}

const PERIODS = [["month", "Месяц"], ["quarter", "3 месяца"], ["all", "Всё время"]] as const;

/** The point's statistics screen: a period, the totals, every weekday, who works there most often */
export function PointStatsDrawer({ point, onClose }: { point: Point; onClose: () => void }) {
  const [period, setPeriod] = useState<"month" | "quarter" | "all">("month");
  // loaded on opening and on every change of the period; a period's numbers are shown only for that period
  const { data, loading } = useLoad(() => api.admin.pointStats(point.id, period), [period]);
  const s: PointStats | undefined = data?.point?.id === point.id && data.period === period ? data : undefined;
  const top = Math.max(1, ...(s?.weekdays.map((w) => w.outings) ?? [1]));
  const best = Math.max(1, ...(s?.people_top.map((p) => p.outings) ?? [1]));
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Статистика точки {point.name}</DrawerTitle>
        <DrawerDescription className="sr-only">Выходы, отчёты, люди и выполнение плана по дням недели</DrawerDescription>
        <div className="pb-safe space-y-4 overflow-y-auto px-5 pt-2">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h2 className="font-display text-xl font-semibold">{point.name}</h2>
              {s && (
                <p className="text-sm text-muted-foreground">
                  {s.created_days != null && (s.created_days === 0 ? "создана сегодня"
                    : `создана ${s.created_days} ${plural(s.created_days, "день", "дня", "дней")} назад`)}
                  {s.rank && ` · ${s.rank.place}-я по популярности из ${s.rank.of}`}
                </p>
              )}
            </div>
            <button type="button" onClick={onClose} className="press shrink-0 rounded-full bg-muted px-4 py-2 text-sm font-semibold">
              Закрыть
            </button>
          </div>
          <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted/50 p-1" role="tablist" aria-label="Период">
            {PERIODS.map(([id, label]) => (
              <button key={id} type="button" role="tab" aria-selected={period === id} onClick={() => setPeriod(id)}
                      className={cn("press rounded-xl py-2 text-sm font-semibold", period === id ? "bg-card text-foreground shadow-lift" : "text-muted-foreground")}>
                {label}
              </button>
            ))}
          </div>
          {!s ? (
            <Skeleton className="h-72 rounded-3xl" />
          ) : (
            <>
              <div className="grid grid-cols-3 gap-2">
                {[
                  ["Выходов", String(s.outings)],
                  ["С отчётом", String(s.confirmed)],
                  ["Людей", String(s.people)],
                ].map(([label, value]) => (
                  <div key={label} className="rounded-2xl bg-muted px-3 py-3">
                    <p className="text-xl font-semibold tabular">{value}</p>
                    <p className="text-xs text-muted-foreground">{label}</p>
                  </div>
                ))}
              </div>
              <div className="rounded-2xl bg-muted px-4 py-3">
                <p className="flex items-baseline justify-between gap-2 text-sm">
                  <span className="text-muted-foreground">Выполнение плана</span>
                  <span className={cn("font-semibold tabular", s.plan_pct == null ? "text-muted-foreground"
                    : s.plan_pct >= 90 ? "text-go" : s.plan_pct >= 70 ? "text-wait" : "text-cancel")}>
                    {s.plan_pct == null ? "нет данных" : `${s.plan_pct} %`}
                  </span>
                </p>
                <div className="mt-2 h-2 overflow-hidden rounded-full bg-background">
                  <span className={cn("block h-full rounded-full", s.plan_pct == null ? "" : s.plan_pct >= 90 ? "bg-go" : s.plan_pct >= 70 ? "bg-wait" : "bg-cancel")}
                        style={{ width: `${Math.min(100, s.plan_pct ?? 0)}%` }} />
                </div>
                <p className="mt-1.5 text-xs text-muted-foreground">
                  {s.plan > 0 ? `${s.fact} из ${s.plan} шт. по принятым отчётам` : "по принятым отчётам плана нет"}
                  {s.days ? ` · за ${s.days} ${plural(s.days, "день", "дня", "дней")}` : " · за всё время"}
                  {!loading && s.outings === 0 ? " · выходов не было" : ""}
                </p>
              </div>
              <section className="space-y-2">
                <h3 className="flex items-center gap-2 text-sm font-semibold"><BarChart3 className="size-4 text-muted-foreground" />По дням недели</h3>
                <ul className="grid grid-cols-7 items-end gap-1.5" aria-label="Выходы по дням недели">
                  {s.weekdays.map((w) => (
                    <li key={w.weekday} className="text-center">
                      <span className="block pb-1 text-xs font-semibold tabular">{w.outings}</span>
                      <span className="mx-auto block w-full max-w-8 rounded-t-xl bg-primary/80" style={{ height: `${8 + Math.round(w.outings / top * 56)}px` }}
                            title={`${WEEKDAYS[w.weekday]}: ${w.outings} ${plural(w.outings, "выход", "выхода", "выходов")}${w.plan_pct != null ? `, план на ${w.plan_pct} %` : ""}`} />
                      <span className="block pt-1 text-[11px] font-semibold text-muted-foreground">{WEEKDAYS_SHORT[w.weekday]}</span>
                      <span className={cn("block text-[11px] tabular", w.plan_pct == null ? "text-muted-foreground/70"
                        : w.plan_pct >= 90 ? "text-go" : w.plan_pct >= 70 ? "text-wait" : "text-cancel")}>
                        {w.plan_pct == null ? "—" : `${w.plan_pct} %`}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
              <section className="space-y-2">
                <h3 className="text-sm font-semibold">Кто чаще всего работает</h3>
                {s.people_top.length === 0 ? (
                  <p className="text-sm text-muted-foreground">За этот период на точке никто не работал.</p>
                ) : (
                  <ul className="space-y-2">
                    {s.people_top.map((p, i) => (
                      <li key={p.name} className="flex items-center gap-3">
                        <span className="w-5 shrink-0 text-right text-sm text-muted-foreground tabular">{i + 1}</span>
                        <span className="min-w-0 flex-1 truncate text-sm font-medium">{p.name}</span>
                        <span className="shrink-0 text-sm text-muted-foreground tabular">{p.outings} {plural(p.outings, "выход", "выхода", "выходов")}</span>
                        <span className="hidden h-2 w-16 shrink-0 overflow-hidden rounded-full bg-muted sm:block">
                          <span className="block h-full rounded-full bg-primary/80" style={{ width: `${Math.round(p.outings / best * 100)}%` }} />
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </>
          )}
          <Button variant="secondary" className="h-12 w-full rounded-2xl font-semibold" onClick={onClose}>Закрыть</Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}
