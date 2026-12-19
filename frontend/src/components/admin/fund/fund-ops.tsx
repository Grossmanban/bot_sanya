"use client";

import { useState } from "react";
import { FileSpreadsheet, LoaderCircle } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { fund, type FundCategory, type FundExportKind, type FundOp, type FundOpKind, type FundReconciliation } from "@/lib/fund-api";
import { plural, rub } from "@/lib/format";
import { useAction, useLoad, moscowToday } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Budgets, Card, CATEGORY_DOT, CATEGORY_TITLE, digits, Empty, FIELD, FIELD_AREA, FilterStrip, group, Loading, Money, opLine, OP_TITLE, Segmented, when,
} from "./fund-ui";

/** «Журнал»: every rouble of the fund line by line, a correction with a comment, the reconciliation with the real
 * account. The Excel export (the owner's Telegram) is opened from here and from the main screen. */

const CATEGORIES: FundCategory[] = ["ops", "team", "reserve"];
const BUDGET_FILTERS: { id: FundCategory | "all"; label: string }[] = [
  { id: "all", label: "Все бюджеты" }, ...CATEGORIES.map((c) => ({ id: c, label: CATEGORY_TITLE[c] })),
];
const KINDS: { id: "all" | FundOpKind; label: string }[] = [
  { id: "all", label: "Все" }, { id: "inflow", label: "Поступления" }, { id: "expense", label: "Расходы" },
  { id: "refund", label: "Возвраты" }, { id: "correction", label: "Корректировки" }, { id: "annul", label: "Аннулирования" },
];
export const PERIODS = [{ id: "month", label: "Месяц" }, { id: "year", label: "Год" }, { id: "all", label: "Всё время" }] as const;
type Period = (typeof PERIODS)[number]["id"];
const PAGE = 50;

/** The first day of the period, in Moscow dates (undefined — the whole history). */
export function periodStart(p: Period): string | undefined {
  const today = moscowToday();
  return p === "month" ? `${today.slice(0, 7)}-01` : p === "year" ? `${today.slice(0, 4)}-01-01` : undefined;
}

export function differenceText(d: number): { text: string; tone: string } {
  if (d === 0) return { text: "Совпадает", tone: "text-go" };
  return d > 0 ? { text: `Превышение на ${rub(d)}`, tone: "text-wait" } : { text: `Недостача ${rub(-d)}`, tone: "text-cancel" };
}

/** The owner types what is really on the account; the journal's sum is compared with it and the check is kept. */
function ReconcileCard({ enabled, last, onChanged }: { enabled: boolean; last: FundReconciliation | null; onChanged: () => Promise<void> }) {
  const [amount, setAmount] = useState("");
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  const sum = Number(amount);
  return (
    <Card title="Сверка с реальным счётом">
      <p className="text-sm text-muted-foreground">Сверка ничего не меняет в журнале — только сравнивает и запоминает результат.</p>
      {last && <p className="mt-1 text-xs text-muted-foreground">Последняя сверка: {when(last.created_at, true)}</p>}
      <label className="mt-3 block space-y-1.5">
        <span className="text-sm font-semibold">Сколько денег на счёте сейчас</span>
        <span className="relative block">
          <input inputMode="numeric" value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
          <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
        </span>
      </label>
      <input className={cn(FIELD, "mt-2")} placeholder="Комментарий (по желанию)" value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} />
      <Button className="press mt-3 h-11 w-full rounded-xl" disabled={!!busy || !enabled || amount === ""}
              onClick={async () => {
                try {
                  if (await run("reconcile", (k) => fund.reconcile(sum, comment.trim() || null, k), "Сверка записана")) {
                    setAmount("");
                    setComment("");
                    await onChanged();
                  }
                } catch { /* toast shown */ }
              }}>
        {busy === "reconcile" && <LoaderCircle className="animate-spin" />} Сверить
      </Button>
      {last && (
        <p className="mt-3 rounded-2xl bg-muted/60 px-4 py-3 text-sm">
          По журналу было <span className="font-semibold tabular">{rub(last.calculated_amount)}</span>, на счёте —{" "}
          <span className="font-semibold tabular">{rub(last.entered_amount)}</span>.
          <span className={cn("mt-1 block font-semibold", differenceText(last.difference).tone)}>{differenceText(last.difference).text}</span>
        </p>
      )}
    </Card>
  );
}

