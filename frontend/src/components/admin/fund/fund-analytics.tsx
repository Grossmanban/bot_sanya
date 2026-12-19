"use client";

import { DateInput } from "@/components/ui/date-input";

import { useState, type ReactNode } from "react";
import { FileSpreadsheet, LoaderCircle, Power } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  fund, fundAnalytics, type FundAnalytics as FundAnalyticsData, type FundAnalyticsBalances, type FundAnalyticsStep,
  type FundCategory, type FundSplit,
} from "@/lib/fund-api";
import { addDays, dayMonth, parseDay, plural, rub } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { differenceText } from "./fund-ops";
import {
  Bar, Budgets, Card, CATEGORY_DOT, CATEGORY_TITLE, FIELD, FilterStrip, Line, Loading, Money, Progress, Segmented, when,
} from "./fund-ui";

/** «Аналитика» of the fund (18.12, этап 5 ТЗ финансовой системы): the owner's charts for any period. The backend
 * answers with one blob (`GET /api/admin/finance/analytics`, backend/app/fund.py `analytics`) — balances, inflow by
 * sources, expenses, dynamics, the real split against the 50/20/30, the reserve, what is expected and the previous
 * period of the same length. Where there is nothing to divide the server sends `null` — the screen shows «—», not
 * a fake zero. The Excel report goes to the owner's Telegram, like every other fund export. All the charts are plain
 * CSS bars, the same way as in `analytics-section.tsx`. */

type PresetId = "month" | "m3" | "year" | "custom";
type SeriesKind = "inflow" | "expense";

