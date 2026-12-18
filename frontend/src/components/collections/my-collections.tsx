"use client";

import { useState } from "react";
import { Ban, Check, ChevronLeft, ExternalLink, HandCoins, LoaderCircle, LogOut } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { collectionsApi, type CollectionMyCard, type CollectionMyItem } from "@/lib/collections-api";
import { rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Back, Card, ColChip, ColImage, contributionSummary, digits, Empty, FIELD, group, KIND_TITLE, Line,
  Loading, MODE_TITLE, PartChip, TotalsGrid, toTop, when,
} from "./col-ui";

/** «Командные сборы» — блок сотрудника в «Профиль» (только своё участие и условия: без полей фонда, процентов и
 * бюджета). Доступные сборы, приглашения, согласие с суммой и правилами до подтверждения, выход и отказ.
 * Кнопка из бота (`…?open=collections&entry=<id>`) открывает конкретный сбор. */

function Header({ title, onBack }: { title: string; onBack?: () => void }) {
  return (
    <div className="mb-5 flex items-center gap-2">
      {onBack && (
        <button onClick={onBack} aria-label="Назад"
                className="press -ml-2 grid size-10 place-items-center rounded-xl text-muted-foreground hover:bg-muted/60">
          <ChevronLeft className="size-5" />
        </button>
      )}
      <h2 className="font-display text-2xl font-semibold tracking-tight">{title}</h2>
    </div>
  );
}

function myStatusLine(c: CollectionMyItem): string {
  const me = c.me;
  if (!me) return c.status === "open" ? "Открыт для участия" : c.status === "paused" ? "На паузе" : "Завершён";
  if (me.status === "invited") return "Вас пригласили — решение за вами";
  if (me.status === "requested") return `Заявка на ${rub(me.promised)} ждёт одобрения`;
  if (me.status === "joined") {
    if (me.promised === 0) return "Вы участвуете (без взноса)";
    return `Обещано ${rub(me.promised)} · внесено ${rub(me.paid)}${me.left > 0 ? ` · остаток ${rub(me.left)}` : ""}`;
  }
  if (me.status === "declined") return "Вы отказались";
  if (me.status === "left") return "Вы вышли из сбора";
  return "Исключены организатором";
}

