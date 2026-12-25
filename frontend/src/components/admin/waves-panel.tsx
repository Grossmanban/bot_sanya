"use client";

import { DateInput } from "@/components/ui/date-input";

import { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, CalendarX, Check, ChevronRight, ListChecks, LoaderCircle, Minus, Plus, RotateCcw, Search, Send,
  Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { ApiError, api, type Application, type Invitation, type Wave, type WaveCounts, type WaveCandidate,
  type WaveOption } from "@/lib/api";
import { useCan } from "@/lib/caps";
import { addDays, dayMonth, plural } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { usePaneActive } from "@/lib/panes";
import { openProfile } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { byNewest, byRating, byWaited, CandidateFilterRows, filtersOn, fits, noFilters, RatingChip, whyRating,
  type CandidateFilters } from "../training/candidate-filters";
import { field, mskShort, ReasonForm } from "../training/shared";

const chip = "rounded-full px-2.5 py-1 text-xs font-semibold";
const card = "rounded-3xl bg-card p-5 shadow-lift md:p-6";
/** The box of a checkbox drawn by hand: the mark and the colour are added by the place. */
const check = "press grid size-6 shrink-0 place-items-center rounded-lg border-2";
const tone = { go: "bg-go-soft text-go", wait: "bg-wait-soft text-wait", cancel: "bg-cancel-soft text-cancel",
  muted: "bg-muted text-muted-foreground" } as const;

/** The board follows the delivery and the answers: every few seconds while the messages are still going out, otherwise
 *  as the other boards (10.12: only while the section is the open screen — kept in the page, it asks nothing). */
function usePolling(reload: () => void, fast: boolean) {
  const active = usePaneActive();
  useEffect(() => {
    const id = window.setInterval(() => {
      if (active && document.visibilityState === "visible") void reload();
    }, fast ? 3000 : 30_000);
    return () => window.clearInterval(id);
  }, [reload, active, fast]);
}

/** How soon the answer came after the message: «сразу после приглашения», «через 7 минут после приглашения». */
function soon(minutes: number): string {
  if (minutes < 1) return "сразу после приглашения";
  const hours = Math.round(minutes / 60), days = Math.round(minutes / 1440);
  const text = minutes < 60 ? `${minutes} ${plural(minutes, "минуту", "минуты", "минут")}`
    : days < 2 ? `${hours} ${plural(hours, "час", "часа", "часов")}` : `${days} ${plural(days, "день", "дня", "дней")}`;
  return `через ${text} после приглашения`;
}

/** 25.12 (ТЗ «Пешеходы» №9): the counters are the filters — a chip click filters the list, the choice lives in the
 * parent and survives the trip into the card and back. */
type WaveFilter = "can" | "cannot" | "waiting" | "sending" | "undelivered" | "selected";
const FILTER_TITLES: Record<WaveFilter, string> = {
  can: "Я могу", cannot: "Я не могу", waiting: "Без ответа", sending: "Отправляется",
  undelivered: "Не доставлено", selected: "Выбрано",
};

/** 18.12 (ТЗ онбординга §5): «Приглашения» — the waves on dates. A wave is one message with «Я могу» / «Я не могу» to
 * every chosen candidate; the list follows the delivery and the answers, a wave opens into the lists by the answer. */
export function WavesPanel({ onDone }: { onDone: () => void }) {
  const canWaves = useCan("training_waves");
  const { data, reload } = useLoad(() => api.admin.waves(), []);
  const [view, setView] = useState<{ kind: "list" } | { kind: "wave"; id: number } | { kind: "new" }>({ kind: "list" });
  // the chip filter of the list — kept here, so coming back from a wave keeps it (№9)
  const [filter, setFilter] = useState<WaveFilter | null>(null);
  usePolling(reload, (data?.items ?? []).some((w) => w.counts.sending > 0));
  const changed = () => { reload(); onDone(); };
  if (view.kind === "new") {
    return <WaveWizard onCancel={() => setView({ kind: "list" })}
                       onSent={(id) => { changed(); setView({ kind: "wave", id }); }} />;
  }
  if (view.kind === "wave") {
    return <WaveCard id={view.id} onBack={() => setView({ kind: "list" })} onChanged={changed}
                     filter={filter} onFilter={setFilter} />;
  }
  const all = data?.items ?? [];
  const items = all.filter((w) => !filter || (w.counts[filter] ?? 0) > 0);
  return (
    <section className={card}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="font-semibold">Приглашения на дату</h3>
        {canWaves && <Button className="h-10 rounded-xl" onClick={() => setView({ kind: "new" })}><Send /> Новая волна</Button>}
      </div>
      <p className="mt-2 text-sm text-muted-foreground">
        Волна — одно приглашение на дату всем выбранным кандидатам: в боте они отвечают кнопками «Я могу» и «Я не могу».
        Число мест не ограничивает рассылку — оно нужно для окончательного выбора. Чипы со счётчиками — фильтры списка.
      </p>
      {filter && (
        <p className="mt-2 flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          Показаны волны, где есть «{FILTER_TITLES[filter]}».
          <Button variant="ghost" size="sm" className="h-8 rounded-lg" onClick={() => setFilter(null)}>Сбросить</Button>
        </p>
      )}
      {!data ? <Skeleton className="mt-4 h-20 rounded-2xl" /> : all.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">Волн ещё не было. Выберите дату — и кандидатам придёт приглашение.</p>
      ) : items.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">Под этот фильтр волн нет.</p>
      ) : (
        <ul className="mt-4 space-y-2">
          {items.map((w) => <li key={w.id}><WaveRow w={w} onOpen={() => setView({ kind: "wave", id: w.id })}
                                                    onPick={setFilter} picked={filter} /></li>)}
        </ul>
      )}
    </section>
  );
}