const PRESETS: { id: PresetId; label: string }[] = [
  { id: "month", label: "Месяц" }, { id: "m3", label: "3 месяца" }, { id: "year", label: "Год" },
  { id: "custom", label: "Свой период" },
];
const STEP_LABEL: Record<FundAnalyticsStep, string> = { day: "по дням", week: "по неделям", month: "по месяцам" };
const MONTHS_SHORT = ["янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
const SOURCE_KIND_LABEL: Record<string, string> = {
  manual: "Ручное пополнение", custom: "Свой источник", subscription: "Подписки", referral: "Реферальные начисления",
  lazy_tax: "Налог на лень", company_fine: "Дополнительные штрафы компании", collection: "Сборы",
};
const BUDGETS: FundCategory[] = ["ops", "team", "reserve"];
const SPLIT_PCT: Record<FundCategory, (s: FundSplit) => number> = {
  ops: (s) => s.ops_pct, team: (s) => s.team_pct, reserve: (s) => s.reserve_pct,
};

const pad = (n: number) => String(n).padStart(2, "0");
/** The preset windows end today, Moscow time: the calendar month, the last three months (from the 1st), the year. */
function presetRange(id: Exclude<PresetId, "custom">, today: string): { from: string; to: string } {
  const { y, m } = parseDay(today);
  if (id === "month") return { from: `${y}-${pad(m)}-01`, to: today };
  if (id === "m3") {
    const back = m <= 2 ? y - 1 : y;
    const month = m <= 2 ? m + 10 : m - 2;
    return { from: `${back}-${pad(month)}-01`, to: today };
  }
  return { from: `${y}-01-01`, to: today };
}
const tick = (iso: string, step: FundAnalyticsStep) =>
  step === "month" ? MONTHS_SHORT[parseDay(iso).m - 1] : String(parseDay(iso).d);
const shortRange = (p: { from: string; to: string }, step: FundAnalyticsStep) =>
  step === "day" ? dayMonth(p.from) : `${dayMonth(p.from)} — ${dayMonth(p.to)}`;
const clampPct = (v: number, max: number) => Math.max(0, Math.min(100, (v / max) * 100));
/** Columns sized to fit the whole period on the phone when it can (~310 px of card content on a 390 px screen):
 * wide for a month, a narrow sparkline for a year of weeks or three months of days, with thinned labels. */
const chartCols = (n: number) => {
  const gap = n > 24 ? 1 : 2;
  const w = Math.min(16, Math.max(5, Math.floor((310 - (n - 1) * gap) / n)));
  return { w, gap, every: n > 24 ? Math.ceil(n / 12) : 1 };
};

/** The module (or the whole system) is off: the route would answer 200 `{"enabled": false}` — an explanation with
 * a way to the settings, not an error. */
function Disabled({ system, onOpenSettings }: { system: boolean; onOpenSettings: () => void }) {
  return (
    <section className="flex items-start gap-3 rounded-3xl bg-wait-soft p-4">
      <Power className="mt-0.5 size-5 shrink-0 text-wait" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-wait">{system ? "Финансовая система выключена" : "Модуль «Аналитика» выключен"}</p>
        <p className="mt-0.5 text-sm text-muted-foreground">
          {system
            ? "Аналитика считается только при включённой системе. Включите её в настройках фонда — и здесь появятся балансы, графики и отчёт за любой период."
            : "Включите модуль в настройках фонда — и здесь появятся балансы, графики и отчёт за любой период."}
        </p>
        <button onClick={onOpenSettings} className="press mt-2 text-sm font-semibold text-wait underline underline-offset-4">
          Открыть настройки фонда
        </button>
      </div>
    </section>
  );
}

export function FundAnalytics({ enabled, analyticsOn, onOpenSettings }: {
  enabled: boolean; analyticsOn: boolean; onOpenSettings: () => void;
}) {
  const today = moscowToday();
  const [preset, setPreset] = useState<PresetId>("month");
  const [range, setRange] = useState(() => presetRange("month", today));
  const { from, to } = range;
  const complete = !!from && !!to;
  const days = complete ? Math.round((Date.parse(to) - Date.parse(from)) / 86400000) + 1 : 0;
  const backwards = complete && to < from;
  const tooLong = complete && !backwards && days > 3652;
  const valid = complete && !backwards && !tooLong;
  const off = !enabled || !analyticsOn;
  const ana = useLoad(() => (off || !valid ? Promise.resolve(null) : fundAnalytics.get(from, to)), [off, valid, from, to]);
  const data = ana.data;
  const { busy, run } = useAction();
  // the same way every fund export goes: the server builds the book and sends the file to the owner's Telegram
  const download = async () => {
    try {
      await run("report", (k) => fund.exportExcel("report", from, to, k), "Отчёт отправлен вам в Telegram");
    } catch { /* toast shown */ }
  };

  if (off || (data && !data.enabled)) {
    return <Disabled system={!enabled} onOpenSettings={onOpenSettings} />;
  }
  return (
    <div className="space-y-4">
      <section className="space-y-3 rounded-3xl bg-card p-4 shadow-lift md:p-5">
        <FilterStrip value={preset}
                     onChange={(id) => { tapHaptic(); setPreset(id); if (id !== "custom") setRange(presetRange(id, today)); }}
                     options={PRESETS} />
        {preset === "custom" && (
          <>
            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1.5">
                <span className="text-sm text-muted-foreground">С</span>
                <DateInput className={FIELD} value={from} onChange={(e) => setRange({ from: e.target.value, to })} />
              </label>
              <label className="space-y-1.5">
                <span className="text-sm text-muted-foreground">По</span>
                <DateInput className={FIELD} value={to} onChange={(e) => setRange({ from, to: e.target.value })} />
              </label>
            </div>
            {!valid && (
              <p className="text-xs font-semibold text-wait">
                {!complete ? "Выберите обе даты — без них период не собрать."
                  : backwards ? "Дата конца раньше даты начала."
                  : "Между датами не больше 10 лет."}
              </p>
            )}
          </>
        )}
      </section>

      <div>
        <Button variant="outline" className="press h-12 w-full rounded-2xl" disabled={!valid || !!busy} onClick={download}>
          {busy === "report" ? <LoaderCircle className="animate-spin" /> : <FileSpreadsheet />} Скачать отчёт (Excel)
        </Button>
        <p className="mt-1.5 text-center text-xs text-muted-foreground">
          Книга с шестью листами за выбранный период придёт вам в Telegram от бота.
        </p>
      </div>

      {ana.error ? (
        <p className="rounded-3xl bg-card p-5 text-sm text-destructive shadow-lift">{ana.error.message}</p>
      ) : !data ? (
        <Loading />
      ) : (
        <Results data={data} />
      )}
    </div>
  );
}

type ResultsData = FundAnalyticsData & {
  enabled: true; range: NonNullable<FundAnalyticsData["range"]>; balances: NonNullable<FundAnalyticsData["balances"]>;
  inflow: NonNullable<FundAnalyticsData["inflow"]>; expenses: NonNullable<FundAnalyticsData["expenses"]>;
  dynamics: NonNullable<FundAnalyticsData["dynamics"]>; split: NonNullable<FundAnalyticsData["split"]>;
  reserve: NonNullable<FundAnalyticsData["reserve"]>; expected: NonNullable<FundAnalyticsData["expected"]>;
  previous: NonNullable<FundAnalyticsData["previous"]>; reconciliation: NonNullable<FundAnalyticsData["reconciliation"]>;
};

function Results({ data: d }: { data: FundAnalyticsData }) {
  if (!d.enabled || !d.range || !d.balances || !d.inflow || !d.expenses || !d.dynamics || !d.split || !d.reserve
      || !d.expected || !d.previous || !d.reconciliation) return null;
  const data = d as ResultsData;
  const { range, balances, inflow, expenses } = data;
  const net = inflow.total - expenses.total + expenses.refunds;
  const prevFrom = addDays(range.from, -range.days);
  const prevTo = addDays(range.from, -1);
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <p className="text-sm text-hero-muted">{dayMonth(range.from)} — {dayMonth(range.to)}</p>
        {/* 18.12 (аудит): the big number is the NET change of the period (поступления − расходы + возвраты),
            signed and coloured — the bare inflow read as a plus even on a loss-making period */}
        <p className={cn("mt-2 font-display text-3xl font-semibold tabular",
                         net > 0 ? "text-go" : net < 0 ? "text-cancel" : "text-hero-foreground")}>
          {net > 0 ? "+" : net < 0 ? "−" : ""}{rub(Math.abs(net))}
        </p>
        <p className="mt-0.5 text-sm text-hero-muted">
          итог за период · {inflow.count} {plural(inflow.count, "взнос", "взноса", "взносов")} · шаг ряда — {STEP_LABEL[range.step]}
        </p>
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <span className="text-hero-muted">Поступило <span className="font-semibold tabular text-hero-foreground">+{rub(inflow.total)}</span></span>
          <span className="text-hero-muted">Расходы <span className="font-semibold tabular text-hero-foreground">−{rub(expenses.total)}</span></span>
          <span className="text-hero-muted">Возвраты <span className="font-semibold tabular text-hero-foreground">+{rub(expenses.refunds)}</span></span>
        </div>
        <Budgets balances={balances.current} onDark className="mt-4" />
      </section>

      <BalancesCard b={balances} />
      <CompareCard prev={data.previous} inflow={inflow.total} expenses={expenses.total} refunds={expenses.refunds}
                   prevFrom={prevFrom} prevTo={prevTo} />
      <SourcesCard inflow={inflow} />
      <ExpensesCard exp={expenses} />
      <SeriesCard inflow={inflow.series} expenses={expenses.series} step={range.step} />
      <DynamicsCard rows={data.dynamics} step={range.step} />
      <SplitCard split={data.split} byCategory={inflow.by_category} />
      <ReserveCard reserve={data.reserve} />
      <ExpectedCard expected={data.expected} />
      <ReconCard recon={data.reconciliation} corrections={data.corrections ?? 0} />
    </div>
  );
}

