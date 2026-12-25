"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { Plus, Power, TriangleAlert, Upload } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { FilterChips } from "@/components/ui/filter-chips";
import { SegmentTabs } from "@/components/ui/segment-tabs";
import { fund, type FundOp, type FundSummary } from "@/lib/fund-api";
import { rub } from "@/lib/format";
import { useLoad } from "@/lib/hooks";
import { linkedEntry } from "@/lib/link";
import { readSession } from "@/lib/scroll";
import { tapHaptic } from "@/lib/telegram";
import { useCountUp } from "@/lib/use-count-up";
import { cn } from "@/lib/utils";
import { FundAudit } from "./fund-audit";
import { FundExpenses } from "./fund-expenses";
import { differenceText, ExportDialog, FundOps } from "./fund-ops";
import { FundTasks, TopUpDialog } from "./fund-tasks";
import { Budgets, Card, CATEGORY_DOT, Empty, Line, Loading, opLine, Progress, toTop, when } from "./fund-ui";

/** «Фонд» (11.12, ТЗ финансовой системы): the owner's closed section. The main screen lives here, the rest — in
 * the neighbouring files. Only the owner holds the `finance` capability, so the admin panel does not even offer
 * the section to anybody else; the server checks it on every route again. */

/** 18.12: the analytics of a period — its own lazy piece, so the section's chunk does not grow. */
const FundAnalytics = dynamic(() => import("./fund-analytics").then((m) => m.FundAnalytics),
  { loading: () => <Skeleton className="h-64 rounded-3xl" /> });

/** 25.12: five tabs; the bar itself is drawn by the panel (`tab` / `onTab`). */
export type FundTab = "home" | "tasks" | "expenses" | "analytics" | "ops";
const TABS: { id: FundTab; label: string }[] = [
  { id: "home", label: "Главная" }, { id: "tasks", label: "Пополнения" }, { id: "expenses", label: "Расходы" },
  { id: "analytics", label: "Аналитика" }, { id: "ops", label: "Журнал" },
];

