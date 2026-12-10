"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Check, Copy, LoaderCircle, Plus, RotateCcw, Undo2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, PRODUCT_TITLES, type EventChanges, type LiveEvent, type PendingEntry, type Product, type User } from "@/lib/api";
import { useCan, useManageableProducts } from "@/lib/caps";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { usePaneActive } from "@/lib/panes";
import { linkedEntry } from "@/lib/link";
import { cn } from "@/lib/utils";
import {
  ANNUL_PRESETS, DeleteButton, EditButton, NotifyDialog, PrizeFields, PrizeThumb, ReasonInput, VisibilityButton,
  prizeMediaValue, prizeState, prizeText, prizeTouched,
} from "../lifecycle";
import { RichEditor, type RichEditorHandle } from "../admin/rich-editor";
import { PhotoThumb } from "../report/photo";
import { PeopleChecklist } from "../people-checklist";
import { duration, Leaderboard, paceText, RULE } from "./board";

// 10.12: the wheel of fortune — its own piece, loaded when a wheel event comes up
const RafflePanel = dynamic(() => import("./raffle").then((m) => m.RafflePanel), { loading: () => <Skeleton className="h-96 rounded-3xl" /> });

const field = "h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

/** Live events (ТЗ 8.2): create, review entries (👑 / reason), watch the board. Polls while open.
 * 10.12: the third kind — «Колесо удачи»; for whom the event is; «Повторить событие». */
export function EventsAdmin({ me }: { me: User }) {
  const everyone = useCan("all_people");
  const { data, reload } = useLoad(() => api.admin.events(), []);
  // opened from the bot's «🏁 Проверить в приложении»: that entry is highlighted
  const [linked] = useState(() => linkedEntry("events"));
  // 10.12: «Повторить событие» — a new one, filled in from the old (the counter makes a second tap on the same card count)
  const [preset, setPreset] = useState<{ event: LiveEvent; n: number } | null>(null);
  // 10.12: only while the section is the open screen — kept in the page, it asks nothing
  const active = usePaneActive();
  // the wheel asks for fresh answers every second while the people are called up and while it turns
  const turning = data?.items.some((e) => e.raffle && (e.raffle.state === "invited" || e.raffle.state === "spinning")) ?? false;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, turning ? 1000 : 7000);
    return () => clearInterval(t);
  }, [reload, active, turning]);

  return (
    <div className="space-y-4">
      <CreateEvent everyone={everyone} myNetwork={me.network_id} myId={me.id} types={data?.prize_types ?? []} preset={preset}
                   onDone={() => { setPreset(null); reload(); }} />
      {!data ? <Skeleton className="h-40 rounded-3xl" /> : (
        <>
          {data.pending.length > 0 && (
            <section className="overflow-hidden rounded-3xl bg-card shadow-lift ring-1 ring-wait/30">
              <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">Заявки на проверку <span className="text-muted-foreground">{data.pending.length}</span></h2>
              <ul className="divide-y">{data.pending.map((p) => <EntryRow key={p.id} entry={p} linked={p.id === linked} onDone={reload} />)}</ul>
            </section>
          )}
          {data.items.length === 0 ? (
            <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">Событий пока не было.</p>
          ) : data.items.map((e) => (
            <EventCard key={e.id} event={e} types={data.prize_types} days={data.hide_after_days} onDone={reload}
                       onRepeat={() => setPreset((p) => ({ event: e, n: (p?.n ?? 0) + 1 }))} />
          ))}
        </>
      )}
    </div>
  );
}