/** The three budgets at the start and the end of the period and right now. */
function BalancesCard({ b }: { b: NonNullable<FundAnalyticsData["balances"]> }) {
  return (
    <Card title="Балансы бюджетов">
      <div className="space-y-3">
        {BUDGETS.map((c) => (
          <div key={c}>
            <div className="flex items-center gap-2 text-sm">
              <span className={cn("size-2 shrink-0 rounded-full", CATEGORY_DOT[c])} />
              <span className="font-medium">{CATEGORY_TITLE[c]}</span>
              <span className="ml-auto tabular font-semibold">{rub(b.current[c])}</span>
            </div>
            <p className="mt-0.5 pl-4 text-xs tabular text-muted-foreground">
              начало — {rub(b.opening[c])} · конец периода — {rub(b.closing[c])}
            </p>
          </div>
        ))}
        <div className="border-t pt-2">
          <div className="flex items-baseline justify-between gap-3 text-sm">
            <span className="font-semibold">Итого</span>
            <span className="font-display text-lg font-semibold tabular">{rub(b.current.total)}</span>
          </div>
          <p className="mt-0.5 text-xs tabular text-muted-foreground">
            начало — {rub(b.opening.total)} · конец периода — {rub(b.closing.total)}
          </p>
        </div>
        <p className="text-xs text-muted-foreground">По журналу фонда; «сейчас» — на момент открытия экрана.</p>
      </div>
    </Card>
  );
}

