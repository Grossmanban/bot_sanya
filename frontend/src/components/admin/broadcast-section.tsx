"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { BarChart3, BellRing, Check, CheckCheck, ChevronDown, ChevronRight, Film, FlaskConical, ImageIcon, LoaderCircle, MessageSquareReply, Pencil, Plus, Search, Send, Trash2 } from "lucide-react";
import { toast } from "sonner";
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
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { api, newKey, type Broadcast, type BroadcastPerson, type BroadcastTemplate, type User } from "@/lib/api";
import { ddmm, plural } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { usePaneActive } from "@/lib/panes";
import { openProfile, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { RichEditor, type RichEditorHandle } from "./rich-editor";
import { PhotoPicker, VideoPicker } from "../report/photo";
import { PollFields, emptyPoll, type PollState } from "./poll-fields";
import { PollResults } from "./poll-results";

const LIMIT = 4000;

export function BroadcastSection({ me }: { me: User }) {
  const { data, reload } = useLoad(() => api.admin.broadcasts(), []);
  const editor = useRef<RichEditorHandle>(null);
  // exactly these people get the message (a checklist); groups and networks only tick boxes
  const [picked, setPicked] = useState<number[]>([]);
  const [unmarked, setUnmarked] = useState(false);
  // one attachment: a photo or a video
  const [photo, setPhoto] = useState<Blob | null>(null);
  const [video, setVideo] = useState<File | null>(null);
  const [mediaId, setMediaId] = useState<{ blob: Blob; id: string } | null>(null);
  const [ack, setAck] = useState(false);
  // 19.11: the time one has to press «✅ Я ознакомился» (null — no deadline) and the fine in units for missing it
  const [ackDeadline, setAckDeadline] = useState<number | null>(null);
  const [fineUnits, setFineUnits] = useState("1");
  const [reply, setReply] = useState(false);
  const [signed, setSigned] = useState(true);
  const [length, setLength] = useState(0);
  const [confirm, setConfirm] = useState(false);
  // 11.12: «Опрос» — the composer switches from a text message to a poll (ack/reply are replaced by voting)
  const [pollMode, setPollMode] = useState(false);
  const [poll, setPoll] = useState<PollState>(emptyPoll);
  const { busy, run } = useAction();

  // the delivery counter fills in while messages go out (10.12: only while the section is the open screen)
  const sending = data?.items.some((b) => b.delivered < b.recipients && Date.now() - Date.parse(b.created_at) < 120_000);
  const active = usePaneActive();
  useEffect(() => {
    if (!sending || !active) return;
    const t = setInterval(reload, 2500);
    return () => clearInterval(t);
  }, [sending, reload, active]);

  const scopeAll = data?.scope !== "network";
  const people = useMemo(() => (data?.people ?? []).filter((p) => scopeAll || p.id !== me.id), [data, scopeAll, me.id]);
  const recipients = useMemo(
    () => people.filter((p) => picked.includes(p.id) && (!unmarked || !p.marked_tomorrow)),
    [people, picked, unmarked],
  );

  const kind: "photo" | "video" = video ? "video" : "photo";
  async function media(): Promise<string | null> {
    const file = video ?? photo;
    if (!file) return null;
    if (mediaId?.blob === file) return mediaId.id;
    const { file_id } = video ? await api.admin.uploadVideo(video) : await api.admin.uploadMedia(file);
    setMediaId({ blob: file, id: file_id });
    return file_id;
  }

  const message = () => {
    const out = editor.current?.getHtml() ?? { html: "", length: 0 };
    if (!out.html.replace(/<[^>]+>/g, "").trim()) {
      toast.error("Напишите текст сообщения");
      return null;
    }
    if (out.length > LIMIT) {
      toast.error(`Сообщение длиннее ${LIMIT} символов`);
      return null;
    }
    return out.html;
  };

  // 11.12: the poll draft, validated on the client before the test/send (the server checks again)
  const pollValid = (): PollState | null => {
    const question = poll.question.trim();
    if (!question) { toast.error("Напишите вопрос опроса"); return null; }
    if (poll.options.some((o) => !o.text.trim())) { toast.error("Заполните текст каждого варианта"); return null; }
    const options = poll.options.map((o) => ({ ...o, text: o.text.trim() }));
    const seen = new Set<string>();
    for (const o of options) {
      const k = o.text.toLowerCase();
      if (seen.has(k)) { toast.error("Варианты не должны повторяться"); return null; }
      seen.add(k);
    }
    if (poll.quiz && !options.some((o) => o.correct)) { toast.error("Отметьте хотя бы один правильный ответ"); return null; }
    if (poll.deadline_custom && (!poll.deadline_value || Number(poll.deadline_value) <= 0)) { toast.error("Укажите своё время опроса (число больше нуля)"); return null; }
    if (poll.quiz && (poll.reward_type === "money" || poll.reward_type === "lp") && (!poll.reward_amount || Number(poll.reward_amount) <= 0)) { toast.error("Укажите сумму награды за правильный ответ"); return null; }
    if (poll.quiz && poll.reward_type === "prize" && !poll.reward_text.trim()) { toast.error("Опишите приз за правильный ответ"); return null; }
    if (poll.quiz && (poll.penalty_type === "money" || poll.penalty_type === "lp") && (!poll.penalty_amount || Number(poll.penalty_amount) <= 0)) { toast.error("Укажите сумму штрафа за неправильный ответ"); return null; }
    return { ...poll, question, options };
  };

  async function test() {
    if (pollMode) {
      const p = pollValid();
      if (!p) return;
      try {
        await run("test", async () => api.admin.broadcastTest({ html: p.question, signed, require_ack: false,
          media_file_id: await media(), media_kind: kind, allow_reply: false,
          poll_question: p.question, poll_description: p.description || null }), "Отправлено вам в бот: проверьте, как выглядит");
      } catch {
        /* toast shown */
      }
      return;
    }
    const html = message();
    if (!html) return;
    try {
      await run("test", async () => api.admin.broadcastTest({ html, signed, require_ack: ack, media_file_id: await media(),
        media_kind: kind, allow_reply: reply }), "Отправлено вам в бот: проверьте, как выглядит");
    } catch {
      /* toast shown */
    }
  }

  async function send() {
    if (pollMode) {
      const p = pollValid();
      if (!p) return;
      try {
        await run("send", async () => api.admin.broadcast({
          audiences: [], html: p.question, signed, network_id: null, user_ids: picked, require_ack: false,
          media_file_id: await media(), only_unmarked_tomorrow: unmarked, media_kind: kind, allow_reply: false,
          poll: { question: p.question, description: p.description || null,
            options: p.options.map((o) => ({ text: o.text, correct: o.correct })),
            multiple: p.multiple, show_names: p.show_names, allow_suggest: p.allow_suggest, allow_change: p.allow_change,
            random_order: p.random_order, quiz: p.quiz,
            deadline_min: p.deadline_custom ? null : p.deadline_min,
            deadline_value: p.deadline_custom ? Number(p.deadline_value) : null,
            deadline_unit: p.deadline_custom ? p.deadline_unit : null,
            reward_type: p.quiz ? p.reward_type : "none",
            reward_amount: p.quiz && (p.reward_type === "money" || p.reward_type === "lp") ? Number(p.reward_amount) : null,
            reward_text: p.quiz && p.reward_type === "prize" ? p.reward_text.trim() : null,
            penalty_type: p.quiz ? p.penalty_type : "none",
            penalty_amount: p.quiz && (p.penalty_type === "money" || p.penalty_type === "lp") ? Number(p.penalty_amount) : null,
            idempotency_key: newKey() },
        }), "Опрос запущен");
        setPoll(emptyPoll());
        setPhoto(null);
        setVideo(null);
        setPicked([]);
        await reload();
      } catch {
        /* toast shown */
      }
      return;
    }
    const html = message();
    if (!html) return;
    if (ackDeadline !== null && (!Number(fineUnits) || Number(fineUnits) < 1)) {
      toast.error("Укажите штраф за просрочку — сколько штрафных единиц");
      return;
    }
    try {
      await run("send", async () => api.admin.broadcast({
        audiences: [], html, signed, network_id: null, user_ids: picked, require_ack: ack, media_file_id: await media(),
        only_unmarked_tomorrow: unmarked, media_kind: kind, allow_reply: reply,
        ack_deadline_min: ackDeadline, ack_fine_units: ackDeadline !== null ? Number(fineUnits) : null,
      }), "Рассылка запущена");
      editor.current?.clear();
      setPhoto(null);
      setVideo(null);
      setPicked([]);
      await reload();
    } catch {
      /* toast shown */
    }
  }

  if (!data) return <Skeleton className="h-96 rounded-3xl" />;

  return (
    <div className="space-y-4">
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div>
          <h2 className="font-semibold">Сообщение от бота</h2>
          <p className="text-sm text-muted-foreground">
            {pollMode ? "Опрос придёт в рассылке с кнопкой «📊 Пройти опрос» — участники голосуют в приложении."
              : "Выделите текст и нажмите кнопку форматирования. Бот отправит сообщение с тем же оформлением."}
          </p>
        </div>
        <label className="flex cursor-pointer items-center gap-4 rounded-2xl bg-muted/50 px-4 py-3">
          <span className="flex-1">
            <span className="block font-medium">Опрос</span>
            <span className="block text-sm text-muted-foreground">Вопрос с вариантами ответа вместо обычного сообщения</span>
          </span>
          <Switch checked={pollMode} onCheckedChange={(v) => { setPollMode(v); if (v) { setAck(false); setReply(false); setAckDeadline(null); } }} />
        </label>
        {pollMode ? (
          <PollFields value={poll} onChange={setPoll} />
        ) : (
          <>
            <Templates editor={editor} />
            <RichEditor ref={editor} placeholder="Например: завтра на Европе новая выкладка, приходите на 10 минут раньше." onChange={setLength} />
            <p className={cn("-mt-2 text-right text-xs tabular", length > LIMIT ? "text-cancel" : "text-muted-foreground")}>
              {length} / {LIMIT}
            </p>
          </>
        )}
        {!video && <PhotoPicker value={photo} onChange={setPhoto} label="Добавить фото" optional />}
        {!photo && <VideoPicker value={video} onChange={setVideo} />}
      </section>

      <Recipients people={people} networks={scopeAll ? data.networks : []} trainerNetwork={scopeAll ? null : data.networks[0]?.name ?? null}
                  value={picked} onChange={setPicked} unmarked={unmarked} onUnmarked={setUnmarked} willGet={recipients.length} />

      <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
        <ul className="divide-y">
          {!pollMode && (<>
          <li>
            <label className="flex cursor-pointer items-center gap-4 px-5 py-3.5 md:px-6">
              <span className="flex-1">
                <span className="block font-medium">Требовать подтверждения прочтения</span>
                <span className="block text-sm text-muted-foreground">Кнопка «✅ Я ознакомился» и список, кто не прочитал</span>
              </span>
              <Switch checked={ack} onCheckedChange={(v) => { setAck(v); if (!v) setAckDeadline(null); }} />
            </label>
            {ack && (
              <div className="space-y-3 px-5 pb-4 md:px-6">
                <div className="flex flex-wrap gap-2">
                  {([[null, "Без срока"], [30, "30 мин"], [60, "1 час"], [180, "3 часа"], [360, "6 часов"],
                    [1440, "Сутки"]] as const).map(([v, label]) => (
                    <button key={label} type="button" onClick={() => setAckDeadline(v)}
                            className={cn("press rounded-full px-3.5 py-1.5 text-sm font-semibold",
                                          ackDeadline === v ? "bg-primary text-primary-foreground" : "bg-muted")}>
                      {label}
                    </button>
                  ))}
                </div>
                {ackDeadline !== null && (
                  <div className="space-y-1">
                    <label className="flex flex-wrap items-center gap-2 text-sm">
                      <span className="text-muted-foreground">Не отметился в срок — штраф,</span>
                      <input inputMode="numeric" className="h-10 w-20 rounded-xl border-0 bg-muted px-3 text-center font-semibold outline-none focus:ring-2 focus:ring-ring/25"
                             value={fineUnits} onChange={(e) => setFineUnits(e.target.value.replace(/\D/g, "").slice(0, 4))} />
                      <span className="text-muted-foreground">штрафн. ед.</span>
                    </label>
                    <p className="text-xs text-muted-foreground">
                      Штраф придёт автоматически, сколько прошло — по ставке человека на момент начисления.
                    </p>
                  </div>
                )}
              </div>
            )}
          </li>
          <li>
            <label className="flex cursor-pointer items-center gap-4 px-5 py-3.5 md:px-6">
              <span className="flex-1">
                <span className="block font-medium">Возможность ответить</span>
                <span className="block text-sm text-muted-foreground">
                  Кнопка «✍️ Ответить»: текст, фото и видео придут вам в бот, а здесь видно, кто ответил
                </span>
              </span>
              <Switch checked={reply} onCheckedChange={setReply} />
            </label>
          </li>
          </>)}
          <li>
            {data.signer.optional ? (
              <label className="flex cursor-pointer items-center gap-4 px-5 py-3.5 md:px-6">
                <span className="flex-1">
                  <span className="block font-medium">Подпись «Сообщение от администратора»</span>
                  <span className="block text-sm text-muted-foreground">Заголовок над текстом</span>
                </span>
                <Switch checked={signed} onCheckedChange={setSigned} />
              </label>
            ) : (
              <div className="px-5 py-3.5 md:px-6">
                <span className="block font-medium">Подпись</span>
                <span className="block text-sm break-words whitespace-pre-line text-muted-foreground">{data.signer.text}</span>
              </div>
            )}
          </li>
        </ul>
      </section>

      <div className="grid gap-2.5 sm:grid-cols-[auto_1fr]">
        <Button variant="secondary" className="press h-12 rounded-2xl px-5 text-[15px] font-semibold" disabled={!!busy} onClick={test}>
          {busy === "test" ? <LoaderCircle className="animate-spin" /> : <FlaskConical />} Отправить себе
        </Button>
        <Button
          className="press h-12 rounded-2xl text-[15px] font-semibold"
          disabled={!!busy || recipients.length === 0}
          onClick={() => (pollMode ? pollValid() : message()) && setConfirm(true)}
        >
          {busy === "send" ? <LoaderCircle className="animate-spin" /> : <Send />}
          {recipients.length ? `Отправить ${recipients.length} ${plural(recipients.length, "человеку", "людям", "людям")}` : "Выберите, кому отправить"}
        </Button>
      </div>

      {data.items.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 pb-2 font-semibold md:px-6">Отправленные</h2>
          <ul className="divide-y">
            {data.items.map((b) => (
              <HistoryItem key={b.id} b={b} audiences={data.audiences} networks={data.networks} refresh={reload} />
            ))}
          </ul>
        </section>
      )}

      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">{pollMode ? "Запустить опрос?" : "Отправить рассылку?"}</AlertDialogTitle>
            <AlertDialogDescription>
              {pollMode ? "Опрос получат" : "Сообщение получат"} {recipients.length} {plural(recipients.length, "человек", "человека", "человек")}
              {pollMode ? ", с кнопкой «📊 Пройти опрос»" : ack ? ", с кнопкой «Я ознакомился»" : ""}. Если что-то не так, после отправки сообщение можно изменить или удалить в «Отправленных» (удаление — в течение 48 часов).
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Ещё поправлю</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" onClick={send}>
              Отправить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** ТЗ: a checkbox next to every person, «Выбрать всех / Снять выбор», «Выбрано: N». Group and network buttons only
 *  tick or untick their people; what is ticked is exactly who gets the message. */
function Recipients({ people, networks, trainerNetwork, value, onChange, unmarked, onUnmarked, willGet }: {
  people: BroadcastPerson[];
  networks: { id: number; name: string }[];
  trainerNetwork: string | null;
  value: number[];
  onChange: (v: number[]) => void;
  unmarked: boolean;
  onUnmarked: (v: boolean) => void;
  willGet: number;
}) {
  const [q, setQ] = useState("");
  const chosen = new Set(value);
  const shown = people.filter((p) => p.name.toLowerCase().includes(q.trim().toLowerCase()));
  const groups: { key: string; label: string; ids: number[] }[] = [
    { key: "all", label: trainerNetwork ? `Вся сеть «${trainerNetwork}»` : "Все", ids: people.map((p) => p.id) },
    { key: "working", label: "Работают", ids: people.filter((p) => p.working).map((p) => p.id) },
    { key: "not_working", label: "Не работают", ids: people.filter((p) => !p.working).map((p) => p.id) },
    // 18.11: whoever stands in the schedule that day (an active shift, like the «Распред»)
    { key: "shift_today", label: "На смене сегодня", ids: people.filter((p) => p.shift_today).map((p) => p.id) },
    { key: "shift_tomorrow", label: "Выходят завтра", ids: people.filter((p) => p.shift_tomorrow).map((p) => p.id) },
    ...(trainerNetwork ? [] : [{ key: "admins", label: "Админы", ids: people.filter((p) => p.admin).map((p) => p.id) }]),
    ...networks.map((n) => ({ key: `n${n.id}`, label: `Сеть «${n.name}»`, ids: people.filter((p) => p.network_id === n.id).map((p) => p.id) })),
  ].filter((g) => g.ids.length > 0);
  const full = (ids: number[]) => ids.length > 0 && ids.every((id) => chosen.has(id));
  const toggle = (ids: number[]) => {
    tapHaptic();
    onChange(full(ids) ? value.filter((id) => !ids.includes(id)) : [...new Set([...value, ...ids])]);
  };
  const unmarkedCount = people.filter((p) => !p.marked_tomorrow).length;
  const picked = value.length;

  return (
    <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
      <div className="space-y-3 px-5 pt-5 md:px-6">
        <h2 className="font-semibold">Кому отправить</h2>
        <div className="flex flex-wrap gap-1.5">
          {groups.map((g) => (
            <button key={g.key} type="button" onClick={() => toggle(g.ids)}
                    className={cn("press h-9 rounded-full px-3.5 text-sm font-medium",
                      full(g.ids) ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {g.label} <span className="tabular opacity-70">{g.ids.length}</span>
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <label className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
            <input className="h-10 w-full rounded-xl border-0 bg-muted pr-3 pl-9 text-sm outline-none focus:ring-2 focus:ring-ring/25"
                   placeholder="Поиск по имени" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <Button variant="ghost" size="sm" className="h-10 shrink-0 rounded-xl" onClick={() => toggle(shown.map((p) => p.id))}>
            {full(shown.map((p) => p.id)) ? "Снять выбор" : "Выбрать всех"}
          </Button>
        </div>
      </div>
      <ul className="mt-2 max-h-80 overflow-y-auto px-3 md:px-4" aria-label="Сотрудники">
        {shown.map((p) => {
          const on = chosen.has(p.id);
          return (
            <li key={p.id}>
              <label className="flex cursor-pointer items-center gap-3 rounded-xl px-2 py-2.5 hover:bg-muted/60">
                <input type="checkbox" className="peer sr-only" checked={on}
                       onChange={() => onChange(on ? value.filter((x) => x !== p.id) : [...value, p.id])} />
                <span aria-hidden className={cn("grid size-5 shrink-0 place-items-center rounded-md border-2 peer-focus-visible:ring-2 peer-focus-visible:ring-ring",
                  on ? "border-primary bg-primary text-primary-foreground" : "border-border")}>
                  {on && <Check className="size-3" strokeWidth={3} />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block break-words font-medium">{p.name}</span>
                  <span className="block line-clamp-2 text-xs text-muted-foreground">
                    {[p.working ? "работает" : "не работает", p.shift_today && "смена сегодня", p.shift_tomorrow && "смена завтра",
                      p.network, p.marked_tomorrow ? null : "не отметил завтра"].filter(Boolean).join(" · ")}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
        {shown.length === 0 && <li className="px-2 py-4 text-sm text-muted-foreground">Никого не нашли</li>}
      </ul>
      <label className="flex cursor-pointer items-center gap-4 border-t px-5 py-3.5 md:px-6">
        <span className="min-w-0 flex-1">
          <span className="block font-medium">Только тем, кто не отметил график на завтра</span>
          <span className="block text-sm text-muted-foreground">
            Нет ни смены, ни выходного на завтра — сейчас {unmarkedCount} {plural(unmarkedCount, "человек", "человека", "человек")}
          </span>
        </span>
        <Switch checked={unmarked} onCheckedChange={onUnmarked} />
      </label>
      <p className="border-t bg-muted/40 px-5 py-3 text-sm md:px-6" aria-live="polite">
        Выбрано: <b className="tabular">{picked}</b>
        {unmarked && picked > 0 && <> · получат <b className="tabular">{willGet}</b>: остальные уже отметили завтра</>}
      </p>
    </section>
  );
}

/** «assign:<date>:<all|point>» in broadcasts.audience — the schedule notice sent from «Распределение по точкам» */
const ASSIGN_AUDIENCE = "assign:";
const isAssignAudience = (a: string) => a.startsWith(ASSIGN_AUDIENCE);

function HistoryItem({ b, audiences, networks, refresh }: { b: Broadcast; audiences: Record<string, string>; networks: { id: number; name: string }[]; refresh: () => Promise<unknown> }) {
  // html is sanitized by the server to Telegram's tag whitelist; spoilers become spans for display
  const html = b.html?.replace(/<tg-spoiler>/g, '<span class="tg-spoiler">').replace(/<\/tg-spoiler>/g, "</span>");
  const [open, setOpen] = useState(false);
  const [full, setFull] = useState(false);
  const who = [
    ...b.audience.split(",").filter(Boolean).map((a) => {
      if (isAssignAudience(a)) {  // 19.11: «график на 25.11 · только своя точка»
        const [, day, mode] = a.slice(ASSIGN_AUDIENCE.length).split(":");
        return `график на ${ddmm(day)}${mode === "point" ? " · только своя точка" : " · весь список"}`;
      }
      return a === "all" ? "все сотрудники" : (audiences[a] ?? a).toLowerCase();
    }),
    ...(b.network_id ? [`сеть «${networks.find((n) => n.id === b.network_id)?.name ?? b.network_id}»`] : []),
  ].join(", ") || "выбранные люди";
  return (
    <li className="px-5 py-3.5 md:px-6">
      {/* the whole message — text, photo, video — opens on tap */}
      <button type="button" className="press group block w-full text-left" onClick={() => { tapHaptic(); setFull(true); }}>
        <span className="flex gap-3">
          {b.media_url && (
            <span className="grid size-14 shrink-0 place-items-center overflow-hidden rounded-xl bg-muted text-muted-foreground">
              {b.media_kind === "video" ? <Film className="size-5" /> : (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={b.media_url} alt="" className="size-full object-cover" onError={(e) => { e.currentTarget.style.display = "none"; }} />
              )}
            </span>
          )}
          {html ? (
            <span className="tg-rich line-clamp-4 min-w-0 flex-1 text-[15px] leading-relaxed whitespace-pre-wrap" dangerouslySetInnerHTML={{ __html: html }} />
          ) : (
            <span className="line-clamp-4 min-w-0 flex-1 text-[15px] whitespace-pre-wrap">{b.text}</span>
          )}
        </span>
        <span className="mt-1 inline-flex items-center gap-0.5 text-xs font-semibold text-primary">
          Открыть целиком <ChevronRight className="size-3.5 transition-transform group-hover:translate-x-0.5" />
        </span>
      </button>
      <p className="mt-1.5 text-xs text-muted-foreground">
        {b.media_file_id ? (b.media_kind === "video" ? "🎬 " : "📷 ") : ""}{who}, доставлено {b.delivered} из {b.recipients}
        {[b.last_name, b.first_name].filter(Boolean).length ? `, ${[b.last_name, b.first_name].filter(Boolean).join(" ")}` : ""}, {ddmm(b.created_at.slice(0, 10))} в {b.created_at.slice(11, 16)}
        {b.audience.split(",").some(isAssignAudience) && (
          // 19.11: the registry keeps the common text; every person got their own point, colleagues and allowance
          <span className="block">Каждому пришло своё сообщение — с его точкой, коллегами и надбавкой; здесь общий текст.</span>
        )}
      </p>
      <SentMessage b={b} html={html} meta={`${who}, ${ddmm(b.created_at.slice(0, 10))} в ${b.created_at.slice(11, 16)}`}
                   open={full} onOpenChange={setFull} refresh={refresh} />
      {!!b.poll_id && (
        <>
          <button onClick={() => setOpen((v) => !v)} className="press mt-2 inline-flex flex-wrap items-center gap-1.5 text-xs font-semibold">
            <span className={cn("inline-flex h-8 items-center gap-1.5 rounded-full px-3",
              b.poll_status === "active" ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
              <BarChart3 className="size-3.5" /> {b.poll_status === "active" ? "опрос идёт" : "опрос завершён"} · проголосовали {b.poll_voted ?? 0}
            </span>
            {!!b.poll_deadline_at && b.poll_status === "active" && (
              <span className="inline-flex h-8 items-center rounded-full bg-muted px-3 text-muted-foreground">
                до {b.poll_deadline_at.slice(8, 10)}.{b.poll_deadline_at.slice(5, 7)} {b.poll_deadline_at.slice(11, 16)}
              </span>
            )}
            <ChevronDown className={cn("size-3.5 text-muted-foreground transition-transform", open && "rotate-180")} />
          </button>
          {open && <PollResults broadcastId={b.id} onChanged={refresh} />}
        </>
      )}
      {(!!b.require_ack || !!b.allow_reply) && (
        <button onClick={() => setOpen((v) => !v)} className="press mt-2 inline-flex flex-wrap items-center gap-1.5 text-xs font-semibold">
          {!!b.require_ack && (
            <span className={cn("inline-flex h-8 items-center gap-1.5 rounded-full px-3",
              b.read >= b.delivered && b.delivered > 0 ? "bg-go-soft text-go" : "bg-wait-soft text-wait")}>
              <CheckCheck className="size-3.5" /> прочитали {b.read} из {b.delivered}
            </span>
          )}
          {!!b.ack_deadline_at && (
            <span className="inline-flex h-8 items-center gap-1.5 rounded-full bg-muted px-3 text-muted-foreground">
              до {b.ack_deadline_at.slice(8, 10)}.{b.ack_deadline_at.slice(5, 7)} {b.ack_deadline_at.slice(11, 16)}
              {!!b.ack_fine_units && ` · штраф ${b.ack_fine_units} ед.`}
            </span>
          )}
          {!!b.fined && (
            <span className="inline-flex h-8 items-center gap-1.5 rounded-full bg-cancel-soft px-3 text-cancel">
              оштрафовано {b.fined}
            </span>
          )}
          {!!b.allow_reply && (
            <span className={cn("inline-flex h-8 items-center gap-1.5 rounded-full px-3",
              (b.replied ?? 0) > 0 ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground")}>
              <MessageSquareReply className="size-3.5" /> ответили {b.replied ?? 0} из {b.delivered}
            </span>
          )}
          <ChevronDown className={cn("size-3.5 text-muted-foreground transition-transform", open && "rotate-180")} />
        </button>
      )}
      {open && !b.poll_id && <Receipts id={b.id} ack={!!b.require_ack} replies={!!b.allow_reply} />}
    </li>
  );
}

/** A sent broadcast in full: the header, the photo or video and all the text — as people got it in the bot. */
function SentMessage({ b, html, meta, open, onOpenChange, refresh }: {
  b: Broadcast; html: string | undefined; meta: string; open: boolean; onOpenChange: (v: boolean) => void; refresh: () => Promise<unknown>;
}) {
  const [broken, setBroken] = useState(false);
  return (
    <Drawer open={open} onOpenChange={onOpenChange}>
      <DrawerContent className="mx-auto max-h-[90dvh] max-w-2xl rounded-t-[1.75rem] border-0 bg-card">
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2 pb-4">
          <DrawerTitle className="font-display text-xl font-semibold">Отправленное сообщение</DrawerTitle>
          <p className="text-xs text-muted-foreground">{meta}</p>
          {b.deleted_at && <p className="text-xs font-semibold text-cancel">Сообщение удалено у получателей</p>}
          {b.edited_at && !b.deleted_at && <p className="text-xs text-muted-foreground">Изменено {b.edited_at.slice(0, 16).replace("T", " ")}</p>}
          {b.media_url && (broken ? (
            <p className="flex items-center gap-2 rounded-2xl bg-muted px-4 py-3 text-sm text-muted-foreground">
              {b.media_kind === "video" ? <Film className="size-4 shrink-0" /> : <ImageIcon className="size-4 shrink-0" />}
              {b.media_kind === "video" ? "Видео не открылось в приложении — оно есть в чате с ботом." : "Фото не открылось — оно есть в чате с ботом."}
            </p>
          ) : b.media_kind === "video" ? (
            <video src={b.media_url} controls playsInline preload="metadata" onError={() => setBroken(true)}
                   className="max-h-[60dvh] w-full rounded-2xl bg-black" />
          ) : (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={b.media_url} alt="Фото рассылки" onError={() => setBroken(true)} className="max-h-[60dvh] w-full rounded-2xl bg-muted object-contain" />
          ))}
          <div className="rounded-2xl bg-muted/50 p-4">
            {b.signature_text && <p className="mb-3 font-semibold break-words whitespace-pre-line">{b.signature_text}</p>}
            {html ? (
              <div className="tg-rich text-[15px] leading-relaxed break-words whitespace-pre-wrap" dangerouslySetInnerHTML={{ __html: html }} />
            ) : (
              <p className="text-[15px] break-words whitespace-pre-wrap">{b.text}</p>
            )}
          </div>
          {open && !b.poll_id && <SentManage b={b} onChanged={refresh} />}
          <Button variant="secondary" className="press h-12 w-full rounded-2xl" onClick={() => onOpenChange(false)}>Закрыть</Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}

/** 11.12: управление отправленной рассылкой — полный список получателей со статусами, правка и удаление
 * отправленного сообщения у всех (бот редактирует/удаляет, не шлёт заново), окно удаления 48 ч. */
function SentManage({ b, onChanged }: { b: Broadcast; onChanged: () => Promise<unknown> }) {
  const { data, reload } = useLoad(() => api.admin.receipts(b.id), [b.id]);
  const { busy, run } = useAction();
  const [editing, setEditing] = useState(false);
  const [del, setDel] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30000);
    return () => clearInterval(t);
  }, []);
  if (!data) return <Skeleton className="h-20 rounded-2xl" />;
  const win = data.window;
  const items = data.items;
  const remainMs = win?.delete_until ? new Date(win.delete_until).getTime() - now : 0;
  const remainLabel = (() => {
    if (remainMs <= 0) return null;
    const mins = Math.floor(remainMs / 60000);
    const h = Math.floor(mins / 60), m = mins % 60;
    return h > 0 ? `${h} ч ${m} мин` : `${m} мин`;
  })();
  const canDelete = !!win?.can_delete && remainMs > 0;
  const tracked = !!b.require_ack || !!b.allow_reply;
  const statusOf = (r: { delivered: boolean; read_at: string | null }) =>
    !r.delivered ? "не доставлено, не прочитано"
      : r.read_at ? "доставлено, прочитано"
        : tracked ? "доставлено, не прочитано"
          : "доставлено";
  async function remove() {
    const res = await run("del", (k) => api.admin.broadcastDeleteSent(b.id, k), "Сообщение удалено у получателей");
    if (res) {
      setDel(false);
      const m = res.messages;
      if (m && m.expired > 0) toast.info(`Удалено не у всех: у ${m.expired} вышло окно 48 ч`);
      else if (m && m.failed > 0) toast.info(`Удалено ${m.deleted}, не удалось ${m.failed}`);
      await reload(); await onChanged();
    }
  }
  return (
    <div className="space-y-3 rounded-2xl bg-muted/50 p-3">
      <div className="space-y-1">
        <p className="text-sm font-semibold">Кому отправлено ({items.length})</p>
        <ul className="space-y-0.5">
          {items.map((r) => (
            <li key={r.user_id} className="flex items-center justify-between gap-2 text-sm">
              <span className="min-w-0 break-words">{r.name}</span>
              <span className={cn("shrink-0 text-xs", !r.delivered ? "text-cancel" : r.read_at ? "text-go" : "text-muted-foreground")}>
                {statusOf(r)}
              </span>
            </li>
          ))}
        </ul>
        <p className="text-xs text-muted-foreground">«Прочитано» — человек нажал «✅ Я ознакомился» или ответил. Telegram не сообщает боту, открыл ли человек чат, поэтому у сообщения без кнопки подтверждения прочтение неизвестно.</p>
      </div>
      {!b.deleted_at && (
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" className="h-10 flex-1 rounded-2xl font-semibold" disabled={!!busy} onClick={() => setEditing(true)}>
            <Pencil className="size-4" /> Изменить
          </Button>
          <Button variant="secondary" className="h-10 flex-1 rounded-2xl font-semibold text-cancel" disabled={!!busy || !canDelete} onClick={() => setDel(true)}>
            <Trash2 className="size-4" /> Удалить
          </Button>
        </div>
      )}
      {win && !b.deleted_at && (
        <p className="text-xs text-muted-foreground">
          {canDelete
            ? <>Удалить сообщение у получателей можно ещё <b>{remainLabel}</b> (окно Telegram 48 ч). Изменение доступно всегда.</>
            : <>Время удаления вышло (48 ч) — сообщение у получателей уже не удалить. Изменить текст можно всегда.</>}
        </p>
      )}
      <AlertDialog open={del} onOpenChange={setDel}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Удалить сообщение у всех?</AlertDialogTitle>
            <AlertDialogDescription>
              Бот удалит это сообщение из чатов всех получателей ({items.length}). Действие необратимо.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl bg-cancel text-white hover:bg-cancel/90" disabled={!!busy} onClick={remove}>
              {busy === "del" ? <LoaderCircle className="animate-spin" /> : null} Удалить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      {editing && <BroadcastEditDrawer b={b} onClose={() => setEditing(false)} reload={async () => { await reload(); await onChanged(); }} />}
    </div>
  );
}

function BroadcastEditDrawer({ b, onClose, reload }: { b: Broadcast; onClose: () => void; reload: () => Promise<void> }) {
  const { busy, run } = useAction();
  const editor = useRef<RichEditorHandle>(null);
  const [attach, setAttach] = useState<{ blob: Blob | null; fileId: string | null; kind: "photo" | "video"; url: string | null }>(
    () => ({ blob: null, fileId: b.media_file_id ?? null, kind: (b.media_kind as "photo" | "video") ?? "photo", url: b.media_url ?? null }));
  const pick = (blob: Blob | null, kind: "photo" | "video") => {
    if (!blob) return;
    setAttach({ blob, fileId: null, kind, url: URL.createObjectURL(blob) });
  };
  const dropMedia = () => setAttach({ blob: null, fileId: null, kind: "photo", url: null });
  async function save() {
    const html = editor.current?.getHtml().html ?? "";
    if (!html.trim()) { toast.error("Напишите текст сообщения"); return; }
    let fileId = attach.fileId;
    if (attach.blob) {
      const up = attach.kind === "video" ? await api.admin.uploadVideo(attach.blob) : await api.admin.uploadMedia(attach.blob);
      fileId = up.file_id;
    }
    const res = await run("edit", (k) => api.admin.broadcastEdit(b.id, html, fileId, attach.kind, k), "Сообщение изменено у получателей");
    if (res) {
      const m = res.messages;
      if (m && m.failed > 0) toast.info(`Изменено ${m.edited}, не удалось ${m.failed} (убрать фото правкой нельзя — удалите сообщение)`);
      await reload(); onClose();
    }
  }
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Изменить сообщение</DrawerTitle>
        <DrawerDescription className="sr-only">Бот отредактирует отправленное сообщение у получателей</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">Изменить сообщение</h2>
          <p className="text-xs text-muted-foreground">Бот отредактирует уже отправленное сообщение у всех получателей — заново оно не отправится. Текст и вложение можно менять без ограничения по времени.</p>
          <RichEditor ref={editor} placeholder="Текст сообщения" initialHtml={b.html || b.text || ""} />
          <div className="space-y-2">
            <span className="block text-sm font-semibold">Вложение <span className="font-normal text-muted-foreground">· фото или видео</span></span>
            {attach.url && (
              <div className="space-y-2">
                {attach.kind === "video"
                  ? <video src={attach.url} controls playsInline preload="metadata" className="max-h-48 w-full rounded-2xl bg-black" />
                  // eslint-disable-next-line @next/next/no-img-element
                  : <img src={attach.url} alt="" className="max-h-48 w-full rounded-2xl bg-muted object-contain" />}
                <button type="button" className="press text-xs font-semibold text-cancel" onClick={dropMedia}>Убрать вложение</button>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {attach.kind !== "video" && <PhotoPicker value={attach.blob} onChange={(blob) => pick(blob, "photo")} label={attach.url ? "Заменить фото" : "Добавить фото"} optional />}
              {attach.kind !== "photo" && <VideoPicker value={attach.blob as File | null} onChange={(f) => pick(f, "video")} />}
            </div>
            <p className="text-xs text-muted-foreground">Заменить или добавить фото/видео бот может правкой. Убрать фото из фото-сообщения Telegram правкой не умеет — если нужно совсем без фото, удалите сообщение и отправьте заново.</p>
          </div>
          <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy} onClick={save}>
            {busy === "edit" ? <LoaderCircle className="animate-spin" /> : null} Сохранить
          </Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}

/** Who hasn't confirmed, with «Напомнить» per person and for everyone (ТЗ 7.3). */
function Receipts({ id, ack, replies }: { id: number; ack: boolean; replies: boolean }) {
  const { data, reload } = useLoad(() => api.admin.receipts(id), [id]);
  const { busy, run } = useAction();
  if (!data) return <Skeleton className="mt-3 h-20 rounded-2xl" />;
  const unread = data.items.filter((r) => !r.read_at);
  const read = data.items.filter((r) => r.read_at);
  const undelivered = data.items.filter((r) => !r.delivered);
  const retry = async () => {
    try {
      const res = await run("retry", () => api.admin.retryBroadcast(id));
      if (res) toast.success(`Повторно отправлено: ${res.sent}`);
      await reload();
    } catch {
      /* toast shown */
    }
  };
  const remind = async (ids: number[] | null, name: string) => {
    try {
      const res = await run(name, () => api.admin.remind(id, ids));
      if (res) toast.success(`Напоминание отправлено: ${res.sent}`);
      await reload();
    } catch {
      /* toast shown */
    }
  };
  const answered = data.items.filter((r) => r.replies.length > 0);
  const silent = data.items.filter((r) => r.replies.length === 0);
  return (
    <div className="row-in mt-3 space-y-3 rounded-2xl bg-muted/50 p-3">
      {/* 08.12: безопасный повтор — исходное сообщение только недоставленным, доставленные дубль не получают */}
      {undelivered.length > 0 && (
        <div className="flex items-center justify-between gap-2">
          <p className="text-sm font-semibold text-cancel">Не доставлено: {undelivered.length}</p>
          <Button size="sm" variant="secondary" className="press h-8 rounded-lg" disabled={!!busy} onClick={retry}>
            {busy === "retry" ? <LoaderCircle className="animate-spin" /> : <Send />} Повторить неотправленные
          </Button>
        </div>
      )}
      {replies && (
        <div className="space-y-2">
          <p className="text-sm font-semibold">Ответили: {answered.length}</p>
          {answered.map((r) => (
            <div key={r.user_id} className="rounded-xl bg-card p-3 text-sm">
              <p className="font-medium">
                {/* 25.12 (ТЗ «Пешеходы» №6): одна политика ссылок — openProfile: t.me при username, без него —
                    запасная шторка с ID; отдельного построения t.me здесь больше нет */}
                <a href="#" className="underline-offset-2 hover:underline"
                   onClick={(e) => { e.preventDefault(); openProfile(r.username, r.telegram_id, r.name); }}>
                  {r.name}
                </a>
                <span className="font-normal text-muted-foreground"> {r.username ? `@${r.username}` : `ID ${r.telegram_id}`}</span>
              </p>
              {r.replies.map((x, i) => (
                <p key={i} className="mt-1 whitespace-pre-wrap">
                  {x.text ?? <span className="text-muted-foreground">без текста</span>}
                  {(x.photos > 0 || x.videos > 0) && (
                    <span className="text-muted-foreground"> · {[x.photos ? `📷 ${x.photos}` : "", x.videos ? `🎬 ${x.videos}` : ""].filter(Boolean).join(" ")} — в боте</span>
                  )}
                </p>
              ))}
            </div>
          ))}
          {silent.length > 0 && <p className="text-xs text-muted-foreground">Не ответили: {silent.map((r) => r.name).join(", ")}</p>}
        </div>
      )}
      {!ack ? null : unread.length > 0 ? (
        <>
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-semibold">Не прочитали: {unread.length}</p>
            <Button size="sm" className="press h-8 rounded-lg" disabled={!!busy} onClick={() => remind(null, "all")}>
              {busy === "all" ? <LoaderCircle className="animate-spin" /> : <BellRing />} Напомнить всем
            </Button>
          </div>
          <ul className="space-y-1">
            {unread.map((r) => (
              <li key={r.user_id} className="flex items-center justify-between gap-2 text-sm">
                <span className="min-w-0 break-words">
                  {r.name}
                  {!r.delivered && <span className="text-cancel"> · не доставлено</span>}
                  {r.fined_at && <span className="text-cancel"> · оштрафован(а)</span>}
                  {r.reminders > 0 && <span className="text-muted-foreground"> · напоминали {r.reminders}×</span>}
                </span>
                <Button size="sm" variant="ghost" className="h-8 shrink-0 rounded-lg" disabled={!!busy} onClick={() => remind([r.user_id], `one-${r.user_id}`)}>
                  {busy === `one-${r.user_id}` ? <LoaderCircle className="animate-spin" /> : <BellRing />} Напомнить
                </Button>
              </li>
            ))}
          </ul>
        </>
      ) : (
        <p className="text-sm font-semibold text-go">Все прочитали</p>
      )}
      {ack && read.length > 0 && (
        <p className="text-xs text-muted-foreground">Прочитали: {read.map((r) => r.name).join(", ")}</p>
      )}
    </div>
  );
}

/** Saved texts: pick one to fill the editor; save the current text as a new one or over the picked one.
 *  19.11: kind «assign» — the texts of «Отправить график» (the same table, shown apart from the broadcast ones). */
export function Templates({ editor, kind = "broadcast", variables, autoPick }: {
  editor: React.RefObject<RichEditorHandle | null>; kind?: "broadcast" | "assign";
  /** 19.11: the template variables of the kind, as buttons that put them where the caret is */
  variables?: { name: string; hint: string }[];
  /** 19.11: fill the empty editor with the first template as soon as they are loaded */
  autoPick?: boolean;
}) {
  const { data, reload } = useLoad(() => api.admin.templates(kind), [kind]);
  const [current, setCurrent] = useState<BroadcastTemplate | null>(null);
  const [naming, setNaming] = useState(false);
  const [title, setTitle] = useState("");
  const [manage, setManage] = useState(false);
  const { busy, run } = useAction();
  const items = data?.items ?? [];
  const firstId = items[0]?.id;

  useEffect(() => {
    if (!autoPick || !firstId || editor.current?.getHtml().html) return;
    const first = items[0];
    editor.current?.setHtml(first.html);
    setCurrent(first);
    // only when the list has arrived: the editor ref is stable, the template is taken by its id
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoPick, firstId]);

  const save = async (over: BroadcastTemplate | null) => {
    const html = editor.current?.getHtml().html ?? "";
    if (!html.replace(/<[^>]+>/g, "").trim()) {
      toast.error("Сначала напишите текст шаблона");
      return;
    }
    try {
      const res = await run("save", () => api.admin.saveTemplate(over ? over.title : title.trim(), html, over?.id, kind),
        over ? "Шаблон обновлён" : "Шаблон сохранён");
      if (res) {
        setCurrent(res.template.id ? { ...res.template, author: null, can_edit: true } : null);
        setNaming(false);
        setTitle("");
        await reload();
      }
    } catch {
      /* toast shown */
    }
  };

  return (
    <div className="space-y-2">
      {variables && variables.length > 0 && (
        // 19.11: what each person gets in their own message — a tap puts the variable where the caret is
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="mr-1 text-xs text-muted-foreground">Подстановки:</span>
          {variables.map((v) => (
            <button key={v.name} type="button" title={v.hint} aria-label={`Вставить {${v.name}}: ${v.hint}`}
                    className="press inline-flex h-7 items-center rounded-full bg-go-soft px-2.5 text-xs font-semibold text-go"
                    onClick={() => editor.current?.insert(`{${v.name}}`)}>
              {`{${v.name}}`}
            </button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-sm text-muted-foreground">Шаблоны:</span>
        {items.length === 0 && <span className="text-sm text-muted-foreground">пока нет</span>}
        {items.map((t) => (
          <span key={t.id} className={cn("inline-flex h-8 items-center rounded-full text-sm font-medium",
            current?.id === t.id ? "bg-primary text-primary-foreground" : "bg-muted")}>
            <button type="button" className="press h-full px-3" onClick={() => { editor.current?.setHtml(t.html); setCurrent(t); }}>
              {t.title}
            </button>
            {manage && t.can_edit && (
              <button type="button" aria-label={`Удалить шаблон «${t.title}»`} className="grid h-full place-items-center pr-2.5 opacity-70 hover:opacity-100"
                      onClick={async () => {
                        try {
                          await run(`del${t.id}`, () => api.admin.deleteTemplate(t.id), "Шаблон удалён");
                          if (current?.id === t.id) setCurrent(null);
                          await reload();
                        } catch { /* toast */ }
                      }}>
                <Trash2 className="size-3.5" />
              </button>
            )}
          </span>
        ))}
        <button type="button" className="press inline-flex h-8 items-center gap-1 rounded-full px-3 text-sm font-medium text-muted-foreground hover:bg-muted"
                onClick={() => setNaming((v) => !v)}>
          <Plus className="size-3.5" /> Сохранить текст
        </button>
        {items.some((t) => t.can_edit) && (
          <button type="button" className="press inline-flex h-8 items-center gap-1 rounded-full px-3 text-sm font-medium text-muted-foreground hover:bg-muted"
                  onClick={() => setManage((v) => !v)}>
            <Pencil className="size-3.5" /> {manage ? "Готово" : "Изменить"}
          </button>
        )}
      </div>
      {current?.can_edit && (
        <button type="button" className="press text-sm font-medium text-primary underline-offset-2 hover:underline" disabled={!!busy}
                onClick={() => save(current)}>
          {busy === "save" ? "Сохраняю…" : `Записать текст редактора в шаблон «${current.title}»`}
        </button>
      )}
      {naming && (
        <div className="row-in flex gap-2">
          <input autoFocus className="h-10 min-w-0 flex-1 rounded-xl border-0 bg-muted px-3 outline-none focus:ring-2 focus:ring-ring/25"
                 placeholder="Название, например «Сбор утром»" value={title} onChange={(e) => setTitle(e.target.value.slice(0, 60))}
                 onKeyDown={(e) => e.key === "Enter" && title.trim() && save(null)} />
          <Button className="press h-10 rounded-xl" disabled={!!busy || !title.trim()} onClick={() => save(null)}>
            {busy === "save" && <LoaderCircle className="animate-spin" />} Сохранить
          </Button>
        </div>
      )}
    </div>
  );
}