function EntryRow({ entry, linked, onDone }: { entry: PendingEntry; linked: boolean; onDone: () => void }) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const row = useRef<HTMLLIElement>(null);
  useEffect(() => {
    if (linked) row.current?.scrollIntoView({ block: "center" });
  }, [linked]);
  const decide = async (approve: boolean) => {
    try {
      await run(approve ? "ok" : "no", (k) => api.admin.reviewEntry(entry.id, approve, approve ? null : reason.trim(), k),
        approve ? (entry.mode === "first_to_reach" ? "👑 Победитель подтверждён" : entry.mode === "raffle" ? "Участник в колесе" : "Засчитано") : "Отклонено");
    } catch {
      /* toast shown — e.g. «Уже решено: ✅ Подтверждено — кто»; the list is refreshed either way */
    }
    onDone();
  };
  return (
    <li ref={row} className={cn("space-y-3 px-5 py-4 md:px-6", linked && "bg-wait/10")}>
      <div className="flex items-start gap-3">
        <PhotoThumb src={entry.photo_url} className="size-16" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold">{entry.name}</p>
          <p className="text-sm text-muted-foreground">{entry.event} · попытка {entry.attempt}</p>
          {/* 10.12: how long after the start the result came, and the pace */}
          {entry.pace != null && (
            <p className="text-xs text-muted-foreground tabular">
              за {duration(entry.elapsed_min ?? 0)} · {paceText(entry.pace)}
            </p>
          )}
        </div>
        <span className="font-display text-xl font-semibold tabular">{entry.value}</span>
      </div>
      {rejecting && (
        <input autoFocus className={field} placeholder="Причина — участник её увидит" value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))} />
      )}
      <div className="flex gap-2">
        <Button className="press h-10 flex-1 rounded-xl bg-go font-semibold text-white hover:bg-go/90" disabled={!!busy} onClick={() => decide(true)}>
          {busy === "ok" ? <LoaderCircle className="animate-spin" /> : <Check />} Подтвердить
        </Button>
        <Button variant="secondary" className="press h-10 flex-1 rounded-xl font-semibold" disabled={!!busy || (rejecting && !reason.trim())}
                onClick={() => (rejecting ? decide(false) : setRejecting(true))}>
          {busy === "no" ? <LoaderCircle className="animate-spin" /> : <X />} Отклонить
        </Button>
      </div>
    </li>
  );
}

const FEED: Record<string, string> = { hidden: "скрыто из ленты", shown: "закреплено в ленте" };

function feedNote(e: LiveEvent, days: number) {
  if (e.visibility !== "auto") return FEED[e.visibility];
  if (e.in_feed === false) return "в архиве";
  return e.status === "active" ? null : `уйдёт в архив через ${days} дн. после финиша`;
}