/** A correction is a new line of the journal that refers to the old one; the old line stays as it was. */
function OpDialog({ op, onClose, onChanged }: { op: FundOp | null; onClose: () => void; onChanged: () => Promise<void> }) {
  const [mode, setMode] = useState<"add" | "take">("take");
  const [amount, setAmount] = useState("");
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  const sum = Number(amount);
  const shut = () => { setAmount(""); setComment(""); onClose(); };
  return (
    <AlertDialog open={!!op} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Операция №{op?.id} · {when(op?.created_at, true)}</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            {op?.comment ?? op?.expense_title ?? op?.source ?? "Без комментария"}
            {op?.corrects_id ? ` · корректирует операцию №${op.corrects_id}` : ""}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {op && (
          <div className="rounded-2xl bg-muted/60 px-4 py-2">
            <div className="flex items-center gap-2 text-sm">
              <span className={cn("size-2 rounded-full", CATEGORY_DOT[op.category])} />
              <span className="text-muted-foreground">{OP_TITLE[op.kind]} · бюджет «{CATEGORY_TITLE[op.category]}»</span>
              <Money n={op.delta} className="ml-auto font-semibold" />
            </div>
            <p className="mt-1 text-xs text-muted-foreground">{op.created_by_name}</p>
          </div>
        )}
        <Segmented value={mode} onChange={setMode} options={[{ id: "add", label: "Добавить в бюджет" }, { id: "take", label: "Снять из бюджета" }]} className="mt-3" />
        <label className="mt-3 block space-y-1.5">
          <span className="text-sm font-semibold">На сколько</span>
          <span className="relative block">
            <input inputMode="numeric" value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
          <span className="block text-xs text-muted-foreground">Запишется новой строкой журнала со ссылкой на эту — прежняя не меняется.</span>
        </label>
        <textarea rows={2} value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} placeholder="Почему (обязательно — попадёт в аудит)"
                  className={cn(FIELD_AREA, "mt-2")} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Закрыть</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !op || sum < 1 || !comment.trim()}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  const delta = mode === "add" ? sum : -sum;
                                  if (await run("correct", (k) => fund.correct(op!.id, delta, comment.trim(), k), "Корректировка записана")) {
                                    shut();
                                    await onChanged();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "correct" && <LoaderCircle className="animate-spin" />} Записать корректировку
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** The Excel goes to the owner's Telegram chat — downloads over HTTP are not the project's way. */
export function ExportDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [kind, setKind] = useState<FundExportKind>("ops");
  const [period, setPeriod] = useState<Period>("month");
  const { busy, run } = useAction();
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Выгрузить в Excel</AlertDialogTitle>
          <AlertDialogDescription className="text-left">Файл придёт вам в Telegram от бота. Раздел закрыт — файл получает только владелец.</AlertDialogDescription>
        </AlertDialogHeader>
        <p className="text-sm font-semibold">Что выгрузить</p>
        <Segmented value={kind} onChange={setKind} className="mt-1.5"
                   options={[{ id: "ops", label: "Журнал" }, { id: "expenses", label: "Расходы" }, { id: "tasks", label: "Задачи" }, { id: "audit", label: "Аудит" }]} />
        <p className="mt-3 text-sm font-semibold">За какое время</p>
        <Segmented value={period} onChange={setPeriod} options={PERIODS.map((p) => ({ id: p.id, label: p.label }))} className="mt-1.5" />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("export", (k) => fund.exportExcel(kind, periodStart(period), null, k), "Файл отправлен вам в Telegram")) onClose();
                                } catch { /* toast shown */ }
                              }}>
            {busy === "export" && <LoaderCircle className="animate-spin" />} <FileSpreadsheet /> Отправить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function FundOps({ enabled, onChanged, onExport }: { enabled: boolean; onChanged: () => Promise<void>; onExport: () => void }) {
  const [v, setV] = useState(0);
  const [kind, setKind] = useState<"all" | FundOpKind>("all");
  const [category, setCategory] = useState<FundCategory | "all">("all");
  const [period, setPeriod] = useState<Period>("month");
  const [limit, setLimit] = useState(PAGE);
  const [picked, setPicked] = useState<FundOp | null>(null);
  const ops = useLoad(() => fund.ops({ kind: kind === "all" ? undefined : kind, category: category === "all" ? undefined : category,
                                       from: periodStart(period), limit }), [v, kind, category, period, limit]);
  const recs = useLoad(() => fund.reconciliations(), [v]);
  const done = async () => { setV((x) => x + 1); await onChanged(); };
  const items = ops.data?.items ?? [];
  const total = ops.data?.total ?? 0;
  const sum = ops.data?.sums;
  return (
    <div className="space-y-4">
      {sum && (
        <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
          <p className="text-sm text-hero-muted">В фонде по журналу</p>
          <p className="font-display text-3xl font-semibold tabular">{rub(sum.total)}</p>
          <Budgets balances={sum} onDark className="mt-4" />
        </section>
      )}
      <Button variant="outline" className="press h-12 w-full rounded-2xl" disabled={!enabled} onClick={() => { tapHaptic(); onExport(); }}>
        <FileSpreadsheet /> Excel в бот
      </Button>
      <ReconcileCard enabled={enabled} last={recs.data?.items[0] ?? null} onChanged={done} />
      {recs.data && recs.data.items.length > 1 && (
        <Card title="Прошлые сверки" flush>
          <ul className="divide-y border-t border-border/60">
            {recs.data.items.slice(1, 6).map((r) => (
              <li key={r.id} className="flex items-baseline gap-3 px-5 py-2.5 md:px-6">
                <span className="min-w-0 flex-1 text-sm">
                  {when(r.created_at, true)}
                  <span className="block text-xs text-muted-foreground tabular">
                    по журналу {rub(r.calculated_amount)} · на счёте {rub(r.entered_amount)}
                  </span>
                </span>
                <span className={cn("text-right text-sm font-semibold", differenceText(r.difference).tone)}>{differenceText(r.difference).text}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <FilterStrip value={kind} onChange={(k) => { setKind(k); setLimit(PAGE); }} options={KINDS} />
      <div className="space-y-2">
        <FilterStrip value={category} onChange={(c) => { setCategory(c); setLimit(PAGE); }} options={BUDGET_FILTERS} />
        <Segmented value={period} onChange={(p) => { setPeriod(p); setLimit(PAGE); }} options={PERIODS.map((p) => ({ id: p.id, label: p.label }))} />
      </div>
      {!ops.data ? <Loading /> : items.length === 0 ? (
        <Empty>В журнале за это время записей нет. Здесь появляется каждый рубль фонда: взносы, расходы, возвраты и корректировки.</Empty>
      ) : (
        <>
          <ul className="overflow-hidden rounded-3xl bg-card shadow-lift">
            {items.map((op) => (
              <li key={op.id} className="border-b border-border/60 last:border-b-0">
                <button onClick={() => setPicked(op)} className="press flex w-full items-center gap-3 px-5 py-3 text-left hover:bg-muted/50 md:px-6">
                  <span className={cn("size-2.5 shrink-0 rounded-full", CATEGORY_DOT[op.category])} />
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-sm font-medium">{opLine(op).title}</span>
                    <span className="block line-clamp-2 text-xs text-muted-foreground">{opLine(op).note}</span>
                  </span>
                  <Money n={op.delta} className="text-sm font-semibold" />
                </button>
              </li>
            ))}
          </ul>
          {items.length < total && (
            <Button variant="outline" className="press h-11 w-full rounded-xl" onClick={() => setLimit((l) => l + PAGE)}>
              Показать ещё ({Math.min(PAGE, total - items.length)})
            </Button>
          )}
          {total > PAGE && (
            <p className="text-center text-xs text-muted-foreground">
              Показано {items.length} из {total} {plural(total, "записи", "записей", "записей")}
            </p>
          )}
        </>
      )}
      <OpDialog op={picked} onClose={() => setPicked(null)} onChanged={done} />
    </div>
  );
}
