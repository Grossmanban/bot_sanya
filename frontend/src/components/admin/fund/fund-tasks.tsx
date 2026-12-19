"use client";

import { useRef, useState } from "react";
import { Ban, CircleCheck, Combine, LoaderCircle, Plus, TriangleAlert, Upload } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { fund, type FundAccrual, type FundSource, type FundTask, type FundTaskStatus } from "@/lib/fund-api";
import { useAction, useLoad } from "@/lib/hooks";
import { plural, rub } from "@/lib/format";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  AccrualChip, Card, digits, Empty, FIELD, FIELD_AREA, Line, group, Loading, Money, Progress, Segmented, TaskChip, TASK_OPEN, when,
} from "./fund-ui";

/** «Пополнения»: the tasks to top the fund up, «Деньги внесены», the queue of accruals without a task, a manual top-up. */

/** «Подписки 4 000 ₽ · Налог на лень 1 500 ₽» — what a task is made of. */
function detailText(t: FundTask) {
  return (t.detail ?? []).map((d) => `${d.title} ${rub(d.amount)}`).join(" · ");
}

/** The sum a task is shown with. An annulled task with no payments has nothing left to wait for (its sum is 0),
 * so it is shown with what it was about — the sum of its accruals. */
function face(t: FundTask): number {
  return t.status === "annulled" && t.paid === 0 && t.amount === 0 ? (t.detail ?? []).reduce((s, d) => s + d.amount, 0) : t.amount;
}

/** A task that needs a check (the payout changed after the top-up): the sum the event expects now. */
const expectedNow = (t: FundTask) => Math.max(0, t.amount - t.excess);

/** A confirmation that needs a reason (it goes to the audit). */
function ReasonDialog({ open, title, text, action, success, onClose, onConfirm }: {
  open: boolean; title: string; text: string; action: string; success: string; onClose: () => void;
  onConfirm: (reason: string, key: string) => Promise<unknown>;
}) {
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const shut = () => { setReason(""); onClose(); };
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">{title}</AlertDialogTitle>
          <AlertDialogDescription className="text-left">{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))} placeholder="Причина (обязательно)"
                  className={FIELD_AREA} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy || !reason.trim()}
                             onClick={async (e) => {
                               e.preventDefault();
                               try {
                                 if (await run("reason", (k) => onConfirm(reason.trim(), k), success)) shut();
                               } catch { /* toast shown */ }
                             }}>
            {busy === "reason" && <LoaderCircle className="animate-spin" />} {action}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** «Деньги внесены»: the remainder, what is in already, and the sum the owner actually transferred. */
function PayDialog({ open, task, onClose, onDone }: { open: boolean; task: FundTask; onClose: () => void; onDone: () => Promise<void> }) {
  const [amount, setAmount] = useState(String(task.left));
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  const sum = Number(amount);
  const ok = sum >= 1 && sum <= task.left;
  const shut = () => { setAmount(String(task.left)); setComment(""); onClose(); };
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Деньги внесены</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Задача №{task.id}: {detailText(task)}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <div className="rounded-2xl bg-muted/60 px-4 py-2">
          <Line label="К внесению" strong><span className={cn(task.left > 0 && "text-wait")}>{rub(task.left)}</span></Line>
          {task.paid > 0 && <Line label="Внесено раньше">{rub(task.paid)}</Line>}
          <Line label="Всего по задаче">{rub(task.amount)}</Line>
        </div>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">Сколько перевели</span>
          <span className="relative block">
            <input inputMode="numeric" value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
          <span className="block text-xs text-muted-foreground">
            {sum > task.left ? `Больше остатка — превышение только отдельной корректировкой в журнале` : "Можно меньше: остаток останется ждать"}
          </span>
        </label>
        <input className={FIELD} placeholder="Комментарий (по желанию)" value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !ok}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("pay", (k) => fund.pay(task.id, sum, comment.trim() || null, k), "Взнос зачислен в фонд")) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "pay" && <LoaderCircle className="animate-spin" />} Внести {ok ? rub(sum) : ""}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** A top-up by hand: a manual accrual in a new task, paid at once — one action for the owner, two ledger events. */
