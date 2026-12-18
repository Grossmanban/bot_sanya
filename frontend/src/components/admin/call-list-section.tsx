"use client";

import { DateInput } from "@/components/ui/date-input";

import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  CalendarPlus, Check, ChevronDown, ChevronRight, History, LoaderCircle, Megaphone, MessageCircle, PhoneOff, Search, X,
} from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerClose, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  api, ApiError, newKey, ROLE_TITLES,
  type CallLine, type CallPerson, type CallResult, type Capability, type Contact, type Shift, type User,
} from "@/lib/api";
import { STATUS_META, WEEKDAYS, addDays, dayMonth, parseDay, timeRange } from "@/lib/format";
import { moscowToday, useLoad } from "@/lib/hooks";
import { refreshPending } from "@/lib/pending";
import { haptic, openProfile, tapHaptic } from "@/lib/telegram";
import { TONE_CHIP } from "@/lib/tone";
import { useWide } from "@/lib/use-media";
import { cn } from "@/lib/utils";
import { Avatar } from "../avatar";
import { PhonePill } from "../phone-pill";
import { VolumeStepper } from "../schedule/volume-stepper";
import { MemberSheet } from "./team-section";

/** What the call ended with: the word, the chip's colour (one scale for the whole app — only status emblems are
 * bright) and the place in the list: those who still need a call stand above the ones already decided. */
const RESULTS: Record<CallResult, { label: string; chip: string; dot: string; rank: number }> = {
  later: { label: "Перезвонить", chip: TONE_CHIP.wait, dot: "bg-wait", rank: 1 },
  no_answer: { label: "Не берёт", chip: TONE_CHIP.archive, dot: "bg-idle", rank: 2 },
  wrong: { label: "Неверный номер", chip: TONE_CHIP.bad, dot: "bg-cancel", rank: 3 },
  yes: { label: "Выйдет", chip: TONE_CHIP.ok, dot: "bg-go", rank: 4 },
  no: { label: "Не выйдет", chip: TONE_CHIP.bad, dot: "bg-cancel", rank: 5 },
};
/** The order of the buttons under the person: from the best outcome to the worst */
const ORDER: CallResult[] = ["yes", "no", "later", "no_answer", "wrong"];
const GOING = ["active", "restored", "awaiting_approval"];
type Filter = "all" | "unset" | CallResult;
const ASK_MS = 10 * 60 * 1000; // the server's pause between two «Попросить номер» to one person (calllist.ASK_GAP_MIN)

/** 10.12 (просьба заказчика): «Обзвон» — the team for one day in one list: a tap on the number starts the call,
 * a tap marks the result, «В график» puts the person in the schedule right here. Filters — by network, by
 * result, by name; the progress and the history stay. People without a number are apart, at the end. */
