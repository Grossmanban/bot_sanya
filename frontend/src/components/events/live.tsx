"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { ChevronLeft, Crown, Disc3, Flag, LoaderCircle, ScrollText, Target, Timer, TrendingUp, Trophy, Users, XCircle } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type EventSummary, type LiveEvent } from "@/lib/api";
import { plural } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { linkedDuel, linkedEvent, linkedPoll } from "@/lib/link";
import { usePaneActive } from "@/lib/panes";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { duration, Leaderboard, paceText } from "./board";
import { PrizeThumb, prizeText } from "../lifecycle";
import { PhotoPicker } from "../report/photo";
import { ArchiveList } from "../archive";
import { displayHtml } from "../admin/rich-editor";

// 10.12: the wheel of fortune — its own piece, loaded when a wheel event is first opened
const RafflePanel = dynamic(() => import("./raffle").then((m) => m.RafflePanel), { loading: () => <Skeleton className="h-96 rounded-3xl" /> });
// 10.12: «Дуэли» — the second half of the tab, loaded when the person switches to it
const DuelsScreen = dynamic(() => import("./duels").then((m) => m.DuelsScreen), { loading: () => <Skeleton className="h-96 rounded-3xl" /> });
// 11.12: «Опросы» — the third half of the tab, loaded when the person switches to it (or a bot button opens one)
const PollsScreen = dynamic(() => import("./polls").then((m) => m.PollsScreen), { loading: () => <Skeleton className="h-96 rounded-3xl" /> });

/** Countdown to a moment, ticking every second. */
export function useCountdown(iso: string) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  const left = Math.max(0, Date.parse(iso) - now);
  const h = Math.floor(left / 3_600_000);
  const m = Math.floor((left % 3_600_000) / 60_000);
  const s = Math.floor((left % 60_000) / 1000);
  const d = Math.floor(h / 24);
  const hms = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return {
    left, days: d, hours: h % 24,
    text: d > 0 ? `${d} д ${h % 24} ч` : hms,
    /** for a badge: «2 д 5 ч», «3 ч 12 мин», «12 мин» */
    short: d > 0 ? `${d} д ${h % 24} ч` : h > 0 ? `${h} ч ${m} мин` : m > 0 ? `${m} мин` : `${s} с`,
  };
}

const PHASE: Record<LiveEvent["phase"], string> = {
  upcoming: "скоро",
  live: "идёт",
  review: "проверка последних заявок",
  finished: "завершено",
  cancelled: "отменено",
};

/** The event's kind as an icon and a short name. */
function ModeIcon({ mode, className }: { mode: LiveEvent["mode"]; className?: string }) {
  if (mode === "first_to_reach") return <Flag className={className} />;
  return mode === "raffle" ? <Disc3 className={className} /> : <TrendingUp className={className} />;
}