/** The main screen: the balance and its three budgets, what is expected, the month, the reserve, the last check. */
function Home({ s, go, onChanged, onSettings, sources }: {
  s: FundSummary; go: (t: FundTab, task?: number) => void; onChanged: () => Promise<void>;
  onSettings: () => void; sources: Parameters<typeof TopUpDialog>[0]["sources"];
}) {
  const [topUp, setTopUp] = useState(false);
  const totalRef = useCountUp(s.balances.total, rub);
  const empty = s.recent_ops.length === 0 && s.open_tasks.length === 0 && s.expected.queued === 0;
  const expected = s.expected.tasks + s.expected.queued;
  // the payout changed after the money came in — such a task waits for the owner's look, not for a top-up
  const checks = s.open_tasks.filter((t) => t.status === "check");
  return (
    <div className="space-y-4">
      <section className="row-in rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <p className="text-sm text-hero-muted">В фонде сейчас</p>
        <p className="font-display text-4xl font-semibold tabular"><span ref={totalRef}>{rub(s.balances.total)}</span></p>
        <Budgets balances={s.balances} split={s.split} onDark className="mt-4" />
        {s.enabled && (
          <div className="mt-5 grid grid-cols-2 gap-2">
            <Button className="press h-12 rounded-2xl bg-white px-4 text-[15px] font-semibold text-hero hover:bg-white/90"
                    onClick={() => { tapHaptic(); setTopUp(true); }}>
              <Upload /> Внести
            </Button>
            <Button className="press h-12 rounded-2xl bg-white/10 px-4 text-[15px] font-semibold text-white hover:bg-white/15"
                    onClick={() => { tapHaptic(); go("expenses"); }}>
              <Plus /> Расход
            </Button>
          </div>
        )}
      </section>

      {!s.enabled && (
        <section className="flex items-start gap-3 rounded-3xl bg-wait-soft p-4">
          <Power className="mt-0.5 size-5 shrink-0 text-wait" />
          <div className="min-w-0 flex-1">
            <p className="font-semibold text-wait">Финансовая система выключена</p>
            <p className="mt-0.5 text-sm text-muted-foreground">
              {empty
                ? "Новые операции не принимаются. Включите её — и раздел начнёт работать."
                : "Новые операции не принимаются. Всё, что записано раньше, сохранено и показано ниже."}
            </p>
            <button onClick={onSettings} className="press mt-2 text-sm font-semibold text-wait underline underline-offset-4">
              {empty ? "Включить в настройках" : "Настройки"}
            </button>
          </div>
        </section>
      )}

      {empty ? (
        <Empty>
          {s.enabled
            ? "Фонд пуст. Внесите первые деньги — они разойдутся по трём бюджетам по действующим процентам, а в журнале появится запись."
            : "Записей пока нет."}
        </Empty>
      ) : (
        <>
          {checks.length > 0 && (
            <button onClick={() => go("tasks", checks[0].id)}
                    className="press flex items-start gap-3 rounded-3xl bg-wait-soft p-4 text-left">
              <TriangleAlert className="mt-0.5 size-5 shrink-0 text-wait" />
              <span className="min-w-0 flex-1">
                <span className="block font-semibold text-wait">
                  {checks.length === 1 ? `Задача №${checks[0].id} требует проверки` : `Требуют проверки: ${checks.length} ${checks.length < 5 ? "задачи" : "задач"}`}
                </span>
                <span className="mt-0.5 block text-sm text-muted-foreground">
                  После взноса ожидаемая сумма уменьшилась — откройте задачу и решите, что с разницей.
                </span>
              </span>
            </button>
          )}

          {expected > 0 && (
            <button onClick={() => go("tasks")}
                    className="press block w-full rounded-3xl bg-card p-5 text-left shadow-lift hover:bg-muted/40 md:p-6">
              <span className="flex items-baseline justify-between gap-3">
                <span className="font-semibold">Ожидает пополнения</span>
                <span className="font-display text-xl font-semibold tabular text-wait">{rub(expected)}</span>
              </span>
              <span className="mt-1 block text-sm text-muted-foreground">
                {s.expected.count > 0
                  ? `${s.expected.count} ${s.expected.count === 1 ? "задача" : s.expected.count < 5 ? "задачи" : "задач"} открыто`
                  : ""}
                {s.expected.count > 0 && s.expected.queued > 0 ? " · " : ""}
                {s.expected.queued > 0 ? `${rub(s.expected.queued)} в очереди без задачи` : ""}
              </span>
            </button>
          )}

          <Card title="Этот месяц" aside={<span className="text-xs text-muted-foreground">за год поступило {rub(s.month.in_year)}</span>}>
            <Line label="Поступило"><span className="font-semibold text-go tabular">+{rub(s.month.in)}</span></Line>
            <Line label="Расходы"><span className="font-semibold text-cancel tabular">−{rub(s.month.out)}</span></Line>
            {s.month.refunds > 0 && <Line label="Вернулось по расходам"><span className="font-semibold text-go tabular">+{rub(s.month.refunds)}</span></Line>}
          </Card>

          {s.reserve_target > 0 && (
            <Card title="Резерв" aside={<span className="text-sm font-semibold tabular">{s.reserve_progress} %</span>}>
              <Progress value={s.reserve_progress} max={100} bar="bg-go" />
              <p className="mt-2 text-sm text-muted-foreground">
                {rub(s.balances.reserve)} из {rub(s.reserve_target)} — цели, которую вы задали в настройках
              </p>
            </Card>
          )}

          <button onClick={() => go("ops")} className="press block w-full rounded-3xl bg-card p-5 text-left shadow-lift hover:bg-muted/40 md:p-6">
            <span className="font-semibold">Сверка с реальным счётом</span>
            {s.last_reconciliation ? (
              <span className="mt-1 block text-sm">
                <span className={differenceText(s.last_reconciliation.difference).tone}>{differenceText(s.last_reconciliation.difference).text}</span>
                <span className="text-muted-foreground"> · {when(s.last_reconciliation.created_at, true)}</span>
              </span>
            ) : (
              <span className="mt-1 block text-sm text-muted-foreground">Ещё не сверяли. Сверьте сумму в журнале с тем, что на счёте.</span>
            )}
          </button>

          {s.open_tasks.length > 0 && (
            <Card title="Открытые задачи" aside={<button className="press -mx-2 inline-flex min-h-9 items-center rounded-lg px-2 text-sm font-semibold text-primary" onClick={() => go("tasks")}>Все</button>}>
              <ul className="divide-y">
                {s.open_tasks.slice(0, 3).map((t) => (
                  <li key={t.id}>
                    <button onClick={() => go("tasks", t.id)} className="press -mx-2 flex w-[calc(100%+1rem)] items-baseline gap-3 rounded-xl px-2 py-2.5">
                      <span className="min-w-0 flex-1 text-sm">
                        Задача №{t.id}
                        {t.status === "check" && <span className="font-semibold text-wait"> · требует проверки</span>}
                        <span className="block line-clamp-2 text-xs text-muted-foreground">{(t.detail ?? []).map((d) => d.title).join(" · ")}</span>
                      </span>
                      <span className="text-sm font-semibold tabular">{rub(t.left)}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card title="Последние операции" aside={<button className="press -mx-2 inline-flex min-h-9 items-center rounded-lg px-2 text-sm font-semibold text-primary" onClick={() => go("ops")}>Весь журнал</button>} flush>
            <ul className="divide-y border-t border-border/60">
              {s.recent_ops.slice(0, 5).map((op: FundOp) => (
                <li key={op.id} className="flex items-center gap-3 px-5 py-2.5 md:px-6">
                  <span className={cn("size-2 shrink-0 rounded-full", CATEGORY_DOT[op.category])} />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-sm">{opLine(op).title}</span>
                    <span className="block line-clamp-2 text-xs text-muted-foreground">{opLine(op).note}</span>
                  </span>
                  <span className={cn("text-sm font-semibold tabular", op.delta > 0 ? "text-go" : "text-cancel")}>
                    {op.delta > 0 ? "+" : "−"}{rub(Math.abs(op.delta))}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </>
      )}
      <TopUpDialog open={topUp} sources={sources} onClose={() => setTopUp(false)} onDone={onChanged} />
    </div>
  );
}

export function FundSection({ tab, onTab, onOpenSettings }: {
  tab: FundTab; onTab: (t: FundTab) => void; onOpenSettings: () => void;
}) {
  const [v, setV] = useState(0);
  const summary = useLoad(() => fund.summary(), [v]);
  const sources = useLoad(() => fund.sources(), [v]);
  // a bot message («Требуется пополнение фонда») opens its task by itself: …?open=fund&entry=<task>
  const [linked] = useState(() => linkedEntry("fund"));
  const [task, setTask] = useState<number | null>(linked);
  // 25.12 (ТЗ «Меньше кнопок», решение владельца 2.4): the bar is the panel's (`tab` / `onTab`); «Аудит» is the
  // second view of «Журнал», «Настройки» moved to the common «Настройки» (seven tabs became five). The place
  // of the old strip is read once, so a person who left the audit comes back to it.
  const [opsView, setOpsView] = useState<"ops" | "audit">(() => (readSession("fund-tab") === "audit" ? "audit" : "ops"));
  const [exporting, setExporting] = useState(false);
  const s = summary.data;
  useEffect(() => { if (linked) onTab("tasks"); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  // anything done in a section changes the sums of the main screen
  const changed = async () => { setV((x) => x + 1); };
  const go = (t: FundTab, openTask?: number) => {
    tapHaptic();
    setTask(openTask ?? null);
    if (t === "ops") setOpsView("ops");
    onTab(t);
    toTop();
  };
  // the number on the tab — how many tasks wait for the owner's money
  const waiting = s?.expected.count ?? 0;
  return (
    <div className="space-y-4">
      <SegmentTabs tabs={TABS.map((t) => ({ id: t.id, label: t.label, n: t.id === "tasks" ? waiting : 0 }))}
                   active={tab} onPick={go} />
      {!s ? <Loading /> : (
        <>
          {tab === "home" && <Home s={s} go={go} onChanged={changed} onSettings={onOpenSettings} sources={sources.data?.items ?? []} />}
          {tab === "tasks" && <FundTasks key={task ?? "list"} entry={task} enabled={s.enabled} onChanged={changed} />}
          {tab === "expenses" && <FundExpenses enabled={s.enabled} big={s.big_expense} onChanged={changed} />}
          {tab === "analytics" && (
            <FundAnalytics enabled={s.enabled} analyticsOn={s.modules.finance_mod_analytics} onOpenSettings={onOpenSettings} />
          )}
          {tab === "ops" && (
            <>
              <FilterChips chips={[{ id: "ops", label: "Операции" }, { id: "audit", label: "Аудит" }]} active={opsView}
                           onPick={(x) => { tapHaptic(); setOpsView(x); }} />
              {opsView === "audit"
                ? <FundAudit />
                : <FundOps enabled={s.enabled} onChanged={changed} onExport={() => setExporting(true)} />}
            </>
          )}
          <ExportDialog open={exporting} onClose={() => setExporting(false)} />
        </>
      )}
    </div>
  );
}