export function CallListSection({ me, caps, onChanged }: { me: User; caps: Capability[]; onChanged: () => void }) {
  const today = moscowToday();
  const [day, setDay] = useState(() => addDays(today, 1));
  const { data, setData, reload, loading } = useLoad(() => api.admin.callList(day), [day]);
  const [network, setNetwork] = useState("all");
  const [filter, setFilter] = useState<Filter>("unset");
  const [query, setQuery] = useState("");
  const [withIdle, setWithIdle] = useState(false);
  const [asked, setAsked] = useState<number | null>(null); // whose result buttons are open before the first call
  const [wrongOf, setWrongOf] = useState<number | null>(null);
  const [scheduling, setScheduling] = useState<CallPerson | null>(null);
  const [selected, setSelected] = useState<User | null>(null);
  const [historyOf, setHistoryOf] = useState<number | null>(null);
  const [history, setHistory] = useState<CallLine[]>([]);
  const [askedAt, setAskedAt] = useState<Record<number, number>>({}); // when the number was asked for, per person
  const [, setClock] = useState(0);
  const [asking, setAsking] = useState(false);
  const wasAsked = (id: number) => { const at = askedAt[id]; return !!at && Date.now() - at < ASK_MS; };
  const noteAsked = (id: number) => {
    setAskedAt((a) => ({ ...a, [id]: Date.now() }));
    window.setTimeout(() => setClock((n) => n + 1), ASK_MS + 1000); // the button is back when the server asks again
  };
  const past = day < today;

  // back from the dialer (the Mini App is shown again) or another manager marked something — the list is fresh
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") void reload();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [reload]);

  const idle = (p: CallPerson) => p.work_status !== "working" || p.account_state === "paused";
  const scoped = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (data?.items ?? []).filter((p) => {
      if (!withIdle && idle(p)) return false;
      if (network === "none" ? p.network_id != null : network !== "all" && String(p.network_id) !== network) return false;
      return !q || `${p.name} ${p.username ?? ""}`.toLowerCase().includes(q);
    });
  }, [data, network, query, withIdle]);
  const count = (r: Filter) => scoped.filter((p) => (r === "all" ? true : r === "unset" ? !p.call?.result : p.call?.result === r)).length;
  const shown = scoped
    .filter((p) => (filter === "all" ? true : filter === "unset" ? !p.call?.result : p.call?.result === filter))
    .sort((a, b) => (a.contacts.length ? 0 : 9) - (b.contacts.length ? 0 : 9)
      || (a.call?.result ? RESULTS[a.call.result].rank : 0) - (b.call?.result ? RESULTS[b.call.result].rank : 0)
      || a.name.localeCompare(b.name, "ru"));
  const withNumber = shown.filter((p) => p.contacts.length > 0);
  const noNumber = shown.filter((p) => p.contacts.length === 0);
  // the progress is about those who can be called at all
  const callable = scoped.filter((p) => p.contacts.length > 0);
  const decided = callable.filter((p) => p.call?.result);
  const nets = useMemo(() => {
    const m = new Map<number, { name: string; count: number }>();
    for (const p of data?.items ?? []) {
      if (idle(p) && !withIdle) continue;
      if (p.network && p.network_id != null) {
        const n = m.get(p.network_id) ?? { name: p.network, count: 0 };
        n.count += 1;
        m.set(p.network_id, n);
      }
    }
    return [...m].sort((a, b) => a[1].name.localeCompare(b[1].name, "ru"));
  }, [data, withIdle]);
  const noNet = (data?.items ?? []).filter((p) => p.network_id == null && (withIdle || !idle(p))).length;
  const idleCount = (data?.items ?? []).filter(idle).length;
  const summary = (["yes", "later", "no_answer", "no"] as CallResult[])
    .map((r) => ({ r, n: count(r) })).filter((x) => x.n > 0)
    .map((x) => `${RESULTS[x.r].label.toLowerCase()} ${x.n}`).join(" · ");

  function patch(id: number, change: (p: CallPerson) => CallPerson) {
    setData((d) => (d ? { ...d, items: d.items.map((p) => (p.id === id ? change(p) : p)) } : d));
  }

  /** The attempt is written down at once; the tel: anchor of the pill opens the dialer — back in the app the
   * card asks how it went. */
  function call(p: CallPerson, c: Contact) {
    setAsked(p.id);
    setWrongOf(null);
    api.admin.callStart(p.id, day, c.id, newKey())
      .then((res) => {
        if (res.call) patch(p.id, (x) => ({ ...x, call: res.call, attempts: x.attempts + 1 }));
      })
      .catch(() => undefined); // the number is dialled anyway; the result can be marked without the attempt
  }

  async function mark(p: CallPerson, result: CallResult, contactId: number | null) {
    haptic("success");
    setWrongOf(null);
    patch(p.id, (x) => ({
      ...x,
      attempts: x.attempts || 1,
      call: { id: x.call?.id ?? 0, result, note: null, contact_id: contactId, caller: x.call?.caller ?? null,
        started_at: x.call?.started_at ?? new Date().toISOString(), decided_at: new Date().toISOString() },
    }));
    try {
      const res = await api.admin.callResult(p.id, day, result, contactId, null, newKey());
      patch(p.id, (x) => ({ ...x, call: res.call ?? x.call, contacts: res.removed ? res.contacts : x.contacts }));
      if (res.removed) toast.success(`Номер ${res.removed.pretty} снят — сотрудник получит просьбу указать верный`);
      void refreshPending();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Не удалось отметить — попробуйте ещё раз");
      void reload();
    }
  }

  function choose(p: CallPerson, result: CallResult) {
    if (result !== "wrong") return void mark(p, result, null);
    // «Неверный номер» снимает номер — сначала подтверждение (и выбор, какой именно, когда их несколько)
    setWrongOf((cur) => (cur === p.id ? null : p.id));
  }

  async function showHistory(p: CallPerson) {
    if (historyOf === p.id) return setHistoryOf(null);
    try {
      const res = await api.admin.callHistory(p.id);
      setHistory(res.items);
      setHistoryOf(p.id);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "История недоступна");
    }
  }

  /** Someone without a number: a tap sends them a personal message in the bot asking for the contacts. */
  async function ask(p: CallPerson): Promise<boolean> {
    try {
      await api.admin.callAskNumber(p.id, newKey());
      noteAsked(p.id);
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.code === "asked_recently") {
        noteAsked(p.id); // asked minutes ago — the server doesn't send twice
        return false;
      }
      toast.error(e instanceof ApiError ? e.message : "Не удалось отправить — попробуйте ещё раз");
      return false;
    }
  }

  async function askAll(people: CallPerson[]) {
    tapHaptic();
    setAsking(true);
    let sent = 0;
    for (const p of people) if (await ask(p)) sent += 1;
    setAsking(false);
    haptic(sent ? "success" : "error");
    toast.message(sent ? `Попросили номер у ${sent} ${sent === 1 ? "человека" : "человек"} — им придёт сообщение в боте`
      : "Напоминание уже отправлено несколько минут назад");
  }

  const chips = [
    { label: "Сегодня", value: today },
    { label: "Завтра", value: addDays(today, 1) },
    { label: "Послезавтра", value: addDays(today, 2) },
  ];
  const { weekday } = parseDay(day);
  const pct = callable.length ? Math.round((decided.length / callable.length) * 100) : 0;
  const card = (p: CallPerson) => (
    <PersonCard key={p.id} p={p} past={past} open={asked === p.id} wrong={wrongOf === p.id} historyOpen={historyOf === p.id}
                history={history} onOpen={() => { tapHaptic(); setAsked((cur) => (cur === p.id ? null : p.id)); }}
                onCall={(c) => call(p, c)} onMark={(r) => choose(p, r)} onWrong={(cid) => void mark(p, "wrong", cid)}
                onWrongCancel={() => setWrongOf(null)}
                onSchedule={() => setScheduling(p)}
                onPick={() => setSelected(p)} onHistory={() => void showHistory(p)}
                asked={wasAsked(p.id)} onAsk={() => { tapHaptic(); void ask(p).then((ok) => ok && haptic("success")); }} />
  );

  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-card p-4 shadow-lift md:p-5">
        <div className="flex flex-wrap gap-2">
          {chips.map((c) => (
            <button key={c.label} type="button" onClick={() => setDay(c.value)}
                    className={cn("press rounded-full px-3.5 py-2 text-sm font-semibold whitespace-nowrap",
                                  day === c.value ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {c.label}
            </button>
          ))}
          <DateInput aria-label="Другая дата" value={day} onChange={(e) => e.target.value && setDay(e.target.value)}
                 className="h-9 min-w-0 max-w-full rounded-full border-0 bg-muted px-4 text-sm outline-none" />
        </div>
        <h2 className="mt-4 font-display text-xl font-semibold break-words">{WEEKDAYS[weekday]}, {dayMonth(day)}</h2>
        {!loading && data && (
          <>
            <div className="mt-3">
              <span className="text-sm font-semibold tabular">Обзвонено {decided.length} из {callable.length}</span>
              <div className="mt-2 h-2 overflow-hidden rounded-full bg-muted" role="progressbar"
                   aria-valuemin={0} aria-valuemax={callable.length} aria-valuenow={decided.length}>
                <div className={cn("h-full rounded-full bg-primary transition-all duration-500", decided.length === callable.length && callable.length > 0 && "bg-go")}
                     style={{ width: `${pct}%` }} />
              </div>
              {summary && <p className="mt-2 text-sm text-muted-foreground">{summary}</p>}
              {noNumber.length > 0 && (
                <p className="mt-2 text-sm text-muted-foreground">
                  Без номера — {noNumber.length} {noNumber.length === 1 ? "человек" : "человека"}: попросите указать контакты в «Профиль → Контакты для связи».
                </p>
              )}
            </div>
            <div className="mt-3 flex flex-wrap gap-2">
              <Chip active={filter === "all"} onClick={() => setFilter("all")}>Все {count("all")}</Chip>
              <Chip active={filter === "unset"} onClick={() => setFilter("unset")}>Не отмечено {count("unset")}</Chip>
              {ORDER.map((r) => (r === "wrong" && count(r) === 0 ? null : (
                <Chip key={r} active={filter === r} onClick={() => setFilter(r)} dot={RESULTS[r].dot}>
                  {RESULTS[r].label} {count(r)}
                </Chip>
              )))}
            </div>
          </>
        )}
      </section>

      {(nets.length > 0 || noNet > 0 || idleCount > 0) && (
        <section className="space-y-3 rounded-3xl bg-card p-4 shadow-lift md:p-5">
          <label className="flex h-12 items-center gap-2 rounded-2xl bg-muted px-4">
            <Search className="size-4 shrink-0 text-muted-foreground" />
            <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground" placeholder="Поиск по имени или @username"
                   value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          {(nets.length > 1 || noNet > 0) && (
            <div className="flex flex-wrap gap-2">
              <Chip active={network === "all"} onClick={() => setNetwork("all")}>Все сети</Chip>
              {nets.map(([id, n]) => (
                <Chip key={id} active={network === String(id)} onClick={() => setNetwork(String(id))}>{n.name} {n.count}</Chip>
              ))}
              {noNet > 0 && <Chip active={network === "none"} onClick={() => setNetwork("none")}>Без сети {noNet}</Chip>}
            </div>
          )}
          {idleCount > 0 && (
            <label className="flex cursor-pointer items-center gap-3 text-sm">
              <Switch checked={withIdle} onCheckedChange={setWithIdle} aria-label="Показать не работающих" />
              <span className="text-muted-foreground">Показать не работающих и на паузе — {idleCount}</span>
            </label>
          )}
        </section>
      )}

      {past && shown.length > 0 && (
        <p className="rounded-2xl bg-muted px-4 py-3 text-sm text-muted-foreground">Прошедший день — только для просмотра: результаты и график меняют в честь сегодняшнего и будущих дней.</p>
      )}

      {!data ? (
        <Skeleton className="h-64 rounded-3xl" />
      ) : data.items.length === 0 ? (
        <p className="rounded-3xl bg-card p-6 text-sm text-muted-foreground shadow-lift">В вашей команде пока никого, кому можно позвонить.</p>
      ) : shown.length === 0 ? (
        <p className="rounded-3xl bg-card p-6 text-sm text-muted-foreground shadow-lift">Здесь никого не осталось — смена фильтра или поиска вернёт остальных.</p>
      ) : (
        <>
          <div className="space-y-3">{withNumber.map(card)}</div>
          {noNumber.length > 0 && (
            <section className="space-y-3 rounded-3xl bg-wait-soft/60 p-4 md:p-5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="font-semibold text-wait">Нет номера — {noNumber.length}</h3>
                {!past && noNumber.length > 1 && (
                  <Button variant="secondary" className="press h-10 rounded-2xl px-3.5 text-sm font-semibold"
                          disabled={asking || noNumber.every((p) => wasAsked(p.id) || p.contacts_pending)}
                          onClick={() => void askAll(noNumber.filter((p) => !wasAsked(p.id) && !p.contacts_pending))}>
                    {asking ? <LoaderCircle className="animate-spin" /> : <Megaphone />} Попросить у всех
                  </Button>
                )}
              </div>
              <p className="text-sm text-muted-foreground">Дозвониться нельзя: человек ещё не указал контакты или номер оказался неверным.</p>
              <div className="space-y-3">{noNumber.map(card)}</div>
            </section>
          )}
        </>
      )}

      {scheduling && (
        <ScheduleSheet person={scheduling} day={day} today={today} onClose={() => setScheduling(null)} onDone={(shift) => {
          patch(scheduling.id, (x) => ({ ...x, shift }));
          setScheduling(null);
          onChanged();
        }} />
      )}
      <MemberSheet user={selected} me={me} caps={caps} onClose={() => setSelected(null)}
                   onChanged={() => { setSelected(null); void reload(); onChanged(); }} onUpdated={() => void reload()} />
    </div>
  );
}