/** The phase as a pill: a pulsing dot while it runs, the time left next to it. */
function PhaseBadge({ event, dark }: { event: LiveEvent; dark?: boolean }) {
  const until = useCountdown(event.phase === "upcoming" ? event.starts_at : event.ends_at);
  const live = event.phase === "live";
  const tail = event.phase === "upcoming" ? ` · через ${until.short}` : live ? ` · ещё ${until.short}` : "";
  return (
    <span className={cn("inline-flex h-7 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold",
      dark ? "bg-white/10 text-hero-foreground" : live ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
      <span className={cn("size-1.5 rounded-full", live ? "animate-pulse bg-[#22c55e]" : dark ? "bg-white/50" : "bg-muted-foreground/60")} />
      {PHASE[event.phase]}{tail}
    </span>
  );
}

/** The employee's events: a list, or straight into the only one. Polls the board every 5 s. 10.12: the tab has
 * a second half — «Дуэли» — behind the switch on top. */
export function EventsScreen({ onBack }: { onBack?: () => void }) {
  const { data, reload, setData } = useLoad(() => api.events(), []);
  // 10.12: opened from the bot («Смотреть розыгрыш», «Колесо удачи выбрало вас») — that very event
  const [openId, setOpenId] = useState<number | null>(() => linkedEvent());
  const link = useRef(linkedEvent());
  const [archive, setArchive] = useState(false);
  // 10.12: events or duels; a bot link to a duel opens the duels at once. 11.12: a poll link opens «Опросы»
  const [part, setPart] = useState<"events" | "duels" | "polls">(() =>
    linkedPoll() != null ? "polls" : linkedDuel() != null ? "duels" : "events");
  // 10.12: only while the tab is the open one — kept in the page, it asks nothing
  const active = usePaneActive();
  // the event the link points at may have left the feed for «Архив» — it is asked for once more, then opens like the others
  useEffect(() => {
    const id = link.current;
    if (!data || id == null || data.items.some((e) => e.id === id)) return;
    link.current = null;
    api.event(id)
      .then((r) => setData({ items: [r.event, ...data.items.filter((e) => e.id !== id)] }))
      .catch(() => { setOpenId(null); toast.error("Событие не найдено"); });
  }, [data, setData]);
  // the wheel asks for fresh answers every second while the people are called up and while it turns
  const turning = data?.items.some((e) => e.raffle && (e.raffle.state === "invited" || e.raffle.state === "spinning")) ?? false;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, turning ? 1000 : 5000);
    return () => clearInterval(t);
  }, [reload, active, turning]);
  const halves = (
    <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1" role="tablist" aria-label="События, дуэли и опросы">
      {(["events", "duels", "polls"] as const).map((p) => (
        <button key={p} role="tab" aria-selected={part === p} onClick={() => { tapHaptic(); setPart(p); }}
                className={cn("press h-10 rounded-xl text-sm font-semibold", part === p ? "bg-card shadow-lift" : "text-muted-foreground")}>
          {p === "events" ? "События" : p === "duels" ? "Дуэли" : "Опросы"}
        </button>
      ))}
    </div>
  );
  // 25.12 (решение владельца 6): the screen has no tab of its own in the bottom bar — when it is opened from «График»,
  // the title and the way back stand above the switcher
  const back = onBack && (
    <div className="flex items-center gap-2">
      <button type="button" onClick={onBack} aria-label="Назад в график"
              className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted"><ChevronLeft className="size-5" /></button>
      <h1 className="font-display text-xl font-semibold">События</h1>
    </div>
  );
  if (part === "duels") {
    return <div className="mx-auto max-w-2xl space-y-4">{back}{halves}<DuelsScreen onEvents={() => setPart("events")} /></div>;
  }
  if (part === "polls") {
    return <div className="mx-auto max-w-2xl space-y-4">{back}{halves}<PollsScreen /></div>;
  }
  if (archive) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        {back}
        {halves}
        <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={() => setArchive(false)}><ChevronLeft /> События</Button>
        <ArchiveList />
      </div>
    );
  }
  if (!data) return <div className="mx-auto max-w-2xl space-y-4">{back}{halves}<Skeleton className="h-96 rounded-3xl" /></div>;
  const items = data.items;
  const current = items.find((e) => e.id === openId) ?? (items.length === 1 ? items[0] : null);
  const toArchive = (
    <button onClick={() => { tapHaptic(); setArchive(true); }} className="press mx-auto flex min-h-9 items-center text-sm font-medium text-muted-foreground underline-offset-4 hover:underline">
      Архив прошедших событий и целей
    </button>
  );
  if (current) {
    return (
      <div className="space-y-4">
        {back}
        {halves}
        <div className="space-y-6">
          <EventView event={current} onBack={items.length > 1 ? () => setOpenId(null) : undefined} onChanged={reload} />
          {toArchive}
        </div>
      </div>
    );
  }
  if (!items.length) {
    return (
      <div className="mx-auto max-w-2xl space-y-4">
        {back}
        {halves}
        <p className="rounded-3xl bg-card p-6 text-muted-foreground shadow-lift">Сейчас событий нет.</p>
        {toArchive}
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      {back}
      {halves}
      <ul className="space-y-3">
        {items.map((e) => (
          <li key={e.id}>
            <button onClick={() => { tapHaptic(); setOpenId(e.id); }}
                    className="press flex w-full items-start gap-4 rounded-3xl bg-card p-5 text-left shadow-lift">
              <span className={cn("grid size-12 shrink-0 place-items-center rounded-2xl",
                e.phase === "live" ? "bg-hero text-hero-foreground" : "bg-muted text-muted-foreground")}>
                <ModeIcon mode={e.mode} className="size-5" />
              </span>
              <span className="min-w-0 flex-1 space-y-1">
                <span className="block font-semibold">{e.title}</span>
                <span className="block text-sm text-muted-foreground">{e.rule}</span>
                {prizeText(e) && <span className="flex items-center gap-1.5 text-sm"><Trophy className="size-4 shrink-0 text-wait" /><span className="line-clamp-2">{prizeText(e)}</span></span>}
                {/* 10.12: how it ended — how many took part and who won */}
                {e.summary && e.phase === "finished" && (
                  <span className="block text-sm text-muted-foreground">
                    Участвовало {e.summary.took_part} из {e.summary.participants}
                    {e.mode === "raffle" && e.raffle?.winner ? ` · победитель: ${e.raffle.winner.short_name}` : ""}
                  </span>
                )}
                <PhaseBadge event={e} />
              </span>
              {e.prize_photo_url && <PrizeThumb url={e.prize_photo_url} kind={e.prize_media_kind} className="size-14" />}
            </button>
          </li>
        ))}
      </ul>
      {toArchive}
    </div>
  );
}

