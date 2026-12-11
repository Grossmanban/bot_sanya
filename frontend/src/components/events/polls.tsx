"use client";

import { useEffect, useRef, useState } from "react";
import { BarChart3, Check, LoaderCircle, Plus, Timer } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type Poll, type PollResultOption } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { linkedPoll } from "@/lib/link";
import { usePaneActive } from "@/lib/panes";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { displayHtml } from "../admin/rich-editor";
import { useCountdown } from "./live";

/** 11.12: «Опросы» — the employee's side (the third half of the «События» tab). A poll arrives as a broadcast with
 * a «📊 Пройти опрос» button; here the person votes, suggests options, changes the answer and sees the results.
 * Tallies come from the server only (after the own vote / once closed) — never computed on the client. */

const moment = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)} ${iso.slice(11, 16)}`;

function Deadline({ iso }: { iso: string }) {
  const until = useCountdown(iso);
  return (
    <span className="inline-flex h-7 items-center gap-1.5 rounded-full bg-wait/15 px-2.5 text-xs font-semibold text-wait">
      <Timer className="size-3.5" /> ещё {until.short}
    </span>
  );
}

function PhaseBadge({ poll }: { poll: Poll }) {
  if (poll.phase === "closed") {
    return <span className="inline-flex h-7 items-center rounded-full bg-muted px-2.5 text-xs font-semibold text-muted-foreground">завершён</span>;
  }
  return (
    <span className="inline-flex h-7 items-center gap-1.5 rounded-full bg-go-soft px-2.5 text-xs font-semibold text-go">
      <span className="size-1.5 animate-pulse rounded-full bg-[#22c55e]" /> идёт
      {poll.deadline_at && <span className="font-normal">· до {moment(poll.deadline_at)}</span>}
    </span>
  );
}

/** The attachment of a poll — a photo or a video, with the same fallback as a sent broadcast. */
function PollMedia({ poll }: { poll: Poll }) {
  const [broken, setBroken] = useState(false);
  if (!poll.media_url || broken) {
    return poll.media_url ? (
      <p className="rounded-2xl bg-muted px-4 py-3 text-sm text-muted-foreground">
        {poll.media_kind === "video" ? "Видео не открылось — оно есть в чате с ботом." : "Фото не открылось — оно есть в чате с ботом."}
      </p>
    ) : null;
  }
  return poll.media_kind === "video" ? (
    <video src={poll.media_url} controls playsInline preload="metadata" onError={() => setBroken(true)}
           className="max-h-[60dvh] w-full rounded-2xl bg-muted" />
  ) : (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={poll.media_url} alt="Вложение опроса" onError={() => setBroken(true)}
         className="max-h-[60dvh] w-full rounded-2xl bg-muted object-contain" />
  );
}

/** One result row: a bar of the votes against the voters' total, the count, names and the correct mark. */
function ResultRow({ poll, option, total }: { poll: Poll; option: PollResultOption; total: number }) {
  const mine = poll.my.option_ids.includes(option.id);
  const pct = total > 0 ? Math.round((option.votes / total) * 100) : 0;
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between gap-2 text-sm">
        <span className={cn("min-w-0 flex-1 truncate", mine && "font-semibold")}>
          {option.correct && <Check className="mb-0.5 mr-1 inline size-3.5 text-go" strokeWidth={3} />}
          {option.text}
          {option.suggested_by != null && <span className="ml-1 text-xs text-muted-foreground">· предложен</span>}
        </span>
        <span className="shrink-0 tabular text-muted-foreground">{option.votes} · {pct}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-muted">
        <div className={cn("h-full rounded-full transition-[width] duration-700", mine ? "bg-primary" : "bg-[#8A8DF6]")}
             style={{ width: `${Math.max(pct, option.votes > 0 ? 4 : 0)}%` }} />
      </div>
      {poll.show_names && option.voters.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {option.voters.map((n, i) => (
            <span key={i} className="rounded-full bg-foreground/[0.07] px-2 py-0.5 text-xs text-foreground/80">{n}</span>
          ))}
        </div>
      )}
    </div>
  );
}

function PollView({ poll, onBack, onChanged }: { poll: Poll; onBack?: () => void; onChanged: () => void }) {
  const { busy, run } = useAction();
  const closed = poll.phase === "closed";
  const [editing, setEditing] = useState(!poll.my.voted);
  const [selected, setSelected] = useState<number[]>(poll.my.option_ids);
  const [suggest, setSuggest] = useState("");
  const toggle = (id: number) => {
    tapHaptic();
    setSelected((s) => poll.multiple ? (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]) : [id]);
  };
  async function vote() {
    if (!selected.length) { toast.error("Выберите вариант"); return; }
    const res = await run("vote", (k) => api.votePoll(poll.id, selected, k), "Голос учтён");
    if (res) { setEditing(false); onChanged(); }
  }
  async function addOption() {
    const text = suggest.trim();
    if (!text) return;
    const res = await run("suggest", (k) => api.suggestPoll(poll.id, text, k), "Вариант добавлен");
    if (res) { setSuggest(""); onChanged(); }
  }
  const results = poll.results;
  return (
    <div className="space-y-4">
      {onBack && <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={onBack}>← Опросы</Button>}
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
        <div className="flex items-start justify-between gap-3">
          <h2 className="font-display text-lg font-semibold leading-snug">{poll.question}</h2>
          <PhaseBadge poll={poll} />
        </div>
        {poll.description_html && (
          <div className="tg-rich text-sm text-foreground/85" dangerouslySetInnerHTML={{ __html: displayHtml(poll.description_html) }} />
        )}
        <PollMedia poll={poll} />
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          {poll.deadline_at && !closed && <Deadline iso={poll.deadline_at} />}
          {poll.multiple && <span className="rounded-full bg-muted px-2.5 py-1">несколько ответов</span>}
          {poll.quiz && <span className="rounded-full bg-muted px-2.5 py-1">викторина</span>}
          {!poll.show_names && <span className="rounded-full bg-muted px-2.5 py-1">анонимно</span>}
          {closed && <span>закрыт {poll.closed_reason === "deadline" ? "по сроку" : "автором"}</span>}
        </div>
      </section>

      {/* the selection: before the vote, or when changing the answer */}
      {!closed && editing && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
          <p className="text-sm font-semibold">{poll.multiple ? "Отметьте один или несколько вариантов" : "Выберите один вариант"}</p>
          <div className="space-y-2">
            {poll.options.map((o) => {
              const on = selected.includes(o.id);
              return (
                <button key={o.id} type="button" onClick={() => toggle(o.id)}
                        className={cn("press flex w-full items-center gap-3 rounded-2xl border px-4 py-3 text-left text-sm transition-colors",
                          on ? "border-primary bg-primary/10 font-semibold" : "border-border bg-muted/40")}>
                  <span className={cn("grid size-5 shrink-0 place-items-center rounded-full border",
                    on ? "border-primary bg-primary text-primary-foreground" : "border-muted-foreground/40",
                    !poll.multiple && "rounded-full")}>
                    {on && <Check className="size-3" strokeWidth={3} />}
                  </span>
                  <span className="min-w-0 flex-1">{o.text}</span>
                </button>
              );
            })}
          </div>
          <Button className="h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !selected.length} onClick={vote}>
            {busy === "vote" && <LoaderCircle className="animate-spin" />} {poll.my.voted ? "Сохранить ответ" : "Проголосовать"}
          </Button>
          {poll.my.voted && poll.my.can_change && (
            <Button variant="ghost" className="h-10 w-full rounded-2xl" onClick={() => { setEditing(false); setSelected(poll.my.option_ids); }}>Отмена</Button>
          )}
        </section>
      )}

      {/* results: after the own vote, once closed, or to the author */}
      {results && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
          <div className="flex items-center justify-between gap-2">
            <p className="flex items-center gap-2 text-sm font-semibold"><BarChart3 className="size-4 text-[#8A8DF6]" /> Результаты</p>
            <span className="text-xs text-muted-foreground tabular">проголосовали {results.total_voters} из {results.recipients}</span>
          </div>
          <div className="space-y-3">
            {results.options.map((o) => <ResultRow key={o.id} poll={poll} option={o} total={results.total_voters} />)}
          </div>
          {poll.quiz && poll.reward_type && poll.reward_type !== "none" && (
            <p className="rounded-2xl bg-go-soft px-4 py-2 text-xs text-go">
              {poll.reward_type === "prize"
                ? <>🎁 Приз за правильный ответ: {poll.reward_text}</>
                : poll.reward_type === "money"
                  ? <>🎁 За правильный ответ — бонус {poll.reward_amount} ₽</>
                  : <>✨ За правильный ответ — +{poll.reward_amount} LP</>}
              {poll.penalty_type && poll.penalty_type !== "none" && (
                <span className="block text-cancel">⚠️ За неправильный — {poll.penalty_type === "money" ? `штраф ${poll.penalty_amount} ₽` : `−${poll.penalty_amount} LP`}</span>
              )}
            </p>
          )}
          {!closed && poll.my.can_change && !editing && (
            <Button variant="secondary" className="h-11 w-full rounded-2xl font-semibold" onClick={() => { setSelected(poll.my.option_ids); setEditing(true); }}>
              Изменить ответ
            </Button>
          )}
        </section>
      )}

      {/* suggest a new option */}
      {!closed && poll.my.can_suggest && (
        <section className="space-y-2 rounded-3xl bg-card p-5 shadow-lift">
          <p className="text-sm font-semibold">Предложить свой вариант</p>
          <div className="flex gap-2">
            <input value={suggest} onChange={(e) => setSuggest(e.target.value.slice(0, 120))} placeholder="Новый вариант…"
                   className="h-11 min-w-0 flex-1 rounded-2xl border-0 bg-muted px-4 text-sm outline-none focus:ring-2 focus:ring-ring/25" />
            <Button className="h-11 shrink-0 rounded-2xl px-4" disabled={!!busy || !suggest.trim()} onClick={addOption}>
              {busy === "suggest" ? <LoaderCircle className="animate-spin" /> : <Plus />}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">Осталось своих вариантов: {poll.my.suggestions_left}</p>
        </section>
      )}
    </div>
  );
}

/** The employee's polls: a list, or straight into the only one (a bot button opens that very poll). */
export function PollsScreen() {
  const { data, reload, setData } = useLoad(() => api.polls(), []);
  const [openId, setOpenId] = useState<number | null>(() => linkedPoll());
  const link = useRef(linkedPoll());
  const paneActive = usePaneActive();
  const active = data?.items.some((p) => p.phase === "active") ?? false;
  useEffect(() => {
    if (!paneActive) return;
    const t = setInterval(reload, active ? 10000 : 20000);
    return () => clearInterval(t);
  }, [reload, paneActive, active]);
  useEffect(() => {
    const id = link.current;
    if (!data || id == null || data.items.some((p) => p.id === id)) return;
    link.current = null;
    api.poll(id)
      .then((r) => setData({ items: [r.poll, ...data.items.filter((p) => p.id !== id)] }))
      .catch(() => { setOpenId(null); toast.error("Опрос не найден"); });
  }, [data, setData]);
  if (!data) return <Skeleton className="h-96 rounded-3xl" />;
  const items = data.items;
  const current = items.find((p) => p.id === openId) ?? (items.length === 1 ? items[0] : null);
  if (current) {
    return <PollView poll={current} onBack={items.length > 1 ? () => setOpenId(null) : undefined} onChanged={reload} />;
  }
  if (!items.length) {
    return (
      <p className="rounded-3xl bg-card p-6 text-muted-foreground shadow-lift">
        У вас пока нет опросов. Когда руководитель пришлёт опрос в рассылке, он появится здесь — с вопросом и вариантами.
      </p>
    );
  }
  return (
    <ul className="space-y-3">
      {items.map((p) => (
        <li key={p.id}>
          <button onClick={() => { tapHaptic(); setOpenId(p.id); }}
                  className="press flex w-full items-start gap-4 rounded-3xl bg-card p-5 text-left shadow-lift">
            <span className={cn("grid size-12 shrink-0 place-items-center rounded-2xl",
              p.phase === "active" ? "bg-hero text-hero-foreground" : "bg-muted text-muted-foreground")}>
              <BarChart3 className="size-5" />
            </span>
            <span className="min-w-0 flex-1 space-y-1">
              <span className="block font-semibold">{p.question}</span>
              <span className="block text-sm text-muted-foreground">
                {p.options.length} вариантов · {p.my.voted ? "вы проголосовали" : "ждёт вашего голоса"}
              </span>
              <PhaseBadge poll={p} />
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}