export function TopUpDialog({ open, sources, onClose, onDone }: {
  open: boolean; sources: FundSource[]; onClose: () => void; onDone: () => Promise<void>;
}) {
  const [amount, setAmount] = useState("");
  const [sourceId, setSourceId] = useState<number | null>(null);
  const [comment, setComment] = useState("");
  // the task created by the first step: a retry after a network error pays it instead of creating a second one
  const created = useRef<number | null>(null);
  const { busy, run } = useAction();
  const sum = Number(amount);
  const usable = sources.filter((s) => !s.archived && (s.kind === "manual" || s.kind === "custom"));
  const source = sourceId ?? usable[0]?.id ?? null;
  const shut = () => { setAmount(""); setComment(""); setSourceId(null); created.current = null; onClose(); };
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Внести деньги в фонд</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Запись о взносе появится в журнале и разойдётся по трём бюджетам по действующим процентам.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">Сумма</span>
          <span className="relative block">
            <input inputMode="numeric" autoFocus value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
        </label>
        {usable.length > 1 && (
          <label className="block space-y-1.5">
            <span className="text-sm font-semibold">Откуда</span>
            <select value={source ?? ""} onChange={(e) => setSourceId(Number(e.target.value))} className={FIELD}>
              {usable.map((s) => <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>
          </label>
        )}
        <input className={FIELD} placeholder="Комментарий (по желанию)" value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || sum < 1 || source == null}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (created.current == null) {
                                    const made = await run("topup", (k) => fund.addAccrual(source, sum, comment.trim() || null, "task", k));
                                    if (!made?.task) return;
                                    created.current = made.task.id;
                                  }
                                  if (await run("pay", (k) => fund.pay(created.current!, sum, comment.trim() || null, k), "Деньги внесены в фонд")) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy && <LoaderCircle className="animate-spin" />} Внести {sum >= 1 ? rub(sum) : ""}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** The sum of an accrual changed before the money came in: the old value stays in the history. */
function AdjustDialog({ accrual, onClose, onDone }: { accrual: FundAccrual | null; onClose: () => void; onDone: () => Promise<void> }) {
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const sum = Number(amount);
  const shut = () => { setAmount(""); setReason(""); onClose(); };
  return (
    <AlertDialog open={!!accrual} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Изменить сумму начисления</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Начисление №{accrual?.id}{accrual?.user_name ? ` · ${accrual.user_name}` : ""}: было {rub(accrual?.amount ?? 0)}
            {accrual && accrual.paid > 0 ? `, уже внесено ${rub(accrual.paid)} — меньше нельзя` : ""}. Прежняя сумма останется в истории.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">Новая сумма</span>
          <span className="relative block">
            <input inputMode="numeric" autoFocus value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))} className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
        </label>
        <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))} placeholder="Причина (обязательно)" className={FIELD_AREA} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !accrual || sum < 1 || sum < accrual.paid || !reason.trim()}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("adjust", (k) => fund.adjustAccrual(accrual!.id, sum, reason.trim(), k), "Сумма изменена")) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "adjust" && <LoaderCircle className="animate-spin" />} Сохранить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** «Проверено: внесённое остаётся в фонде» — the owner has looked at a task where more came in than the event
 * expects now. The confirmation closes the check; it moves no money and returns nothing by itself. */
function CheckDialog({ task, onClose, onDone }: { task: FundTask | null; onClose: () => void; onDone: () => Promise<void> }) {
  const { busy, run } = useAction();
  return (
    <AlertDialog open={!!task} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Проверено: внесённое остаётся в фонде?</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Внесено {rub(task?.paid ?? 0)}, ожидается теперь {rub(task ? expectedNow(task) : 0)}. Разница{" "}
            {rub(task?.excess ?? 0)} остаётся в фонде, задача станет пополненной.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <p className="text-sm text-muted-foreground">
          Система не проверяет банковский перевод и не возвращает деньги сама. Если лишнее уже забрали со счёта,
          запишите это корректировкой в журнале.
        </p>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !task}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("check", (k) => fund.checkTask(task!.id, k), "Проверка закрыта — внесённое остаётся в фонде")) {
                                    onClose();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "check" && <LoaderCircle className="animate-spin" />} Проверено
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** Two or more tasks without payments become one — the breakdown of every one is kept. */function MergeDialog({ task, others, onClose, onDone }: { task: FundTask | null; others: FundTask[]; onClose: () => void; onDone: () => Promise<void> }) {
  const [picked, setPicked] = useState<number[]>([]);
  const { busy, run } = useAction();
  const shut = () => { setPicked([]); onClose(); };
  return (
    <AlertDialog open={!!task} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Объединить задачи</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Задача №{task?.id} и отмеченные ниже станут одной задачей. Так можно соединять только задачи без взносов.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="divide-y">
          {others.map((t) => (
            <li key={t.id}>
              <label className="flex cursor-pointer items-center gap-3 py-2.5">
                <input type="checkbox" className="size-5" checked={picked.includes(t.id)}
                       onChange={(e) => setPicked((cur) => (e.target.checked ? [...cur, t.id] : cur.filter((x) => x !== t.id)))} />
                <span className="min-w-0 flex-1 text-sm">
                  Задача №{t.id}
                  <span className="block line-clamp-2 text-xs text-muted-foreground">{detailText(t)}</span>
                </span>
                <span className="text-sm font-semibold tabular">{rub(t.amount)}</span>
              </label>
            </li>
          ))}
        </ul>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || picked.length === 0 || !task}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("merge", (k) => fund.mergeTasks([task!.id, ...picked], k), "Задачи объединены")) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "merge" && <LoaderCircle className="animate-spin" />} Объединить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** One task: what it is made of, its payments and history, «Деньги внесены», the remainder's annulment. */