/** HH:MM:SS as three tiles; days when it's far. The duels' hero (./duels) shows the same clock. */
export function Clock({ iso, stopped }: { iso: string; stopped?: boolean }) {
  const c = useCountdown(iso);
  if (!stopped && c.days > 0) {
    return <p className="font-display text-3xl font-semibold tabular">{c.days} {plural(c.days, "день", "дня", "дней")} {c.hours} ч</p>;
  }
  const parts = stopped ? ["00", "00", "00"] : c.text.split(":");
  return (
    <div className="flex items-start gap-1.5">
      {parts.map((p, i) => (
        <div key={i} className="flex items-start gap-1.5">
          {i > 0 && <span className="pt-1.5 font-display text-2xl font-semibold text-hero-muted">:</span>}
          <span className="grid min-w-14 place-items-center rounded-2xl bg-white/10 px-2 py-1.5">
            <span className="font-display text-3xl leading-none font-semibold tabular">{p}</span>
            <span className="mt-1 text-[10px] tracking-wide text-hero-muted uppercase">{["час", "мин", "сек"][i]}</span>
          </span>
        </div>
      ))}
    </div>
  );
}

/** 10.12: after the finish — how many took part, the best pace, the fastest to the goal. */
function Summary({ summary, raffle }: { summary: EventSummary; raffle: boolean }) {
  const tile = "min-w-0 rounded-2xl bg-card px-3 py-3";
  const label = "text-xs text-muted-foreground";
  return (
    <div className="mb-4 grid gap-2 rounded-2xl bg-muted/50 p-2 sm:grid-cols-3">
      <div className={tile}>
        <p className={label}>Участвовало</p>
        <p className="mt-1 font-display text-2xl font-semibold tabular">
          {summary.took_part} <span className="text-sm font-normal text-muted-foreground">из {summary.participants}</span>
        </p>
      </div>
      {summary.best_pace && (
        <div className={tile}>
          <p className={label}>Лучший темп · {summary.best_pace.short_name}</p>
          <p className="mt-1 font-display text-2xl font-semibold tabular">{paceText(summary.best_pace.pace)}</p>
        </div>
      )}
      {summary.fastest && (
        <div className={tile}>
          <p className={label}>{raffle ? "Быстрее всех до порога" : "Быстрее всех до цели"} · {summary.fastest.short_name}</p>
          <p className="mt-1 font-display text-2xl font-semibold tabular">за {duration(summary.fastest.minutes)}</p>
        </div>
      )}
    </div>
  );
}