/** The previous period of the same length, right before the chosen one. No fake zeros: where there was nothing
 * in either period the screen says «—», where the old period was empty the delta is signed plainly. */
function CompareCard({ prev, inflow, expenses, refunds, prevFrom, prevTo }: {
  prev: { inflow: number; expenses: number; refunds: number };
  inflow: number; expenses: number; refunds: number; prevFrom: string; prevTo: string;
}) {
  const rows = [
    { label: "Поступления", cur: inflow, before: prev.inflow, better: "up" as const },
    { label: "Расходы", cur: expenses, before: prev.expenses, better: "down" as const },
    { label: "Возвраты", cur: refunds, before: prev.refunds, better: "up" as const },
  ];
  return (
    <Card title="Против прошлого периода"
          aside={<span className="text-xs text-muted-foreground">{dayMonth(prevFrom)} — {dayMonth(prevTo)}</span>}>
      <ul className="divide-y">
        {rows.map((row) => {
          const diff = row.cur - row.before;
          const tone = diff === 0 || (row.before === 0 && row.cur === 0) ? "text-muted-foreground"
            : (diff > 0) === (row.better === "up") ? "text-go" : "text-cancel";
          let text: string;
          if (row.before === 0 && row.cur === 0) text = "— не было ни разу";
          else if (row.before === 0) text = `+${rub(diff)} — раньше не было`;
          else if (diff === 0) text = "без изменений";
          else {
            const change = Math.round((Math.abs(diff) / row.before) * 100);
            text = `${diff > 0 ? "↑" : "↓"} ${diff > 0 ? "+" : "−"}${rub(Math.abs(diff))} (${diff > 0 ? "+" : "−"}${change} %)`;
          }
          return (
            <li key={row.label} className="flex items-baseline justify-between gap-3 py-2 text-sm">
              <span className="text-muted-foreground">{row.label}</span>
              <span className="text-right">
                <span className="font-semibold tabular">{rub(row.cur)}</span>
                <span className={cn("mt-0.5 block text-xs font-semibold tabular", tone)}>{text}</span>
              </span>
            </li>
          );
        })}
      </ul>
      <p className="mt-2 text-xs text-muted-foreground">Прошлый период — такой же длины, сразу перед выбранным.</p>
    </Card>
  );
}

/** Inflow by sources: collections and subscriptions stand as their own rows, shares are whole percents. */
function SourcesCard({ inflow }: { inflow: ResultsData["inflow"] }) {
  const rows = inflow.by_source;
  return (
    <Card title="Поступления по источникам"
          aside={rows.length > 0 ? <span className="text-xs text-muted-foreground">доля — целые проценты</span> : undefined}>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {inflow.total > 0
            ? "Поступления за период есть, но разбор по источникам не сохранился."
            : "Поступлений за период нет."}
        </p>
      ) : (
        <div className="space-y-3">
          {rows.map((s) => (
            <div key={`${s.kind}-${s.source_id ?? s.collection_id ?? s.subscription_id ?? s.title}`}>
              <div className="flex items-baseline gap-2 text-sm">
                <span className="min-w-0 flex-1 break-words font-medium">{s.title}</span>
                <span className="tabular font-semibold">{rub(s.amount)}</span>
                <span className="w-11 text-right text-xs tabular text-muted-foreground">{s.share == null ? "—" : `${s.share} %`}</span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-foreground/10">
                {s.share != null && s.share > 0 && (
                  <span className="block h-full rounded-full bg-primary" style={{ width: `${s.share}%` }} />
                )}
              </div>
              <p className="mt-0.5 text-xs text-muted-foreground">
                {s.collection_id != null ? "Командный сбор" : s.subscription_id != null ? "Подписка" : SOURCE_KIND_LABEL[s.kind] ?? s.kind}
              </p>
            </div>
          ))}
        </div>
      )}
      {rows.length > 0 && (
        <p className="mt-3 text-xs text-muted-foreground">
          Сумма строк равна поступлениям периода ({rub(inflow.total)}); остаток округления — у крупнейшей строки.
        </p>
      )}
    </Card>
  );
}

