"use client";

import { useMemo, useState } from "react";
import { LoaderCircle, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type AnalyticsCard, type AnalyticsPersonRow } from "@/lib/api";
import { addDays, dayMonth, parseDay, plural, rub, weekRange } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { openProfile, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

const SOURCE_LABEL: Record<string, string> = {
  manual: "Вручную", final_cancel: "Отмена смены", report: "Отчёт", no_show: "Неявка",
  payout: "Выплата", attendance: "Дисциплина", broadcast: "Рассылка", review_fine: "При проверке",
};

const SKIP_LABEL: Record<string, string> = {
  no_start: "без времени начала", no_report: "без отчёта", before_start: "отчёт раньше начала",
  non_positive: "слишком короткое время", manual: "внесён вручную",
};

function presets(today: string) {
  const { weekday, y, m } = parseDay(today);
  const monday = addDays(today, -weekday);
  const monthStart = `${y}-${String(m).padStart(2, "0")}-01`;
  const nextMonth = m === 12 ? `${y + 1}-01-01` : `${y}-${String(m + 1).padStart(2, "0")}-01`;
  const prevMonth = m === 1 ? `${y - 1}-12-01` : `${y}-${String(m - 1).padStart(2, "0")}-01`;
  return [
    { label: "Сегодня", from: today, to: today },
    { label: "Эта неделя", from: monday, to: addDays(monday, 6) },
    { label: "Прошлая неделя", from: addDays(monday, -7), to: addDays(monday, -1) },
    { label: "Этот месяц", from: monthStart, to: addDays(nextMonth, -1) },
    { label: "Прошлый месяц", from: prevMonth, to: addDays(monthStart, -1) },
    { label: "Всё время", from: "2020-01-01", to: today },
  ];
}

const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25";

export function AnalyticsSection() {
  const [showBlocked, setShowBlocked] = useState(false);
  const people = useLoad(() => api.admin.analyticsPeople(showBlocked), [showBlocked]);
  const [user, setUser] = useState<AnalyticsPersonRow | null>(null);
  const ranges = useMemo(() => presets(moscowToday()), []);
  const [range, setRange] = useState(ranges[1]);
  const card = useLoad(
    () => (user ? api.admin.analyticsPerson(user.user_id, range.from, range.to) : Promise.resolve(null)),
    [user?.user_id, range.from, range.to],
  );

  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        {people.data ? (
          <PersonPicker people={people.data.items} value={user} onChange={setUser} />
        ) : <Skeleton className="h-12 rounded-2xl" />}
        <label className="flex cursor-pointer items-center justify-between gap-3">
          <span className="min-w-0 text-sm text-muted-foreground">Показывать заблокированных (их история сохраняется)</span>
          <Switch checked={showBlocked} onCheckedChange={(v) => { tapHaptic(); setShowBlocked(v); }} />
        </label>
        <div className="flex flex-wrap gap-2">
          {ranges.map((r) => (
            <button key={r.label} onClick={() => { tapHaptic(); setRange(r); }}
                    className={cn("press rounded-full px-4 py-2 text-sm font-semibold", range.label === r.label ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {r.label}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <label className="space-y-1.5">
            <span className="text-sm text-muted-foreground">С</span>
            <input type="date" className={field} value={range.from} onChange={(e) => e.target.value && setRange({ label: "", from: e.target.value, to: range.to })} />
          </label>
          <label className="space-y-1.5">
            <span className="text-sm text-muted-foreground">По</span>
            <input type="date" className={field} value={range.to} onChange={(e) => e.target.value && setRange({ label: "", from: range.from, to: e.target.value })} />
          </label>
        </div>
      </section>

      {!user ? (
        <section className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
          Выберите сотрудника — покажем объёмы, штрафы и производительность за период.
        </section>
      ) : card.error ? (
        <p className="text-sm text-destructive">{card.error.message}</p>
      ) : !card.data ? (
        <Skeleton className="h-72 rounded-3xl" />
      ) : (
        <AnalyticsCardView card={card.data} onChanged={() => void card.reload()} />
      )}
    </div>
  );
}

function PersonPicker({ people, value, onChange }: { people: AnalyticsPersonRow[]; value: AnalyticsPersonRow | null; onChange: (p: AnalyticsPersonRow | null) => void }) {
  const [q, setQ] = useState("");
  const filtered = useMemo(() => {
    const s = q.trim().toLowerCase().replace(/^@/, "");
    if (!s) return people;
    return people.filter((p) => `${p.name} ${p.username ?? ""}`.toLowerCase().includes(s));
  }, [q, people]);

  if (value) {
    return (
      <div className="flex items-center justify-between rounded-2xl bg-muted px-4 py-3">
        <button className="min-w-0 text-left" onClick={() => openProfile(value.username, value.telegram_id, value.name)}>
          <span className="block truncate font-semibold">{value.name}</span>
          {value.username && <span className="text-sm text-muted-foreground">@{value.username}</span>}
        </button>
        <button className="shrink-0 text-sm font-semibold" onClick={() => onChange(null)}>Сменить</button>
      </div>
    );
  }
  return (
    <div className="space-y-2">
      <div className="relative">
        <Search className="absolute top-1/2 left-4 size-4 -translate-y-1/2 text-muted-foreground" />
        <input className={cn(field, "pl-11")} placeholder="Имя или @username" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <ul className="max-h-60 divide-y overflow-y-auto rounded-2xl border">
        {filtered.map((p) => (
          <li key={p.user_id}>
            <button className="flex w-full items-center justify-between px-4 py-3 text-left hover:bg-muted/60" onClick={() => { tapHaptic(); onChange(p); }}>
              <span className="font-medium">{p.name}</span>
              <span className="flex items-center gap-2 text-sm text-muted-foreground">
                {p.blocked && <span className="rounded-md bg-cancel-soft px-1.5 py-0.5 text-xs font-semibold text-cancel">заблокирован</span>}
                {p.username ? `@${p.username}` : ""}
              </span>
            </button>
          </li>
        ))}
        {filtered.length === 0 && <li className="px-4 py-3 text-sm text-muted-foreground">Никого не нашли</li>}
      </ul>
    </div>
  );
}

function AnalyticsCardView({ card, onChanged }: { card: AnalyticsCard; onChanged: () => void }) {
  const v = card.volumes;
  const p = card.productivity;
  const f = card.fines;
  const skippedTotal = Object.values(p.skipped).reduce((a, b) => a + b, 0);
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <button className="block max-w-full truncate text-left font-display text-xl font-semibold underline-offset-2 hover:underline"
                    onClick={() => openProfile(card.user.username, card.user.telegram_id, card.user.name)}>{card.user.name}</button>
            <p className="text-sm text-muted-foreground">{dayMonth(card.from)} — {dayMonth(card.to)}{card.user.blocked ? " · заблокирован" : ""}</p>
          </div>
        </div>
        <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 md:grid-cols-4">
          <Metric label="Запрос (план)">{v.requested} шт.</Metric>
          <Metric label="Сделано (факт)">{v.done} шт.</Metric>
          <Metric label="Выполнение">
            <span className={cn(v.pct == null ? "text-muted-foreground" : v.pct >= 100 ? "text-go" : v.pct >= 70 ? "text-foreground" : "text-cancel")}>
              {v.pct == null ? "—" : `${v.pct}%`}
            </span>
          </Metric>
          <Metric label="Подтверждено смен">{v.confirmed_shifts} из {v.active_shifts}</Metric>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          % = сумма подтверждённого факта ÷ сумма запроса. В факт идут только принятые отчёты.
          {v.cancelled > 0 ? ` Отменено: ${v.cancelled} шт.` : ""}
        </p>
      </section>

      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Производительность</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          ед/час = (время сдачи отчёта − начало смены){p.tolerance_hours > 0 ? ` − погрешность ${p.tolerance_hours} ч` : ""}.
        </p>
        <p className="mt-3 font-display text-3xl font-semibold">
          {p.units_per_hour == null ? <span className="text-muted-foreground">—</span> : `${p.units_per_hour} шт/ч`}
        </p>
        {p.units_per_hour != null && (
          <p className="mt-1 text-sm text-muted-foreground">
            {p.sum_fact} шт. за {p.sum_hours} ч · учтено {p.counted_shifts} {plural(p.counted_shifts, "смена", "смены", "смен")}
          </p>
        )}
        {skippedTotal > 0 && (
          <p className="mt-2 rounded-xl bg-muted px-3 py-2 text-xs text-muted-foreground">
            Не учтено {skippedTotal} {plural(skippedTotal, "смена", "смены", "смен")}:{" "}
            {Object.entries(p.skipped).filter(([, n]) => n > 0).map(([k, n]) => `${SKIP_LABEL[k]} — ${n}`).join(", ")}.
            Часы не выдумываются.
          </p>
        )}
        {p.items.some((i) => i.units_per_hour != null) && (
          <ul className="mt-3 divide-y border-t">
            {p.items.filter((i) => i.units_per_hour != null).map((i) => (
              <li key={i.shift_id} className="flex items-center justify-between py-2 text-sm">
                <span className="text-muted-foreground">{dayMonth(i.date)}</span>
                <span className="tabular">{i.fact} шт. / {i.hours} ч = <b>{i.units_per_hour} шт/ч</b></span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Штрафы за период</h3>
        <p className="mt-3 font-display text-3xl font-semibold text-cancel">{rub(f.total)}</p>
        <p className="mt-1 text-sm text-muted-foreground">
          {f.count} {plural(f.count, "штраф", "штрафа", "штрафов")} · {f.units} ед.
        </p>
        {Object.keys(f.by_source).length > 0 && (
          <ul className="mt-3 divide-y border-t">
            {Object.entries(f.by_source).sort((a, b) => b[1] - a[1]).map(([src, amount]) => (
              <li key={src} className="flex items-center justify-between py-2 text-sm">
                <span className="text-muted-foreground">{SOURCE_LABEL[src] ?? src}</span>
                <span className="tabular font-semibold">{rub(amount)}</span>
              </li>
            ))}
          </ul>
        )}
        {f.count === 0 && <p className="mt-2 text-sm text-muted-foreground">Штрафов за период нет.</p>}
      </section>

      <QualityBlock userId={card.user.id} quality={card.quality} onChanged={onChanged} />
    </div>
  );
}

const stamp = (iso: string) => `${iso.slice(11, 16)} ${dayMonth(iso.slice(0, 10))}`;

function QualityBlock({ userId, quality, onChanged }: { userId: number; quality: AnalyticsCard["quality"]; onChanged: () => void }) {
  const [editing, setEditing] = useState<string | null>(null);
  const [history, setHistory] = useState<string | null>(null);
  const [pct, setPct] = useState("");
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  const weeks = useMemo(() => [...quality.weeks].reverse(), [quality.weeks]);
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Качество по неделям</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Оценка вручную за календарную неделю. Нет оценки — «нет оценки», а не 100%. История изменений (кто/когда) сохраняется.
      </p>
      {quality.truncated && <p className="mt-1 text-xs text-muted-foreground">Показаны последние 52 недели периода.</p>}
      <ul className="mt-3 divide-y border-t">
        {weeks.map((w) => (
          <li key={w.week_start} className="py-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm text-muted-foreground">{weekRange(w.week_start, addDays(w.week_start, 6))}</span>
              <span className="flex items-center gap-2">
                <span className={cn("font-semibold tabular", w.pct == null ? "text-muted-foreground" : w.pct >= 80 ? "text-go" : w.pct >= 50 ? "text-foreground" : "text-cancel")}>
                  {w.pct == null ? "нет оценки" : `${w.pct}%`}
                </span>
                <button className="press rounded-lg bg-muted px-2.5 py-1 text-xs font-semibold"
                        onClick={() => { tapHaptic(); setEditing(editing === w.week_start ? null : w.week_start); setPct(w.pct == null ? "" : String(w.pct)); setComment(""); }}>
                  {w.pct == null ? "Оценить" : "Изменить"}
                </button>
                {w.marks > 0 && (
                  <button className="text-xs text-muted-foreground underline-offset-2 hover:underline"
                          onClick={() => setHistory(history === w.week_start ? null : w.week_start)}>
                    история{w.marks > 1 ? ` (${w.marks})` : ""}
                  </button>
                )}
              </span>
            </div>
            {w.pct != null && w.set_by && <p className="mt-0.5 text-xs text-muted-foreground">{w.set_by} · {w.set_at ? stamp(w.set_at) : ""}</p>}
            {history === w.week_start && w.history.length > 0 && (
              <ul className="mt-2 space-y-1 rounded-xl bg-muted px-3 py-2">
                {w.history.map((h, i) => (
                  <li key={i} className="text-xs text-muted-foreground">
                    <b className="text-foreground">{h.pct}%</b> · {h.set_by} · {stamp(h.set_at)}{h.comment ? ` — ${h.comment}` : ""}
                  </li>
                ))}
              </ul>
            )}
            {editing === w.week_start && (
              <div className="row-in mt-2 space-y-2 rounded-xl border p-3">
                <label className="flex items-center gap-2">
                  <span className="text-sm font-semibold">Качество, %</span>
                  <input inputMode="numeric" value={pct} onChange={(e) => setPct(e.target.value.replace(/\D/g, "").slice(0, 3))}
                         className="h-10 w-24 rounded-xl border-0 bg-muted px-3 text-center font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
                </label>
                <textarea rows={2} value={comment} onChange={(e) => setComment(e.target.value.slice(0, 500))} placeholder="Комментарий (необязательно)"
                          className="w-full resize-none rounded-xl border-0 bg-muted px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring/25" />
                <Button className="press h-10 w-full rounded-xl font-semibold" disabled={!!busy || pct === "" || Number(pct) > 100}
                        onClick={async () => {
                          try {
                            await run(`quality-${w.week_start}`, (k) => api.admin.setQuality(userId, w.week_start, Number(pct), comment.trim(), k), "Качество сохранено");
                            setEditing(null);
                            onChanged();
                          } catch {
                            /* toast shown */
                          }
                        }}>
                  {busy && <LoaderCircle className="animate-spin" />} Сохранить оценку
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Metric({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-0.5 font-semibold">{children}</p>
    </div>
  );
}