function EventView({ event, onBack, onChanged }: { event: LiveEvent; onBack?: () => void; onChanged: () => void }) {
  const leader = event.leaderboard[0]?.score ?? 0;
  const raffle = event.mode === "raffle";
  const goal = event.mode === "accumulative" ? Math.max(leader, 1) : event.target ?? 1;
  const pct = Math.min(100, Math.round((event.my.score / goal) * 100));
  const lastRejected = event.my.entries.find((e) => e.status === "rejected");
  const prize = prizeText(event);
  const showRejected = lastRejected && !event.my.pending && event.my.entries[0]?.status === "rejected";
  const chip = "inline-flex h-8 items-center gap-1.5 rounded-full bg-white/10 px-3 text-sm font-medium";
  const running = event.phase === "live" || event.phase === "review";
  const title = event.my.winner ? (raffle ? "🎡 Вы победитель розыгрыша" : "👑 Вы победитель")
    : raffle && event.my.in_raffle ? "🎡 Вы в колесе" : "Мой результат";
  return (
    <div className="mx-auto max-w-2xl space-y-4 lg:grid lg:max-w-6xl lg:grid-cols-[minmax(0,1fr)_24rem] lg:items-start lg:gap-6 lg:space-y-0">
      <div className="space-y-4">
        {onBack && <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={onBack}><ChevronLeft /> Все события</Button>}
        <section className="relative overflow-hidden rounded-3xl bg-hero p-6 text-hero-foreground shadow-lift-strong">
          <span className="absolute -top-16 -right-16 size-56 rounded-full bg-white/5" aria-hidden />
          <span className="absolute -bottom-20 -left-10 size-44 rounded-full bg-white/[0.03]" aria-hidden />
          <div className="relative flex flex-wrap items-center gap-2">
            <PhaseBadge event={event} dark />
            {event.network && <span className="text-xs text-hero-muted">сеть «{event.network}»</span>}
          </div>
          <h1 className="relative mt-3 font-display text-[1.75rem] leading-tight font-semibold break-words">{event.title}</h1>
          {/* the conditions as chips: the kind with its target, winners, attempts */}
          <div className="relative mt-3 flex flex-wrap gap-1.5">
            <span className={chip}>
              <ModeIcon mode={event.mode} className="size-3.5" />
              {event.mode === "first_to_reach" ? `Гонка до ${event.target} шт.`
                : raffle ? `Колесо удачи · порог ${event.target} шт.` : "Кто больше сделает"}
            </span>
            {!raffle && <span className={chip}><Crown className="size-3.5" />{event.max_winners} {plural(event.max_winners, "победитель", "победителя", "победителей")}</span>}
            <span className={chip}><Target className="size-3.5" />{event.max_attempts} {plural(event.max_attempts, "попытка", "попытки", "попыток")}</span>
            {event.audience?.kind === "people" && (
              <span className={chip}><Users className="size-3.5" />для {event.audience.count} {plural(event.audience.count, "человека", "человек", "человек")}</span>
            )}
          </div>
          <p className="relative mt-3 text-[15px] text-hero-muted">{event.how_to_win}</p>

          <div className="relative mt-5">
            <p className="mb-1.5 flex items-center gap-1.5 text-xs text-hero-muted"><Timer className="size-3.5" />
              {event.phase === "upcoming" ? "до старта" : event.phase === "live" ? "до финиша" : "время вышло"}</p>
            <Clock iso={event.phase === "upcoming" ? event.starts_at : event.ends_at} stopped={event.phase !== "upcoming" && event.phase !== "live"} />
          </div>

          {(prize || event.prize_photo_url) && (
            <div className="relative mt-5 flex items-center gap-4 rounded-2xl bg-white/10 p-3">
              {/* ТЗ №20: the prize photo or video opens full screen; 🎁 when there is none */}
              <PrizeThumb url={event.prize_photo_url} kind={event.prize_media_kind} className="size-16 bg-white/10" />
              <div className="min-w-0">
                <p className="flex items-center gap-1.5 text-xs text-hero-muted"><Trophy className="size-3.5" /> Приз</p>
                <p className="text-lg leading-snug font-semibold break-words">{prize || "Сюрприз"}</p>
              </div>
            </div>
          )}
        </section>

        {/* 10.12: the wheel of fortune — the wheel, the turn and the winner */}
        {raffle && event.raffle && <RafflePanel event={event} />}

        {event.description_html && (
          <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
            <h2 className="mb-2 flex items-center gap-2 font-semibold"><ScrollText className="size-4" /> Правила</h2>
            <div className="tg-rich text-[15px] leading-relaxed break-words whitespace-pre-wrap"
                 dangerouslySetInnerHTML={{ __html: displayHtml(event.description_html) }} />
          </section>
        )}

        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <div className="flex items-baseline justify-between gap-3">
            <h2 className="min-w-0 font-semibold">{title}</h2>
            <span className="shrink-0 text-sm text-muted-foreground">попыток: {event.my.attempts_left} из {event.max_attempts}</span>
          </div>
          <div className="relative h-3 overflow-hidden rounded-full bg-muted">
            <span className={cn("bar-draw absolute inset-y-0 left-0 rounded-full", event.my.winner ? "bg-go" : "bg-primary")} style={{ width: `${pct}%` }} />
          </div>
          <p className="text-sm tabular">
            <b>{event.my.score} шт.</b>
            {event.mode === "first_to_reach" ? ` из ${event.target}` : raffle ? ` из ${event.target} до колеса` : leader ? ` · у лидера ${leader}` : ""}
            {event.my.pending && <span className="text-wait"> · заявка на проверке</span>}
          </p>
          {/* 10.12: how long the person has been in the event and the pace of their result */}
          {event.my.participating && (running || event.phase === "finished") && (
            <p className="text-sm text-muted-foreground tabular">
              Вы в событии {duration(event.my.elapsed_min ?? 0)}
              {event.my.pace != null ? ` · ${paceText(event.my.pace)}` : event.my.has_result ? "" : " · результата ещё нет"}
            </p>
          )}
          {showRejected && (
            <div className="row-in flex items-start gap-3 rounded-2xl bg-cancel-soft p-4 text-sm">
              <XCircle className="mt-0.5 size-5 shrink-0 text-cancel" />
              <div>
                <p className="font-semibold text-cancel">
                  {lastRejected!.annulled ? `Результат отменён (${lastRejected!.value} шт.)` : `Заявка отклонена (попытка ${lastRejected!.attempt})`}
                </p>
                <p className="mt-0.5">{lastRejected!.reason}</p>
                <p className="mt-1 text-muted-foreground">
                  {lastRejected!.annulled && event.my.can_submit ? "Попытка не сгорела — можно отправить заявку снова."
                    : event.my.attempts_left ? `Исправьте и отправьте снова — осталось ${event.my.attempts_left}.` : "Попытки закончились, участие закрыто."}
                </p>
              </div>
            </div>
          )}
          {event.my.can_submit && <EntryForm event={event} onDone={onChanged} />}
          {!event.my.can_submit && event.my.not_working && event.phase === "live" && (
            <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">
              Заявки в событии — только со статусом «Работаю». Включите его в профиле.
            </p>
          )}
        </section>
      </div>

      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6 lg:sticky lg:top-10">
        <h2 className="mb-3 flex items-center gap-2 font-semibold">
          <Trophy className="size-4" /> {raffle ? "Участники" : "Рейтинг"}
          {event.participants != null && <span className="ml-auto text-sm font-normal text-muted-foreground">участников: {event.participants}</span>}
        </h2>
        {event.summary && event.phase === "finished" && <Summary summary={event.summary} raffle={raffle} />}
        {event.leaderboard.length ? <Leaderboard event={event} /> : <p className="text-sm text-muted-foreground">Пока никто не отправил результат.</p>}
        {event.mode === "accumulative" && <p className="mt-3 text-xs text-muted-foreground">Светлая часть — заявки на проверке; призы — по подтверждённым.</p>}
      </section>
    </div>
  );
}

