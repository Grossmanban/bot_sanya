"use client";

import { DateInput } from "@/components/ui/date-input";

import { useEffect, useRef, useState } from "react";
import { Check, Crown, LoaderCircle, Plus, Swords, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type Duel, type DuelChanges, type PendingDuelEntry, type User } from "@/lib/api";
import { useCan } from "@/lib/caps";
import { addDays } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { usePaneActive } from "@/lib/panes";
import { cn } from "@/lib/utils";
import { PhotoPicker, PhotoThumb } from "../report/photo";
import { SafeThumb } from "../safe-thumb";

/** 10.12: «Дуэль» (Админ → Дуэли): a challenge to two people, the results on check, the stake. The duel is on
 * only when both press «Принять» in their app; the stake is applied by itself when the result is known. */

const field = "h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

const PHASE: Record<Duel["phase"], string> = {
  offered: "ждёт ответа",
  upcoming: "оба согласны — скоро старт",
  live: "идёт",
  review: "проверка последних результатов",
  finished: "завершено",
  declined: "не состоялась — отказ",
  expired: "не состоялась — нет ответа",
  cancelled: "отменена",
};
const OPEN: Duel["status"][] = ["offered", "active"];
const STATE: Record<Duel["entries"][number]["status"], string> = {
  pending_review: "⏳ на проверке", confirmed: "✅ подтверждено", rejected: "❌ отклонено",
};
const SOURCES: { id: Duel["source"]; title: string; note: string }[] = [
  { id: "entries", title: "По заявкам", note: "Каждый сдаёт число и скриншот внутри дуэли — подтверждаете вы." },
  { id: "report", title: "По отчёту", note: "Считается принятый отчёт за смену выбранного дня — сдавать ничего не нужно." },
  { id: "event", title: "По событию", note: "Побеждает тот, кто больше подтвердит в событии. Дуэль заканчивается вместе с ним." },
];
/** «Аня» of «Петров Аня» — what a name starts with in the admin lists; without a surname — the whole name. */
const given = (name: string) => name.split(" ")[1] ?? name;
/** «15.10 10:00» — the date and the time of what the server wrote in Moscow time. */
const moment = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)} ${iso.slice(11, 16)}`;
/** «YYYY-MM-DDTHH:MM» in Moscow time — what the datetime-local inputs hold. */
const local = (d: Date) => new Date(d.getTime() + 3 * 3_600_000).toISOString().slice(0, 16);

export function DuelsAdmin({ me }: { me: User }) {
  const { data, reload } = useLoad(() => api.admin.duels(), []);
  // 10.12: only while the section is the open screen — kept in the page, it asks nothing
  const active = usePaneActive();
  const running = data?.items.some((d) => d.phase === "live") ?? false;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, running ? 10000 : 20000);
    return () => clearInterval(t);
  }, [reload, active, running]);
  // a transfer between employees and a stake left unapplied are the business of an owner or an admin
  const moneyMan = !!me.is_owner || me.role === "admin";
  return (
    <div className="space-y-4">
      <CreateDuel me={me} moneyMan={moneyMan} events={data?.events ?? []} onDone={reload} />
      {!data ? <Skeleton className="h-40 rounded-3xl" /> : (
        <>
          {data.pending.length > 0 && (
            <section className="overflow-hidden rounded-3xl bg-card shadow-lift ring-1 ring-wait/30">
              <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">
                Результаты на проверке <span className="text-muted-foreground">{data.pending.length}</span>
              </h2>
              <ul className="divide-y">{data.pending.map((p) => <PendingRow key={p.id} entry={p} onDone={reload} />)}</ul>
            </section>
          )}
          {data.items.length === 0 ? (
            <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">Дуэлей пока не было.</p>
          ) : data.items.map((d) => <DuelCard key={d.id} duel={d} moneyMan={moneyMan} onDone={reload} />)}
        </>
      )}
    </div>
  );
}

function PendingRow({ entry, onDone }: { entry: PendingDuelEntry; onDone: () => void }) {
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const decide = async (approve: boolean) => {
    try {
      await run(approve ? "ok" : "no", (k) => api.admin.reviewDuelEntry(entry.id, approve, approve ? null : reason.trim(), k),
        approve ? "Подтверждено" : "Отклонено");
    } catch {
      /* toast shown — e.g. «Уже решено: …»; the list is refreshed either way */
    }
    onDone();
  };
  return (
    <li className="space-y-3 px-5 py-4 md:px-6">
      <div className="flex items-start gap-3">
        <PhotoThumb src={entry.photo_url} className="size-16" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold">{entry.name}</p>
          <p className="text-sm text-muted-foreground">
            Дуэль «{entry.duel}»{entry.elapsed_min != null ? ` · за ${entry.elapsed_min} мин` : ""}
          </p>
        </div>
        <span className="font-display text-xl font-semibold tabular">
          {entry.value} <span className="text-xs font-normal text-muted-foreground">шт.</span>
        </span>
      </div>
      {rejecting && (
        <input autoFocus className={field} placeholder="Причина — сотрудник её увидит" value={reason}
               onChange={(e) => setReason(e.target.value.slice(0, 300))} />
      )}
      <div className="flex gap-2">
        <Button className="press h-10 flex-1 rounded-xl bg-go font-semibold text-white hover:bg-go/90" disabled={!!busy}
                onClick={() => decide(true)}>
          {busy === "ok" ? <LoaderCircle className="animate-spin" /> : <Check />} Подтвердить
        </Button>
        <Button variant="secondary" className="press h-10 flex-1 rounded-xl font-semibold"
                disabled={!!busy || (rejecting && !reason.trim())} onClick={() => (rejecting ? decide(false) : setRejecting(true))}>
          {busy === "no" ? <LoaderCircle className="animate-spin" /> : <X />} Отклонить
        </Button>
      </div>
    </li>
  );
}

function DuelCard({ duel, moneyMan, onDone }: { duel: Duel; moneyMan: boolean; onDone: () => void }) {
  const [cancelling, setCancelling] = useState(false);
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const open = OPEN.includes(duel.status);
  const tile = "min-w-0 rounded-2xl bg-muted px-3 py-3";
  return (
    <section className="row-in space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-display text-lg font-semibold">{duel.title}</h3>
          <p className="text-sm text-muted-foreground">{duel.a.name} против {duel.b.name}</p>
          <p className="mt-1 text-sm">{duel.rule} · до {moment(duel.ends_at)}</p>
          <p className={cn("mt-1 text-xs font-semibold", duel.phase === "live" ? "text-go" : "text-muted-foreground")}>
            {PHASE[duel.phase]}{duel.stake.type !== "none" ? ` · ставка: ${duel.stake.line}` : ""}
          </p>
          {/* who has answered so far, and until when the other one may */}
          {duel.status === "offered" && (
            <p className="mt-1 text-xs text-muted-foreground tabular">
              {[duel.a, duel.b].map((s) => `${given(s.name)}: ${s.accepted ? "✅" : "—"}`).join(" · ")} · ответ до {moment(duel.accept_until)}
            </p>
          )}
        </div>
        {duel.photo_url ? (
          <SafeThumb src={duel.photo_url} className="size-14 shrink-0 rounded-2xl bg-muted object-cover" />
        ) : (
          <span aria-hidden className="grid size-14 shrink-0 place-items-center rounded-2xl bg-muted">
            <Swords className="size-6 text-muted-foreground" />
          </span>
        )}
      </div>

      {(duel.status === "active" || duel.status === "finished") && (
        <div className="grid grid-cols-2 gap-2">
          {[duel.a, duel.b].map((s) => (
            <div key={s.user_id} className={tile}>
              <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <span className="min-w-0 truncate">{s.name}</span>
                {s.won && <Crown className="size-3.5 shrink-0 text-go" aria-label="Победитель" />}
              </p>
              <p className={cn("mt-1 font-display text-2xl font-semibold tabular", s.won && "text-go")}>
                {s.score} <span className="text-sm font-normal text-muted-foreground">шт.</span>
              </p>
              {s.pending > 0 && <p className="text-xs text-wait">результат на проверке</p>}
            </div>
          ))}
        </div>
      )}

      {duel.stake_outcome && duel.stake.type !== "none" && (
        <p className={cn("rounded-2xl px-4 py-3 text-sm", duel.stake_outcome.startsWith("Ставка не начислена") ? "bg-wait/10" : "bg-muted/60")}>
          {duel.stake_outcome}
          {duel.stake_outcome.startsWith("Ставка не начислена") && moneyMan && duel.can_manage && (
            <Button size="sm" className="press ml-2 h-8 rounded-lg" disabled={!!busy}
                    onClick={async () => {
                      try {
                        const res = await run("stake", (k) => api.admin.duelStake(duel.id, k), "Ставка начислена");
                        if (res) onDone();
                      } catch {
                        /* toast shown */
                      }
                    }}>
              {busy && <LoaderCircle className="animate-spin" />} Начислить ставку
            </Button>
          )}
        </p>
      )}
      {duel.reason && !open && duel.status === "cancelled" && (
        <p className="text-sm text-muted-foreground">Причина отмены: {duel.reason}</p>
      )}

      {duel.entries.length > 0 && (
        <ul className="divide-y">
          {duel.entries.slice().reverse().map((x) => (
            // who sent it and what came of it — on two lines: the full name doesn't fit next to the verdict
            <li key={x.id} className="flex items-center gap-3 py-2.5 text-sm">
              <PhotoThumb src={x.photo_url} className="size-10 rounded-lg" />
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{x.name}</p>
                <p className={cn("text-xs", x.status === "confirmed" ? "text-go" : x.status === "rejected" ? "text-cancel" : "text-wait")}>
                  {STATE[x.status]}{x.status === "rejected" && x.reason ? ` — ${x.reason}` : ""}
                </p>
              </div>
              <span className="font-semibold tabular">{x.value} шт.</span>
            </li>
          ))}
        </ul>
      )}

      {duel.can_manage && open && (cancelling ? (
        <div className="row-in space-y-2">
          <input autoFocus className={field} placeholder="Причина — увидят оба соперника" value={reason}
                 onChange={(e) => setReason(e.target.value.slice(0, 300))} />
          <div className="flex gap-2">
            <Button variant="secondary" className="press h-10 rounded-xl" onClick={() => setCancelling(false)}>Оставить</Button>
            <Button className="press h-10 flex-1 rounded-xl" disabled={!!busy}
                    onClick={async () => {
                      try {
                        await run("cancel", (k) => api.admin.cancelDuel(duel.id, reason.trim() || null, k), "Дуэль отменена");
                        onDone();
                      } catch {
                        /* toast shown */
                      }
                    }}>
              {busy && <LoaderCircle className="animate-spin" />} Отменить дуэль
            </Button>
          </div>
        </div>
      ) : (
        <div className="-mx-2 flex flex-wrap items-center gap-0.5">
          <Button variant="ghost" size="sm" className="h-8 rounded-lg text-muted-foreground" onClick={() => setCancelling(true)}>
            Отменить
          </Button>
        </div>
      ))}
    </section>
  );
}

const STAKES: { id: Duel["stake"]["type"]; title: string }[] = [
  { id: "none", title: "Без ставки" }, { id: "prize", title: "Свой приз" },
  { id: "fine", title: "Штраф" }, { id: "transfer", title: "Перевод" },
];

function CreateDuel({ me, moneyMan, events, onDone }: {
  me: User; moneyMan: boolean; events: { id: number; title: string; rule: string }[]; onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const top = useRef<HTMLDivElement>(null);
  return (
    <section ref={top} className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <button className="flex w-full items-center gap-3 text-left" onClick={() => setOpen((v) => !v)}>
        <span className="grid size-10 place-items-center rounded-xl bg-primary text-primary-foreground"><Plus className="size-5" /></span>
        <span className="flex-1">
          <span className="block font-semibold">Новая дуэль</span>
          <span className="block text-sm text-muted-foreground">Соревнование одного сотрудника с другим — по согласию обоих</span>
        </span>
      </button>
      {open && (
        <div className="row-in mt-4">
          <DuelForm me={me} moneyMan={moneyMan} events={events} onDone={() => { setOpen(false); onDone(); }} />
        </div>
      )}
    </section>
  );
}

function DuelForm({ me, moneyMan, events, onDone }: {
  me: User; moneyMan: boolean; events: { id: number; title: string; rule: string }[]; onDone: () => void;
}) {
  const users = useLoad(() => api.admin.users(), []);
  const canRequestFine = useCan("fine_request");
  const canFineDirect = useCan("fine_direct");
  const canFine = canRequestFine || canFineDirect;
  const today = moscowToday();
  // the start — a quarter of an hour from now, rounded to five minutes; the finish — four hours later
  const startAt = new Date(Math.ceil((Date.now() + 15 * 60_000) / (5 * 60_000)) * 5 * 60_000);
  const [title, setTitle] = useState("");
  const [source, setSource] = useState<Duel["source"]>("entries");
  const [format, setFormat] = useState<Duel["format"]>("most");
  const [first, setFirst] = useState<number | null>(null);
  const [second, setSecond] = useState<number | null>(null);
  const [target, setTarget] = useState("30");
  const [starts, setStarts] = useState(local(startAt));
  const [ends, setEnds] = useState(local(new Date(startAt.getTime() + 4 * 3_600_000)));
  const [day, setDay] = useState(today);
  const [deadline, setDeadline] = useState(`${addDays(today, 1)}T23:59`);
  const [eventId, setEventId] = useState<number | null>(null);
  const [stake, setStake] = useState<Duel["stake"]["type"]>("none");
  const [amount, setAmount] = useState("");
  const [prize, setPrize] = useState("");
  const [photo, setPhoto] = useState<Blob | null>(null);
  const [description, setDescription] = useState("");
  const { busy, run } = useAction();
  // a duellist is a plain employee — managers aren't fined by a duel; the maker doesn't stand in their own one
  const people = (users.data?.items ?? []).filter(
    (u) => u.id !== me.id && u.role === "employee" && !u.hidden && !u.grants?.length);
  const stakes = STAKES.filter((s) => (s.id !== "fine" || canFine) && (s.id !== "transfer" || moneyMan));
  const byEvent = source === "event";
  const race = !byEvent && format === "first";
  const n = Number(amount);
  const ready = Boolean(title.trim() && first != null && second != null
    && (source !== "event" || eventId != null) && (!race || Number(target) > 0)
    && (source !== "entries" || starts < ends) && (source !== "report" || deadline > `${day}T00:00`)
    && (stake !== "fine" || n > 0) && (stake !== "transfer" || n > 0) && (stake !== "prize" || prize.trim()));

  async function save() {
    try {
      const res = await run("save", async (k) => {
        const body: DuelChanges = {
          title: title.trim(), user_a: first!, user_b: second!, source, format: byEvent ? "most" : format,
          target: race ? Number(target) : null,
          starts_at: source === "entries" ? starts : null,
          ends_at: source === "event" ? null : source === "report" ? deadline : ends,
          event_id: source === "event" ? eventId : null, report_date: source === "report" ? day : null,
          stake_type: stake, stake_amount: stake === "fine" || stake === "transfer" ? n : null,
          stake_text: stake === "prize" ? prize.trim() : null, description: description.trim() || null,
          photo_file_id: photo ? (await api.admin.uploadMedia(photo)).file_id : null,
        };
        return api.admin.createDuel(body, k);
      });
      if (res) toast.success("Вызов отправлен — дуэль действует, когда оба нажмут «Принять»");
      onDone();
    } catch {
      /* toast shown — the server says what is wrong */
    }
  }

  const rival = (who: "a" | "b") => {
    const value = who === "a" ? first : second;
    const other = who === "a" ? second : first;
    const set = who === "a" ? setFirst : setSecond;
    return (
      <label className="block min-w-0 space-y-1">
        <span className="text-xs text-muted-foreground">{who === "a" ? "Кто выходит" : "Против кого"}</span>
        <select aria-label={who === "a" ? "Первый соперник" : "Второй соперник"} className={field}
                value={value ?? ""} onChange={(e) => set(e.target.value ? Number(e.target.value) : null)}>
          <option value="">Выберите</option>
          {people.filter((u) => u.id !== other).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select>
      </label>
    );
  };
  return (
    <div className="space-y-3">
      <input className={field} placeholder="Например, «Вечерний спарринг»" value={title}
             onChange={(e) => setTitle(e.target.value.slice(0, 80))} />
      <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1">
        {SOURCES.map((s) => (
          <button key={s.id} type="button" onClick={() => setSource(s.id)}
                  className={cn("press h-10 rounded-xl px-0.5 text-xs leading-tight font-semibold", source === s.id ? "bg-card shadow-lift" : "text-muted-foreground")}>
            {s.title}
          </button>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">{SOURCES.find((s) => s.id === source)!.note}</p>
      <div className="grid grid-cols-2 gap-2">{rival("a")}{rival("b")}</div>
      {people.length < 2 && (
        <p className="rounded-2xl bg-wait/10 px-4 py-3 text-sm text-muted-foreground">
          Некого выбрать: для дуэли нужны два сотрудника, которыми вы руководите. Круг людей расширяет тумблер
          «Дуэли — вся команда» в карточке человека.
        </p>
      )}
      {!byEvent && (
        <>
          <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1">
            <button type="button" onClick={() => setFormat("first")}
                    className={cn("press h-10 rounded-xl px-0.5 text-xs leading-tight font-semibold", format === "first" ? "bg-card shadow-lift" : "text-muted-foreground")}>
              Кто первым сделает
            </button>
            <button type="button" onClick={() => setFormat("most")}
                    className={cn("press h-10 rounded-xl px-0.5 text-xs leading-tight font-semibold", format === "most" ? "bg-card shadow-lift" : "text-muted-foreground")}>
              Кто больше за период
            </button>
          </div>
          {race && (
            <label className="block space-y-1"><span className="text-xs text-muted-foreground">Цель, шт.</span>
              <input inputMode="numeric" aria-label="Цель, шт." className={field} value={target}
                     onChange={(e) => setTarget(e.target.value.replace(/\D/g, "").slice(0, 6))} /></label>
          )}
        </>
      )}
      {source === "entries" && (
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="space-y-1"><span className="text-xs text-muted-foreground">Старт</span>
            <input type="datetime-local" aria-label="Старт" className={field} value={starts} onChange={(e) => setStarts(e.target.value)} /></label>
          <label className="space-y-1"><span className="text-xs text-muted-foreground">Финиш</span>
            <input type="datetime-local" aria-label="Финиш" className={field} value={ends} onChange={(e) => setEnds(e.target.value)} /></label>
        </div>
      )}
      {source === "report" && (
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="space-y-1"><span className="text-xs text-muted-foreground">День смены</span>
            <DateInput aria-label="День смены" className={field} value={day} max={today} min={addDays(today, -30)}
                   onChange={(e) => setDay(e.target.value)} /></label>
          <label className="space-y-1"><span className="text-xs text-muted-foreground">Итог не позже</span>
            <input type="datetime-local" aria-label="Итог не позже" className={field} value={deadline}
                   onChange={(e) => setDeadline(e.target.value)} /></label>
        </div>
      )}
      {byEvent && (events.length > 0 ? (
        <label className="block space-y-1"><span className="text-xs text-muted-foreground">Событие</span>
          <select aria-label="Событие" className={field} value={eventId ?? ""} onChange={(e) => setEventId(e.target.value ? Number(e.target.value) : null)}>
            <option value="">Выберите</option>
            {events.map((e) => <option key={e.id} value={e.id}>{e.title}</option>)}
          </select></label>
      ) : (
        <p className="text-xs text-muted-foreground">
          Подходящих событий нет: дуэль привязывается к живому или будущему событию без продукта.
        </p>
      ))}
      <div>
        <p className="mb-1.5 text-xs text-muted-foreground">Ставка</p>
        <div className={cn("grid gap-1 rounded-2xl bg-muted p-1", stakes.length === 3 ? "grid-cols-3" : "grid-cols-2")}>
          {stakes.map((s) => (
            <button key={s.id} type="button" onClick={() => setStake(s.id)}
                    className={cn("press h-10 rounded-xl px-0.5 text-xs leading-tight font-semibold", stake === s.id ? "bg-card shadow-lift" : "text-muted-foreground")}>
              {s.title}
            </button>
          ))}
        </div>
        {stake === "fine" && (
          <label className="mt-2 block space-y-1"><span className="text-xs text-muted-foreground">Штраф проигравшему, шт.</span>
            <input inputMode="numeric" aria-label="Штраф, шт." className={field} value={amount}
                   onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 4))} /></label>
        )}
        {stake === "transfer" && (
          <label className="mt-2 block space-y-1"><span className="text-xs text-muted-foreground">Перевод победителю, ₽</span>
            <input inputMode="numeric" aria-label="Перевод, ₽" className={field} value={amount}
                   onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 7))} /></label>
        )}
        {stake === "prize" && (
          <input className={cn(field, "mt-2")} placeholder="Например: энергетик" aria-label="Свой приз"
                 value={prize} onChange={(e) => setPrize(e.target.value.slice(0, 200))} />
        )}
        <p className="mt-1.5 text-xs text-muted-foreground">
          {stake === "fine" && (canFineDirect ? "Штраф попадает проигравшему сам — как обычный штраф."
                                              : "Штраф уйдёт на согласование — как обычный штраф.")}
          {stake === "transfer" && "Проигравшему — вычет, победителю — бонус, на одну сумму."}
          {stake === "prize" && "Проигравший выполняет условие — например, приносит энергетик."}
        </p>
      </div>
      <PhotoPicker value={photo} onChange={setPhoto} label="Картинка дуэли" optional />
      <textarea className={cn(field, "h-24 resize-none py-3")} placeholder="Условия и правила" aria-label="Условия и правила"
                value={description} onChange={(e) => setDescription(e.target.value.slice(0, 1000))} />
      <p className="text-xs text-muted-foreground">
        Оба получат вызов в Telegram. Дуэль действует, только когда оба нажмут «Принять»; ставка применяется сама,
        когда результат известен.
      </p>
      <Button className="press h-12 rounded-2xl text-[15px] font-semibold" disabled={!!busy || !ready} onClick={save}>
        {busy && <LoaderCircle className="animate-spin" />} Вызвать на дуэль
      </Button>
    </div>
  );
}
