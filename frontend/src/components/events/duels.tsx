"use client";

import { useEffect, useRef, useState } from "react";
import { Check, ChevronLeft, LoaderCircle, Swords, Target, Timer, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type Duel } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { linkedDuel } from "@/lib/link";
import { usePaneActive } from "@/lib/panes";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { displayHtml } from "../admin/rich-editor";
import { PhotoPicker, PhotoThumb } from "../report/photo";
import { Clock, useCountdown } from "./live";

/** 10.12: «Дуэль» — the employee's side (the second half of the «События» tab): a challenge to answer, the duel
 * against one rival, the result to send. Lists are polled slowly: by reports and events the score grows by itself. */

const PHASE: Record<Duel["phase"], string> = {
  offered: "ждёт ответа",
  upcoming: "скоро старт",
  live: "идёт",
  review: "проверка последних результатов",
  finished: "завершено",
  declined: "не состоялась",
  expired: "не состоялась",
  cancelled: "отменена",
};

const OPEN: Duel["phase"][] = ["offered", "upcoming", "live", "review"];

/** «15.10 10:00» — the date and the time of what the server wrote in Moscow time. */
const moment = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)} ${iso.slice(11, 16)}`;

/** The phase as a pill: a pulsing dot while it runs, the time left next to it, amber while the answer is waited for. */
function PhaseBadge({ duel, dark }: { duel: Duel; dark?: boolean }) {
  const until = useCountdown(duel.phase === "upcoming" ? duel.starts_at : duel.ends_at);
  const live = duel.phase === "live";
  const tail = duel.phase === "upcoming" ? ` · через ${until.short}` : live ? ` · ещё ${until.short}` : "";
  return (
    <span className={cn("inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold",
      dark ? "bg-white/10 text-hero-foreground" : live ? "bg-go-soft text-go"
        : duel.phase === "offered" ? "bg-wait/15 text-wait" : "bg-muted text-muted-foreground")}>
      <span className={cn("size-1.5 rounded-full", live ? "animate-pulse bg-[#22c55e]" : dark ? "bg-white/50"
        : duel.phase === "offered" ? "bg-wait" : "bg-muted-foreground/60")} />
      {PHASE[duel.phase]}{tail}
    </span>
  );
}

/** The employee's duels: a list, or straight into the only one. */
export function DuelsScreen({ onEvents }: { onEvents: () => void }) {
  const { data, reload, setData } = useLoad(() => api.duels(), []);
  // opened from the bot («Вас вызывают на дуэль», «Дуэль действует») — that very duel
  const [openId, setOpenId] = useState<number | null>(() => linkedDuel());
  const link = useRef(linkedDuel());
  // only while the tab is the open one — kept in the page, it asks nothing
  const paneActive = usePaneActive();
  const running = data?.items.some((d) => d.phase === "live") ?? false;
  useEffect(() => {
    if (!paneActive) return;
    const t = setInterval(reload, running ? 10000 : 20000);
    return () => clearInterval(t);
  }, [reload, paneActive, running]);
  // the duel the link points at may have left the list — it is asked for once more, then opens like the others
  useEffect(() => {
    const id = link.current;
    if (!data || id == null || data.items.some((d) => d.id === id)) return;
    link.current = null;
    api.duel(id)
      .then((r) => setData({ items: [r.duel, ...data.items.filter((d) => d.id !== id)] }))
      .catch(() => { setOpenId(null); toast.error("Дуэль не найдена"); });
  }, [data, setData]);
  if (!data) return <Skeleton className="h-96 rounded-3xl" />;
  const items = data.items;
  const current = items.find((d) => d.id === openId) ?? (items.length === 1 ? items[0] : null);
  if (current) {
    return <DuelView duel={current} onBack={items.length > 1 ? () => setOpenId(null) : undefined}
                     onEvents={onEvents} onChanged={reload} />;
  }
  if (!items.length) {
    return (
      <p className="rounded-3xl bg-card p-6 text-muted-foreground shadow-lift">
        У вас пока нет дуэлей. Когда руководитель вызовет вас на дуэль, она появится здесь — вместе с условием и ставкой.
      </p>
    );
  }
  return (
    <ul className="space-y-3">
      {items.map((d) => {
        const mine = d.my!;
        return (
          <li key={d.id}>
            <button onClick={() => { tapHaptic(); setOpenId(d.id); }}
                    className="press flex w-full items-start gap-4 rounded-3xl bg-card p-5 text-left shadow-lift">
              <span className={cn("grid size-12 shrink-0 place-items-center rounded-2xl",
                OPEN.includes(d.phase) ? "bg-hero text-hero-foreground" : "bg-muted text-muted-foreground")}>
                <Swords className="size-5" />
              </span>
              <span className="min-w-0 flex-1 space-y-1">
                <span className="block font-semibold">{d.title}</span>
                <span className="block text-sm text-muted-foreground">Соперник — {mine.rival_name}</span>
                {d.stake.type !== "none" && <span className="block truncate text-sm">🎯 {d.stake.line}</span>}
                {/* how it ended: who won, a draw, or nobody reached the goal */}
                {d.phase === "finished" && (
                  <span className={cn("block text-sm font-semibold", mine.won ? "text-go" : mine.lost ? "text-muted-foreground" : "")}>
                    {mine.won ? "🏆 Вы победили" : mine.lost ? `Победитель — ${mine.rival_name}`
                      : d.result === "draw" ? "Ничья" : "Без победителя"}
                  </span>
                )}
                {mine.can_answer && <span className="block text-sm font-semibold text-wait">Ждёт вашего ответа</span>}
                {/* the one that waits for this person's answer says so in bold — the pill would repeat it */}
                {!(mine.can_answer && d.phase === "offered") && <PhaseBadge duel={d} />}
              </span>
              {d.photo_url && (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={d.photo_url} alt="" loading="lazy" className="size-14 shrink-0 rounded-2xl bg-muted object-cover" />
              )}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

function DuelView({ duel, onBack, onEvents, onChanged }: {
  duel: Duel; onBack?: () => void; onEvents: () => void; onChanged: () => void;
}) {
  const my = duel.my!;
  const rival = my.rival_name;
  // what the bars are measured against: the goal of a race, or whoever is ahead in «who makes more»
  const goal = duel.format === "first" ? (duel.target ?? 1) : Math.max(my.score, my.rival_score, 1);
  const pct = (n: number) => `${Math.round((Math.min(n, goal) / goal) * 100)}%`;
  const mineAhead = my.score > my.rival_score;
  // a duel that didn't take place has no score to show — only how it ended
  const over = duel.phase === "declined" || duel.phase === "expired" || duel.phase === "cancelled";
  // the score card's heading: «Счёт» while it runs, then how it ended
  const title = duel.phase !== "finished" ? "Счёт"
    : my.won ? "🏆 Вы победили" : my.lost ? `Победитель — ${rival}`
      : duel.result === "draw" ? "Ничья" : "До цели никто не дошёл";
  const { busy: answering, run: answer } = useAction();
  return (
    <div className="space-y-4">
      {onBack && <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={onBack}><ChevronLeft /> Все дуэли</Button>}
      <section className="relative overflow-hidden rounded-3xl bg-hero p-6 text-hero-foreground shadow-lift-strong">
        <span className="absolute -top-16 -right-16 size-56 rounded-full bg-white/5" aria-hidden />
        <span className="absolute -bottom-20 -left-10 size-44 rounded-full bg-white/[0.03]" aria-hidden />
        <div className="relative flex flex-wrap items-center gap-2"><PhaseBadge duel={duel} dark /></div>
        <h1 className="relative mt-3 font-display text-[1.75rem] leading-tight font-semibold break-words">{duel.title}</h1>
        <p className="relative mt-2 text-lg font-semibold text-hero-muted">Соперник — {rival}</p>
        <div className="relative mt-3 flex flex-wrap gap-1.5">
          <span className="inline-flex h-8 items-center gap-1.5 rounded-full bg-white/10 px-3 text-sm font-medium">
            <Swords className="size-3.5" />{duel.rule}
          </span>
        </div>
        <p className="relative mt-3 text-[15px] text-hero-muted">{duel.how_to_win}</p>
        {(duel.phase === "upcoming" || duel.phase === "live") && (
          <div className="relative mt-5">
            <p className="mb-1.5 flex items-center gap-1.5 text-xs text-hero-muted">
              <Timer className="size-3.5" />{duel.phase === "upcoming" ? "до старта" : "до финиша"}
            </p>
            <Clock iso={duel.phase === "upcoming" ? duel.starts_at : duel.ends_at} />
          </div>
        )}
        <div className="relative mt-5 flex items-center gap-4 rounded-2xl bg-white/10 p-3">
          {duel.photo_url ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={duel.photo_url} alt="" className="size-16 shrink-0 rounded-2xl bg-white/10 object-cover" />
          ) : (
            <span aria-hidden className="grid size-16 shrink-0 place-items-center rounded-2xl bg-white/10 text-2xl">🎯</span>
          )}
          <div className="min-w-0">
            <p className="flex items-center gap-1.5 text-xs text-hero-muted"><Target className="size-3.5" /> Ставка</p>
            <p className="text-lg leading-snug font-semibold break-words">{duel.stake.line}</p>
          </div>
        </div>
      </section>

      {/* the challenge: the duel is on only with both «yes» */}
      {my.can_answer && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <p className="text-sm text-muted-foreground">
            Дуэль действует, только если согласятся оба. Ответьте до {moment(duel.accept_until)} — иначе она не состоится.
          </p>
          <div className="flex gap-2">
            <Button className="press h-12 flex-1 rounded-2xl bg-go text-[15px] font-semibold text-white hover:bg-go/90"
                    disabled={!!answering} onClick={async () => {
                      try {
                        const res = await answer("accept", (k) => api.answerDuel(duel.id, true, k), "Вы приняли вызов");
                        if (res) onChanged();
                      } catch { /* toast shown */ }
                    }}>
              {answering ? <LoaderCircle className="animate-spin" /> : <Check />} Принять
            </Button>
            <Button variant="secondary" className="press h-12 flex-1 rounded-2xl text-[15px] font-semibold"
                    disabled={!!answering} onClick={async () => {
                      try {
                        const res = await answer("decline", (k) => api.answerDuel(duel.id, false, k), "Вы отказались — дуэль не состоится");
                        if (res) onChanged();
                      } catch { /* toast shown */ }
                    }}>
              {answering ? <LoaderCircle className="animate-spin" /> : <X />} Отказаться
            </Button>
          </div>
        </section>
      )}
      {duel.phase === "offered" && !my.can_answer && (
        <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">
          Вы приняли вызов. {my.rival_accepted ? "" : `Ждём ответа: ${rival}.`}
        </p>
      )}

      {/* the score: two bars, mine from the left, the rival's from the right; an offer has no score yet */}
      {duel.phase !== "offered" && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          {!over && (
            <>
              <h2 className={cn("font-semibold", my.won && "text-go")}>{title}</h2>
              <div className="grid grid-cols-2 gap-2">
                <div className="min-w-0 rounded-2xl bg-muted px-3 py-3">
                  <p className="text-xs text-muted-foreground">Вы</p>
                  <p className={cn("mt-1 font-display text-2xl font-semibold tabular", mineAhead && "text-go")}>
                    {my.score} <span className="text-sm font-normal text-muted-foreground">шт.</span>
                  </p>
                </div>
                <div className="min-w-0 rounded-2xl bg-muted px-3 py-3 text-right">
                  <p className="truncate text-xs text-muted-foreground">{rival}</p>
                  <p className={cn("mt-1 font-display text-2xl font-semibold tabular", my.rival_score > my.score && "text-go")}>
                    {my.rival_score} <span className="text-sm font-normal text-muted-foreground">шт.</span>
                  </p>
                </div>
              </div>
              {(duel.phase === "live" || duel.phase === "review" || duel.phase === "finished") && (
                <div className="flex h-3 gap-1" aria-hidden>
                  <div className="relative h-3 flex-1 overflow-hidden rounded-full bg-muted">
                    <span className={cn("bar-draw absolute inset-y-0 left-0 rounded-full", my.won ? "bg-go" : "bg-primary")}
                          style={{ width: pct(my.score) }} />
                  </div>
                  <div className="relative h-3 flex-1 overflow-hidden rounded-full bg-muted">
                    <span className="bar-draw absolute inset-y-0 right-0 rounded-full bg-foreground/30" style={{ width: pct(my.rival_score) }} />
                  </div>
                </div>
              )}
              {my.pending && <p className="text-sm text-wait">Ваш результат на проверке — пока не проверят, новый не отправить</p>}
              {duel.phase === "finished" && duel.stake_outcome && duel.stake.type !== "none" && (
                <p className={cn("rounded-2xl px-4 py-3 text-sm", duel.stake_outcome.startsWith("Ставка не") ? "bg-wait/10" : "bg-muted/60")}>
                  {duel.stake_outcome}
                </p>
              )}
            </>
          )}
          {duel.phase === "cancelled" && (
            <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">Дуэль отменили{duel.reason ? `: ${duel.reason}` : ""}.</p>
          )}
          {duel.phase === "expired" && (
            <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">Ответа не было до срока — дуэль не состоялась.</p>
          )}
          {duel.phase === "declined" && (
            <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">
              {my.rival_refused ? "Отказ соперника — дуэль не состоялась." : "Вы отказались от дуэли."}
            </p>
          )}
          {my.can_submit && <EntryForm duel={duel} onDone={onChanged} />}
          {!my.can_submit && my.not_working && duel.phase === "live" && (
            <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">
              Результаты дуэли сдаются со статусом «Работаю». Включите его в профиле.
            </p>
          )}
          {duel.phase === "live" && duel.source === "event" && (
            <Button variant="secondary" className="press h-11 w-full rounded-2xl" onClick={onEvents}>Открыть событие</Button>
          )}
        </section>
      )}

      {duel.description_html && (
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h2 className="mb-2 font-semibold">Условия</h2>
          <div className="tg-rich text-[15px] leading-relaxed break-words whitespace-pre-wrap"
               dangerouslySetInnerHTML={{ __html: displayHtml(duel.description_html) }} />
        </section>
      )}

      {duel.entries.length > 0 && (
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h2 className="mb-1 font-semibold">Мои результаты</h2>
          <ul className="divide-y">
            {duel.entries.slice().reverse().map((e) => (
              <li key={e.id} className="flex items-center gap-3 py-2.5">
                <PhotoThumb src={e.photo_url} className="size-12 rounded-xl" />
                <div className="min-w-0 flex-1">
                  <p className="font-semibold tabular">{e.value} шт.</p>
                  <p className={cn("text-xs", e.status === "confirmed" ? "text-go" : e.status === "rejected" ? "text-cancel" : "text-wait")}>
                    {e.status === "confirmed" ? "✅ Засчитано" : e.status === "rejected" ? `❌ Отклонено${e.reason ? `: ${e.reason}` : ""}` : "⏳ На проверке"}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function EntryForm({ duel, onDone }: { duel: Duel; onDone: () => void }) {
  const toTarget = duel.format === "first";
  const [value, setValue] = useState("");
  const [photo, setPhoto] = useState<Blob | null>(null);
  const { busy, run } = useAction();
  const n = Number(value);
  return (
    <div className="space-y-3 rounded-2xl bg-muted/60 p-4">
      <p className="font-semibold">{toTarget ? "Дошли до цели? Сдайте результат" : "Сдать результат"}</p>
      <input inputMode="numeric" aria-label="Сколько штук" placeholder={toTarget ? `Сколько штук — цель ${duel.target}` : "Сколько штук"}
             value={value} onChange={(e) => setValue(e.target.value.replace(/\D/g, "").slice(0, 7))}
             className="h-12 w-full rounded-2xl border-0 bg-card px-4 font-display text-xl font-semibold tabular outline-none placeholder:font-sans placeholder:text-[15px] placeholder:font-normal focus:ring-2 focus:ring-ring/25" />
      <PhotoPicker value={photo} onChange={setPhoto} />
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold"
              disabled={!!busy || !n || !photo || (toTarget && n < (duel.target ?? 1))}
              onClick={async () => {
                try {
                  const res = await run("entry", (k) => api.submitDuelEntry(duel.id, n, photo!, k), "Результат отправлен на проверку");
                  if (res) { setValue(""); setPhoto(null); onDone(); }
                } catch {
                  /* toast shown */
                }
              }}>
        {busy && <LoaderCircle className="animate-spin" />} Сдать результат
      </Button>
    </div>
  );
}