function MyCollectionCard({ entry, onBack }: {
  entry: number; onBack: () => void;
}) {
  const [v, setV] = useState(0);
  const card = useLoad(() => collectionsApi.myCard(entry), [entry, v]);
  const { busy, run } = useAction();
  const [amountStr, setAmountStr] = useState<string>("");
  const [confirmJoin, setConfirmJoin] = useState(false);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [confirmDecline, setConfirmDecline] = useState(false);

  const c: CollectionMyCard | null = card.data;
  if (!c) {
    return (
      <div className="space-y-4">
        <Back onBack={onBack} label="К списку сборов" />
        <Loading />
      </div>
    );
  }

  const me = c.me;
  const fixed = c.kind === "fixed" && !c.recommended;
  const needsAmount = !fixed || c.allow_more;
  const defaultAmt = c.amount ?? (me?.status === "invited" && me.amount ? me.amount : 0);
  const parsedAmt = amountStr.trim() === "" ? (fixed ? defaultAmt : c.kind === "free" ? 0 : null) : Number(digits(amountStr));

  const validateAmount = (): string | null => {
    if (!needsAmount && !fixed) {
      if (parsedAmt == null) return "Укажите сумму взноса";
    }
    if (c.kind === "free") {
      if (parsedAmt == null) return "Укажите сумму взноса (или 0 ₽)";
      if (c.mode === "paid_event" && parsedAmt === 0) return "У платного мероприятия взнос обязателен";
    } else if (c.kind === "fixed" && !c.recommended) {
      const val = parsedAmt ?? c.amount ?? 0;
      if (val < (c.amount ?? 0)) return `Минимальный взнос — ${rub(c.amount ?? 0)}`;
      if (!c.allow_more && val !== c.amount) return `Взнос — ровно ${rub(c.amount ?? 0)}`;
    } else if (parsedAmt == null || (c.mode === "paid_event" && parsedAmt === 0)) {
      return "Укажите сумму взноса";
    }
    if (parsedAmt != null) {
      if (c.min_amount != null && parsedAmt < c.min_amount) return `Минимальный взнос — ${rub(c.min_amount)}`;
      if (c.max_amount != null && parsedAmt > c.max_amount) return `Максимальный взнос — ${rub(c.max_amount)}`;
    }
    return null;
  };

  const startJoin = () => {
    tapHaptic();
    if (fixed && !c.allow_more && c.amount != null) {
      setAmountStr(String(c.amount));
    } else if (!amountStr && c.amount != null) {
      setAmountStr(String(c.amount));
    }
    setConfirmJoin(true);
  };

  const doJoin = () => {
    const err = validateAmount();
    if (err) {
      setConfirmJoin(false);
      return;
    }
    const amt = c.kind === "free" ? (parsedAmt ?? 0) : parsedAmt;
    void run("col-join", async (key) => {
      await collectionsApi.myJoin(c.id, amt, c.terms_version, key);
      setConfirmJoin(false);
      setV((x) => x + 1);
    }, c.approval ? "Заявка отправлена на одобрение" : "Вы участвуете в сборе").then((ok) => {
      if (!ok) setConfirmJoin(false);
    });
  };

  const doLeave = () => {
    void run("col-leave", async (key) => {
      await collectionsApi.myLeave(c.id, key);
      setConfirmLeave(false);
      setV((x) => x + 1);
    }, "Вы вышли из сбора").then((ok) => {
      if (!ok) setConfirmLeave(false);
    });
  };

  const doDecline = () => {
    void run("col-decline", async (key) => {
      await collectionsApi.myDecline(c.id, key);
      setConfirmDecline(false);
      setV((x) => x + 1);
    }, me?.status === "requested" ? "Заявка отозвана" : "Приглашение отклонено").then((ok) => {
      if (!ok) setConfirmDecline(false);
    });
  };

  const amtError = confirmJoin ? validateAmount() : null;

  return (
    <div className="space-y-4">
      <Back onBack={onBack} label="К списку сборов" />

      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong">
        {/* 18.12 (аудит): статус — семантическим цветом, вид — контуром, тип взноса — в подписи рядом с целью:
            три одинаковых серых чипа не читались */}
        <div className="flex flex-wrap items-center gap-2">
          <ColChip status={c.status} />
          <span className="rounded-full border border-white/25 px-2.5 py-0.5 text-[11px] font-semibold text-hero-muted">
            {MODE_TITLE[c.mode]}
          </span>
        </div>
        <h3 className="mt-2 font-display text-2xl font-semibold">{c.title}</h3>
        <p className="mt-1 text-sm text-hero-muted">
          {c.kind === "free" ? "Свободный взнос" : `${KIND_TITLE[c.kind]} · ${contributionSummary(c)}`}
          {c.deadline_at ? ` · до ${when(c.deadline_at, true)}` : ""}
          {c.organizer_name ? ` · орг. ${c.organizer_name}` : ""}
        </p>
        <div className="mt-4 rounded-2xl bg-white/10 p-4">
          <TotalsGrid totals={c.totals} goal={c.goal} onDark />
        </div>
      </section>

      {me && (
        <Card title="Ваше участие" aside={<PartChip status={me.status} />}>
          <Line label="Статус" strong>{myStatusLine(c)}</Line>
          {me.status === "joined" && (
            <>
              <Line label="Обещано"><span className="font-semibold tabular">{rub(me.promised)}</span></Line>
              <Line label="Внесено"><span className="font-semibold tabular text-go">{rub(me.paid)}</span></Line>
              <Line label="Остаток к удержанию"><span className="font-semibold tabular text-wait">{rub(me.left)}</span></Line>
              {me.refunded > 0 && (
                <Line label="Возвращено"><span className="font-semibold tabular">{rub(me.refunded)}</span></Line>
              )}
            </>
          )}
          {me.reason && <p className="mt-2 text-xs text-muted-foreground">Комментарий: {me.reason}</p>}
        </Card>
      )}

      <Card title="Условия участия">
        <ul className="space-y-2 text-sm">
          {c.rules.map((rule, i) => (
            <li key={i} className="flex items-start gap-2">
              <span className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
              <span>{rule}</span>
            </li>
          ))}
        </ul>
        {c.description_html && (
          <div className="mt-3 border-t border-border/60 pt-3 text-sm text-muted-foreground"
               dangerouslySetInnerHTML={{ __html: c.description_html }} />
        )}
        <div className="mt-4 flex flex-col gap-2">
          {c.can.join && (
            <Button className="press h-12 rounded-2xl" disabled={!!busy} onClick={startJoin}>
              <HandCoins className="size-4" /> {c.approval ? "Подать заявку" : "Участвовать"}
            </Button>
          )}
          {!c.can.join && c.can.join_why && !me && (
            <p className="text-sm text-muted-foreground">{c.can.join_why}</p>
          )}
          {c.can.leave && (
            <Button variant="secondary" className="press h-11 rounded-2xl" disabled={!!busy} onClick={() => { tapHaptic(); setConfirmLeave(true); }}>
              <LogOut className="size-4" /> Выйти из сбора
            </Button>
          )}
          {me?.status === "joined" && !c.can.leave && c.can.leave_why && (
            <p className="text-sm text-muted-foreground">{c.can.leave_why}</p>
          )}
          {c.can.decline && (
            <Button variant="ghost" className="press h-11 rounded-2xl text-cancel" disabled={!!busy} onClick={() => { tapHaptic(); setConfirmDecline(true); }}>
              <Ban className="size-4" /> {me?.status === "requested" ? "Отозвать заявку" : "Отказаться от приглашения"}
            </Button>
          )}
        </div>
      </Card>

      {c.media.length > 0 && (
        <Card title="Фотографии">
          <div className="grid grid-cols-3 gap-2">
            {c.media.map((u, idx) => (
              <ColImage key={u} url={u} label={`Фото ${idx + 1}`} className="aspect-square w-full" />
            ))}
          </div>
        </Card>
      )}

      {c.links.length > 0 && (
        <Card title="Ссылки и материалы" flush>
          <ul className="divide-y border-t border-border/60">
            {c.links.map((l, i) => (
              <li key={i}>
                <a href={l.url} target="_blank" rel="noopener noreferrer"
                   className="press flex items-center justify-between gap-3 px-5 py-3 text-sm font-medium text-primary">
                  <span className="truncate">{l.title}</span>
                  <ExternalLink className="size-4 shrink-0" />
                </a>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {c.participants && c.participants.length > 0 && (
        <Card title={`Участники (${c.participants.length})`} flush>
          <ul className="divide-y border-t border-border/60">
            {c.participants.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-3 px-5 py-2.5 text-sm">
                <span className="truncate font-medium">{p.name}</span>
                <span className="shrink-0 tabular text-muted-foreground">{p.promised > 0 ? rub(p.promised) : "без взноса"}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <AlertDialog open={confirmJoin} onOpenChange={setConfirmJoin}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{c.approval ? "Подать заявку на участие?" : "Подтвердить участие?"}</AlertDialogTitle>
            <AlertDialogDescription>
              {c.mode === "paid_event"
                ? "Платное мероприятие: подтверждая участие, вы соглашаетесь с условиями ниже. Сумма удержится из ближайшей выплаты (без минуса)."
                : "Подтверждая участие, вы соглашаетесь с условиями сбора. Обязательство удержится из ближайшей выплаты (без минуса)."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {needsAmount && (
            <div className="space-y-1.5">
              <label className="text-sm font-medium">
                {c.kind === "free" ? "Сумма взноса, ₽ (можно 0)" : "Сумма взноса, ₽"}
              </label>
              <input inputMode="numeric" value={amountStr ? group(digits(amountStr)) : ""}
                     onChange={(e) => setAmountStr(digits(e.target.value))}
                     placeholder={c.amount ? group(String(c.amount)) : c.kind === "free" ? "0" : "Например, 1 000"}
                     className={FIELD} />
              {(c.min_amount != null || c.max_amount != null) && (
                <p className="text-xs text-muted-foreground">
                  {c.min_amount != null ? `От ${rub(c.min_amount)}` : ""}
                  {c.min_amount != null && c.max_amount != null ? " · " : ""}
                  {c.max_amount != null ? `до ${rub(c.max_amount)}` : ""}
                </p>
              )}
              {amtError && <p className="text-xs font-medium text-cancel">{amtError}</p>}
            </div>
          )}
          {!needsAmount && c.amount != null && (
            <p className="text-sm font-semibold tabular">Сумма взноса: {rub(c.amount)}</p>
          )}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy || !!amtError} onClick={(e) => { e.preventDefault(); doJoin(); }}>
              {busy ? <LoaderCircle className="size-4 animate-spin" /> : <Check className="size-4" />}
              Подтверждаю
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={confirmLeave} onOpenChange={setConfirmLeave}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Выйти из сбора?</AlertDialogTitle>
            <AlertDialogDescription>
              {c.late_refund
                ? "Невнесённый остаток будет снят, а уже удержанная сумма вернётся бонусом в ближайшей выплате."
                : "Невнесённый остаток будет снят. Возврат уже удержанной суммы зависит от срока бесплатной отмены."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Остаться</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy} onClick={(e) => { e.preventDefault(); doLeave(); }}>
              Выйти
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={confirmDecline} onOpenChange={setConfirmDecline}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{me?.status === "requested" ? "Отозвать заявку?" : "Отказаться от приглашения?"}</AlertDialogTitle>
            <AlertDialogDescription>Никакого обязательства по выплате не возникнет.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy} onClick={(e) => { e.preventDefault(); doDecline(); }}>
              Подтвердить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

export function MyCollections({ entry }: { entry?: number | null }) {
  const [v, setV] = useState(0);
  const list = useLoad(() => collectionsApi.myList(), [v]);
  const [openId, setOpenId] = useState<number | null>(entry ?? null);

  if (openId != null) {
    return (
      <MyCollectionCard
        entry={openId}
        onBack={() => { setOpenId(null); setV((x) => x + 1); toTop(); }}
      />
    );
  }

  const items = list.data?.items ?? [];
  const enabled = list.data?.enabled ?? true;
  const invited = items.filter((c) => c.me?.status === "invited");
  const active = items.filter((c) => (c.status === "open" || c.status === "paused") && c.me?.status !== "invited");
  const past = items.filter((c) => c.status === "closed" || c.status === "cancelled");

  const openCard = (id: number) => { tapHaptic(); setOpenId(id); toTop(); };

  const row = (c: CollectionMyItem) => (
    <li key={c.id}>
      <button onClick={() => openCard(c.id)}
              className={cn("press flex w-full items-start gap-3 px-5 py-3.5 text-left hover:bg-muted/40",
                            entry === c.id && "bg-primary/5")}>
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <ColChip status={c.status} />
            {c.me && <PartChip status={c.me.status} />}
            <span className="text-xs text-muted-foreground">{MODE_TITLE[c.mode]}</span>
          </div>
          <p className="font-semibold leading-snug">{c.title}</p>
          <p className="text-xs text-muted-foreground">{myStatusLine(c)}</p>
          <p className="text-xs text-muted-foreground">
            {contributionSummary(c)}
            {c.deadline_at ? ` · до ${when(c.deadline_at)}` : ""}
          </p>
        </div>
        <div className="shrink-0 text-right tabular">
          {c.me && c.me.promised > 0 ? (
            <span className="text-sm font-semibold">{rub(c.me.promised)}</span>
          ) : (
            <span className="text-xs text-muted-foreground">{c.totals.received > 0 ? rub(c.totals.received) : ""}</span>
          )}
        </div>
      </button>
    </li>
  );

  return (
    <div className="space-y-4">
      <Header title="Командные сборы" />
      {!list.data ? <Loading /> : (
        <>
          {!enabled && (
            <div className="rounded-3xl bg-wait-soft p-4 text-sm text-muted-foreground">
              Сборы сейчас выключены владельцем — список доступен для просмотра, новые записи не принимаются.
            </div>
          )}
          {items.length === 0 ? (
            <Empty>Сейчас нет доступных сборов. Когда организатор откроет сбор или пригласит вас, он появится здесь.</Empty>
          ) : (
            <>
              {invited.length > 0 && (
                <Card title={`Приглашения (${invited.length})`} flush>
                  <ul className="divide-y border-t border-border/60">{invited.map(row)}</ul>
                </Card>
              )}
              {active.length > 0 && (
                <Card title={`Актуальные (${active.length})`} flush>
                  <ul className="divide-y border-t border-border/60">{active.map(row)}</ul>
                </Card>
              )}
              {past.length > 0 && (
                <Card title={`Завершённые и отменённые (${past.length})`} flush>
                  <ul className="divide-y border-t border-border/60">{past.map(row)}</ul>
                </Card>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