/** Posted expenses by budgets and by subcategories (top-15 by sum, no subcategory — «Прочее»). */
function ExpensesCard({ exp }: { exp: ResultsData["expenses"] }) {
  const maxSub = Math.max(1, ...exp.by_subcategory.map((s) => s.amount));
  return (
    <Card title="Расходы">
      <Line label="Проведено" strong><span>−{rub(exp.total)}</span></Line>
      <Line label="Вернулось по возвратам"><span className="font-semibold text-go">+{rub(exp.refunds)}</span></Line>
      <Line label="За вычетом возвратов" strong><span>−{rub(exp.net)}</span></Line>
      <Line label="Ждут проведения"><span className="text-muted-foreground">{rub(exp.planned)}</span></Line>
      {exp.total === 0 ? (
        <p className="mt-2 text-sm text-muted-foreground">Проведённых расходов за период нет.</p>
      ) : (
        exp.by_category.length > 0 && (
          <div className="mt-3 space-y-1.5">
            {exp.by_category.map((c) => (
              <div key={c.category} className="flex items-center gap-2 text-sm">
                <span className={cn("size-2 shrink-0 rounded-full", CATEGORY_DOT[c.category])} />
                <span className="text-muted-foreground">{c.title}</span>
                <span className="ml-auto tabular font-semibold">{rub(c.amount)}</span>
              </div>
            ))}
          </div>
        )
      )}
      {exp.by_subcategory.length > 0 && (
        <div className="mt-4">
          <p className="text-xs font-semibold text-muted-foreground">По подкатегориям — до 15 строк по сумме</p>
          <div className="mt-2 space-y-2">
            {exp.by_subcategory.map((s) => (
              <div key={`${s.category}-${s.subcategory}`}>
                <div className="flex items-baseline gap-2 text-sm">
                  <span className={cn("size-2 shrink-0 rounded-full", CATEGORY_DOT[s.category])} />
                  <span className="min-w-0 flex-1 break-words">{s.subcategory}</span>
                  <span className="tabular">{rub(s.amount)}</span>
                </div>
                <div className="ml-4 mt-1 h-1.5 overflow-hidden rounded-full bg-foreground/10">
                  <span className={cn("block h-full rounded-full", CATEGORY_DOT[s.category])}
                        style={{ width: `${clampPct(s.amount, maxSub)}%` }} />
                </div>
              </div>
            ))}
          </div>
          <p className="mt-2 text-xs text-muted-foreground">Расход без подкатегории — строка «Прочее» своего бюджета.</p>
        </div>
      )}
    </Card>
  );
}

/** The rows of the period, by the steps the server picked. */
function SeriesCard({ inflow, expenses, step }: {
  inflow: { from: string; to: string; amount: number }[]; expenses: { from: string; to: string; amount: number }[];
  step: FundAnalyticsStep;
}) {
  const [kind, setKind] = useState<SeriesKind>("inflow");
  const rows = kind === "inflow" ? inflow : expenses;
  const any = rows.some((r) => r.amount > 0);
  return (
    <Card title="По шагам периода">
      <Segmented value={kind} onChange={setKind}
                 options={[{ id: "inflow" as const, label: "Поступления" }, { id: "expense" as const, label: "Расходы" }]} />
      {!any ? (
        <p className="mt-3 text-sm text-muted-foreground">
          {kind === "inflow" ? "Поступлений по шагам нет — за период их не было." : "Расходов по шагам нет — за период их не было."}
        </p>
      ) : (
        <>
          <SeriesBars rows={rows} step={step} tone={kind === "inflow" ? "bg-go" : "bg-cancel"} />
          <p className="mt-2 text-xs text-muted-foreground">
            {kind === "inflow"
              ? "Взносы по строкам журнала на каждом шаге."
              : "Проведённые расходы по строкам журнала; возвраты не вычитаются."}
          </p>
        </>
      )}
    </Card>
  );
}

