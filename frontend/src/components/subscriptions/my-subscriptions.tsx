"use client";

import { useState } from "react";
import { Ban, BellOff, CalendarX, Check, ChevronLeft, HandCoins, LoaderCircle } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Skeleton } from "@/components/ui/skeleton";
import { subs, type MySubscription, type MySubscriptionCard, type PayMethod } from "@/lib/subscriptions-api";
import { rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Card, daysText, Empty, Line, Loading, MemberChip, PeriodChip, periodNote, SubImage, when,
} from "./sub-ui";

/** «Мои подписки» — the employee's block in «Профиль» (own things only: no percents, no fund, no other people).
 * Available subscriptions with the self-signup, invitations, the current periods with their statuses in plain
 * words, the auto-renew toggle, «Я оплатил» for the manual payment and giving a period up. The bot's button
 * (`…?open=subscriptions&entry=<id>`) opens the very subscription. When the finance system is off the list is
 * still readable; every action answers 409 with the server's own words. */

function Header({ title, onBack }: { title: string; onBack?: () => void }) {
  return (
    <div className="mb-5 flex items-center gap-2">
      {onBack && (
        <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
          <ChevronLeft className="size-5" />
        </button>
      )}
      <h1 className="font-display text-xl font-semibold">{title}</h1>
    </div>
  );
}

/** What returning the money looks like if the person gives the period up now — the same rule as the server's
 * (the refund window counts from the period's start, by its own terms version). */
function refundWords(p: { starts_at: string; paid: number; pay_method: PayMethod } | null, refundDays: number, refundMode: "full" | "prorated", periodDays: number): string {
  if (!p || p.paid <= 0) return "Оплаченного за этот период пока нет.";
  if (!refundDays) return "Условия этого периода не предусматривают возврат — оплаченное не вернётся.";
  const start = new Date(p.starts_at);
  const now = new Date();
  if (now > new Date(start.getTime() + refundDays * 24 * 3600 * 1000)) {
    return `Окно возврата (${daysText(refundDays)} от начала периода) уже прошло — оплаченное не вернётся.`;
  }
  if (refundMode === "full") return `Вернётся вся оплаченная сумма — ${rub(p.paid)} бонусом в следующей выплате.`;
  const used = Math.max(0, Math.floor((now.getTime() - start.getTime()) / (24 * 3600 * 1000)));
  const unused = Math.max(0, periodDays - used);
  const amount = Math.round((p.paid * unused) / periodDays);
  return `Вернётся сумма за неиспользованные дни — примерно ${rub(amount)} бонусом в следующей выплате.`;
}

