"use client";

import { DateInput } from "@/components/ui/date-input";

import { useMemo, useState } from "react";
import { Check, Download, LoaderCircle, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, type AnalyticsBucket, type AnalyticsCard, type AnalyticsPersonRow, type AnalyticsTeam, type AnalyticsTeamPerson,
         type Efficiency, type EfficiencyCandidate, type EfficiencyLeader, type EfficiencyPerson, type EfficiencyPoint,
         type EffDirection, type EffZone } from "@/lib/api";
import { WEEKDAYS_SHORT, addDays, dayMonth, parseDay, plural, rub, weekRange } from "@/lib/format";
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

function presets(today: string, firstDate?: string | null) {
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
    // «всё время» — с первого дня фактического хранения (границы с сервера), а не выдуманной даты
    { label: "Всё время", from: firstDate ?? "2020-01-01", to: today },
  ];
}

const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25";

export function AnalyticsSection({ view, onView }: { view: "person" | "team"; onView: (v: "person" | "team") => void }) {
  const [showBlocked, setShowBlocked] = useState(false);
  const people = useLoad(() => api.admin.analyticsPeople(showBlocked), [showBlocked]);
  const [user, setUser] = useState<AnalyticsPersonRow | null>(null);
  const bounds = useLoad(() => api.admin.analyticsBounds(), []);
  const ranges = useMemo(() => presets(moscowToday(), bounds.data?.first_date), [bounds.data?.first_date]);
  const [range, setRange] = useState(ranges[1]);
  const [compare, setCompare] = useState(false);
  const [range2, setRange2] = useState(ranges[2]);
  const card = useLoad(
    () => (view === "person" && user ? api.admin.analyticsPerson(user.user_id, range.from, range.to) : Promise.resolve(null)),
    [view, user?.user_id, range.from, range.to],
  );
  const card2 = useLoad(
    () => (view === "person" && compare && user ? api.admin.analyticsPerson(user.user_id, range2.from, range2.to) : Promise.resolve(null)),
    [view, compare, user?.user_id, range2.from, range2.to],
  );
  const team = useLoad(
    () => (view === "team" ? api.admin.analyticsTeam(range.from, range.to, showBlocked) : Promise.resolve(null)),
    [view, range.from, range.to, showBlocked],
  );
  const { busy: exportBusy, run: runExport } = useAction();
  const doExport = async () => {
    try {
      await runExport("export", () => api.admin.analyticsExport({
        date_from: range.from, date_to: range.to, show_blocked: showBlocked,
        user_id: view === "person" && user ? user.user_id : undefined,
        compare_from: view === "person" && compare ? range2.from : undefined,
        compare_to: view === "person" && compare ? range2.to : undefined,
      }), "Экспорт анализа отправлен в бот");
    } catch {
      /* toast shown */
    }
  };

  const pickPerson = (p: AnalyticsTeamPerson) => {
    tapHaptic();
    setUser({ user_id: p.user_id, name: p.name, username: p.username, telegram_id: p.telegram_id, blocked: p.blocked, network_id: null });
    onView("person");
  };

  const periodPicker = (r: { label: string; from: string; to: string }, set: (r: { label: string; from: string; to: string }) => void) => (
    <>
      <div className="flex flex-wrap gap-2">
        {ranges.map((p) => (
          <button key={p.label} onClick={() => { tapHaptic(); set(p); }}
                  className={cn("press rounded-full px-4 py-2 text-sm font-semibold", r.label === p.label ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            {p.label}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <label className="space-y-1.5">
          <span className="text-sm text-muted-foreground">С</span>
          <DateInput className={field} value={r.from} onChange={(e) => e.target.value && set({ label: "", from: e.target.value, to: r.to })} />
        </label>
        <label className="space-y-1.5">
          <span className="text-sm text-muted-foreground">По</span>
          <DateInput className={field} value={r.to} onChange={(e) => e.target.value && set({ label: "", from: r.from, to: e.target.value })} />
        </label>
      </div>
    </>
  );

  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        {/* 25.12 (ТЗ «Меньше кнопок»): «Сотрудник / Команда» moved to the section's tab bar (admin-screen.tsx) —
            here it was a second switch under the section's own tabs */}
        {view === "person" && (people.data ? (
          <PersonPicker people={people.data.items} value={user} onChange={setUser} />
        ) : <Skeleton className="h-12 rounded-2xl" />)}
        <label className="flex cursor-pointer items-center justify-between gap-3">
          <span className="min-w-0 text-sm text-muted-foreground">Показывать заблокированных (их история сохраняется)</span>
          <Switch checked={showBlocked} onCheckedChange={(v) => { tapHaptic(); setShowBlocked(v); }} />
        </label>
        <p className="text-xs font-semibold text-muted-foreground">{view === "person" && compare ? "Период А" : "Период"}</p>
        {periodPicker(range, setRange)}
        {view === "person" && (
          <>
            <label className="flex cursor-pointer items-center justify-between gap-3 border-t pt-3">
              <span className="min-w-0 text-sm font-medium">Сравнить два периода</span>
              <Switch checked={compare} onCheckedChange={(v) => { tapHaptic(); setCompare(v); }} />
            </label>
            {compare && (
              <div className="row-in space-y-3 rounded-2xl bg-muted/50 p-3">
                <p className="text-xs font-semibold text-muted-foreground">Период Б</p>
                {periodPicker(range2, setRange2)}
              </div>
            )}
          </>
        )}
      </section>

      <Button variant="secondary" className="press h-11 w-full rounded-xl font-semibold"
              disabled={!!exportBusy || (view === "person" && !user)} onClick={doExport}>
        {exportBusy ? <LoaderCircle className="animate-spin" /> : <Download />} Экспорт анализа (Excel)
      </Button>

      {view === "team" ? (
        team.error ? <p className="text-sm text-destructive">{team.error.message}</p>
          : !team.data ? <Skeleton className="h-72 rounded-3xl" />
            : <TeamView data={team.data} onPick={pickPerson} from={range.from} to={range.to} />
      ) : !user ? (
        <section className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
          Выберите сотрудника — покажем объёмы, штрафы и производительность за период.
        </section>
      ) : card.error ? (
        <p className="text-sm text-destructive">{card.error.message}</p>
      ) : !card.data ? (
        <Skeleton className="h-72 rounded-3xl" />
      ) : compare ? (
        card2.error ? <p className="text-sm text-destructive">{card2.error.message}</p>
          : !card2.data ? <Skeleton className="h-72 rounded-3xl" />
            : <ComparisonTable a={card.data} b={card2.data} />
      ) : (
        <AnalyticsCardView card={card.data} onChanged={() => void card.reload()} />
      )}
    </div>
  );
}

/** 10.12: «Запрошено / Выдано / Недобор» — запрос автоматом из смен, выдача вручную за период (хранится). */
function RequestsBlock({ from, to }: { from: string; to: string }) {
  const { data, reload } = useLoad(() => api.admin.analyticsRequests(from, to), [from, to]);
  const [issued, setIssued] = useState<string | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Skeleton className="h-32 rounded-3xl" />;
  const value = issued ?? (data.issued != null ? String(data.issued) : "");
  const save = async () => {
    if (!value.trim()) return;
    if (await run("issued", (k) => api.admin.saveAnalyticsRequests(from, to, Number(value), k), "Выдача сохранена")) {
      setIssued(null);
      void reload();
    }
  };
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Запросы и выдача</h3>
      <p className="mt-1 text-xs text-muted-foreground">
        Запрошено — сумма объёмов смен команды за период. Выдано введите вручную — сохранится за этот период,
        процент недобора посчитается сам.
      </p>
      <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 md:grid-cols-4">
        <Metric label="Запрошено">{data.requested} шт.</Metric>
        <Metric label="Выдано">{data.issued == null ? "не указано" : `${data.issued} шт.`}</Metric>
        <Metric label="Недобор">
          {data.shortfall_pct == null ? "—" :
            <span className={data.shortfall_pct > 0 ? "text-cancel" : "text-go"}>{data.shortfall_pct}%</span>}
        </Metric>
      </div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="space-y-1.5">
          <span className="text-sm text-muted-foreground">Выдано, шт.</span>
          <input inputMode="numeric"
                 className="h-12 w-32 rounded-2xl border-0 bg-muted px-4 tabular outline-none focus:ring-2 focus:ring-ring/25"
                 value={value} onChange={(e) => setIssued(e.target.value.replace(/\D/g, ""))} />
        </label>
        <Button className="press h-12 rounded-xl" disabled={!!busy || !value.trim()} onClick={save}>
          {busy === "issued" ? <LoaderCircle className="animate-spin" /> : <Check />} Сохранить выдачу
        </Button>
      </div>
      {data.set_at && (
        <p className="mt-2 text-xs text-muted-foreground">Выдачу сохранили {dayMonth(data.set_at.slice(0, 10))}</p>
      )}
    </section>
  );
}

function TeamView({ data, onPick, from, to }: { data: AnalyticsTeam; onPick: (p: AnalyticsTeamPerson) => void; from: string; to: string }) {
  const t = data.totals;
  const [sort, setSort] = useState("pct_asc");
  const pctTone = (p: number | null) => p == null ? "text-muted-foreground" : p >= 100 ? "text-go" : p >= 70 ? "text-foreground" : "text-cancel";
  const sorted = useMemo(() => {
    const arr = [...data.people];
    const nullLast = (v: number | null) => v == null ? Number.POSITIVE_INFINITY : v;
    if (sort === "pct_asc") arr.sort((a, b) => nullLast(a.pct) - nullLast(b.pct));
    else if (sort === "pct_desc") arr.sort((a, b) => nullLast(b.pct) - nullLast(a.pct));
    else if (sort === "uph_desc") arr.sort((a, b) => nullLast(b.units_per_hour) - nullLast(a.units_per_hour));
    else if (sort === "fines_desc") arr.sort((a, b) => b.fines - a.fines);
    else if (sort === "done_desc") arr.sort((a, b) => b.done - a.done);
    return arr;
  }, [data.people, sort]);
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">Команда за период</h3>
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 md:grid-cols-4">
          <Metric label="Людей">{t.people}</Metric>
          <Metric label="Запрос (план)">{t.requested} шт.</Metric>
          <Metric label="Сделано (факт)">{t.done} шт.</Metric>
          <Metric label="Выполнение"><span className={pctTone(t.pct)}>{t.pct == null ? "—" : `${t.pct}%`}</span></Metric>
          <Metric label="Штрафы"><span className="text-cancel">{rub(t.fines)}</span></Metric>
          <Metric label="ед/час">{t.units_per_hour == null ? "—" : t.units_per_hour}</Metric>
          <Metric label="Подтверждено смен">{t.confirmed_shifts}</Metric>
        </div>
      </section>

      <RequestsBlock from={from} to={to} />

      {data.problems.length > 0 && (
        <section className="rounded-3xl bg-cancel-soft p-5 shadow-lift md:p-6">
          <h3 className="font-semibold text-cancel">Проблемные сотрудники: {data.problems.length}</h3>
          <ul className="mt-2 space-y-1.5">
            {data.problems.map((p) => (
              <li key={p.user_id} className="text-sm">
                <button className="font-medium underline-offset-2 hover:underline"
                        onClick={() => { const row = data.people.find((x) => x.user_id === p.user_id); if (row) onPick(row); }}>{p.name}</button>
                <span className="text-muted-foreground"> — {p.reasons.join("; ")}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-muted-foreground">Пороги: выполнение ниже 70%, штрафы ≥ 1000 ₽, ед/час ниже 3, нет подтверждённых отчётов при выходах.</p>
        </section>
      )}

      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h3 className="font-semibold">По дням недели</h3>
        <ul className="mt-2 divide-y border-t">
          {data.weekdays.map((w) => (
            <li key={w.weekday} className="flex items-center gap-2 py-2 text-sm">
              <span className="w-10 shrink-0 text-muted-foreground">{WEEKDAYS_SHORT[w.weekday]}</span>
              <span className="flex-1 tabular">{w.done}/{w.requested} шт.</span>
              <span className={cn("w-14 text-right tabular font-semibold", pctTone(w.pct))}>{w.pct == null ? "—" : `${w.pct}%`}</span>
              <span className="w-20 text-right tabular text-cancel">{w.fines ? rub(w.fines) : "—"}</span>
            </li>
          ))}
        </ul>
      </section>

      <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
        <div className="space-y-2 p-5 md:p-6">
          <h3 className="font-semibold">Сотрудники — сравнение и рейтинг</h3>
          <p className="text-sm text-muted-foreground">Нажмите на человека — откроется его карточка.</p>
          <select aria-label="Сортировка" className="h-10 rounded-xl border-0 bg-muted px-3 text-sm outline-none"
                  value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="pct_asc">Выполнение: худшие сверху</option>
            <option value="pct_desc">Выполнение: лучшие сверху</option>
            <option value="uph_desc">ед/час: лучшие сверху</option>
            <option value="fines_desc">Штрафы: большие сверху</option>
            <option value="done_desc">Сделано: больше сверху</option>
          </select>
        </div>
        <div className="divide-y border-t">
          {sorted.map((p) => (
            <button key={p.user_id} onClick={() => onPick(p)}
                    className="grid w-full grid-cols-[1fr_auto_auto] items-center gap-2 px-5 py-3 text-left hover:bg-muted/60 md:px-6">
              <span className="min-w-0 truncate font-medium">
                {p.name}{p.blocked && <span className="ml-1.5 rounded bg-cancel-soft px-1 text-xs font-semibold text-cancel">блок</span>}
                {p.underwork_days > 0 && <span className="ml-1.5 rounded bg-wait-soft px-1 text-xs font-semibold text-wait">−{p.underwork_days} дн.</span>}
              </span>
              <span className="tabular text-sm text-muted-foreground">{p.done}/{p.requested}</span>
              <span className={cn("w-14 text-right tabular text-sm font-semibold", pctTone(p.pct))}>{p.pct == null ? "—" : `${p.pct}%`}</span>
            </button>
          ))}
          {data.people.length === 0 && <p className="px-5 py-4 text-sm text-muted-foreground md:px-6">Нет людей в вашей сфере.</p>}
        </div>
      </section>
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

      <DynamicsBlock userId={card.user.id} from={card.from} to={card.to} />

      <TrendsBlock userId={card.user.id} />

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
      <UnderworkBlock u={card.underwork} />
    </div>
  );
}

/** 09.12: недоработки при полном объёме — дни, когда команде хватило объёма, а человек сделал меньше запроса. */
function UnderworkBlock({ u }: { u: AnalyticsCard["underwork"] }) {
  const [open, setOpen] = useState(false);
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Недоработки при полном объёме</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Дни, когда команде выдали не меньше запрошенного, а человек сделал меньше своего запроса.
      </p>
      <p className="mt-2 text-sm text-muted-foreground">
        <span className="font-display text-xl font-semibold tabular text-foreground">{u.days}</span> дн. · недобор{" "}
        <span className="font-semibold tabular text-foreground">{u.shortfall}</span> шт.
      </p>
      {u.items.length > 0 && (
        <>
          <button className="mt-2 text-sm font-semibold text-primary" onClick={() => setOpen(!open)}>
            {open ? "Скрыть дни" : "Показать дни"}
          </button>
          {open && (
            <ul className="mt-2 space-y-1.5">
              {u.items.map((i) => (
                <li key={i.shift_date} className="text-xs text-muted-foreground">
                  <span className="font-semibold text-foreground">{dayMonth(i.shift_date)}</span> · запрос {i.plan}, факт {i.fact} (−{i.shortfall}) · команда: запрос {i.team_plan}, выдано {i.issued}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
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

function trendArrow(d: "up" | "down" | "flat" | null) {
  if (d == null) return { sym: "—", tone: "text-muted-foreground", label: "мало данных" };
  if (d === "up") return { sym: "↑", tone: "text-go", label: "растёт" };
  if (d === "down") return { sym: "↓", tone: "text-cancel", label: "падает" };
  return { sym: "→", tone: "text-muted-foreground", label: "стабильно" };
}

function TrendsBlock({ userId }: { userId: number }) {
  const { data } = useLoad(() => api.admin.analyticsTrends(userId), [userId]);
  if (!data) return <Skeleton className="h-32 rounded-3xl" />;
  const weeks = data.weeks.filter((w) => w.pct != null || w.done > 0);
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Тренд по неделям</h3>
      <p className="mt-1 text-sm text-muted-foreground">
        Последние завершённые недели. Направление — вторая половина против первой (порог 2%); мало данных — «—».
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        {([["Выполнение", data.direction.pct], ["ед/час", data.direction.units_per_hour], ["Сделано", data.direction.done]] as const).map(([label, d]) => {
          const a = trendArrow(d);
          return (
            <span key={label} className="rounded-xl bg-muted px-3 py-1.5 text-sm">
              <span className="text-muted-foreground">{label}: </span>
              <b className={a.tone}>{a.sym} {a.label}</b>
            </span>
          );
        })}
      </div>
      {weeks.length > 0 && (
        <ul className="mt-3 divide-y border-t">
          {weeks.map((w) => (
            <li key={w.start} className="flex items-center justify-between gap-2 py-1.5 text-sm">
              <span className="shrink-0 text-muted-foreground">{weekRange(w.start, w.end)}</span>
              <span className="text-right tabular">
                {w.done}/{w.requested} шт. · {w.pct == null ? "—" : `${w.pct}%`}
                {w.units_per_hour != null ? ` · ${w.units_per_hour} шт/ч` : ""}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

type TrendMetric = "volume" | "fines" | "uph";

function DynamicsBlock({ userId, from, to }: { userId: number; from: string; to: string }) {
  const days = useMemo(() => Math.round((Date.parse(to) - Date.parse(from)) / 86400000) + 1, [from, to]);
  const gran: "day" | "week" = days <= 31 ? "day" : "week";
  const { data } = useLoad(() => api.admin.analyticsSeries(userId, from, to, gran), [userId, from, to, gran]);
  const [metric, setMetric] = useState<TrendMetric>("volume");
  if (!data) return <Skeleton className="h-44 rounded-3xl" />;
  const buckets = data.buckets;
  const val = (b: AnalyticsBucket) => metric === "volume" ? Math.max(b.requested, b.done) : metric === "fines" ? b.fines : (b.units_per_hour ?? 0);
  const max = Math.max(1, ...buckets.map(val));
  const tabs: { id: TrendMetric; label: string }[] = [
    { id: "volume", label: "Объём" }, { id: "fines", label: "Штрафы" }, { id: "uph", label: "ед/час" },
  ];
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-semibold">Динамика по {gran === "day" ? "дням" : "неделям"}</h3>
        <div className="flex gap-1 rounded-xl bg-muted p-0.5">
          {tabs.map((t) => (
            <button key={t.id} onClick={() => { tapHaptic(); setMetric(t.id); }}
                    className={cn("press rounded-lg px-2.5 py-1 text-xs font-semibold", metric === t.id ? "bg-card shadow-lift" : "text-muted-foreground")}>
              {t.label}
            </button>
          ))}
        </div>
      </div>
      {data.truncated && <p className="mt-1 text-xs text-muted-foreground">Показаны последние {buckets.length} {gran === "day" ? "дней" : "недель"}.</p>}
      {buckets.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">Нет данных за период.</p>
      ) : (
        <>
          <div className="mt-4 overflow-x-auto no-scrollbar">
            <div className="flex items-end gap-1" style={{ minWidth: buckets.length * 26 }}>
              {buckets.map((b) => (
                <div key={b.start} className="flex flex-1 flex-col items-center gap-1" style={{ minWidth: 22 }}>
                  <div className="flex h-28 w-full items-end justify-center gap-0.5">
                    {metric === "volume" ? (
                      <>
                        <div className="w-2.5 rounded-t bg-muted-foreground/25" style={{ height: `${(b.requested / max) * 100}%` }} title={`план ${b.requested} шт.`} />
                        <div className={cn("w-2.5 rounded-t", b.done >= b.requested ? "bg-go" : "bg-cancel")} style={{ height: `${(b.done / max) * 100}%` }} title={`факт ${b.done} шт.`} />
                      </>
                    ) : (
                      <div className={cn("w-3 rounded-t", metric === "fines" ? "bg-cancel" : "bg-primary")}
                           style={{ height: `${(val(b) / max) * 100}%` }}
                           title={metric === "fines" ? `${rub(b.fines)}` : b.units_per_hour == null ? "нет данных" : `${b.units_per_hour} шт/ч`} />
                    )}
                  </div>
                  <span className="text-[9px] leading-tight text-muted-foreground">{dayMonth(b.start).split(" ")[0]}</span>
                </div>
              ))}
            </div>
          </div>
          {metric === "volume" && (
            <p className="mt-2 flex items-center gap-3 text-xs text-muted-foreground">
              <span className="flex items-center gap-1"><span className="inline-block size-2.5 rounded-sm bg-muted-foreground/25" /> план</span>
              <span className="flex items-center gap-1"><span className="inline-block size-2.5 rounded-sm bg-go" /> факт ≥ плана</span>
              <span className="flex items-center gap-1"><span className="inline-block size-2.5 rounded-sm bg-cancel" /> факт &lt; плана</span>
            </p>
          )}
        </>
      )}
    </section>
  );
}

function ComparisonTable({ a, b }: { a: AnalyticsCard; b: AnalyticsCard }) {
  const rows: { label: string; av: number | null; bv: number | null; fmt: (n: number) => string; goodUp: boolean }[] = [
    { label: "Запрос (план), шт.", av: a.volumes.requested, bv: b.volumes.requested, fmt: (n) => String(n), goodUp: true },
    { label: "Сделано (факт), шт.", av: a.volumes.done, bv: b.volumes.done, fmt: (n) => String(n), goodUp: true },
    { label: "Выполнение, %", av: a.volumes.pct, bv: b.volumes.pct, fmt: (n) => `${n}%`, goodUp: true },
    { label: "Подтверждено смен", av: a.volumes.confirmed_shifts, bv: b.volumes.confirmed_shifts, fmt: (n) => String(n), goodUp: true },
    { label: "Штрафы", av: a.fines.total, bv: b.fines.total, fmt: rub, goodUp: false },
    { label: "Производительность, шт/ч", av: a.productivity.units_per_hour, bv: b.productivity.units_per_hour, fmt: (n) => String(n), goodUp: true },
  ];
  return (
    <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
      <div className="p-5 md:p-6">
        <h3 className="font-semibold">Сравнение периодов</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          А: {dayMonth(a.from)} — {dayMonth(a.to)} · Б: {dayMonth(b.from)} — {dayMonth(b.to)}
        </p>
      </div>
      <div className="divide-y border-t">
        <div className="grid grid-cols-[1fr_auto_auto_auto] gap-2 px-5 py-2 text-xs font-semibold text-muted-foreground md:px-6">
          <span>Показатель</span><span className="w-16 text-right">А</span><span className="w-16 text-right">Б</span><span className="w-16 text-right">Δ</span>
        </div>
        {rows.map((r) => {
          const delta = r.av != null && r.bv != null ? Math.round((r.bv - r.av) * 10) / 10 : null;
          const good = delta == null || delta === 0 ? null : (delta > 0) === r.goodUp;
          return (
            <div key={r.label} className="grid grid-cols-[1fr_auto_auto_auto] items-center gap-2 px-5 py-2.5 text-sm md:px-6">
              <span className="min-w-0 truncate text-muted-foreground">{r.label}</span>
              <span className="w-16 text-right tabular">{r.av == null ? "—" : r.fmt(r.av)}</span>
              <span className="w-16 text-right tabular font-semibold">{r.bv == null ? "—" : r.fmt(r.bv)}</span>
              <span className={cn("w-16 text-right tabular text-xs font-semibold", good == null ? "text-muted-foreground" : good ? "text-go" : "text-cancel")}>
                {delta == null ? "—" : `${delta > 0 ? "+" : ""}${delta}`}
              </span>
            </div>
          );
        })}
      </div>
      <p className="border-t px-5 py-3 text-xs text-muted-foreground md:px-6">
        Δ = Б − А. «—» — нет данных (не ноль). Зелёный — изменение к лучшему, красный — к худшему.
      </p>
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

// ---------------------------------------------------------------- 25.12 (ТЗ «Пешеходы» №2): вкладка «Эффективность»

/* Слой оценки поверх обычной аналитики: система считает и рекомендует, решение о статусе — за руководителем
   (LADDER не меняется, §23 п.16). Личная цель = запрос × min(1, выдано команде ÷ план команды) за день —
   за объём, который не выдали, не наказываем. Периоды — те же пресеты, что в «Аналитике». */

const EFF_ZONE_CLS: Record<NonNullable<EffZone>, string> = {
  low: "bg-cancel-soft text-cancel",
  norm: "bg-go-soft text-go",
  high: "bg-primary/10 text-primary",
};

const EFF_ARROW: Record<NonNullable<EffDirection>, string> = { up: "▲", down: "▼", flat: "—" };

const EFF_FLAG_RU: Record<string, string> = {
  underfulfilled: "недовыполнение",
  low_uph: "низкая производительность",
  idle_possible: "возможное бездействие",
};

const EFF_TRAINING_RU: Record<string, string> = {
  new: "новые", scheduled: "назначены", internship: "стажировка", done: "обучены",
  rejected: "отклонены", returned: "вернулись",
};

function EffChip({ zone, zoneRu }: { zone: EffZone; zoneRu: string | null }) {
  if (!zone || !zoneRu) return <span className="text-sm text-muted-foreground">нет данных</span>;
  return <span className={cn("shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-semibold", EFF_ZONE_CLS[zone])}>{zoneRu}</span>;
}

function EffDyn({ v }: { v: EffDirection }) {
  if (!v) return <span className="text-muted-foreground">—</span>;
  return <span title="К предыдущему периоду той же длины" className={cn("tabular", v === "up" ? "text-go" : v === "down" ? "text-cancel" : "text-muted-foreground")}>{EFF_ARROW[v]}</span>;
}

function EffPeriodPicker({ ranges, r, set }: {
  ranges: { label: string; from: string; to: string }[];
  r: { label: string; from: string; to: string };
  set: (p: { label: string; from: string; to: string }) => void;
}) {
  return (
    <>
      <div className="flex flex-wrap gap-2">
        {ranges.map((p) => (
          <button key={p.label} onClick={() => { tapHaptic(); set(p); }}
                  className={cn("press rounded-full px-4 py-2 text-sm font-semibold", r.label === p.label ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            {p.label}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3">
        <label className="space-y-1.5">
          <span className="text-sm text-muted-foreground">С</span>
          <DateInput className={field} value={r.from} onChange={(e) => e.target.value && set({ label: "", from: e.target.value, to: r.to })} />
        </label>
        <label className="space-y-1.5">
          <span className="text-sm text-muted-foreground">По</span>
          <DateInput className={field} value={r.to} onChange={(e) => e.target.value && set({ label: "", from: r.from, to: e.target.value })} />
        </label>
      </div>
    </>
  );
}

export function EfficiencySection() {
  const bounds = useLoad(() => api.admin.analyticsBounds(), []);
  const ranges = useMemo(() => presets(moscowToday(), bounds.data?.first_date), [bounds.data?.first_date]);
  const [range, setRange] = useState(ranges[1]);
  const eff = useLoad(() => api.admin.analyticsEfficiency(range.from, range.to), [range.from, range.to]);
  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <p className="text-xs font-semibold text-muted-foreground">Период</p>
        <EffPeriodPicker ranges={ranges} r={range} set={setRange} />
        <p className="text-xs text-muted-foreground">
          Система считает и рекомендует: решение о статусе — за руководителем. Личная цель учитывает только
          выданный команде объём — за невыданное оценка не наказывает.
        </p>
      </section>
      {eff.error ? <p className="text-sm text-destructive">{eff.error.message}</p>
        : !eff.data ? <Skeleton className="h-72 rounded-3xl" />
          : <EfficiencyView data={eff.data} />}
    </div>
  );
}

function EfficiencyView({ data }: { data: Efficiency }) {
  const t = data.team;
  const s = data.settings;
  const leaders = [...data.trainers.map((l) => ({ l, kind: "trainer" as const })),
                   ...data.instructors.map((l) => ({ l, kind: "instructor" as const }))];
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-semibold">Команда за период</h3>
          <EffChip zone={t.zone} zoneRu={t.zone_ru} />
        </div>
        <p className="mt-2 text-sm text-muted-foreground">{t.summary}</p>
        <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-3 md:grid-cols-4">
          <Metric label="Людей">{t.people}</Metric>
          <Metric label="Выдано">{t.issued ? `${t.issued} шт.` : "—"}</Metric>
          <Metric label="Сделано">{t.done} шт.</Metric>
          <Metric label="Закрыли выданное">{t.fulfillment_pct == null ? "—" : `${t.fulfillment_pct}%`}</Metric>
          <Metric label="ед/час на человека">{t.units_per_hour == null ? "—" : t.units_per_hour}</Metric>
          <Metric label="Норма ед/час">{s.norm_uph}</Metric>
          <Metric label="Среднее по PRIME">
            {t.prime_uph == null ? "—" : <span>{t.prime_uph} <span className="text-xs font-normal text-muted-foreground">({t.prime_count} чел.)</span></span>}
          </Metric>
          <Metric label="Динамика (выполнение · ед/час)">
            <span className="inline-flex gap-1.5"><EffDyn v={t.dynamics.fulfillment} /><EffDyn v={t.dynamics.units_per_hour} /></span>
          </Metric>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          Зоны: ниже {s.low_pct}% цели — «ниже нормы», от {s.high_pct}% — «выше нормы». Оценка 0–100:
          выполнение {s.weight_fulfillment} · ед/час {s.weight_uph} · качество {s.weight_quality}.
        </p>
      </section>

      <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
        <div className="space-y-1 p-5 md:p-6">
          <h3 className="font-semibold">Люди — по балльной оценке</h3>
          <p className="text-sm text-muted-foreground">Выполнение считается от личной цели с поправкой на выданное.</p>
        </div>
        <div className="divide-y border-t">
          {data.people.map((p) => <EffPersonRow key={p.user_id} p={p} />)}
          {data.people.length === 0 && <p className="px-5 py-4 text-sm text-muted-foreground md:px-6">Нет людей в вашей сфере.</p>}
        </div>
      </section>

      {data.points.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <div className="space-y-1 p-5 md:p-6">
            <h3 className="font-semibold">Точки</h3>
            <p className="text-sm text-muted-foreground">Запрос, факт и результат/час по местам смен.</p>
          </div>
          <div className="divide-y border-t">
            {data.points.map((pt) => <EffPointRow key={pt.name} pt={pt} />)}
          </div>
        </section>
      )}

      {(leaders.length > 0 || data.candidates.length > 0) && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <div className="space-y-1 p-5 md:p-6">
            <h3 className="font-semibold">Тренеры и инструкторы</h3>
            <p className="text-sm text-muted-foreground">Средние показатели их людей и динамика команды.</p>
          </div>
          <div className="divide-y border-t">
            {leaders.map(({ l, kind }) => <EffLeaderRow key={`${kind}-${l.leader_id}`} l={l} kind={kind} />)}
            {data.candidates.map((c) => <EffCandidateRow key={c.user_id} c={c} />)}
            {leaders.length === 0 && data.candidates.length === 0 &&
              <p className="px-5 py-4 text-sm text-muted-foreground md:px-6">Пока некого показывать.</p>}
          </div>
        </section>
      )}
    </div>
  );
}

function EffPersonRow({ p }: { p: EfficiencyPerson }) {
  return (
    <div className="space-y-1.5 px-5 py-3 md:px-6">
      <div className="flex items-center justify-between gap-2">
        <button className="min-w-0 truncate text-left font-medium underline-offset-2 hover:underline"
                onClick={() => openProfile(p.username, p.telegram_id, p.name)}>
          {p.name}
          {p.blocked && <span className="ml-1.5 rounded bg-cancel-soft px-1 text-xs font-semibold text-cancel">блок</span>}
        </button>
        <EffChip zone={p.zone} zoneRu={p.zone_ru} />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-sm">
        <span className="tabular font-semibold">{p.score == null ? "—" : p.score}</span>
        <span className="text-muted-foreground">из 100</span>
        <span className="tabular">{p.done}/{p.goal} шт. · {p.fulfillment_pct == null ? "—" : `${p.fulfillment_pct}%`}</span>
        <span className="tabular">{p.units_per_hour == null ? "—" : `${p.units_per_hour} ед/час`}</span>
        <span className="tabular">качество {p.quality_pct == null ? "—" : `${p.quality_pct}%`}</span>
        <span className="inline-flex gap-0.5"><EffDyn v={p.dynamics.fulfillment} /><EffDyn v={p.dynamics.units_per_hour} /></span>
      </div>
      {p.flags.length > 0 && (
        <p className="text-xs font-medium text-wait">{p.flags.map((f) => EFF_FLAG_RU[f] ?? f).join(" · ")}</p>
      )}
      <p className="text-xs text-muted-foreground">{p.recommendation}</p>
    </div>
  );
}

function EffPointRow({ pt }: { pt: EfficiencyPoint }) {
  return (
    <div className="space-y-1 px-5 py-3 md:px-6">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-medium">{pt.name}</span>
        <EffChip zone={pt.zone} zoneRu={pt.zone_ru} />
      </div>
      <p className="tabular text-sm text-muted-foreground">
        {pt.done}/{pt.requested} шт. · {pt.people} чел. · {pt.hours} ч · {pt.units_per_hour == null ? "—" : `${pt.units_per_hour} ед/час`}
      </p>
      <p className="text-xs text-muted-foreground">
        {!pt.registered
          ? "Точки нет в справочнике «Точки»"
          : pt.bonus_tiers > 0
            ? `Надбавка до ${pt.bonus_max} ₽ за день · ступеней: ${pt.bonus_tiers}`
            : "Без надбавки за точку"}
      </p>
    </div>
  );
}

function EffLeaderRow({ l, kind }: { l: EfficiencyLeader; kind: "trainer" | "instructor" }) {
  return (
    <div className="space-y-1 px-5 py-3 md:px-6">
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-medium">
          {l.name} <span className="text-xs font-normal text-muted-foreground">({kind === "trainer" ? "тренер" : "инструктор"}, людей: {l.people})</span>
        </span>
        <span className="inline-flex shrink-0 gap-1"><EffDyn v={l.dynamics.fulfillment} /><EffDyn v={l.dynamics.units_per_hour} /></span>
      </div>
      <p className="tabular text-sm text-muted-foreground">
        Сделано {l.done} шт. · выполнение {l.avg_fulfillment_pct == null ? "—" : `${l.avg_fulfillment_pct}%`} ·{" "}
        {l.units_per_hour == null ? "—" : `${l.units_per_hour} ед/час`} · качество {l.avg_quality_pct == null ? "—" : `${l.avg_quality_pct}%`}
      </p>
    </div>
  );
}

function EffCandidateRow({ c }: { c: EfficiencyCandidate }) {
  const statuses = Object.entries(c.training.statuses)
    .map(([k, n]) => `${EFF_TRAINING_RU[k] ?? k}: ${n}`).join(", ") || "нет назначений";
  return (
    <div className="space-y-1 bg-muted/40 px-5 py-3 md:px-6">
      <p className="font-medium">
        {c.name} <span className="text-xs font-normal text-muted-foreground">— кандидат в инструкторы, заявка с {dayMonth(c.requested_at.slice(0, 10))}</span>
      </p>
      <p className="tabular text-sm text-muted-foreground">
        Своя неделя: {c.own.done}/{c.own.requested} шт. · {c.own.units_per_hour == null ? "—" : `${c.own.units_per_hour} ед/час`} ·{" "}
        обучал: {c.training.count} ({statuses}) · закреплено людей: {c.assigned_people}
      </p>
      <p className="text-xs text-muted-foreground">Оценка за неделю до конца периода — что удаётся посчитать из данных.</p>
    </div>
  );
}