/** One row of columns shared by both charts: wide for a short period, a narrow sparkline for a long one. */
function Bars<T extends { from: string; to: string }>({ rows, step, children }: {
  rows: T[]; step: FundAnalyticsStep; children: (r: T) => ReactNode;
}) {
  const { w, gap, every } = chartCols(rows.length);
  return (
    <div className="no-scrollbar mt-4 overflow-x-auto">
      <div className="flex items-end" style={{ gap, minWidth: rows.length * w + (rows.length - 1) * gap }}>
        {rows.map((r, i) => (
          <div key={r.from} className="flex shrink-0 flex-col items-center gap-1" style={{ width: w }}>
            <div className="flex h-24 w-full items-end">{children(r)}</div>
            <span className="text-center text-[9px] leading-none text-muted-foreground">
              {i % every === 0 ? tick(r.from, step) : ""}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

/** The rows of the period as single bars of one color. */
function SeriesBars({ rows, step, tone }: {
  rows: { from: string; to: string; amount: number }[]; step: FundAnalyticsStep; tone: string;
}) {
  const max = Math.max(1, ...rows.map((r) => r.amount));
  return (
    <Bars rows={rows} step={step}>
      {(r) => (
        <span className={cn("w-full rounded-t", tone)}
              style={{ height: `${clampPct(r.amount, max)}%` }}
              title={`${shortRange(r, step)}: ${rub(r.amount)}`} />
      )}
    </Bars>
  );
}

/** The balance at the end of every step, by budgets — stacked columns, the project's own colors. */
function DynamicsCard({ rows, step }: { rows: ({ from: string; to: string } & FundAnalyticsBalances)[]; step: FundAnalyticsStep }) {
  const max = Math.max(1, ...rows.map((r) => r.total));
  const any = rows.some((r) => r.total !== 0);
  return (
    <Card title="Динамика накоплений">
      <p className="text-sm text-muted-foreground">Баланс на конец каждого шага, разложен по бюджетам.</p>
      {!any ? (
        <p className="mt-3 text-sm text-muted-foreground">Движения за период не было — балансы не менялись.</p>
      ) : (
        <>
          <Bars rows={rows} step={step}>
            {(r) => (
              <div className="flex h-full w-full flex-col-reverse items-stretch gap-px"
                   title={`${shortRange(r, step)}: ${rub(r.total)} (опер. ${rub(r.ops)}, команда ${rub(r.team)}, резерв ${rub(r.reserve)})`}>
                {BUDGETS.map((c) => (r[c] > 0
                  ? <span key={c} className={cn("w-full", CATEGORY_DOT[c])} style={{ height: `${clampPct(r[c], max)}%` }} />
                  : null))}
              </div>
            )}
          </Bars>
          <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
            {BUDGETS.map((c) => (
              <span key={c} className="flex items-center gap-1">
                <span className={cn("inline-block size-2 rounded-full", CATEGORY_DOT[c])} />{CATEGORY_TITLE[c]}
              </span>
            ))}
          </div>
        </>
      )}
    </Card>
  );
}

/** The acting 50/20/30 against how the period's inflow really landed. */
function SplitCard({ split, byCategory }: {
  split: { current: FundSplit; actual: { ops: number | null; team: number | null; reserve: number | null } | null };
  byCategory: Record<FundCategory, number>;
}) {
  const actual = split.actual;
  return (
    <Card title="Распределение поступлений">
      <p className="text-sm text-muted-foreground">Действующая версия процентов — и как реально легли деньги периода.</p>
      <div className="mt-3 space-y-3">
        <div>
          <p className="text-xs font-semibold text-muted-foreground">План · версия от {when(split.current.created_at)}</p>
          <Bar className="mt-1" parts={BUDGETS.map((c) => ({ value: SPLIT_PCT[c](split.current), className: CATEGORY_DOT[c] }))} />
        </div>
        <div>
          <p className="text-xs font-semibold text-muted-foreground">Факт периода</p>
          {actual ? (
            <Bar className="mt-1" parts={BUDGETS.map((c) => ({ value: actual[c] ?? 0, className: CATEGORY_DOT[c] }))} />
          ) : (
            <p className="mt-1 text-sm text-muted-foreground">Поступлений за период нет — распределение не считается.</p>
          )}
        </div>
      </div>
      <div className="mt-3 space-y-0.5">
        {BUDGETS.map((c) => (
          <Line key={c} label={
            <span className="flex items-center gap-2">
              <span className={cn("size-2 shrink-0 rounded-full", CATEGORY_DOT[c])} />{CATEGORY_TITLE[c]}
            </span>
          }>
            <span className="tabular text-sm">
              {SPLIT_PCT[c](split.current)} %
              <span className="text-muted-foreground"> · факт {actual ? `${actual[c]} %` : "—"} · {rub(byCategory[c])}</span>
            </span>
          </Line>
        ))}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        Новая версия процентов действует только на будущие взносы; записанные не пересчитываются.
      </p>
    </Card>
  );
}

/** The reserve: the target set in the settings, how full it is, and the average monthly expense of the last year. */
function ReserveCard({ reserve }: { reserve: NonNullable<FundAnalyticsData["reserve"]> }) {
  return (
    <Card title="Резерв">
      {reserve.target > 0 ? (
        <>
          <div className="flex items-baseline justify-between gap-3">
            <span className="text-sm text-muted-foreground">Накоплено</span>
            <span className="font-semibold tabular">{rub(reserve.balance)} из {rub(reserve.target)}</span>
          </div>
          <Progress value={Math.min(reserve.progress ?? 0, 100)} max={100} bar="bg-go" className="mt-2" />
          <p className="mt-1 text-xs text-muted-foreground">
            {reserve.progress} % цели{reserve.progress != null && reserve.progress > 100 ? " — цель перекрыта" : ""}
          </p>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          Цель резерва не задана — сейчас в резерве {rub(reserve.balance)}. Цель можно задать в настройках фонда.
        </p>
      )}
      <Line label="Средние расходы в месяц" strong>
        {reserve.avg_monthly_expense == null ? <span className="text-muted-foreground">—</span> : rub(reserve.avg_monthly_expense)}
      </Line>
      {reserve.avg_monthly_expense == null && (
        <p className="text-xs text-muted-foreground">
          Появится, когда расходам будет месяц истории: считаются последние 365 дней за вычетом возвратов.
        </p>
      )}
    </Card>
  );
}

/** What the fund is still waiting for, as of now: open tasks, the queue, and what is promised by collections and
 * subscriptions but not withheld by a payout yet. */
function ExpectedCard({ expected }: { expected: NonNullable<FundAnalyticsData["expected"]> }) {
  const nw = expected.not_yet_withheld;
  const quiet = expected.total === 0 && nw.collections === 0 && nw.subscriptions === 0;
  return (
    <Card title="Ожидаемое" aside={<span className="text-xs text-muted-foreground">на сейчас</span>}>
      {quiet ? (
        <p className="text-sm text-muted-foreground">Фонд ничего не ждёт: открытых задач и очереди начислений нет.</p>
      ) : (
        <>
          <Line label="Открытые задачи" strong>{rub(expected.tasks)}</Line>
          <Line label="Очередь без задачи" strong>{rub(expected.queued)}</Line>
          <Line label="Итого ждёт денег" strong>{rub(expected.total)}</Line>
          {expected.by_source.length > 0 && (
            <ul className="mt-2 divide-y border-t border-border/60">
              {expected.by_source.map((s) => (
                <li key={`${s.kind}-${s.title}`} className="flex items-baseline justify-between gap-3 py-1.5 text-sm">
                  <span className="min-w-0 break-words text-muted-foreground">{s.title}</span>
                  <span className="tabular">{rub(s.amount)}</span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
      {(nw.collections > 0 || nw.subscriptions > 0) && (
        <div className="mt-3 rounded-2xl bg-muted/60 px-4 py-3 text-sm">
          <p className="font-semibold">Обещанное, но ещё не удержанное выплатами</p>
          {nw.collections > 0 && (
            <p className="mt-1 text-muted-foreground">
              Сборы: <span className="font-semibold tabular text-foreground">{rub(nw.collections)}</span>
            </p>
          )}
          {nw.subscriptions > 0 && (
            <p className="mt-1 text-muted-foreground">
              Подписки: <span className="font-semibold tabular text-foreground">{rub(nw.subscriptions)}</span>
            </p>
          )}
          <p className="mt-1 text-xs text-muted-foreground">Попадёт в фонд, когда выплата удержит взнос или оплату периода.</p>
        </div>
      )}
    </Card>
  );
}

/** The last reconciliation of the journal with the real account, and the period's corrections. */
function ReconCard({ recon, corrections }: {
  recon: NonNullable<FundAnalyticsData["reconciliation"]>; corrections: number;
}) {
  const last = recon.last;
  const diff = last ? recon.diff ?? 0 : null;
  return (
    <Card title="Сверка и корректировки">
      {last && diff != null ? (
        <>
          <Line label="Последняя сверка" strong>
            <span className={differenceText(diff).tone}>{differenceText(diff).text}</span>
          </Line>
          <p className="text-xs tabular text-muted-foreground">
            {when(last.created_at, true)} · по журналу {rub(last.calculated_amount)} · на счёте {rub(last.entered_amount)}
          </p>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">
          Сверок ещё не было: сравните журнал с реальным счётом во вкладке «Журнал».
        </p>
      )}
      <Line label="Сверок за период">{recon.count}</Line>
      <Line label="Корректировки за период"><Money n={corrections} className="text-sm" /></Line>
    </Card>
  );
}