function EventCard({ event, types, days, onDone, onRepeat }: {
  event: LiveEvent; types: string[]; days: number; onDone: () => void; onRepeat: () => void;
}) {
  const { busy, run } = useAction();
  const [editing, setEditing] = useState<"edit" | "restart" | null>(null);
  const names = new Map(event.leaderboard.map((r) => [r.user_id, r.name]));
  const note = feedNote(event, days);
  const prize = prizeText(event);
  const raffle = event.mode === "raffle";
  const spun = (event.raffle?.spins ?? 0) > 0;
  return (
    <section className={cn("row-in space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6", event.visibility === "hidden" && "opacity-80")}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-display text-lg font-semibold">{event.title}</h3>
          <p className="text-sm text-muted-foreground">
            {RULE(event)}{event.network ? ` · ${event.network}` : ""} · до {event.ends_at.slice(11, 16)} {event.ends_at.slice(8, 10)}.{event.ends_at.slice(5, 7)}
          </p>
          {/* 10.12: an event for chosen people — who exactly */}
          {event.audience_people && event.audience_people.length > 0 && (
            <p className="mt-1 text-sm text-muted-foreground">Для: {event.audience_people.map((p) => p.name).join(", ")}</p>
          )}
          <p className={cn("mt-1 text-xs font-semibold", event.phase === "live" ? "text-go" : "text-muted-foreground")}>
            {{ upcoming: "скоро старт", live: "идёт", review: "проверка последних заявок", finished: "завершено", cancelled: "отменено" }[event.phase]}
            {prize ? ` · приз: ${prize}` : ""}
            {note && <span className="text-wait"> · {note}</span>}
          </p>
        </div>
        <PrizeThumb url={event.prize_photo_url} kind={event.prize_media_kind} className="size-14" />
      </div>
      {event.can_manage && (
        <div className="-mx-2 flex flex-wrap items-center gap-0.5">
          {event.status !== "cancelled" && <EditButton onClick={() => setEditing(editing ? null : "edit")} />}
          <VisibilityButton item={event} noun="событие" onToggle={async (hidden, k) => { await api.admin.eventVisibility(event.id, hidden, k); onDone(); }} />
          <DeleteButton noun="событие" onDelete={async (k) => { await api.admin.deleteEvent(event.id, k); onDone(); }} />
          <span className="flex-1" />
          {event.status === "finished" && !spun && (
            <Button variant="ghost" size="sm" className="h-8 rounded-lg text-muted-foreground" onClick={() => setEditing("restart")}>
              <RotateCcw /> Перезапустить
            </Button>
          )}
          {(event.status === "finished" || event.status === "cancelled") && (
            <Button variant="ghost" size="sm" className="h-8 rounded-lg text-muted-foreground" onClick={onRepeat}>
              <Copy /> Повторить
            </Button>
          )}
          {event.status === "active" && (
            <Button variant="ghost" size="sm" className="h-8 shrink-0 rounded-lg text-muted-foreground" disabled={!!busy}
                    onClick={async () => { try { await run("cancel", (k) => api.admin.cancelEvent(event.id, k), "Событие отменено"); onDone(); } catch { /* toast */ } }}>
              Отменить
            </Button>
          )}
        </div>
      )}
      {editing && (
        <div className="row-in rounded-2xl bg-muted/50 p-4">
          {editing === "restart" && (
            <p className="mb-3 text-sm text-muted-foreground">
              Поставьте новый финиш позже текущего времени — событие снова примет заявки, результаты сохранятся.
              {event.mode === "first_to_reach" && event.winners_count >= event.max_winners ? " Все победители уже есть — увеличьте их число." : ""}
            </p>
          )}
          <EventForm initial={event} types={types} everyone={false} myNetwork={null} myId={0}
                     onDone={() => { setEditing(null); onDone(); }} onCancel={() => setEditing(null)} />
        </div>
      )}
      {/* 10.12: the wheel — the call, the turn, the winner and the bonus */}
      {raffle && event.raffle && <RafflePanel event={event} onChanged={onDone} />}
      {event.leaderboard.length > 0 ? <Leaderboard event={event} /> : <p className="text-sm text-muted-foreground">Заявок пока нет.</p>}
      {event.can_manage && (event.entries?.length ?? 0) > 0 && (
        <details className="group rounded-2xl bg-muted/40 px-4 py-3">
          <summary className="cursor-pointer text-sm font-medium">Подтверждённые результаты <span className="text-muted-foreground">{event.entries!.length}</span></summary>
          <ul className="mt-2 divide-y">
            {event.entries!.map((x) => <ConfirmedEntry key={x.id} id={x.id} name={names.get(x.user_id) ?? "Участник"} value={x.value} onDone={onDone} />)}
          </ul>
        </details>
      )}
    </section>
  );
}