function WaveChips({ c, status = "sent", onPick, picked }: { c: WaveCounts; status?: Wave["status"];
  onPick?: (f: WaveFilter | null) => void; picked?: WaveFilter | null }) {
  const pick = (f: WaveFilter) => onPick?.(picked === f ? null : f);
  const clickable = "press inline-flex min-h-6 items-center gap-1";
  return (
    <div className="flex flex-wrap gap-1.5">
      {status === "selected" && <span className={cn(chip, tone.go)}>Список сформирован</span>}
      {status === "closed" && <span className={cn(chip, tone.muted)}>Закрыта без выбора</span>}
      <button type="button" aria-pressed={picked === "can"} onClick={() => pick("can")}
              className={cn(clickable, chip, c.can ? tone.go : tone.muted, picked === "can" && "ring-2 ring-primary")}>
        Я могу · {c.can}
      </button>
      <button type="button" aria-pressed={picked === "cannot"} onClick={() => pick("cannot")}
              className={cn(clickable, chip, c.cannot ? "bg-muted text-foreground" : tone.muted, picked === "cannot" && "ring-2 ring-primary")}>
        Я не могу · {c.cannot}
      </button>
      <button type="button" aria-pressed={picked === "waiting"} onClick={() => pick("waiting")}
              className={cn(clickable, chip, c.overdue ? tone.cancel : c.waiting ? tone.wait : tone.muted, picked === "waiting" && "ring-2 ring-primary")}>
        Без ответа · {c.waiting}{c.overdue > 0 ? ` (просрочено ${c.overdue})` : ""}
      </button>
      {c.sending > 0 && (
        <button type="button" aria-pressed={picked === "sending"} onClick={() => pick("sending")}
                className={cn(clickable, chip, tone.wait, picked === "sending" && "ring-2 ring-primary")}>
          <LoaderCircle className="mr-1 inline size-3 animate-spin" />Отправляется · {c.sending}
        </button>
      )}
      {c.undelivered > 0 && (
        <button type="button" aria-pressed={picked === "undelivered"} onClick={() => pick("undelivered")}
                className={cn(clickable, chip, tone.cancel, picked === "undelivered" && "ring-2 ring-primary")}>
          Не доставлено · {c.undelivered}
        </button>
      )}
      {c.selected + c.not_selected > 0 && (
        <button type="button" aria-pressed={picked === "selected"} onClick={() => pick("selected")}
                className={cn(clickable, chip, tone.muted, picked === "selected" && "ring-2 ring-primary")}>
          Выбрано · {c.selected} · не выбрано · {c.not_selected}
        </button>
      )}
    </div>
  );
}

const trainersLine = (list: Wave["trainers"]) =>
  list.map((t) => `${t.name} — ${t.current} из ${t.recommended}`).join(", ");

function WaveRow({ w, onOpen, onPick, picked }: { w: Wave; onOpen: () => void;
  onPick?: (f: WaveFilter | null) => void; picked?: WaveFilter | null }) {
  return (
    <div className="space-y-2 rounded-2xl bg-muted/50 px-4 py-3">
      {/* 25.12 (№9): the row opens by its head, the chips are the filters of the list — they must not nest in a button */}
      <button type="button" onClick={onOpen} className="press block w-full space-y-1 text-left">
        <span className="flex items-center justify-between gap-3">
          <span className="min-w-0 font-semibold">
            {w.date_text}, {w.weekday}{w.time ? ` · в\u00a0${w.time}` : ""}{w.location ? ` · ${w.location}` : ""}
          </span>
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
        </span>
        <span className="block text-xs text-muted-foreground">Отправлена {w.sent_text}{w.wait ? ` · ${w.wait} назад` : ""}</span>
      </button>
      <WaveChips c={w.counts} status={w.status} onPick={onPick} picked={picked} />
      {w.trainers.length > 0 && <p className="text-xs text-muted-foreground">Обучающие: {trainersLine(w.trainers)}</p>}
    </div>
  );
}

/** The draft of the final choice on one candidate (ТЗ онбординга §5): taken or not, and with whom. */
interface Draft {
  on: boolean;
  toggle: () => void;
  trainer: number;
  setTrainer: (id: number) => void;
  options: WaveOption[];
}

/** Whom a candidate goes to when the staff just ticks them: the trainer with the most free seats on the date — what
 *  is assigned there already plus the draft — and the least loaded one when everybody is past the recommended. */
function leastLoaded(options: WaveOption[], draft: Record<number, number>): WaveOption {
  const count = (o: WaveOption) => Object.values(draft).filter((id) => id === o.id).length;
  const free = (o: WaveOption) => o.recommended - o.current - count(o);
  const ratio = (o: WaveOption) => (o.current + count(o)) / Math.max(1, o.recommended);
  return [...options].sort((a, b) => free(b) - free(a) || ratio(a) - ratio(b) || a.id - b.id)[0];
}

/** One wave in full: the counters (the chips filter the groups here too, №9), the repeat for the undelivered, the
 *  candidates by their answer and — while the wave is open — the final choice (ТЗ онбординга §5): whom to take on
 *  the date and the trainer for each. Those who can go by the rating (§6) — the switch returns the pure answer time. */