function Chip({ active, onClick, dot, children }: { active: boolean; onClick: () => void; dot?: string; children: ReactNode }) {
  return (
    <button type="button" onClick={() => { tapHaptic(); onClick(); }}
            className={cn("press inline-flex items-center gap-1.5 rounded-full px-3.5 py-2 text-sm font-semibold whitespace-nowrap transition-colors",
                          active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground hover:text-foreground")}>
      {dot && <span className={cn("size-2 shrink-0 rounded-full", dot)} />}
      {children}
    </button>
  );
}

function PersonCard({ p, past, open, wrong, historyOpen, history, asked, onOpen, onCall, onMark, onWrong, onWrongCancel, onSchedule, onPick,
  onHistory, onAsk }: {
  p: CallPerson; past: boolean; open: boolean; wrong: boolean; historyOpen: boolean; history: CallLine[]; asked: boolean;
  onOpen: () => void; onCall: (c: Contact) => void; onMark: (r: CallResult) => void; onWrong: (contactId: number) => void;
  onWrongCancel: () => void; onSchedule: () => void; onPick: () => void; onHistory: () => void; onAsk: () => void;
}) {
  const meta = p.call?.result ? RESULTS[p.call.result] : null;
  const going = !!p.shift && GOING.includes(p.shift.status);
  const caption = [p.network, p.role !== "employee" ? ROLE_TITLES[p.role] : null,
    p.work_status !== "working" ? "не работает" : null, p.account_state === "paused" ? "пауза" : null].filter(Boolean).join(" · ");
  const shiftLine = !p.shift ? "В графике не отмечен"
    : going ? `В графике: ${[timeRange(p.shift), p.shift.location, p.shift.volume ? `${p.shift.volume} шт.` : null].filter(Boolean).join(", ")}`
      : STATUS_META[p.shift.status].label;
  const showMarks = !past && p.contacts.length > 0 && (open || !!p.call);
  // without a number there are no call buttons under the name — the status stands there, and the name stays whole
  const statusBelow = !!meta && p.contacts.length === 0;
  const pendingBelow = !meta && p.contacts.length === 0 && p.contacts_pending;
  return (
    <article className="rounded-3xl bg-card p-4 shadow-lift md:p-5">
      <button type="button" onClick={onPick} className="press flex w-full items-center gap-3 text-left">
        <Avatar user={p} className="size-11 rounded-xl text-sm" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-semibold">{p.name}</span>
          {caption && <span className="block truncate text-xs text-muted-foreground">{caption}</span>}
          {statusBelow && (
            <span className={cn("mt-1.5 inline-block rounded-full px-2.5 py-1 text-xs font-semibold", meta.chip)}>{meta.label}</span>
          )}
          {pendingBelow && (
            <span className="mt-1.5 inline-block rounded-full bg-wait-soft px-2.5 py-1 text-xs font-semibold text-wait">Номер на проверке</span>
          )}
        </span>
        {meta ? (
          !statusBelow && (
            <span className={cn("shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold", meta.chip)}>{meta.label}</span>
          )
        ) : p.call ? (
          <span className="shrink-0 rounded-full bg-wait-soft px-2.5 py-1 text-xs font-semibold text-wait">Звонок идёт</span>
        ) : (
          <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
        )}
      </button>

      <p className={cn("mt-2.5 text-sm", going ? "text-foreground" : "text-muted-foreground")}>{shiftLine}</p>

      {p.contacts.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-2">
          {p.contacts.map((c) => (
            <PhonePill key={c.id} pretty={c.pretty} tel={c.tel} label={c.primary ? "основной" : c.label} name={p.name} solid={c.primary}
                       onCall={() => onCall(c)} copy={false} />
          ))}
        </div>
      )}

      {wrong && (
        <div className="row-in mt-3 rounded-2xl bg-cancel-soft p-3">
          <p className="text-sm font-semibold">Номер точно неверный?</p>
          <p className="mt-1 text-sm text-muted-foreground">
            {p.contacts.length > 1 ? "Выберите, какой номер снять. " : "Номер будет снят. "}
            Человек получит просьбу указать новый — пока он не укажет, дозвониться до него нельзя.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {p.contacts.map((c) => (
              <button key={c.id} type="button" onClick={() => onWrong(c.id)}
                      aria-label={`Снять номер ${c.pretty} — он неверный`}
                      className="press inline-flex h-10 items-center gap-2 rounded-full bg-card px-3.5 text-sm font-semibold tabular">
                <PhoneOff className="size-4 text-cancel" /> {c.pretty}
              </button>
            ))}
            <button type="button" onClick={onWrongCancel}
                    className="press inline-flex h-10 items-center rounded-full px-3.5 text-sm font-semibold text-muted-foreground hover:text-foreground">
              Отмена
            </button>
          </div>
        </div>
      )}

      {!past && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          {p.contacts.length > 0 && !showMarks && (
            <Button variant="ghost" className="press h-11 rounded-2xl px-3 text-[15px] font-semibold" onClick={onOpen}>
              Отметить результат <ChevronDown className="size-4" />
            </Button>
          )}
          {showMarks && (
            <div className="flex w-full flex-wrap gap-2">
              {ORDER.map((r) => (
                <button key={r} type="button" onClick={() => onMark(r)} aria-pressed={p.call?.result === r}
                        className={cn("press inline-flex h-10 items-center gap-1.5 rounded-full px-3.5 text-sm font-semibold transition-colors",
                                      p.call?.result === r ? RESULTS[r].chip : "bg-muted text-muted-foreground hover:text-foreground")}>
                  {p.call?.result === r && <Check className="size-4" />}
                  {RESULTS[r].label}
                </button>
              ))}
            </div>
          )}
          {p.contacts.length > 0 && !going && (
            <Button variant="secondary" className="press h-11 rounded-2xl px-4 text-[15px] font-semibold"
                    onClick={() => { tapHaptic(); onSchedule(); }}>
              <CalendarPlus /> В график
            </Button>
          )}
          {going && (
            <Button variant="secondary" className="press h-11 rounded-2xl px-4 text-[15px] font-semibold" onClick={() => { tapHaptic(); onSchedule(); }}>
              <CalendarPlus /> Изменить время и точку
            </Button>
          )}
          {!past && p.contacts.length === 0 && !p.contacts_pending && (
            <Button variant="secondary" className="press h-11 rounded-2xl px-4 text-[15px] font-semibold" disabled={asked}
                    onClick={onAsk}>
              {asked ? <Check /> : <Megaphone />} {asked ? "Попросили номер" : "Попросить номер"}
            </Button>
          )}
          <Button variant="ghost" className="press h-11 rounded-2xl px-3 text-[15px] font-semibold"
                  onClick={() => { tapHaptic(); openProfile(p.username, p.telegram_id, p.name); }}>
            <MessageCircle /> Написать
          </Button>
          <Button variant="ghost" className="press h-11 rounded-2xl px-3 text-[15px] font-semibold" onClick={onHistory}>
            <History /> История
          </Button>
        </div>
      )}

      {historyOpen && (
        <ul className="row-in mt-3 space-y-2 rounded-2xl bg-muted/50 p-3 text-sm">
          {history.length === 0 && <li className="text-muted-foreground">Звонков ещё не было.</li>}
          {history.map((h) => (
            <li key={h.id} className="flex flex-wrap items-baseline gap-x-2">
              <span className="tabular text-muted-foreground">{h.started_at.slice(8, 10)}.{h.started_at.slice(5, 7)} {h.started_at.slice(11, 16)}</span>
              {h.result ? (
                <span className={cn("rounded-full px-2 py-0.5 text-xs font-semibold", RESULTS[h.result].chip)}>{RESULTS[h.result].label}</span>
              ) : (
                <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-semibold text-muted-foreground">без результата</span>
              )}
              {h.note && <span className="break-words">{h.note}</span>}
              {h.caller && <span className="ml-auto text-xs text-muted-foreground">{h.caller}</span>}
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

/** «В график» right from the call: the day, the time, the volume and (if known) the point. The person gets a
 * message about the shift; an existing shift of that day is corrected, a day off gives way to it. */
function ScheduleSheet({ person, day, today, onClose, onDone }: {
  person: CallPerson; day: string; today: string; onClose: () => void; onDone: (shift: Shift | null) => void;
}) {
  const wide = useWide();
  const [date, setDate] = useState(day);
  const [start, setStart] = useState(person.shift?.start_time ?? "10:00");
  const [end, setEnd] = useState(person.shift?.end_time ?? "18:00");
  const [volume, setVolume] = useState(person.shift?.volume ? String(person.shift.volume) : "20");
  const [location, setLocation] = useState(person.shift?.location ?? "");
  const [busy, setBusy] = useState(false);
  const points = useLoad(() => api.points(), []);
  const chips = [
    { label: "Сегодня", value: today },
    { label: "Завтра", value: addDays(today, 1) },
    { label: "Послезавтра", value: addDays(today, 2) },
  ];
  const ready = !!start && !!end && end > start && Number(volume) > 0 && date >= today;

  async function save() {
    setBusy(true);
    try {
      const res = await api.admin.callSchedule(person.id, {
        day: date, start_time: start, end_time: end, volume: Number(volume), location: location || null,
      }, newKey());
      haptic("success");
      toast.success(res.created ? `${person.name.split(" ")[0]} — в графике на ${dayMonth(date)}` : "Смена обновлена");
      onDone(res.shift);
    } catch (e) {
      haptic("error");
      toast.error(e instanceof ApiError ? e.message : "Не удалось сохранить — попробуйте ещё раз");
    } finally {
      setBusy(false);
    }
  }

  const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25";
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} direction={wide ? "right" : "bottom"} repositionInputs={false}>
      <DrawerContent className={cn("border-0 bg-card", wide ? "w-[28rem] max-w-[28rem] sm:max-w-[28rem]" : "mx-auto max-h-[92dvh] max-w-2xl rounded-t-[1.75rem]")}>
        <div className={cn("overflow-y-auto px-5", wide ? "h-full py-8" : "pb-safe pt-2")}>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <DrawerTitle className="truncate font-display text-xl font-semibold">{person.name}</DrawerTitle>
              <DrawerDescription>{person.contacts[0]?.pretty ?? "номера нет"} · сотрудник получит сообщение о смене</DrawerDescription>
            </div>
            {wide && (
              <DrawerClose className="grid size-9 place-items-center rounded-full bg-muted" aria-label="Закрыть">
                <X className="size-4" />
              </DrawerClose>
            )}
          </div>
          <div className="mt-5 space-y-4">
            <div className="flex flex-wrap gap-2">
              {chips.map((c) => (
                <button key={c.label} type="button" onClick={() => setDate(c.value)}
                        className={cn("press rounded-full px-3.5 py-2 text-sm font-semibold whitespace-nowrap",
                                      date === c.value ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                  {c.label}
                </button>
              ))}
              <DateInput aria-label="Другая дата" min={today} value={date} onChange={(e) => e.target.value && setDate(e.target.value)}
                     className="h-9 min-w-0 max-w-full rounded-full border-0 bg-muted px-4 text-sm outline-none" />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Начало"><input type="time" className={cn(field, "tabular")} value={start} onChange={(e) => setStart(e.target.value)} /></Field>
              <Field label="Конец"><input type="time" className={cn(field, "tabular")} value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
            </div>
            <Field label="Объём, шт."><VolumeStepper value={volume} onChange={setVolume} /></Field>
            <Field label="Точка">
              <select className={field} value={location} onChange={(e) => setLocation(e.target.value)}>
                <option value="">Пока не выбрана — назначим позже</option>
                {(points.data?.items ?? []).map((pt) => <option key={pt.id} value={pt.name}>{pt.name}</option>)}
              </select>
            </Field>
            <Button className="press h-14 w-full rounded-2xl text-base font-semibold" disabled={busy || !ready} onClick={() => void save()}>
              {busy && <LoaderCircle className="animate-spin" />} {GOING.includes(person.shift?.status ?? "") ? "Сохранить" : "Поставить в график"}
            </Button>
            <Button variant="ghost" className="h-12 w-full rounded-2xl text-[15px] font-semibold" onClick={onClose}>Отмена</Button>
          </div>
        </div>
      </DrawerContent>
    </Drawer>
  );
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}