function EntryForm({ event, onDone }: { event: LiveEvent; onDone: () => void }) {
  const toTarget = event.mode !== "accumulative";
  const [value, setValue] = useState(toTarget ? String(event.target ?? "") : "");
  const [photo, setPhoto] = useState<Blob | null>(null);
  const { busy, run } = useAction();
  const n = Number(value);
  return (
    <div className="space-y-3 rounded-2xl bg-muted/60 p-4">
      <p className="font-semibold">
        {event.mode === "first_to_reach" ? "Дошли до цели? Отправьте результат"
          : event.mode === "raffle" ? "Дошли до порога? Отправьте результат — и вы в колесе" : "Добавить результат"}
      </p>
      <input inputMode="numeric" aria-label="Сколько штук" placeholder="Сколько штук" value={value}
             onChange={(e) => setValue(e.target.value.replace(/\D/g, "").slice(0, 7))}
             className="h-12 w-full rounded-2xl border-0 bg-card px-4 font-display text-xl font-semibold tabular outline-none placeholder:font-sans placeholder:text-[15px] placeholder:font-normal focus:ring-2 focus:ring-ring/25" />
      <PhotoPicker value={photo} onChange={setPhoto} />
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !n || !photo || (toTarget && n < (event.target ?? 1))}
              onClick={async () => {
                try {
                  const res = await run("entry", (k) => api.submitEntry(event.id, n, photo!, k), "Заявка отправлена на проверку");
                  if (res) { setPhoto(null); onDone(); }
                } catch {
                  /* toast shown */
                }
              }}>
        {busy && <LoaderCircle className="animate-spin" />} Отправить
      </Button>
    </div>
  );
}