function TaskView({ id, enabled, onBack, onChanged }: { id: number; enabled: boolean; onBack: () => void; onChanged: () => Promise<void> }) {
  const { data, reload } = useLoad(() => fund.task(id), [id]);
  const others = useLoad(() => fund.tasks("open", 200).then((r) => r.items.filter((t) => t.id !== id && t.paid === 0)), [id]);
  const [paying, setPaying] = useState(false);
  const [annulling, setAnnulling] = useState(false);
  const [merging, setMerging] = useState(false);
  const [adjusting, setAdjusting] = useState<FundAccrual | null>(null);
  const [checking, setChecking] = useState(false);
  const done = async () => { await reload(); await onChanged(); };
  if (!data) return <Loading />;
  const t = data;
  const open = TASK_OPEN.includes(t.status);
  const can = open && enabled;
  // the payout changed after the money came in: the task waits for the owner's look, not for a new top-up
  const needsCheck = t.status === "check" && t.excess > 0;
  const comment = t.status === "check" ? "Внесено больше, чем ожидается теперь, — проверьте"
    : t.status === "annulled" ? "Аннулирована — невнесённой части больше не ждут"
    : t.status === "adjusted" ? "Невнесённая часть аннулирована, внесённое осталось в фонде"
    : t.status === "full" ? "Пополнена полностью" : null;
  return (
    <div className="space-y-4">
      <button onClick={onBack} className="press -ml-2 flex h-9 items-center gap-1 rounded-xl px-2 text-sm font-semibold text-muted-foreground hover:bg-muted/60">
        ← Все задачи
      </button>
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <div className="flex items-center gap-2">
          <p className="text-sm text-hero-muted">Задача №{t.id}</p>
          <TaskChip status={t.status} className="bg-white/15 text-white" />
        </div>
        <p className="mt-1 font-display text-3xl font-semibold tabular">{rub(face(t))}</p>
        <Progress value={t.paid} max={face(t) || 1} className="mt-4 bg-white/15" bar="bg-go" />
        <div className="mt-2 flex justify-between text-sm">
          <span className="text-hero-muted">Внесено <span className="font-semibold text-hero-foreground tabular">{rub(t.paid)}</span></span>
          <span className={cn("font-semibold tabular", open && (t.left > 0 || t.status === "check") ? "text-wait" : "text-hero-muted")}>
            {open && t.status !== "check" ? `Осталось ${rub(t.left)}` : t.status === "check" ? "Ждёт проверки" : comment ?? ""}
          </span>
        </div>
        <p className="mt-3 text-sm text-hero-muted">Создана {when(t.created_at, true)}</p>
        {comment && <p className="mt-1 text-sm text-hero-muted">{comment}</p>}
        {can && !needsCheck && (
          <div className="mt-4 flex flex-wrap gap-2">
            <Button className="press h-11 rounded-xl bg-white px-4 text-[15px] font-semibold text-hero hover:bg-white/90" onClick={() => { tapHaptic(); setPaying(true); }}>
              <Upload /> Деньги внесены
            </Button>
            <Button variant="ghost" className="press h-11 rounded-xl px-4 text-[15px] text-hero-foreground hover:bg-white/10 hover:text-cancel"
                    onClick={() => { tapHaptic(); setAnnulling(true); }}>
              <Ban /> {t.paid > 0 ? "Аннулировать остаток" : "Аннулировать"}
            </Button>
          </div>
        )}
      </section>
      {t.status === "check" && (
        <section className="space-y-3 rounded-3xl bg-wait-soft p-5">
          <p className="flex items-center gap-2 font-semibold text-wait"><TriangleAlert className="size-5 shrink-0" /> Требует проверки</p>
          <p className="text-sm text-muted-foreground">
            После взноса ожидаемая сумма уменьшилась — выплата изменилась или деньги вернули. Внесено{" "}
            <span className="font-semibold text-foreground tabular">{rub(t.paid)}</span>, ожидается теперь{" "}
            <span className="font-semibold text-foreground tabular">{rub(expectedNow(t))}</span>
            {t.excess > 0 && <> — на <span className="font-semibold text-foreground tabular">{rub(t.excess)}</span> больше, чем нужно было вносить</>}.
          </p>
          <p className="text-sm text-muted-foreground">
            Внесённое не переписывается: деньги уже в фонде. Решите, что с разницей, — подтверждение ниже закроет проверку.
          </p>
          {enabled && (
            <>
              <Button className="press h-12 w-full rounded-2xl" onClick={() => { tapHaptic(); setChecking(true); }}>
                <CircleCheck /> Проверено: внесённое остаётся в фонде
              </Button>
              <Button variant="ghost" className="press h-11 w-full rounded-2xl text-muted-foreground hover:text-cancel"
                      onClick={() => { tapHaptic(); setAnnulling(true); }}>
                <Ban /> Аннулировать остаток
              </Button>
            </>
          )}
        </section>
      )}
      {can && t.paid === 0 && (others.data?.length ?? 0) > 0 && (
        <Button variant="outline" className="press h-11 w-full rounded-2xl" onClick={() => setMerging(true)}>
          <Combine /> Объединить с другой задачей
        </Button>
      )}
      <Card title="Из чего состоит" aside={<span className="text-sm font-semibold tabular">{rub(t.amount)}</span>}>
        <ul className="divide-y">
          {(t.accruals ?? []).map((a) => (
            <li key={a.id} className="py-3">
              <div className="flex items-start gap-3">
                <span className="min-w-0 flex-1">
                  <span className="block font-medium">{a.source?.title ?? "Начисление"}</span>
                  {(a.collection_title ?? a.subscription_title) && (
                    <span className="block text-xs text-muted-foreground">{a.collection_title ?? a.subscription_title}</span>
                  )}
                  <span className="block text-xs text-muted-foreground">
                    Начисление №{a.id}{a.user_name ? ` · ${a.user_name}` : ""} · {when(a.created_at)}
                  </span>
                </span>
                <span className="text-right">
                  <span className={cn("block font-semibold tabular", a.status === "void" && "text-muted-foreground line-through")}>{rub(a.amount)}</span>
                  <AccrualChip status={a.status} />
                </span>
              </div>
              {a.paid > 0 && a.status !== "filled" && <p className="mt-1 text-xs text-muted-foreground">Из них внесено {rub(a.paid)}</p>}
              {a.excess > 0 && (
                <p className="mt-1 text-xs font-semibold text-wait">
                  Внесено больше ожидаемого на {rub(a.excess)}{a.changes.length > 0 ? ` — ${a.changes[a.changes.length - 1].reason ?? ""}` : ""}
                </p>
              )}
              {a.void_reason && <p className="mt-1 text-xs text-muted-foreground">Аннулировано: {a.void_reason}</p>}
              {a.changes.length > 0 && (
                <p className="mt-1 text-xs text-muted-foreground">
                  Сумма менялась: {a.changes.map((c) => `${rub(c.old_amount)} → ${rub(c.new_amount)}`).join(", ")}
                </p>
              )}
              {enabled && (a.status === "in_task" || a.status === "queued") && (
                <button onClick={() => setAdjusting(a)} className="press mt-1.5 text-sm font-semibold text-primary">Изменить сумму</button>
              )}
            </li>
          ))}
        </ul>
        {!t.accruals?.length && <p className="text-sm text-muted-foreground">Состав пуст</p>}
      </Card>
      {(t.payments?.length ?? 0) > 0 && (
        <Card title="Взносы">
          <ul className="divide-y">
            {t.payments!.map((p) => (
              <li key={p.id} className="flex items-baseline gap-3 py-2.5">
                <span className="min-w-0 flex-1 text-sm">
                  {when(p.created_at, true)}

                </span>
                <Money n={p.amount} className="font-semibold" />
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card title="История" flush>
        <ul className="divide-y border-t border-border/60">
          {(t.history ?? []).map((h, i) => (
            <li key={i} className="flex gap-3 px-5 py-2.5 text-sm md:px-6">
              <span className="shrink-0 text-xs text-muted-foreground tabular">{when(h.at, true)}</span>
              <span className="min-w-0">{h.text}</span>
            </li>
          ))}
        </ul>
      </Card>
      <PayDialog open={paying} task={t} onClose={() => setPaying(false)} onDone={done} />
      <ReasonDialog open={annulling} title={t.paid > 0 ? "Аннулировать остаток задачи?" : "Аннулировать задачу?"}
                    text={t.paid > 0
                      ? "Невнесённая часть больше не будет ждать пополнения. Внесённые деньги остаются в фонде."
                      : "Задача закроется, начисления в ней аннулируются. Ничего не удаляется — запись остаётся в истории."}
                    action="Аннулировать" success="Задача аннулирована" onClose={() => setAnnulling(false)}
                    onConfirm={(reason, k) => fund.annulTask(t.id, reason, k).then(() => done())} />
      <MergeDialog task={merging ? t : null} others={others.data ?? []} onClose={() => setMerging(false)} onDone={async () => { await onChanged(); onBack(); }} />
      <AdjustDialog accrual={adjusting} onClose={() => setAdjusting(null)} onDone={done} />
      <CheckDialog task={checking ? t : null} onClose={() => setChecking(false)} onDone={done} />
    </div>
  );
}

/** Accruals waiting for a task: collected into one by a tap, or annulled with a reason. */
function QueueCard({ enabled, v, onChanged }: { enabled: boolean; v: number; onChanged: () => Promise<void> }) {
  const queue = useLoad(() => fund.accruals({ status: "queued" }), [v]);
  const [voiding, setVoiding] = useState<FundAccrual | null>(null);
  const [adjusting, setAdjusting] = useState<FundAccrual | null>(null);
  const { busy, run } = useAction();
  if (!queue.data || queue.data.items.length === 0) return null;
  const items = queue.data.items;
  const total = items.reduce((s, a) => s + a.amount, 0);
  const done = async () => { await queue.reload(); await onChanged(); };
  return (
    <Card title={`В очереди · ${items.length} ${plural(items.length, "начисление", "начисления", "начислений")}`}
          aside={<span className="text-sm font-semibold tabular">{rub(total)}</span>}>
      <p className="mb-2 text-sm text-muted-foreground">Ждут задачи на пополнение.</p>
      <ul className="divide-y">
        {items.map((a) => (
          <li key={a.id} className="flex items-center gap-3 py-2.5">
            <span className="min-w-0 flex-1 text-sm">
              {a.source?.title ?? "Начисление"} <span className="text-muted-foreground">· {when(a.created_at)}</span>
              {a.user_name && <span className="block text-xs text-muted-foreground">{a.user_name}</span>}
            </span>
            <span className="font-semibold tabular">{rub(a.amount)}</span>
          </li>
        ))}
      </ul>
      {enabled && (
        <div className="mt-3 space-y-1.5">
          <Button className="press h-11 w-full rounded-2xl" disabled={!!busy}
                  onClick={async () => { try { if (await run("collect", (k) => fund.createTask(null, null, k), "Задача на пополнение создана")) await done(); } catch { /* toast shown */ } }}>
            <Plus /> Собрать в задачу
          </Button>
          {/* 18.12 (аудит): separate pills with a gap — the bare links stood touch to touch and «аннулировать»
              was easy to hit by mistake; the confirmation dialog stays */}
          <div className="flex flex-wrap gap-2">
            {items.map((a) => (
              <span key={a.id} className="inline-flex items-center gap-2">
                <button className="press inline-flex min-h-9 items-center rounded-full bg-muted px-3 text-sm font-semibold text-primary"
                        onClick={() => setAdjusting(a)}>№{a.id} — изменить</button>
                <button className="press inline-flex min-h-9 items-center rounded-full bg-cancel-soft px-3 text-sm font-semibold text-cancel"
                        onClick={() => setVoiding(a)}>аннулировать</button>
              </span>
            ))}
          </div>
    </div>
      )}
      <ReasonDialog open={!!voiding} title="Аннулировать начисление?" text="Начисление закроется и не попадёт в задачу. Запись останется в истории."
                    action="Аннулировать" success="Начисление аннулировано" onClose={() => setVoiding(null)}
                    onConfirm={(reason, k) => fund.voidAccrual(voiding!.id, reason, k).then(() => done())} />
      <AdjustDialog accrual={adjusting} onClose={() => setAdjusting(null)} onDone={done} />
    </Card>
  );
}

/** `entry` — the task a bot message or the main screen points at: it opens at once instead of the list. */
export function FundTasks({ entry = null, enabled, onChanged }: {
  entry?: number | null; enabled: boolean; onChanged: () => Promise<void>;
}) {
  const [v, setV] = useState(0);
  const [closed, setClosed] = useState(false);
  const [openId, setOpenId] = useState<number | null>(entry);
  const [topUp, setTopUp] = useState(false);
  const open = useLoad(() => fund.tasks("open", 200).then((r) => r.items.sort((x, y) => x.id - y.id)), [v]);
  const done = useLoad(() => Promise.all((["full", "adjusted", "annulled"] as FundTaskStatus[]).map((s) => fund.tasks(s, 200)))
    .then((parts) => parts.flatMap((p) => p.items).sort((x, y) => y.id - x.id)), [v]);
  const sources = useLoad(() => fund.sources(), [v]);
  const refresh = async () => { setV((x) => x + 1); await onChanged(); };
  if (openId != null) return <TaskView id={openId} enabled={enabled} onBack={() => setOpenId(null)} onChanged={refresh} />;
  const shown = closed ? done : open;
  const tasks = shown.data ?? [];
  return (
    <div className="space-y-4">
      <Segmented value={closed ? "closed" : "open"} onChange={(x) => setClosed(x === "closed")}
                 options={[{ id: "open", label: "Открытые", n: open.data?.length }, { id: "closed", label: "Закрытые" }]} />
      {!closed && enabled && (
        <Button className="press h-12 w-full rounded-2xl" onClick={() => { tapHaptic(); setTopUp(true); }}>
          <Upload /> Внести деньги в фонд
        </Button>
      )}
      {!closed && <QueueCard enabled={enabled} v={v} onChanged={onChanged} />}
      {!shown.data ? <Loading /> : tasks.length === 0 ? (
        <Empty>{closed ? "Закрытых задач пока нет." : "Открытых задач нет. Начисления собираются в задачи, а деньги в фонд вносятся кнопкой выше."}</Empty>
      ) : (
        <ul className="space-y-3">
          {tasks.map((t) => (
            <li key={t.id}>
              <button onClick={() => { tapHaptic(); setOpenId(t.id); }}
                      className="press block w-full rounded-3xl bg-card p-5 text-left shadow-lift hover:bg-muted/40 md:p-6">
                <span className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">Задача №{t.id}</span>
                  <TaskChip status={t.status} />
                </span>
                <span className="mt-1 block font-display text-2xl font-semibold tabular">{rub(face(t))}</span>
                <Progress value={t.paid} max={face(t) || 1} className="mt-3" bar={t.left > 0 ? "bg-wait" : "bg-go"} />
                <span className="mt-2 block text-sm text-muted-foreground">
                  Внесено <span className="font-semibold text-foreground tabular">{rub(t.paid)}</span>
                  {t.left > 0 && <> · осталось <span className="font-semibold text-foreground tabular">{rub(t.left)}</span></>}
                </span>
                {t.status === "check" && (
                  <span className="mt-1.5 flex items-center gap-1.5 text-sm font-semibold text-wait">
                    <TriangleAlert className="size-4 shrink-0" /> Требует проверки{t.excess > 0 ? ` — внесено на ${rub(t.excess)} больше ожидаемого` : ""}
                  </span>
                )}
                <span className="mt-2 block text-xs text-muted-foreground">{detailText(t)} · {when(t.created_at)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <TopUpDialog open={topUp} sources={sources.data?.items ?? []} onClose={() => setTopUp(false)} onDone={refresh} />
    </div>
  );
}