function WaveCard({ id, onBack, onChanged, filter, onFilter }: { id: number; onBack: () => void; onChanged: () => void;
  filter: WaveFilter | null; onFilter: (f: WaveFilter | null) => void }) {
  const canWaves = useCan("training_waves");
  const canAssign = useCan("training_assign");
  const { data, reload } = useLoad(() => api.admin.wave(id), [id]);
  const { busy, run } = useAction();
  const [byTime, setByTime] = useState(false);
  // the draft of the final choice: application id → trainer id; absent — not taken
  const [picks, setPicks] = useState<Record<number, number>>({});
  const [time, setTime] = useState("");
  const [place, setPlace] = useState("");
  const [force, setForce] = useState(false);
  const [askClose, setAskClose] = useState(false);
  const [cancel, setCancel] = useState<number | null>(null);  // the application whose training the staff cancel
  const seeded = useRef(false);
  usePolling(reload, (data?.counts.sending ?? 0) > 0);
  useEffect(() => {  // the material comes once: the time and the place; everyone who agreed is taken by default
    // 18.12 (аудит): canWaves is a dependency — rights arriving without a remount seed the draft too;
    // once seeded with rights, polling does not reset the draft (the fields are hidden without canWaves)
    if (!data || (seeded.current && canWaves)) return;
    seeded.current = true;
    setTime(data.time ?? "");
    setPlace(data.location ?? "");
    const draft: Record<number, number> = {};
    if (canWaves && data.status === "sent" && data.options.length > 0) {
      for (const i of data.can.filter((i) => i.active)) draft[i.application_id] = leastLoaded(data.options, draft).id;
    }
    setPicks(draft);
  }, [data, canWaves]);
  const resend = async () => {
    try {
      if (await run("resend", (k) => api.admin.resendWave(id, k), "Приглашения отправляются ещё раз")) {
        reload();
        onChanged();
      }
    } catch {
      /* toast shown */
    }
  };
  const close = async () => {
    setAskClose(false);
    try {
      if (await run("close", (k) => api.admin.closeWave(id, k), (data?.counts.can ?? 0) > 0
        ? "Волна закрыта: согласившимся придёт сообщение, что мест не хватило" : "Волна закрыта без выбора")) {
        reload();
        onChanged();
      }
    } catch {
      /* toast shown */
    }
  };
  // 18.12 (the decision of the owner, question 8): a «не могу» after the choice goes through the staff — the old
  // cancellation of the training on the candidate's card, from here too
  const cancelIt = async (reason: string) => {
    try {
      if (await run("cancel", (k) => api.admin.cancelTraining(cancel ?? 0, reason, "cancel", k),
                     "Обучение отменено: кандидат вернулся в «Ожидают рассмотрения»")) {
        setCancel(null);
        reload();
        onChanged();
      }
    } catch {
      /* toast shown */
    }
  };
  if (!data) return <Skeleton className="h-64 rounded-3xl" />;
  const c = data.counts;
  const open = data.status === "sent";
  const canChoose = open && canWaves;
  const canTake = (i: Invitation) => canChoose && i.active && (i.status === "can" || i.status === "invited");
  const mine = [...data.can, ...data.waiting].filter((i) => canTake(i) && picks[i.application_id] != null);
  // every trainer with this choice: what is on the date already and what is chosen now
  const load = data.options.map((option) => ({ option, now: mine.filter((i) => picks[i.application_id] === option.id).length }));
  const over = load.some(({ option, now }) => now > 0 && option.current + now > option.recommended);
  const ready = mine.length > 0 && !!time && !!place.trim();
  const submit = async () => {
    try {
      const done = await run("select", (k) => api.admin.selectWave(id, {
        time, location: place.trim(),
        chosen: mine.map((i) => ({ application_id: i.application_id, trainer_id: picks[i.application_id] })), force,
      }, k), `Список сформирован: ${mine.length} ${plural(mine.length, "кандидату", "кандидатам", "кандидатам")} назначено обучение`);
      if (done) {
        reload();
        onChanged();
      }
    } catch (e) {
      // the warning about the seats was shown — the button becomes «Всё равно сформировать»
      if (e instanceof ApiError && e.code === "trainer_overloaded") setForce(true);
      if (e instanceof ApiError && e.code === "not_available") void reload();  // someone left — show it
    }
  };
  const left = [...data.can, ...data.cannot, ...data.waiting].filter((i) => !i.active);
  // the trainer of a candidate the staff ticks: the least loaded of the date
  const next = data.options.length > 0 ? leastLoaded(data.options, picks).id : 0;
  const can = byTime
    ? [...data.can].sort((a, b) => (a.answered_at ?? "").localeCompare(b.answered_at ?? "") || a.id - b.id)
    : data.can;
  const group = (title: string, items: Invitation[], note?: string, extra?: React.ReactNode, pick = false) => items.length > 0 && (
    <section className={card}>
      <h3 className="font-semibold">{title} · {items.length}</h3>
      {extra}
      {note && <p className="mt-1 text-xs text-muted-foreground">{note}</p>}
      <ul className="mt-3 space-y-2">
        {items.map((i) => (
          <InvitationRow key={i.id} i={i}
            draft={pick && canTake(i) ? {
              on: picks[i.application_id] != null,
              toggle: () => setPicks(picks[i.application_id] != null
                ? Object.fromEntries(Object.entries(picks).filter(([app]) => Number(app) !== i.application_id))
                : { ...picks, [i.application_id]: next }),
              trainer: picks[i.application_id] ?? next,
              setTrainer: (trainerId: number) => setPicks({ ...picks, [i.application_id]: trainerId }),
              options: data.options,
            } : undefined}
            onCancel={canAssign && i.status === "selected" && i.late_answer === "cannot" && !i.ended ? () => setCancel(i.application_id) : undefined}
            form={cancel === i.application_id ? (
              <ReasonForm kind="cancel_training" tone="cancel" busy={!!busy} confirm="Да, отменить обучение"
                          note="Кандидат вернётся в «Ожидают рассмотрения» и сможет попасть на другую дату." onSave={cancelIt} />
            ) : undefined} />
        ))}
      </ul>
    </section>
  );
  return (
    <div className="space-y-3">
      <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={onBack}><ArrowLeft /> К списку волн</Button>
      <section className={card}>
        <h3 className="font-semibold">{data.date_text}, {data.weekday}</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          {data.time ? `в ${data.time}` : "время не указано"}{data.location ? ` · ${data.location}` : ""}
          {" · "}отправлена {data.sent_text}{data.wait ? ` · ${data.wait} назад` : ""}
        </p>
        <div className="mt-3"><WaveChips c={c} status={data.status} onPick={onFilter} picked={filter} /></div>
        {filter && (
          <p className="mt-2 text-xs text-muted-foreground">
            Показаны только «{FILTER_TITLES[filter]}».
            <button type="button" className="ml-2 font-semibold text-primary underline-offset-2 hover:underline"
                    onClick={() => onFilter(null)}>Показать всех</button>
          </p>
        )}
        {c.undelivered > 0 && (
          <div className="mt-3 space-y-2 rounded-2xl bg-cancel-soft px-4 py-3 text-sm text-cancel">
            <p className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" />
              <span>
                Бот не смог написать {c.undelivered} {plural(c.undelivered, "кандидату", "кандидатам", "кандидатам")} — возможно,
                они заблокировали бота. Приглашение не потеряно.
              </span>
            </p>
            {canWaves && (
              <Button size="sm" className="h-9 rounded-xl" disabled={!!busy || c.sending > 0} onClick={resend}>
                {busy === "resend" ? <LoaderCircle className="animate-spin" /> : <RotateCcw />} Повторить недоставленным · {c.undelivered}
              </Button>
            )}
          </div>
        )}
        {data.trainers.length > 0 && (
          <p className="mt-3 text-xs text-muted-foreground">Обучающие на дату: {trainersLine(data.trainers)}</p>
        )}
        {data.status === "selected" && (
          <p className="mt-2 text-sm text-muted-foreground">Список на дату сформирован — выбранным назначено обучение.</p>
        )}
        {data.status === "closed" && (
          <p className="mt-2 text-sm text-muted-foreground">Волна закрыта без выбора — на эту дату из неё никто не записан.</p>
        )}
      </section>
      {canChoose && (
        <section className={card}>
          <h3 className="font-semibold">Окончательный выбор</h3>
          <p className="mt-1 text-xs text-muted-foreground">
            Отметьте, кого берёте на эту дату, и обучающего для каждого — взять можно и того, кто ещё не ответил. Выбранным
            придёт назначение обучения, остальным согласившимся — сообщение, что мест не хватило.
          </p>
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <label className="block space-y-1">
              <span className="block text-xs text-muted-foreground">Время</span>
              <input type="time" aria-label="Время обучения" className={cn(field, "w-32")} value={time}
                     onChange={(e) => setTime(e.target.value)} />
            </label>
            <label className="block min-w-0 flex-1 basis-40 space-y-1">
              <span className="block text-xs text-muted-foreground">Место</span>
              <input aria-label="Место обучения" placeholder="куда ехать" maxLength={100} className={field} value={place}
                     onChange={(e) => setPlace(e.target.value)} />
            </label>
          </div>
          {load.length > 0 ? (
            <ul className="mt-3 space-y-1.5 text-xs">
              {load.map(({ option, now }) => (
                <li key={option.id}
                    className={cn("flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5",
                                  now > 0 && option.current + now > option.recommended && "font-semibold text-wait")}>
                  <span className="min-w-0 truncate">{option.name}</span>
                  <span className="tabular-nums">
                    на дату {option.current}{now > 0 ? ` + ${now} ${plural(now, "выбран", "выбрано", "выбрано")}` : ""} из {option.recommended}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-xs text-muted-foreground">
              Обучающих на дату не отмечено — места считаются по одному на каждого, кого выберете.
            </p>
          )}
          <p className="mt-2 text-xs text-muted-foreground">
            Выбрано {mine.length}{data.seats > 0 ? ` · мест по рекомендации ${data.seats}` : ""}
            {over && " · кто-то из обучающих сверх рекомендуемых мест — это предупреждение, не запрет"}
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button className="press h-11 rounded-xl" disabled={!!busy || !ready} onClick={submit}>
              {busy === "select" ? <LoaderCircle className="animate-spin" /> : <ListChecks />}
              {force ? "Всё равно сформировать" : "Сформировать список"}{mine.length > 0 ? ` · ${mine.length}` : ""}
            </Button>
            <Button variant="ghost" className="press h-11 rounded-xl text-cancel hover:bg-cancel-soft hover:text-cancel" disabled={!!busy}
                    onClick={() => setAskClose(true)}><CalendarX /> Закрыть без выбора</Button>
          </div>
        </section>
      )}
      {open && !canWaves && (
        <p className="px-1 text-xs text-muted-foreground">
          Окончательный выбор и отправку волн делают те, у кого есть право «Массовые приглашения».
        </p>
      )}
      {/* №9: the chips filter the groups — only the matching ones (or their subset) stay on the screen */}
      {(!filter || filter === "can") && group("Я могу", can.filter((i) => i.active), !canChoose ? undefined : byTime
        ? "Сверху — кто ответил раньше. Отметьте галочками, кого берёте."
        : "Сверху — приоритетные анкеты, дальше по рейтингу (опыт, общение, удобные дни, ожидание); при равном — кто ответил раньше. Отметьте галочками, кого берёте.",
        (
          <div className="mt-3 flex rounded-xl bg-muted p-0.5" role="group" aria-label="Порядок списка «Я могу»">
            {([["rating", "По рейтингу"], ["time", "По времени ответа"]] as const).map(([k, label]) => (
              <button key={k} type="button" onClick={() => setByTime(k === "time")} aria-pressed={(k === "time") === byTime}
                      className={cn("press h-9 flex-1 rounded-lg px-2 text-sm font-semibold whitespace-nowrap",
                                    (k === "time") === byTime ? "bg-card shadow-lift" : "text-muted-foreground")}>
                {label}
              </button>
            ))}
          </div>
        ), canChoose)}
      {(!filter || filter === "cannot") && group("Я не могу", data.cannot.filter((i) => i.active), "Кандидаты остаются в онбординге — им предложат другую дату.")}
      {(!filter || ["waiting", "sending", "undelivered"].includes(filter)) && group(
        "Ждут ответа",
        data.waiting.filter((i) => i.active && (filter !== "sending" || i.sending)
          && (filter !== "undelivered" || i.delivered === false)),
        undefined, undefined, canChoose)}
      {(!filter) && group("Больше не в онбординге", left, "Этим кандидатам напоминания не уходят.")}
      {(!filter || filter === "selected") && group("Итог выбора", data.rest, "Выбранным назначено обучение — как при обычном назначении: те же подтверждения и напоминания.")}
      <AlertDialog open={askClose} onOpenChange={(o) => !o && setAskClose(false)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Закрыть волну без выбора?</AlertDialogTitle>
            <AlertDialogDescription>
              На эту дату из этой волны никто не записывается{c.can > 0
                ? `, ${c.can} ${plural(c.can, "согласившемуся", "согласившимся", "согласившимся")} придёт сообщение, что мест не хватило`
                : ""}. Приглашения и ответы останутся в истории.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Не закрывать</AlertDialogCancel>
            <Button className="press rounded-xl bg-cancel text-white hover:bg-cancel/90" disabled={!!busy} onClick={close}>
              {busy === "close" ? <LoaderCircle className="animate-spin" /> : <CalendarX />} Закрыть волну
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function InvitationRow({ i, draft, onCancel, form }: { i: Invitation; draft?: Draft; onCancel?: () => void; form?: React.ReactNode }) {
  const overdue = i.state === "overdue";
  // 18.12 (ТЗ онбординга §5): how the training of this choice ended later
  const ended = i.status === "selected" ? (i.ended ?? null) : null;
  const [label, color] = !i.active ? ["Не в онбординге", tone.muted]
    : ended ? [ended.kind === "no_show" ? "Неявка" : "Обучение отменено", tone.cancel]
    : i.status === "selected" ? ["Выбран", tone.go] : i.status === "not_selected" ? ["Не выбран", tone.muted]
    : i.status === "can" ? ["Я могу", tone.go] : i.status === "cannot" ? ["Я не могу", "bg-muted text-foreground"]
    : i.sending ? ["Отправляется…", tone.wait] : i.delivered === false ? ["Не доставлено", tone.cancel]
    : overdue ? [`Просрочено ${i.overdue_wait}`, tone.cancel] : ["Ждёт ответа", tone.wait];
  const lines: string[] = [];
  if (i.answered_at) {
    lines.push(`Ответил(а) ${mskShort(i.answered_at)} · ${soon(i.answer_minutes ?? 0)}`);
    if (i.answer_changes > 0) {
      lines.push(`Менял(а) ответ ${i.answer_changes} ${plural(i.answer_changes, "раз", "раза", "раз")}` + (i.answer_prev_title ? ` · до этого: ${i.answer_prev_title}` : ""));
    }
  } else if (i.status === "invited") {
    lines.push(i.sending ? "Сообщение отправляется…" : i.delivered === false ? "Сообщение не доставлено: бот не смог написать"
      : `Приглашение отправлено ${mskShort(i.invited_at)} · ждём ${i.wait}`);
    if (i.reminded) lines.push(`Напоминание отправлено ${mskShort(i.reminded_at)}`);
    if (overdue) lines.push(`Просрочено с ${mskShort(i.overdue_at)} · ${i.overdue_wait}`);
  }
  if (i.late_answer) lines.push(`Ответ после выбора: ${i.late_answer_title} (${mskShort(i.late_answered_at)})`);
  if (i.trainer) lines.push(`Обучающий: ${i.trainer.name}`);
  if (ended) {
    lines.push(ended.kind === "no_show" ? "Кандидат не пришёл на обучение" : "Обучение отменено");
    if (ended.text) lines.push(ended.text);
    if (ended.reason) lines.push(`Причина: ${ended.reason}`);
  }
  // 18.12 (the decision of the owner, question 8): «не могу» after the choice goes through the staff
  if (i.status === "selected" && !ended && i.late_answer === "cannot") {
    lines.push("После выбора: «Я не могу» — если кандидат не приедет, отмените обучение");
  }
  // 18.12 (ТЗ онбординга §6): where the rating's points come from
  if (i.rating) lines.push(whyRating(i.rating));
  lines.push(`Опыт: ${i.experience ?? "не заполнено"}`);
  if (!i.active && i.stage_title) lines.push(i.stage_title);
  return (
    <li className="rounded-2xl bg-muted/50 px-4 py-3">
      {/* with the tick of the choice the status stays on the line of the name — the rating goes below it */}
      <div className={draft ? "flex items-center gap-2" : "flex flex-wrap items-center justify-between gap-x-3 gap-y-1"}>
        {draft && (
          <button type="button" role="checkbox" aria-checked={draft.on} aria-label={`Взять на обучение: ${i.full_name}`}
                  onClick={draft.toggle}
                  className={cn(check, "shrink-0", draft.on ? "border-go bg-go text-white" : "border-muted-foreground/40 bg-card")}>
            {draft.on && <Check className="size-4" />}
          </button>
        )}
        <span className={draft ? "flex min-w-0 flex-1 basis-0 flex-wrap items-center gap-1.5"
                               : "flex min-w-0 max-w-full items-center gap-1.5"}>
          {i.priority && <Star className="size-3.5 shrink-0 fill-current text-primary" />}
          <button type="button" className="min-w-0 truncate text-left font-semibold underline-offset-2 hover:underline"
                  onClick={() => openProfile(i.username, i.telegram_id, i.full_name)}>{i.full_name}</button>
          <RatingChip r={i.rating} />
        </span>
        <span className={cn("shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold", color)}>{label}</span>
      </div>
      {draft?.on && (
        <label className="mt-2 block text-xs text-muted-foreground">Обучающий
          <select aria-label={`Обучающий для ${i.full_name}`} className={cn(field, "mt-1 h-10")}
                  value={draft.trainer} onChange={(e) => draft.setTrainer(Number(e.target.value))}>
            {draft.options.map((o) => <option key={o.id} value={o.id}>{o.name} — на дату {o.current} из {o.recommended}</option>)}
          </select>
        </label>
      )}
      {lines.map((text) => <p key={text} className="mt-0.5 text-xs text-muted-foreground">{text}</p>)}
      {onCancel && (
        <div className="mt-2">
          {form ?? (
            <Button size="sm" variant="secondary" className="press h-9 rounded-xl text-cancel hover:bg-cancel-soft hover:text-cancel"
                    onClick={onCancel}><CalendarX /> Отменить обучение</Button>
          )}
        </div>
      )}
    </li>
  );
}

/** 18.12 (ТЗ онбординга §5): the candidate's card — on which dates the person was invited and how they answered. */
export function InvitationsLine({ a }: { a: Application }) {
  const list = a.invitations ?? [];
  if (list.length === 0) return null;
  return (
    <p className="text-xs text-muted-foreground">
      Приглашения:{" "}
      {list.map((x, n) => (
        <span key={x.wave_id}>
          {n > 0 && " · "}
          <b className="font-semibold text-foreground">{dayMonth(x.date)}</b>
          {" — "}
          <b className={cn("font-semibold", x.status === "can" || x.status === "selected" ? "text-go" : x.overdue ? "text-cancel" : "")}>
            {x.status === "can" ? "может" : x.status === "cannot" ? "не может" : x.status === "selected" ? "выбран(а)"
              : x.status === "not_selected" ? "не выбран(а)" : x.overdue ? "просрочено" : "ждёт ответа"}
          </b>
          {x.changes > 0 ? ` (менял(а) ${x.changes} ${plural(x.changes, "раз", "раза", "раз")})` : ""}
        </span>
      ))}
    </p>
  );
}

/** The new wave: the date (the time and the place — from the last wave, both optional), the candidates who fit it —
 *  by the rating, with the filters (ТЗ онбординга §6) — the trainers of the date, the look of the message — and
 *  «Отправить». Nothing is written until the button. */
function WaveWizard({ onCancel, onSent }: { onCancel: () => void; onSent: (id: number) => void }) {
  const [date, setDate] = useState(addDays(moscowToday(), 3));
  // the material feeds a draft: a fresh copy would throw away what is already chosen
  const { data, error, loading, reload } = useLoad(() => api.admin.waveNew(date), [date], false);
  const [time, setTime] = useState("");
  const [place, setPlace] = useState("");
  const [chosen, setChosen] = useState<number[]>([]);
  const [trainers, setTrainers] = useState<{ id: number; recommended: number }[]>([]);
  const [q, setQ] = useState("");
  // 18.12 (ТЗ онбординга §6): the metro search, the questionnaire's filters and the order — by the rating first
  const [metro, setMetro] = useState("");
  const [cf, setCf] = useState<CandidateFilters>(noFilters);
  const [order, setOrder] = useState<"rating" | "new" | "wait">("rating");
  const { busy, run } = useAction();
  useEffect(() => {  // the material of the date: the last wave's time and place, everyone who fits, the ready trainers
    if (!data) return;
    setTime(data.time ?? "");
    setPlace(data.location ?? "");
    setChosen(data.candidates.filter((c) => !c.training_on).map((c) => c.id));
    setTrainers(data.trainers.filter((t) => t.ready).map((t) => ({ id: t.id, recommended: t.recommended })));
  }, [data]);
  const [slow, setSlow] = useState({ time, place });  // the preview asks the server after a pause in typing
  useEffect(() => {
    const id = window.setTimeout(() => setSlow({ time, place }), 400);
    return () => window.clearTimeout(id);
  }, [time, place]);
  const preview = useLoad(() => api.admin.wavePreview(date, slow.time, slow.place), [date, slow.time, slow.place], false);
  const list = useMemo(() => {
    const qq = q.trim().toLowerCase(), mq = metro.trim().toLowerCase();
    const chosen = order === "new" ? byNewest : order === "wait" ? byWaited : byRating;
    // the ⭐ ones come first — as on every onboarding list — then the chosen order
    const prio = (c: WaveCandidate) => Number(!!c.priority);
    return (data?.candidates ?? [])
      .filter((c) => (!qq || c.full_name.toLowerCase().includes(qq) || `@${c.username ?? ""}`.includes(qq))
        && (!mq || c.metro.toLowerCase().includes(mq)) && fits(c, cf))
      .sort((a, b) => prio(b) - prio(a) || chosen(a, b));
  }, [data, q, metro, cf, order]);
  const filtered = filtersOn(cf) || !!metro.trim() || !!q.trim();
  const candidates = data?.candidates ?? [];
  const toggle = (id: number) => setChosen(chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id]);
  // «Отметить все» / «Снять все» — about what is on the screen now; those hidden by the filters stay as they are
  const allOn = list.length > 0 && list.every((c) => chosen.includes(c.id));
  const markAll = () => setChosen(allOn
    ? chosen.filter((id) => !list.some((c) => c.id === id))
    : [...new Set([...chosen, ...list.map((c) => c.id)])]);
  const ready = trainers;
  const others = (id: number) => ready.filter((t) => t.id !== id);
  const switchTrainer = (t: { id: number }) =>
    setTrainers(ready.some((x) => x.id === t.id) ? others(t.id) : [...others(t.id), { id: t.id, recommended: 1 }]);
  const stepTrainer = (id: number, recommended: number, by: number) =>
    setTrainers([...others(id), { id, recommended: Math.min(20, Math.max(1, recommended + by)) }]);
  const send = async () => {
    try {
      const sent = await run("send", (k) => api.admin.sendWave(
        { date, time: time || null, location: place.trim() || null, candidates: chosen, trainers: ready }, k),
        `Волна отправлена: ${chosen.length} ${plural(chosen.length, "кандидат", "кандидата", "кандидатов")}`);
      if (sent) onSent(sent.wave.id);
    } catch (e) {
      if (e instanceof ApiError && e.code === "not_available") void reload();  // the list of the date has changed — show it
    }
  };
  const stepButton = "press grid size-9 shrink-0 place-items-center rounded-xl bg-card hover:bg-secondary disabled:opacity-50";
  const section = "rounded-3xl bg-card p-5 shadow-lift md:p-6";
  return (
    <div className="space-y-3">
      <section className={section}>
        <h3 className="font-semibold">Новая волна</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          Кандидатам придёт сообщение с кнопками «Я могу» и «Я не могу». Подходят те, у кого этот день недели в «Удобных днях».
        </p>
        <label className="mt-3 block space-y-1"><span className="block text-xs text-muted-foreground">Дата обучения</span>
          <DateInput aria-label="Дата обучения" min={moscowToday()} className={field} value={date}
                 onChange={(e) => e.target.value && setDate(e.target.value)} />
        </label>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <label className="block space-y-1"><span className="block text-xs text-muted-foreground">Время</span>
            <input type="time" aria-label="Время" className={cn(field, "h-10 w-32")} value={time} onChange={(e) => setTime(e.target.value)} />
          </label>
          <label className="block min-w-0 flex-1 basis-40 space-y-1"><span className="block text-xs text-muted-foreground">Место</span>
            <input aria-label="Место" list="wave-points" placeholder="не обязательно" maxLength={100} className={cn(field, "h-10")}
                   value={place} onChange={(e) => setPlace(e.target.value)} />
            <datalist id="wave-points">{(data?.points ?? []).map((p) => <option key={p} value={p} />)}</datalist>
          </label>
        </div>
        {error && <p className="mt-2 text-sm text-cancel">{error.message}</p>}
        {!data && !error && <Skeleton className="mt-3 h-10 rounded-xl" />}
        {data && !error && (
          <p className="mt-3 text-sm text-muted-foreground">
            {loading ? "Считаем, кто подходит…" : `${data.date_text}, ${data.weekday} · подходит ${candidates.length} ${plural(candidates.length, "кандидат", "кандидата", "кандидатов")}`}
          </p>
        )}
      </section>

      {/* another date is being read — the lists of the old one must not be sent */}
      {loading && !error && <Skeleton className="h-48 rounded-3xl" />}
      {data && !loading && !error && (
        <>
          <section className={section}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="font-semibold">Кандидаты · отмечено {chosen.length}</h3>
              <Button variant="ghost" size="sm" className="h-9 rounded-xl" disabled={!!busy || list.length === 0} onClick={markAll}>
                {allOn ? "Снять все" : "Отметить все"}
              </Button>
            </div>
            <p className="mt-1 text-xs text-muted-foreground">
              Сверху — приоритетные анкеты, дальше по рейтингу: опыт работы, общение, удобные дни и время ожидания. Отметить можно любого.
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <label className="relative min-w-0 flex-1 basis-44">
                <Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <input aria-label="Поиск по имени" placeholder="Поиск по имени или @username" value={q}
                       onChange={(e) => setQ(e.target.value.slice(0, 40))} className={cn(field, "pl-9")} />
              </label>
              <label className="relative min-w-0 flex-1 basis-40">
                <Search className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                <input aria-label="Метро содержит" placeholder="Метро" maxLength={30} value={metro}
                       onChange={(e) => setMetro(e.target.value)} className={cn(field, "pl-9")} />
              </label>
            </div>
            <details className="group" open={filtered || undefined}>
              <summary className="cursor-pointer py-2 text-sm font-semibold">Фильтры и сортировка{filtered ? " · включены" : ""}</summary>
              <div className="space-y-3 text-sm">
                <CandidateFilterRows f={cf} set={setCf} sales={data.sales} />
                <div className="flex flex-wrap items-center gap-2">
                  <span className="w-28 text-muted-foreground">Сортировка</span>
                  <select aria-label="Сортировка" className={cn(field, "h-10 w-auto min-w-0 max-w-full")} value={order}
                          onChange={(e) => setOrder(e.target.value as typeof order)}>
                    <option value="rating">по рейтингу</option>
                    <option value="new">сначала новые</option>
                    <option value="wait">кто дольше ждёт</option>
                  </select>
                  {filtered && (
                    <Button variant="ghost" size="sm" className="rounded-lg" onClick={() => { setCf(noFilters); setMetro(""); setQ(""); }}>
                      Сбросить
                    </Button>
                  )}
                </div>
              </div>
            </details>
            {candidates.length === 0 ? (
              <p className="mt-3 text-sm text-muted-foreground">На этот день недели нет активных кандидатов.</p>
            ) : list.length === 0 ? (
              <p className="mt-3 text-sm text-muted-foreground">Под фильтры никто не подходит.</p>
            ) : (
              <ul className="mt-3 space-y-2">
                {list.map((c) => {
                  const on = chosen.includes(c.id);
                  return (
                    <li key={c.id} className={cn("rounded-2xl px-4 py-3", on && "bg-go-soft")}>
                      <button type="button" aria-pressed={on} onClick={() => toggle(c.id)} className="flex w-full items-start gap-3 text-left">
                        <span className={cn(check, "mt-0.5", on ? "border-go bg-go text-white" : "border-muted-foreground/40")}>
                          {on && <Check className="size-4" />}
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center justify-between gap-2">
                            <span className="flex min-w-0 items-center gap-1.5 font-semibold">
                              <span className="min-w-0 truncate">{c.full_name}</span>
                              {c.priority && <Star className="size-3.5 shrink-0 fill-current text-primary" />}
                            </span>
                            <RatingChip r={c.rating} />
                          </span>
                          <span className="block text-xs text-muted-foreground">
                            {c.age} {plural(c.age, "год", "года", "лет")} · м. {c.metro} · навыки {c.communication}/10
                          </span>
                          <span className="block text-xs text-muted-foreground">Опыт: {c.experience ?? "не заполнено"}</span>
                          <span className="block text-xs text-muted-foreground">{whyRating(c.rating)}</span>
                          {c.training_on && <span className="block text-xs text-wait">Обучение уже назначено на {dayMonth(c.training_on)}</span>}
                          {c.invited && (
                            <span className="block text-xs text-wait">
                              Уже приглашён(а) на эту дату: {c.invited.answer === "can" ? "может" : c.invited.answer === "cannot" ? "не может" : "ждёт ответа"}
                            </span>
                          )}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className={section}>
            <h3 className="font-semibold">Обучающие на дату</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              Отметьте, кто готов обучать в этот день, и скольким кандидатам каждый готов помочь — по умолчанию одному.
              Список сохранится и во вкладке «Обучающие».
            </p>
            <ul className="mt-4 space-y-2">
              {data.trainers.map((t) => {
                const mine = ready.find((x) => x.id === t.id);
                return (
                  <li key={t.id} className="rounded-2xl bg-muted/50 px-4 py-3">
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0">
                        <button type="button" className="block max-w-full truncate py-0.5 text-left font-semibold underline-offset-2 hover:underline"
                                onClick={() => openProfile(t.username, t.telegram_id, t.name)}>{t.name}</button>
                        <p className="text-xs text-muted-foreground">записано на дату: {t.current}</p>
                      </div>
                      <label className="flex shrink-0 items-center gap-2 text-sm font-semibold">
                        <Switch checked={!!mine} onCheckedChange={() => switchTrainer(t)} />
                        Готов
                      </label>
                    </div>
                    {mine && (
                      <div className="mt-2 flex items-center justify-between gap-3">
                        <span className="text-sm text-muted-foreground">Рекомендуется</span>
                        <div className="flex items-center gap-1" role="group" aria-label="Рекомендуемое число кандидатов">
                          <button type="button" aria-label="Меньше" className={stepButton} disabled={mine.recommended <= 1}
                                  onClick={() => stepTrainer(t.id, mine.recommended, -1)}><Minus className="size-4" /></button>
                          <span className="w-8 text-center font-semibold tabular">{mine.recommended}</span>
                          <button type="button" aria-label="Больше" className={stepButton} disabled={mine.recommended >= 20}
                                  onClick={() => stepTrainer(t.id, mine.recommended, 1)}><Plus className="size-4" /></button>
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          </section>

          <section className={section}>
            <h3 className="font-semibold">Сообщение кандидатам</h3>
            <p className="whitespace-pre-line mt-3 rounded-2xl bg-muted/50 px-4 py-3 text-sm">
              {preview.data?.text ?? "…"}
            </p>
            <p className="mt-2 text-xs text-muted-foreground">
              Кнопки «Я могу» и «Я не могу» бот добавляет сам. Текст меняется в настройках сообщений.
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Button className="h-11 rounded-xl" disabled={!!busy || chosen.length === 0} onClick={send}>
                {busy === "send" ? <LoaderCircle className="animate-spin" /> : <Send />} Отправить {chosen.length}{" "}
                {plural(chosen.length, "кандидату", "кандидатам", "кандидатам")}
              </Button>
              <Button variant="ghost" className="h-11 rounded-xl" disabled={!!busy} onClick={onCancel}>Отмена</Button>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
