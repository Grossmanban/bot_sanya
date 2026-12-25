"use client";

import { useEffect, useState } from "react";
import { Check, ChevronRight, LoaderCircle, MessageCircle, Plus, Repeat, X } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerClose, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type LazyConversion, type LazyConvertPreview, type LazyDay, type MoneyPerson, type Tx, type TxType, type User } from "@/lib/api";
import { useCan } from "@/lib/caps";
import { ddmm, rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { openProfile } from "@/lib/telegram";
import { useWide } from "@/lib/use-media";
import { cn } from "@/lib/utils";
import { Avatar } from "../avatar";
import { BalanceCard, TxForm, TxRow, unitsText } from "./money";

export type FinanceTab = "people" | "approvals" | "journal";

/** Money: balances (/finances), trainer fine approvals and fine drafts, the ledger (ТЗ модуль 4).
 * 25.12 (ТЗ «Меньше кнопок»): the bar is the panel's (`view`) — the payouts, the balances, the
 * approvals and the ledger stand on one line; before, the ledger hid one level deeper under «Штрафы». */
export function FinanceSection({ onChanged, view }: { onChanged: () => void; view: FinanceTab }) {
  const tab = view;
  const [person, setPerson] = useState<{ id: number; name: string; username: string | null; telegram_id: number } | null>(null);
  const summary = useLoad(() => api.admin.financeSummary(), []);
  const reload = async () => {
    await summary.reload();
    onChanged();
  };

  return (
    <div className="space-y-4">
      {tab === "people" && (
        <>
          <NewEntry onPick={(u) => setPerson({ id: u.id, name: `${u.first_name} ${u.last_name}`, username: u.username, telegram_id: u.telegram_id })} />
          {!summary.data ? <Skeleton className="h-48 rounded-3xl" /> : (
            <People people={summary.data.people} onPick={(p) => setPerson({ id: p.user_id, name: p.name, username: p.username, telegram_id: p.telegram_id })} />
          )}
        </>
      )}
      {tab === "approvals" && (!summary.data ? <Skeleton className="h-48 rounded-3xl" /> : (
        <Approvals pending={summary.data.pending} drafts={summary.data.drafts} onChanged={reload} />
      ))}
      {tab === "journal" && <Journal />}

      <PersonMoney person={person} onClose={() => setPerson(null)} onChanged={reload} />
    </div>
  );
}

function NewEntry({ onPick }: { onPick: (u: User) => void }) {
  const users = useLoad(() => api.admin.users(), []);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  // 09.12: заблокированные по умолчанию скрыты — тумблер показывает их осознанно
  const [showBlocked, setShowBlocked] = useState(false);
  const list = (users.data?.items ?? []).filter((u) =>
    (showBlocked || u.account_state !== "blocked") &&
    `${u.first_name} ${u.last_name} ${u.username ?? ""}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <button className="flex w-full items-center gap-3 text-left" onClick={() => setOpen((v) => !v)}>
        <span className="grid size-10 place-items-center rounded-xl bg-primary text-primary-foreground"><Plus className="size-5" /></span>
        <span className="flex-1">
          <span className="block font-semibold">Штраф, бонус или вычет</span>
          <span className="block text-sm text-muted-foreground">Выберите сотрудника</span>
        </span>
        <ChevronRight className={cn("size-4 text-muted-foreground transition-transform", open && "rotate-90")} />
      </button>
      {open && (
        <div className="row-in mt-4 space-y-2">
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Поиск по имени"
                 className="h-11 w-full rounded-xl border-0 bg-muted px-3 outline-none focus:ring-2 focus:ring-ring/25" />
          <label className="flex cursor-pointer items-center gap-2 px-1 text-sm text-muted-foreground">
            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={showBlocked}
                   onChange={(e) => setShowBlocked(e.target.checked)} />
            Показывать заблокированных
          </label>
          <ul className="max-h-64 overflow-y-auto">
            {list.map((u) => (
              <li key={u.id}>
                <button className="press flex w-full items-center gap-3 rounded-xl px-2 py-2 text-left hover:bg-muted" onClick={() => onPick(u)}>
                  <Avatar user={u} className="size-8 rounded-lg text-xs" />
                  <span className="truncate">{u.name}</span>
                  {u.account_state === "blocked" && <span className="ml-auto shrink-0 text-xs text-cancel">заблокирован</span>}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function PersonRow({ p, onPick }: { p: MoneyPerson; onPick: (p: MoneyPerson) => void }) {
  return (
    <li>
      <button onClick={() => onPick(p)} className="press flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-muted/60 md:px-6">
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{p.name}</span>
          <span className="block text-xs text-muted-foreground">
            {[p.fines && `штрафы ${rub(p.fines)}`, p.bonuses && `бонусы ${rub(p.bonuses)}`, p.deductions && `вычеты ${rub(p.deductions)}`,
              p.pending && `на согласовании ${rub(p.pending)}`, p.drafts && `без суммы: ${p.drafts}`,
              p.lazy_pool ? `копилка ${p.lazy_pool} шт.` : ""].filter(Boolean).join(" · ")}
          </span>
        </span>
        <span className={cn("font-display font-semibold tabular", p.balance < 0 ? "text-cancel" : p.balance > 0 ? "text-go" : "text-muted-foreground")}>
          {p.balance > 0 ? "+" : p.balance < 0 ? "−" : ""}{rub(Math.abs(p.balance))}
        </span>
        <ChevronRight className="size-4 text-muted-foreground" />
      </button>
    </li>
  );
}

/** 08.12: заблокированные полностью исключены из основного списка — отдельный свёрнутый блок. */
function People({ people, onPick }: { people: MoneyPerson[]; onPick: (p: MoneyPerson) => void }) {
  const [showBlocked, setShowBlocked] = useState(false);
  const active = people.filter((p) => !p.blocked);
  const blocked = people.filter((p) => p.blocked);
  const poolTotal = people.reduce((s, p) => s + (p.lazy_pool ?? 0), 0);
  const poolPeople = people.filter((p) => (p.lazy_pool ?? 0) > 0).length;
  if (people.length === 0) {
    return <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">Долгов и начислений нет.</p>;
  }
  return (
    <div className="space-y-4">
      {poolTotal > 0 && (
        <p className="rounded-2xl bg-muted/50 px-4 py-3 text-sm text-muted-foreground">
          Копилки налога на лень: <span className="font-semibold text-foreground tabular">{poolTotal} шт.</span> у {poolPeople} чел.
          Нажмите на человека, чтобы конвертировать его копилку в штрафные или обнулить.
        </p>
      )}
      {active.length > 0 ? (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <ul className="divide-y">{active.map((p) => <PersonRow key={p.user_id} p={p} onPick={onPick} />)}</ul>
        </section>
      ) : (
        <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
          Среди действующих сотрудников долгов и начислений нет.
        </p>
      )}
      {blocked.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <button className="press flex w-full items-center gap-3 px-5 py-4 text-left md:px-6"
                  onClick={() => setShowBlocked((v) => !v)}>
            <span className="min-w-0 flex-1">
              <span className="block font-semibold">Скрытые сотрудники</span>
              <span className="block text-sm text-muted-foreground">
                Заблокированные аккаунты: {blocked.length}. Балансы и история сохраняются.
              </span>
            </span>
            <ChevronRight className={cn("size-4 shrink-0 text-muted-foreground transition-transform", showBlocked && "rotate-90")} />
          </button>
          {showBlocked && (
            <ul className="divide-y border-t">{blocked.map((p) => <PersonRow key={p.user_id} p={p} onPick={onPick} />)}</ul>
          )}
        </section>
      )}
    </div>
  );
}

/** 25.12 (ТЗ «Пешеходы» №7): конвертация копилки налога на лень в штрафные единицы — предпросмотр с
 *  расчётом, подтверждение, история. Отдельная операция: правка или аннулирование выплаты её не откатывает.
 *  `onDone` получает проведённую конвертацию (сколько штук списано). */
export function LazyConvertDialog({ person, open, onOpenChange, onDone }: {
  person: { id: number; name: string };
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onDone?: (conversion: LazyConversion) => void;
}) {
  const preview = useLoad(() => (open ? api.admin.lazyConvertPreview(person.id) : Promise.resolve(null)),
    [open, person.id]);
  const [histOpen, setHistOpen] = useState(false);
  const convs = useLoad(() => (open && histOpen ? api.admin.lazyConversions(person.id) : Promise.resolve(null)),
    [open, histOpen, person.id]);
  const { busy, run } = useAction();
  const p = preview.data as LazyConvertPreview | null;

  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent className="max-h-[92dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Конвертировать в штрафные</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="space-y-3 text-sm">
              <p className="text-muted-foreground">
                Копилка налога на лень превратится в штрафные единицы — они гасятся как обычный штраф.
                Операция отдельная: правка или аннулирование выплаты её не откатывает.
              </p>
              {!p ? <Skeleton className="h-28 rounded-2xl" /> : p.units <= 0 ? (
                <p className="rounded-2xl bg-muted/50 px-3.5 py-2.5 text-muted-foreground">Копилка пуста.</p>
              ) : (
                <div className="space-y-2 rounded-2xl bg-muted/50 px-3.5 py-3 text-foreground">
                  <p>{p.formula}</p>
                  <p className="text-muted-foreground">
                    Денежный эквивалент копилки: {rub(p.rub_equivalent)} ({p.units} шт. × ({p.rate_base} − {p.rate_lazy}) ₽),
                    цена единицы {rub(p.unit_rate)}.
                  </p>
                  {p.remainder_units > 0 && (
                    <p className="text-muted-foreground">
                      Дробный остаток — {p.remainder_units} шт. — останется в копилке.
                    </p>
                  )}
                </div>
              )}
              <button type="button" className="flex w-full items-center justify-between text-left text-sm font-semibold"
                      onClick={() => setHistOpen((v) => !v)}>
                История конвертаций
                <ChevronRight className={cn("size-4 transition-transform", histOpen && "rotate-90")} />
              </button>
              {histOpen && (
                convs.data === null ? <p className="text-xs text-muted-foreground">Загрузка…</p>
                  : (convs.data as { items: LazyConversion[] }).items.length === 0
                    ? <p className="text-xs text-muted-foreground">Конвертаций ещё не было.</p>
                    : <ul className="space-y-1.5">
                        {(convs.data as { items: LazyConversion[] }).items.map((c) => (
                          <li key={c.id} className="text-xs text-muted-foreground">
                            {ddmm(c.created_at.slice(0, 10))} · {c.pool_units} шт. → {unitsText(c.fine_units)},
                            остаток {c.remainder_units} шт. (ставки {c.rate_base}/{c.rate_lazy} ₽, цена {c.unit_rate} ₽)
                          </li>
                        ))}
                      </ul>
              )}
            </div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!p || p.units <= 0 || p.fine_units <= 0 || !!busy}
                             onClick={async (e) => {
                               e.preventDefault();
                               try {
                                 const res = await run("lazy-convert", (k) => api.admin.lazyConvert(person.id, k),
                                   "Конвертировано в штрафные единицы");
                                 if (res) {
                                   onOpenChange(false);
                                   await preview.reload();
                                   onDone?.(res.conversion);
                                 }
                               } catch {
                                 /* toast shown */
                               }
                             }}>
            {busy === "lazy-convert" && <LoaderCircle className="animate-spin" />} Конвертировать
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function Approvals({ pending, drafts, onChanged }: { pending: Tx[]; drafts: Tx[]; onChanged: () => void }) {
  const canApprove = useCan("approve_fines");
  if (!pending.length && !drafts.length) {
    return <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">Решений не ждёт ничего.</p>;
  }
  return (
    <div className="space-y-4">
      {pending.length > 0 && canApprove && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 font-semibold md:px-6">Штрафы от тренеров</h2>
          <p className="px-5 pb-2 text-sm text-muted-foreground md:px-6">Баланс не изменится, пока вы не одобрите.</p>
          <ul className="divide-y">
            {pending.map((tx) => <PendingRow key={tx.id} tx={tx} onDone={onChanged} />)}
          </ul>
        </section>
      )}
      {drafts.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 font-semibold md:px-6">Штрафы без суммы</h2>
          <p className="px-5 pb-2 text-sm text-muted-foreground md:px-6">Окончательные отмены смен — назначьте сумму или аннулируйте.</p>
          <ul className="divide-y">
            {drafts.map((tx) => <TxRow key={tx.id} tx={tx} showName actions onChanged={onChanged} />)}
          </ul>
        </section>
      )}
    </div>
  );
}

function PendingRow({ tx, onDone }: { tx: Tx; onDone: () => void }) {
  const { busy, run } = useAction();
  const [comment, setComment] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const decide = async (approve: boolean) => {
    try {
      await run(approve ? "ok" : "no", (k) => api.admin.decideTx(tx.id, approve, comment.trim() || null, k), approve ? "Штраф одобрен" : "Заявка отклонена");
      onDone();
    } catch {
      /* toast shown */
    }
  };
  return (
    <li className="space-y-3 px-5 py-4 md:px-6">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-semibold">{tx.name}</p>
          <p className="text-sm text-muted-foreground">{tx.reason}</p>
          <p className="text-xs text-muted-foreground">от {tx.created_by}</p>
        </div>
        <span className="font-display text-lg font-semibold text-cancel tabular">{rub(tx.amount ?? 0)}</span>
      </div>
      {rejecting && (
        <input autoFocus value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} placeholder="Комментарий тренеру (необязательно)"
               className="h-10 w-full rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
      )}
      <div className="flex gap-2">
        <Button className="press h-10 flex-1 rounded-xl bg-go font-semibold text-white hover:bg-go/90" disabled={!!busy} onClick={() => decide(true)}>
          {busy === "ok" ? <LoaderCircle className="animate-spin" /> : <Check />} Одобрить
        </Button>
        <Button variant="secondary" className="press h-10 flex-1 rounded-xl font-semibold" disabled={!!busy}
                onClick={() => (rejecting ? decide(false) : setRejecting(true))}>
          {busy === "no" ? <LoaderCircle className="animate-spin" /> : <X />} Отклонить
        </Button>
      </div>
    </li>
  );
}

const FILTERS: { id: TxType | "all"; label: string }[] = [
  { id: "all", label: "Все" },
  { id: "fine", label: "Штрафы" },
  { id: "bonus", label: "Бонусы" },
  { id: "deduction", label: "Вычеты" },
];

function Journal() {
  const [type, setType] = useState<TxType | "all">("all");
  const { data, reload } = useLoad(() => api.admin.finances({ type: type === "all" ? undefined : type }), [type]);
  return (
    <div className="space-y-3">
      <div className="flex gap-2 overflow-x-auto no-scrollbar">
        {FILTERS.map((f) => (
          <button key={f.id} onClick={() => setType(f.id)}
                  className={cn("press h-9 shrink-0 rounded-full px-4 text-sm font-semibold", type === f.id ? "bg-primary text-primary-foreground" : "bg-card shadow-lift")}>
            {f.label}
          </button>
        ))}
      </div>
      {!data ? <Skeleton className="h-48 rounded-3xl" /> : data.items.length === 0 ? (
        <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift">Записей нет.</p>
      ) : (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <ul className="divide-y">{data.items.map((tx) => <TxRow key={tx.id} tx={tx} showName actions onChanged={reload} />)}</ul>
        </section>
      )}
    </div>
  );
}

/** One person's money: balance, quick fine/bonus/deduction, «погасить всё», the ledger with annul. */
export function PersonMoney({ person, onClose, onChanged }: {
  person: { id: number; name: string; username: string | null; telegram_id: number } | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const wide = useWide();
  const canPay = useCan("money");
  const { data, reload } = useLoad(() => (person ? api.admin.finances({ userId: person.id }) : Promise.resolve(null)), [person?.id]);
  const { busy, run } = useAction();
  const [resetPool, setResetPool] = useState(false);
  const [convertOpen, setConvertOpen] = useState(false);
  const [hist, setHist] = useState<LazyDay[] | null>(null);
  const [histOpen, setHistOpen] = useState(false);
  useEffect(() => { setHist(null); setHistOpen(false); setConvertOpen(false); }, [person?.id]);
  const refresh = async () => {
    await reload();
    onChanged();
  };
  const pool = data?.balance?.lazy_pool ?? 0;

  return (
    <Drawer open={!!person} onOpenChange={(o) => !o && onClose()} direction={wide ? "right" : "bottom"} repositionInputs={false}>
      <DrawerContent className={cn("border-0 bg-card", wide ? "w-[28rem] max-w-[28rem] sm:max-w-[28rem]" : "mx-auto max-h-[92dvh] max-w-2xl rounded-t-[1.75rem]")}>
        {person && (
          <div className={cn("space-y-5 overflow-y-auto px-5", wide ? "h-full py-8" : "pb-safe pt-2")}>
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1">
                <DrawerTitle className="font-display text-xl font-semibold">
                  <button type="button" className="text-left underline-offset-2 hover:underline"
                          onClick={() => openProfile(person.username, person.telegram_id, person.name)}>{person.name}</button>
                </DrawerTitle>
                <DrawerDescription>Штрафы, бонусы и вычеты</DrawerDescription>
              </div>
              {person.username && (
                <Button variant="secondary" size="sm" className="press h-9 rounded-xl" onClick={() => openProfile(person.username, person.telegram_id)}>
                  <MessageCircle /> Написать
                </Button>
              )}
              {wide && (
                <DrawerClose className="grid size-9 place-items-center rounded-full bg-muted" aria-label="Закрыть"><X className="size-4" /></DrawerClose>
              )}
            </div>
            {data?.balance && <BalanceCard balance={data.balance} />}
            {canPay && pool > 0 && (
              <div className="flex items-center gap-3 rounded-2xl bg-muted/50 p-4">
                <span className="min-w-0 flex-1 text-sm">
                  <span className="block font-semibold">Копилка налога на лень: {pool} шт.</span>
                  <span className="block text-xs text-muted-foreground">
                    Накопилось ниже порога — в ближайшей выплате эти штуки оплачиваются по ставке лени.
                  </span>
                </span>
                <div className="flex shrink-0 flex-col gap-2">
                  {/* 25.12 (№7): конвертация копилки в штрафные единицы — с предпросмотром и подтверждением */}
                  <Button size="sm" className="press h-9 rounded-xl" disabled={!!busy}
                          onClick={() => setConvertOpen(true)}>
                    <Repeat /> Конвертировать
                  </Button>
                  <Button size="sm" variant="outline" className="press h-9 rounded-xl" disabled={!!busy}
                          onClick={() => setResetPool(true)}>
                    {busy === "pool-reset" && <LoaderCircle className="animate-spin" />} Обнулить
                  </Button>
                </div>
              </div>
            )}
            {person && canPay && (
              <LazyConvertDialog person={person} open={convertOpen} onOpenChange={setConvertOpen} onDone={refresh} />
            )}
            <AlertDialog open={resetPool} onOpenChange={setResetPool}>
              <AlertDialogContent className="rounded-3xl">
                <AlertDialogHeader>
                  <AlertDialogTitle className="font-display">Обнулить копилку?</AlertDialogTitle>
                  <AlertDialogDescription>
                    Копилка налога на лень ({pool} шт.) будет обнулена, налог считается с сегодня. Копилки остальных не затрагиваются.
                  </AlertDialogDescription>
                </AlertDialogHeader>
                <AlertDialogFooter>
                  <AlertDialogCancel className="rounded-xl">Оставить</AlertDialogCancel>
                  <AlertDialogAction className="rounded-xl" onClick={async () => {
                    try {
                      const res = await run("pool-reset", (k) => api.admin.resetLazyPoolUser(person.id, k), "Копилка обнулена");
                      if (res) await refresh();
                    } catch {
                      /* toast shown */
                    }
                  }}>Обнулить</AlertDialogAction>
                </AlertDialogFooter>
              </AlertDialogContent>
            </AlertDialog>
            {canPay && (
              <div className="rounded-2xl bg-muted/50 p-4">
                <button className="flex w-full items-center justify-between text-sm font-semibold"
                        onClick={async () => {
                          const next = !histOpen;
                          setHistOpen(next);
                          if (next && !hist) {
                            try {
                              setHist((await api.admin.lazyHistory(person.id)).days);
                            } catch {
                              /* toast shown */
                            }
                          }
                        }}>
                  История налога на лень
                  <ChevronRight className={cn("size-4 transition-transform", histOpen && "rotate-90")} />
                </button>
                {histOpen && (
                  hist === null ? <p className="mt-2 text-xs text-muted-foreground">Загрузка…</p> :
                  hist.length === 0 ? <p className="mt-2 text-xs text-muted-foreground">Дней с налогом на лень нет.</p> : (
                    <ul className="mt-2 space-y-2">
                      {hist.map((d) => (
                        <li key={d.shift_date} className="text-xs">
                          <span className="font-semibold">{ddmm(d.shift_date)}</span> · запрос {d.plan}, факт {d.fact} (порог {d.threshold})
                          {d.rule === "v3" && (
                            <span className="block text-muted-foreground">
                              Правило v3: цель {d.goal}, недобор {d.shortfall} ({d.shortfall_pct}%)
                              {d.gate_ok ? `, допуск ${d.allowance}%, кратность ×${d.multiplier}` : ""}
                            </span>
                          )}
                          <span className="block text-muted-foreground">
                            Команда: запрос {d.team_plan}, выдано {d.issued ?? "не внесено"}
                            {d.tolerance > 0 ? ` (допуск ${d.tolerance}%)` : ""} —{" "}
                            {d.accrued ? `налог +${d.units ?? d.fact} шт.` : d.issued == null ? "налога нет: выдача не внесена" : "налога нет: объёма не хватило"}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )
                )}
              </div>
            )}
            {canPay && !!data?.balance?.fines && (
              <Button variant="secondary" className="press h-11 w-full rounded-xl font-semibold" disabled={!!busy}
                      onClick={async () => {
                        try {
                          const res = await run("pay", (k) => api.admin.payAll(person.id, k));
                          if (res) await refresh();
                        } catch {
                          /* toast shown */
                        }
                      }}>
                {busy === "pay" && <LoaderCircle className="animate-spin" />} Погасить все штрафы ({rub(data.balance.fines)})
              </Button>
            )}
            <div className="rounded-2xl bg-muted/50 p-4">
              <TxForm userId={person.id} onDone={refresh} />
            </div>
            {!data ? <Skeleton className="h-32 rounded-2xl" /> : data.items.length > 0 && (
              <section className="-mx-5 overflow-hidden border-t">
                <ul className="divide-y">{data.items.map((tx) => <TxRow key={tx.id} tx={tx} actions onChanged={refresh} />)}</ul>
              </section>
            )}
          </div>
        )}
      </DrawerContent>
    </Drawer>
  );
}