/** The subscription's card: the terms in plain words (the server's `rules`), my period, the actions. */
function SubCardView({ id, onBack, onChanged }: {
  id: number; onBack: () => void; onChanged: () => Promise<void>;
}) {
  const { data } = useLoad(() => subs.myCard(id), [id]);
  const [agreeing, setAgreeing] = useState<"subscribe" | "accept" | null>(null);
  const [declining, setDeclining] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [claiming, setClaiming] = useState(false);
  const { busy, run } = useAction();
  if (!data) return <div className="space-y-4"><Header title="Подписка" onBack={onBack} /><Loading /></div>;
  const s: MySubscriptionCard = data;
  const me = s.me;
  const p = me?.period ?? null;
  const both = !!s.pay_payout && !!s.pay_manual;
  const closed = s.status === "closed";

  const subscribe = async (pay: PayMethod | null) => {
    if (agreeing === "accept" && me) {
      const made = await run("agree", (k) => subs.acceptInvite(me.id, pay, k), "Вы подключились");
      if (made) { setAgreeing(null); await onChanged(); }
    } else {
      const made = await run("agree", (k) => subs.subscribe(s.id, pay, s.version, k), "Вы подключились");
      if (made) { setAgreeing(null); await onChanged(); }
    }
  };

  return (
    <div className="space-y-4">
      <Header title={s.title} onBack={onBack} />
      <section className="overflow-hidden rounded-3xl bg-hero text-hero-foreground shadow-lift-strong md:p-6">
        {s.media[0] && s.cover_kind && <SubImage url={s.media[0]} label="Обложка" className="mb-4 h-36 w-full rounded-2xl" />}
        <div className="p-5 md:p-0">
          <div className="flex flex-wrap items-center gap-2">
            {me && <MemberChip status={me.display_status} className="bg-white/15 text-white" />}
            {closed && <span className="rounded-full bg-white/15 px-2 py-0.5 text-[11px] font-semibold text-white">Закрыта</span>}
          </div>
          <p className="mt-1 font-display text-3xl font-semibold tabular">
            {rub(s.terms.price)} <span className="text-lg font-normal text-hero-muted">/ {daysText(s.terms.period_days)}</span>
          </p>
          {s.description && <p className="mt-2 whitespace-pre-wrap text-sm text-hero-muted">{s.description}</p>}
          {s.status === "closed" && s.closed_at && (
            <p className="mt-2 text-sm text-hero-muted">Подписка закрыта {when(s.closed_at)} владельцем.</p>
          )}
        </div>
      </section>

      {me && p && (
        <Card title={`Мой период №${p.n}`} aside={<PeriodChip status={p.status} />}>
          <Line label="Срок"><span className="font-semibold">{when(p.starts_at)} – {when(p.ends_at)}</span></Line>
          <Line label="Цена периода">{rub(p.price)}</Line>
          {p.paid > 0 && <Line label="Оплачено"><span className="font-semibold text-go">{rub(p.paid)}</span></Line>}
          {p.left > 0 && p.status !== "cancelled" && <Line label="Ещё удержится"><span className="font-semibold text-wait">{rub(p.left)}</span></Line>}
          {p.refunded > 0 && <Line label="Возвращено">{rub(p.refunded)}</Line>}
          <Line label="Оплата">{p.pay_method === "payout" ? "удержанием из выплаты" : "вручную"}</Line>
          <p className="mt-2 text-sm text-muted-foreground">
            {periodNote({ status: p.status, pay_method: p.pay_method, ends_at: p.ends_at, grace_until: p.grace_until })}
          </p>
          {p.claimed_paid_at && !p.paid_at && (
            <p className="mt-2 rounded-2xl bg-wait-soft px-3 py-2 text-sm text-wait">
              Вы сообщили об оплате {when(p.claimed_paid_at, true)} — владелец сверится и подтвердит. Отметка — не оплата.
            </p>
          )}
          {p.close_reason && <p className="mt-2 text-sm text-muted-foreground">{p.close_reason}</p>}
          <div className="mt-3 flex flex-wrap gap-2">
            {s.can.mark_paid && (
              <Button size="sm" className="press h-10 rounded-xl" onClick={() => { tapHaptic(); setClaiming(true); }}>
                <HandCoins /> Я оплатил
              </Button>
            )}
            {s.can.cancel && (
              <Button size="sm" variant="ghost" className="press h-10 rounded-xl text-cancel hover:bg-cancel-soft hover:text-cancel"
                      onClick={() => { tapHaptic(); setCancelling(true); }}>
                <CalendarX /> Отказаться от периода
              </Button>
            )}
          </div>
        </Card>
      )}

      {me && s.can.auto_renew && (
        <label className="flex cursor-pointer items-center gap-4 rounded-3xl bg-card p-5 shadow-lift md:px-6">
          <span className="min-w-0 flex-1">
            <span className="block font-medium">Автопродление</span>
            <span className="mt-0.5 block text-sm text-muted-foreground">
              {me.auto_renew
                ? "Период продлится сам — доступ сохранится без перерыва. Выключите, если хотите решить каждый раз заново."
                : "Выключено: период закончится, подключиться снова можно в любой момент."}
            </span>
          </span>
          <Switch checked={!!me.auto_renew} disabled={!!busy}
                  onCheckedChange={async (on) => {
                    try { await run("renew", (k) => subs.autoRenew(me.id, on, k), on ? "Автопродление включено" : "Автопродление выключено"); await onChanged(); } catch { /* toast shown */ }
                  }} />
        </label>
      )}

      {me && me.status === "invited" && (
        <Card title="Вас пригласили">
          <p className="text-sm text-muted-foreground">Примите приглашение — создастся период и обязательство платить. Откажетесь — ничего не произойдёт.</p>
          <div className="mt-3 flex flex-wrap gap-2">
            <Button className="press h-11 flex-1 rounded-2xl" disabled={!!busy} onClick={() => { tapHaptic(); setAgreeing("accept"); }}>
              <Check /> Принять
            </Button>
            <Button variant="ghost" className="press h-11 flex-1 rounded-2xl text-muted-foreground hover:text-cancel" onClick={() => { tapHaptic(); setDeclining(true); }}>
              <Ban /> Отклонить
            </Button>
          </div>
        </Card>
      )}

      {/* available with the self-signup: the consent comes before any money */}
      {!me && s.can.subscribe && (
        <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" onClick={() => { tapHaptic(); setAgreeing("subscribe"); }}>
          <Check /> Подключиться
        </Button>
      )}
      {!me && !s.can.subscribe && s.can.subscribe_why && (
        <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift">{s.can.subscribe_why}.</p>
      )}

      <Card title="Условия">
        <ul className="space-y-1.5">
          {s.rules.map((r, i) => (
            <li key={i} className="flex gap-2 text-sm">
              <span className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
              <span>{r}</span>
            </li>
          ))}
        </ul>
        <p className="mt-3 rounded-2xl bg-muted/60 px-3 py-2 text-xs text-muted-foreground">
          Условия вашей версии периода не меняются: новая цена и правила касаются только будущих периодов.
        </p>
      </Card>

      {agreeing && (
        <AgreeDialog kind={agreeing} title={s.title} rules={s.rules} both={both}
                     onClose={() => setAgreeing(null)} onAgree={subscribe} busy={busy === "agree"} />
      )}
      {declining && me && (
        <AlertDialog open onOpenChange={(o) => { if (!o && !busy) setDeclining(false); }}>
          <AlertDialogContent className="rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Отклонить приглашение?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Никаких списаний не будет — обязательство возникает только после согласия. Приглашён снова владелец сможет.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Оставить</AlertDialogCancel>
              <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy}
                                  onClick={async (e) => {
                                    e.preventDefault();
                                    try {
                                      if (await run("decline", (k) => subs.declineInvite(me.id, k), "Приглашение отклонено")) {
                                        setDeclining(false);
                                        await onChanged();
                                      }
                                    } catch { /* toast shown */ }
                                  }}>
                {busy === "decline" && <LoaderCircle className="animate-spin" />} Отклонить
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
      {claiming && p && (
        <AlertDialog open onOpenChange={(o) => { if (!o && !busy) setClaiming(false); }}>
          <AlertDialogContent className="rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Сообщить об оплате?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Это только отметка «Я оплатил» — не оплата. Владелец сверится с счётом и подтвердит: именно его
                подтверждение делает период оплаченным.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
              <AlertDialogAction className="rounded-xl" disabled={!!busy}
                                  onClick={async (e) => {
                                    e.preventDefault();
                                    try {
                                      if (await run("claim", (k) => subs.markPaid(p.id, k), "Владелец получил отметку об оплате")) {
                                        setClaiming(false);
                                        await onChanged();
                                      }
                                    } catch { /* toast shown */ }
                                  }}>
                {busy === "claim" && <LoaderCircle className="animate-spin" />} Я оплатил
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
      {cancelling && p && (
        <AlertDialog open onOpenChange={(o) => { if (!o && !busy) setCancelling(false); }}>
          <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Отказаться от периода?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Период №{p.n} подписки «{s.title}» отменится: услуга выключится сразу.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <p className="text-sm text-muted-foreground">{refundWords(
              { starts_at: p.starts_at, paid: p.paid, pay_method: p.pay_method },
              s.terms.refund_days, s.terms.refund_mode, s.terms.period_days)}</p>
            <p className="text-xs text-muted-foreground">
              Подключение останется в истории; платить за этот период вы больше не будете.
            </p>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Оставить</AlertDialogCancel>
              <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy}
                                  onClick={async (e) => {
                                    e.preventDefault();
                                    try {
                                      if (await run("cancel", (k) => subs.cancelPeriod(p.id, k), "Период отменён")) {
                                        setCancelling(false);
                                        await onChanged();
                                      }
                                    } catch { /* toast shown */ }
                                  }}>
                {busy === "cancel" && <LoaderCircle className="animate-spin" />} Отказаться
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}

/** The consent: the rules from the server, the pay method when there are two, one button. */
function AgreeDialog({ kind, title, rules, both, busy, onClose, onAgree }: {
  kind: "subscribe" | "accept"; title: string; rules: string[]; both: boolean; busy: boolean;
  onClose: () => void; onAgree: (pay: PayMethod | null) => Promise<void>;
}) {
  const [pay, setPay] = useState<PayMethod | null>(null);
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">
            {kind === "accept" ? "Принять приглашение?" : "Подключиться?"}
          </AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Подписка «{title}». Согласие создаст период и обязательство платить — до этого ничего не списывается.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="space-y-1.5 rounded-2xl bg-muted/60 p-3">
          {rules.map((r, i) => (
            <li key={i} className="flex gap-2 text-sm">
              <span className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
              <span>{r}</span>
            </li>
          ))}
        </ul>
        {both && (
          <div className="space-y-1.5">
            <span className="text-sm font-semibold">Как платить</span>
            <div className="grid gap-2 min-[380px]:grid-cols-2">
              <button type="button" onClick={() => setPay("payout")}
                      className={cn("press rounded-2xl p-3 text-left text-sm font-semibold",
                                    pay === "payout" ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
                Удержанием из выплаты
              </button>
              <button type="button" onClick={() => setPay("manual")}
                      className={cn("press rounded-2xl p-3 text-left text-sm font-semibold",
                                    pay === "manual" ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
                Вручную
              </button>
            </div>
          </div>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={onClose}>Не сейчас</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={busy || (both && !pay)}
                              onClick={(e) => {
                                e.preventDefault();
                                void onAgree(pay).catch(() => undefined);
                              }}>
            {busy && <LoaderCircle className="animate-spin" />}
            {kind === "accept" ? "Принять" : "Подключиться"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** One subscription row of a list: the name, the price and what happens with me. */
function ListRow({ s, onClick }: { s: MySubscription; onClick: () => void }) {
  const me = s.me;
  const p = me?.period ?? null;
  return (
    <li>
      <button onClick={onClick} className="press flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-muted/60 md:px-6">
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="truncate font-medium">{s.title}</span>
            {me && <MemberChip status={me.display_status} />}
            {s.status === "paused" && !me && <span className="rounded-full bg-wait-soft px-2 py-0.5 text-[11px] font-semibold text-wait">на паузе</span>}
          </span>
          <span className="mt-0.5 block truncate text-sm text-muted-foreground">
            {me
              ? p ? periodNote({ status: p.status, pay_method: p.pay_method, ends_at: p.ends_at, grace_until: p.grace_until })
                  : me.status === "invited" ? "Вас пригласили — ждёт ответа" : "Подключение без периода"
              : `${rub(s.price)} / ${daysText(s.period_days)} · доступна для подключения`}
          </span>
        </span>
        <span className="shrink-0 text-right text-sm font-semibold tabular">{rub(s.price)}</span>
      </button>
    </li>
  );
}

/** The whole block: invitations, mine, available. `entry` — the subscription the bot's button points at. */
export function MySubscriptions({ entry = null }: { entry?: number | null }) {
  const [v, setV] = useState(0);
  const { data } = useLoad(() => subs.my(), [v]);
  const [openId, setOpenId] = useState<number | null>(entry);
  if (openId != null) {
    return <SubCardView id={openId} onBack={() => setOpenId(null)} onChanged={async () => setV((x) => x + 1)} />;
  }
  const items = data?.items ?? [];
  const enabled = data?.enabled ?? true;
  const invited = items.filter((s) => s.me?.status === "invited");
  const mine = items.filter((s) => s.me && s.me.status !== "invited");
  const available = items.filter((s) => !s.me);
  return (
    <div className="space-y-4">
      <Header title="Мои подписки" />
      {!enabled && (
        <p className="flex items-start gap-3 rounded-3xl bg-wait-soft p-4 text-sm">
          <BellOff className="mt-0.5 size-5 shrink-0 text-wait" />
          <span>
            <b className="text-wait">Подписки сейчас выключены.</b>{" "}
            <span className="text-muted-foreground">Список виден, подключаться и отказываться нельзя — напишите руководителю, если это ошибка.</span>
          </span>
        </p>
      )}
      {!data ? <Skeleton className="h-40 rounded-3xl" /> : items.length === 0 ? (
        <Empty>Для вас пока нет доступных подписок. Когда владелец добавит услуги для вашей команды, они появятся здесь.</Empty>
      ) : (
        <>
          {invited.length > 0 && (
            <Card title={`Приглашения · ${invited.length}`} flush>
              <ul className="divide-y border-t border-border/60">
                {invited.map((s) => <ListRow key={s.id} s={s} onClick={() => { tapHaptic(); setOpenId(s.id); }} />)}
              </ul>
            </Card>
          )}
          {mine.length > 0 && (
            <Card title={`Мои подключения · ${mine.length}`} flush>
              <ul className="divide-y border-t border-border/60">
                {mine.map((s) => <ListRow key={s.id} s={s} onClick={() => { tapHaptic(); setOpenId(s.id); }} />)}
              </ul>
            </Card>
          )}
          {available.length > 0 && (
            <Card title={`Доступные · ${available.length}`} flush>
              <ul className="divide-y border-t border-border/60">
                {available.map((s) => <ListRow key={s.id} s={s} onClick={() => { tapHaptic(); setOpenId(s.id); }} />)}
              </ul>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