/** ТЗ №20: take a confirmed result back — conditions changed or the work was dishonest. */
function ConfirmedEntry({ id, name, value, onDone }: { id: number; name: string; value: number; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  return (
    <li className="space-y-2 py-2.5">
      <div className="flex items-center gap-3 text-sm">
        <span className="min-w-0 flex-1 truncate">{name}</span>
        <span className="font-semibold tabular">{value} шт.</span>
        <Button variant="ghost" size="sm" className="h-8 rounded-lg text-muted-foreground" onClick={() => setOpen((v) => !v)}>
          <Undo2 /> Отменить
        </Button>
      </div>
      {open && (
        <div className="row-in space-y-2">
          <ReasonInput value={reason} onChange={setReason} presets={ANNUL_PRESETS} />
          <Button className="press h-10 w-full rounded-xl" disabled={!!busy || !reason.trim()}
                  onClick={async () => {
                    try {
                      const res = await run("annul", (k) => api.admin.annulEntry(id, reason.trim(), k));
                      if (res) {
                        toast.success(res.reopened ? "Результат отменён, гонка продолжается" : "Результат отменён, участник получил уведомление");
                        onDone();
                      }
                    } catch {
                      /* toast shown */
                    }
                  }}>
            {busy && <LoaderCircle className="animate-spin" />} Отменить результат
          </Button>
        </div>
      )}
    </li>
  );
}

function CreateEvent({ everyone, myNetwork, myId, types, preset, onDone }: {
  everyone: boolean; myNetwork: number | null; myId: number; types: string[];
  preset: { event: LiveEvent; n: number } | null; onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const top = useRef<HTMLDivElement>(null);
  // 10.12: «Повторить событие» opens the form filled in from the old event — every tap gives a fresh form
  useEffect(() => {
    if (!preset) return;
    setOpen(true);
    top.current?.scrollIntoView({ block: "start" });
  }, [preset]);
  return (
    <section ref={top} className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <button className="flex w-full items-center gap-3 text-left" onClick={() => setOpen((v) => !v)}>
        <span className="grid size-10 place-items-center rounded-xl bg-primary text-primary-foreground"><Plus className="size-5" /></span>
        <span className="flex-1">
          <span className="block font-semibold">Новое событие</span>
          <span className="block text-sm text-muted-foreground">Соревнование с таймером, призом и живым рейтингом — или колесо удачи</span>
        </span>
      </button>
      {open && (
        <div className="row-in mt-4">
          <EventForm key={preset?.n ?? 0} types={types} everyone={everyone} myNetwork={myNetwork} myId={myId}
                     preset={preset?.event ?? null} onDone={() => { setOpen(false); onDone(); }} />
        </div>
      )}
    </section>
  );
}

const local = (iso: string) => iso.slice(0, 16);
const CRITICAL: (keyof EventChanges)[] = ["starts_at", "ends_at", "target", "max_winners", "max_attempts", "prize", "prize_type"];
const MODES: { id: LiveEvent["mode"]; title: string }[] = [
  { id: "accumulative", title: "Кто больше" }, { id: "first_to_reach", title: "Гонка до цели" }, { id: "raffle", title: "Колесо удачи" }];
const AUTO_MIN = [3, 5, 10, 15, 30, 60];
type Who = "all" | "network" | "people";

/** One form to create and to edit (ТЗ №20: the same form, filled in; 10.12: `preset` — a new event that repeats an old one). */
function EventForm({ initial, preset, types, everyone, myNetwork, myId, onDone, onCancel }: {
  initial?: LiveEvent; preset?: LiveEvent | null; types: string[]; everyone: boolean; myNetwork: number | null; myId: number;
  onDone: () => void; onCancel?: () => void;
}) {
  const editing = !!initial;
  const from = initial ?? preset ?? undefined;
  const nets = useLoad(() => (everyone && !initial ? api.admin.networks() : Promise.resolve({ items: [] })), [everyone, initial]);
  const users = useLoad(() => (initial ? Promise.resolve({ items: [] as User[] }) : api.admin.users()), [initial]);
  const today = moscowToday();
  const [mode, setMode] = useState<LiveEvent["mode"]>(from?.mode ?? "accumulative");
  const [title, setTitle] = useState(from?.title ?? "");
  const [prize, setPrize] = useState(prizeState(from));
  // the description with formatting: what the editor holds, and what it held when opened (to tell a real change)
  const editor = useRef<RichEditorHandle>(null);
  const [description, setDescription] = useState("");
  const [descLength, setDescLength] = useState(0);
  const baseline = useRef<string | null>(null);
  const [target, setTarget] = useState(from?.target ? String(from.target) : "");
  const [winners, setWinners] = useState(String(from?.max_winners ?? 3));
  const [attempts, setAttempts] = useState(String(from?.max_attempts ?? 3));
  const [starts, setStarts] = useState(initial ? local(initial.starts_at) : `${today}T10:00`);
  const [ends, setEnds] = useState(initial ? local(initial.ends_at) : `${today}T20:00`);
  // 10.12: for whom the event is — the whole team, a network or chosen people
  const [who, setWho] = useState<Who>(() => from?.audience?.kind === "people" ? "people" : from?.audience?.kind === "network" || !everyone ? "network" : "all");
  const [network, setNetwork] = useState<number | null>(everyone ? null : myNetwork);
  const [picked, setPicked] = useState<number[]>(() => preset?.audience_people?.map((p) => p.id) ?? []);
  const [auto, setAuto] = useState(String(initial?.raffle?.auto_min ?? 0));
  const [product, setProduct] = useState<Product | "">("");  // ТЗ 27.10 §29: only those with access take part
  const allowed = useManageableProducts();  // ТЗ «Яндекс Плюс» §11: never a product the author can't manage
  const [asking, setAsking] = useState<string[] | null>(null);
  const { busy, run } = useAction();
  const started = !!initial && initial.phase !== "upcoming";
  const raceLocked = !!initial && initial.mode === "first_to_reach" && initial.winners_count > 0;
  // the wheel's threshold doesn't move under confirmed results, like a race's goal
  const thresholdLocked = raceLocked || (!!initial && initial.mode === "raffle" && (initial.entries?.length ?? 0) > 0);
  // 10.12: в событии только действующие — заблокированные, скрытые и на паузе не предлагаются
  const people = (users.data?.items ?? []).filter((u) => u.id !== myId && u.account_state === "active" && !u.hidden);
  // «Сеть» chosen — the first of them is taken at once, so the choice is never empty
  const netsList = nets.data?.items ?? [];
  useEffect(() => {
    if (who === "network" && everyone && network == null && netsList[0]) setNetwork(netsList[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once the networks are there
  }, [who, everyone, netsList.length]);

  useEffect(() => {
    if (from?.description_html) editor.current?.setHtml(from.description_html);
    else baseline.current = "";
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, when the form opens
  }, []);
  const onDescription = (length: number) => {
    const html = editor.current?.getHtml().html ?? "";
    if (baseline.current === null) baseline.current = html;
    setDescription(html);
    setDescLength(length);
  };

  function changes(): EventChanges {
    const next: EventChanges = {
      title: title.trim(), prize: prize.prize.trim() || null,
      prize_type: prize.type.trim() || null, starts_at: starts, ends_at: ends,
      max_winners: Number(winners) || 1, max_attempts: Number(attempts) || 3,
      ...(mode !== "accumulative" ? { target: Number(target) } : {}),
      ...(mode === "raffle" ? { raffle_auto_min: Number(auto) || null } : {}),
    };
    if (!initial) return { ...next, description: description || null };
    const was: Record<string, unknown> = {
      ...initial, starts_at: local(initial.starts_at), ends_at: local(initial.ends_at), raffle_auto_min: initial.raffle?.auto_min ?? null,
    };
    const changed = Object.fromEntries(Object.entries(next).filter(([k, v]) => (was[k] ?? null) !== v)) as EventChanges;
    return description !== (baseline.current ?? "") ? { ...changed, description: description || null } : changed;
  }

  async function save(notify: boolean) {
    setAsking(null);
    try {
      const res = await run("save", async (k) => {
        const media = await prizeMediaValue(prize);
        const body = { ...changes(), ...media };
        if (!initial) {
          return api.admin.createEvent({
            title: body.title!, mode, starts_at: starts, ends_at: ends, prize: body.prize ?? undefined, prize_type: body.prize_type,
            prize_photo: media.prize_photo ?? null, prize_media_kind: media.prize_media_kind, description: body.description ?? undefined,
            target: mode === "accumulative" ? null : Number(target), max_winners: mode === "raffle" ? 1 : body.max_winners!,
            max_attempts: body.max_attempts!,
            network_id: who === "network" ? network : null, product: product || null,
            audience: who === "people" ? picked : null, raffle_auto_min: body.raffle_auto_min ?? null,
          }, k);
        }
        return api.admin.updateEvent(initial.id, { ...body, version: initial.version, notify }, k);
      });
      if (!res) return;
      if (!initial) toast.success(mode === "raffle" ? "Событие запущено, участники получили уведомление — колесо после финиша"
        : "Событие запущено, участники получили уведомление");
      else if ("restarted" in res && res.restarted) toast.success("Событие перезапущено");
      else if ("finished" in res && res.finished) toast.success("Финиш уже прошёл — событие завершено, итоги разосланы");
      else toast.success(notify ? "Сохранено, участники уведомлены" : "Сохранено");
      onDone();
    } catch {
      /* toast shown; a stale version asks to reopen */
    }
  }

  function submit() {
    const critical = initial ? CRITICAL.filter((k) => k in changes()) : [];
    if (critical.length) setAsking(critical);
    else void save(false);
  }

  const nothing = editing && Object.keys(changes()).length === 0 && !prizeTouched(prize);
  const tooLong = descLength > 1000;
  const raffle = mode === "raffle";
  const options: { id: Who; title: string }[] = everyone
    ? [{ id: "all", title: "Вся команда" }, { id: "network", title: "Сеть" }, { id: "people", title: "Выбранные люди" }]
    : [{ id: "network", title: "Моя сеть" }, { id: "people", title: "Выбранные люди" }];
  return (
    <div className="space-y-3">
      {!editing && (
        <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1">
          {MODES.map((m) => (
            <button key={m.id} onClick={() => setMode(m.id)}
                    className={cn("press h-10 rounded-xl px-1 text-xs leading-tight font-semibold", mode === m.id ? "bg-card shadow-lift" : "text-muted-foreground")}>
              {m.title}
            </button>
          ))}
        </div>
      )}
      {raffle && (
        <p className="rounded-2xl bg-muted/50 px-4 py-3 text-sm text-muted-foreground">
          Кто сделает порог и подтвердит скриншотом — попадает в колесо. После финиша позовите участников и крутите: колесо
          выберет одного победителя.
        </p>
      )}
      <input className={field} placeholder={raffle ? "Например, «Розыгрыш выходного»" : "Например, «Пятничный спринт»"} value={title}
             onChange={(e) => setTitle(e.target.value.slice(0, 80))} />
      <div className={cn("grid gap-2", raffle ? "grid-cols-2" : "grid-cols-3")}>
        {mode !== "accumulative" && (
          <label className="space-y-1"><span className="text-xs text-muted-foreground">{raffle ? "Порог, шт." : "Цель, шт."}</span>
            <input inputMode="numeric" className={cn(field, thresholdLocked && "opacity-60")} disabled={thresholdLocked} value={target}
                   onChange={(e) => setTarget(e.target.value.replace(/\D/g, "").slice(0, 6))} /></label>
        )}
        {!raffle && (
          <label className="space-y-1"><span className="text-xs text-muted-foreground">Победителей</span>
            <input inputMode="numeric" className={field} value={winners} onChange={(e) => setWinners(e.target.value.replace(/\D/g, "").slice(0, 3))} /></label>
        )}
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Попыток</span>
          <input inputMode="numeric" className={field} value={attempts} onChange={(e) => setAttempts(e.target.value.replace(/\D/g, "").slice(0, 3))} /></label>
      </div>
      {raceLocked && <p className="text-xs text-muted-foreground">У гонки уже есть победители — цель не меняется. Чтобы изменить, сначала отмените их результат.</p>}
      {!raceLocked && thresholdLocked && <p className="text-xs text-muted-foreground">У колеса уже есть подтверждённые результаты — порог не меняется.</p>}
      {raffle && (
        <label className="block space-y-1"><span className="text-xs text-muted-foreground">Колесо закрутится само</span>
          <select className={field} value={auto} onChange={(e) => setAuto(e.target.value)}>
            <option value="0">Только кнопкой — когда решите</option>
            {AUTO_MIN.map((m) => <option key={m} value={m}>Через {m} мин после «Позвать»</option>)}
          </select>
          {Number(auto) > 0 && <p className="text-xs text-muted-foreground">После «Позвать» на экранах идёт отсчёт; кнопкой можно крутить и раньше.</p>}
        </label>
      )}
      {/* 10.12: on a phone the start and the finish are one under another — side by side a field with the date
          and the time was too narrow and the time broke off */}
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Старт</span>
          <input type="datetime-local" className={cn(field, started && "opacity-60")} disabled={started} value={starts} onChange={(e) => setStarts(e.target.value)} /></label>
        <label className="space-y-1"><span className="text-xs text-muted-foreground">Финиш</span>
          <input type="datetime-local" className={field} value={ends} onChange={(e) => setEnds(e.target.value)} /></label>
      </div>
      {started && <p className="text-xs text-muted-foreground">Событие уже началось — старт не меняется. Финиш раньше текущего времени завершит его сразу.</p>}
      {editing && initial.audience?.kind === "people" && (
        <p className="rounded-2xl bg-muted/50 px-4 py-3 text-sm text-muted-foreground">
          Событие для выбранных людей — состав не меняется. Нужен другой круг — повторите событие новым.
        </p>
      )}
      {!editing && (
        <div className="space-y-2">
          <p className="text-xs text-muted-foreground">Для кого</p>
          <div className={cn("grid gap-1 rounded-2xl bg-muted p-1", everyone ? "grid-cols-3" : "grid-cols-2")}>
          {/* 11 px: «Выбранные люди» must not tear into two lines in a third of the width */}
          {options.map((o) => <button key={o.id} onClick={() => setWho(o.id)}
                                      className={cn("press h-10 rounded-xl px-0.5 text-[11px] leading-tight font-semibold whitespace-nowrap", who === o.id ? "bg-card shadow-lift" : "text-muted-foreground")}>
            {o.title}
          </button>)}
        </div>
        {who === "network" && everyone && (netsList.length > 0 ? (
          <select aria-label="Сеть" className={field} value={network ?? netsList[0].id}
                  onChange={(e) => setNetwork(Number(e.target.value))}>
            {netsList.map((n) => <option key={n.id} value={n.id}>Сеть «{n.name}»</option>)}
          </select>
        ) : <p className="text-xs text-muted-foreground">Сетей пока нет — их добавляют в разделе «Команда → Сети».</p>)}
          {who === "people" && (
            <PeopleChecklist people={people} value={picked} onChange={setPicked} label="Для кого событие" />
          )}
        </div>
      )}
      {!editing && allowed.length > 0 && (
        <select aria-label="Продукт" className={field} value={product} onChange={(e) => setProduct(e.target.value as Product | "")}>
          <option value="">Для всех продуктов</option>
          {(Object.keys(PRODUCT_TITLES) as Product[]).filter((p) => allowed.includes(p)).map((p) => (
            <option key={p} value={p}>Только с доступом к «{PRODUCT_TITLES[p]}»</option>
          ))}
        </select>
      )}
      <PrizeFields types={types} value={prize} onChange={setPrize} currentUrl={initial?.prize_photo_url}
                   currentKind={initial?.prize_media_kind} allowVideo />
      <div className="space-y-1">
        <p className="text-xs text-muted-foreground">Правила и описание — можно выделить жирным, курсивом, добавить ссылку</p>
        <RichEditor ref={editor} label="Правила события" compact
                    placeholder={raffle ? "Например: сделайте 20 штук до конца смены — все, кто успел, попадают в колесо"
                      : "Например: первый, кто сделает 30 отзывов и загрузит скриншот, получает приз"}
                    onChange={onDescription} />
        {descLength > 800 && <p className={cn("text-right text-xs", tooLong ? "text-cancel" : "text-muted-foreground")}>{descLength} / 1000</p>}
      </div>
      {!editing && <p className="text-xs text-muted-foreground">{raffle
        ? "Участие начинается со стартом события. После финиша проверьте последние заявки — и зовите на розыгрыш."
        : "После финиша ещё 15 минут на проверку последних заявок, затем итоги уходят всем участникам."}</p>}
      <div className="flex gap-2">
        {onCancel && <Button variant="secondary" className="press h-12 rounded-2xl px-5" onClick={onCancel}>Отмена</Button>}
        <Button className="press h-12 flex-1 rounded-2xl text-[15px] font-semibold"
                disabled={!!busy || !title.trim() || (mode !== "accumulative" && !Number(target)) || nothing || tooLong
                  || (!editing && who === "people" && picked.length === 0)} onClick={submit}>
          {busy && <LoaderCircle className="animate-spin" />} {editing ? "Сохранить" : "Запустить"}
        </Button>
      </div>
      <NotifyDialog fields={asking} onChoose={save} onCancel={() => setAsking(null)} />
    </div>
  );
}
