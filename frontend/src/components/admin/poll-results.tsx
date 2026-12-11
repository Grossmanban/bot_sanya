"use client";

import { useState } from "react";
import { BarChart3, Check, Eye, EyeOff, LoaderCircle, Pencil, Trash2 } from "lucide-react";
import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Skeleton } from "@/components/ui/skeleton";
import { api, type Poll } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { PollFields, emptyPoll, type PollState } from "./poll-fields";

/** 11.12: the author's poll results in «Отправленные» — tallies, names (when shown), the correct marks of a quiz,
 * suggested options, «Закрыть опрос», не проголосовавшие + напоминание, и lifecycle (изменить/скрыть/удалить). */
export function PollResults({ broadcastId, onChanged }: { broadcastId: number; onChanged?: () => void }) {
  const { data, reload } = useLoad(() => api.admin.pollResults(broadcastId), [broadcastId]);
  const { busy, run } = useAction();
  const [confirm, setConfirm] = useState(false);
  const [del, setDel] = useState(false);
  const [editing, setEditing] = useState(false);
  if (!data) return <Skeleton className="mt-3 h-24 rounded-2xl" />;
  const poll = data.poll;
  const results = poll.results;
  const total = results?.total_voters ?? 0;
  const nonVoters = results?.non_voters ?? [];
  const win = data.window;
  const hidden = poll.visibility === "hidden";
  async function close() {
    const res = await run("close", (k) => api.admin.closePoll(broadcastId, k), "Опрос закрыт, итоги разосланы");
    if (res) { setConfirm(false); await reload(); onChanged?.(); }
  }
  async function remind(userId: number | null) {
    await run(userId == null ? "remind-all" : `remind-${userId}`,
      (k) => api.admin.pollRemind(broadcastId, userId == null ? null : [userId], k),
      userId == null ? "Напоминание отправлено всем не проголосовавшим" : "Напоминание отправлено");
    await reload();
  }
  async function toggleHide() {
    const res = await run("vis", (k) => api.admin.pollVisibility(broadcastId, !hidden, k), hidden ? "Опрос снова виден" : "Опрос скрыт");
    if (res) { await reload(); onChanged?.(); }
  }
  async function remove() {
    const res = await run("del", (k) => api.admin.pollDelete(broadcastId, k), "Опрос удалён");
    if (res) {
      setDel(false);
      const m = res.messages;
      if (m && m.expired > 0) toast.info(`Сообщения удалены не у всех: у ${m.expired} вышло окно 48 ч`);
      await reload(); onChanged?.();
    }
  }
  return (
    <div className="mt-3 space-y-3 rounded-2xl bg-muted/50 p-4">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-sm font-semibold"><BarChart3 className="size-4 text-[#8A8DF6]" /> {poll.question}</p>
        <span className="shrink-0 text-xs text-muted-foreground tabular">{total} из {results?.recipients ?? 0}</span>
      </div>
      {hidden && <p className="text-xs font-semibold text-wait">Опрос скрыт из ленты участников</p>}
      {poll.deleted_at && <p className="text-xs font-semibold text-cancel">Опрос удалён</p>}
      {results && (
        <div className="space-y-3">
          {results.options.map((o) => {
            const pct = total > 0 ? Math.round((o.votes / total) * 100) : 0;
            return (
              <div key={o.id} className="space-y-1">
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span className="min-w-0 flex-1 truncate">
                    {o.correct && <Check className="mb-0.5 mr-1 inline size-3.5 text-go" strokeWidth={3} />}
                    {o.text}
                    {o.suggested_by != null && <span className="ml-1 text-xs text-muted-foreground">· предложен</span>}
                  </span>
                  <span className="shrink-0 tabular text-muted-foreground">{o.votes} · {pct}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-foreground/[0.08]">
                  <div className="h-full rounded-full bg-[#8A8DF6] transition-[width] duration-700"
                       style={{ width: `${Math.max(pct, o.votes > 0 ? 4 : 0)}%` }} />
                </div>
                {o.voters.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {o.voters.map((n, i) => (
                      <span key={i} className="rounded-full bg-foreground/[0.07] px-2 py-0.5 text-xs text-foreground/80">{n}</span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {poll.phase === "active" && nonVoters.length > 0 && (
        <div className="space-y-2 rounded-2xl bg-background/60 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs font-semibold text-muted-foreground">Не проголосовали ({nonVoters.length})</span>
            <button className="press text-xs font-semibold text-primary" disabled={!!busy} onClick={() => remind(null)}>
              {busy === "remind-all" ? <LoaderCircle className="inline size-3 animate-spin" /> : null} Напомнить всем
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {nonVoters.map((n) => (
              <span key={n.user_id} className="flex items-center gap-1 rounded-full bg-foreground/[0.07] px-2 py-0.5 text-xs">
                {n.name}
                <button className="press font-semibold text-primary" disabled={!!busy} onClick={() => remind(n.user_id)} title="Напомнить">
                  {busy === `remind-${n.user_id}` ? <LoaderCircle className="size-3 animate-spin" /> : "↗"}
                </button>
              </span>
            ))}
          </div>
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        {poll.phase === "active" && (
          <Button variant="secondary" className="h-10 flex-1 rounded-2xl font-semibold" disabled={!!busy} onClick={() => setConfirm(true)}>
            {busy === "close" ? <LoaderCircle className="animate-spin" /> : null} Закрыть опрос
          </Button>
        )}
        {!poll.deleted_at && (
          <Button variant="secondary" className="h-10 rounded-2xl px-3 font-semibold" disabled={!!busy} onClick={() => setEditing(true)}>
            <Pencil className="size-4" /> Изменить
          </Button>
        )}
        {!poll.deleted_at && (
          <Button variant="secondary" className="h-10 rounded-2xl px-3 font-semibold" disabled={!!busy} onClick={toggleHide}>
            {busy === "vis" ? <LoaderCircle className="size-4 animate-spin" /> : hidden ? <Eye className="size-4" /> : <EyeOff className="size-4" />}
            {hidden ? "Показать" : "Скрыть"}
          </Button>
        )}
        {!poll.deleted_at && (
          <Button variant="secondary" className="h-10 rounded-2xl px-3 font-semibold text-cancel" disabled={!!busy} onClick={() => setDel(true)}>
            <Trash2 className="size-4" /> Удалить
          </Button>
        )}
      </div>
      {win && !poll.deleted_at && (
        <p className="text-xs text-muted-foreground">
          {win.can_delete
            ? <>Удалить сообщения у получателей можно до {win.delete_until?.slice(0, 16).replace("T", " ")} (окно Telegram 48 ч). Изменение доступно всегда.</>
            : <>Время удаления вышло (48 ч) — сообщения у получателей уже не удалить. Изменение доступно всегда.</>}
        </p>
      )}
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Закрыть опрос?</AlertDialogTitle>
            <AlertDialogDescription>
              Голосование остановится, а итоги придут вам и участникам. Открыть опрос снова будет нельзя.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Ещё пусть голосуют</AlertDialogCancel>
            <AlertDialogAction className={cn("rounded-xl")} onClick={close}>Закрыть</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog open={del} onOpenChange={setDel}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Удалить опрос?</AlertDialogTitle>
            <AlertDialogDescription>
              Опрос исчезнет для всех, а бот удалит отправленное сообщение из чатов получателей
              {win?.can_delete ? " (пока действует окно 48 ч)" : " — окно 48 ч вышло, сообщения останутся у получателей"}.
              Голоса и итоги сохранятся в базе. Действие необратимо.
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
      {editing && <PollEdit poll={poll} onClose={() => setEditing(false)} reload={async () => { await reload(); onChanged?.(); }} />}
    </div>
  );
}

function pollToState(p: Poll): PollState {
  return {
    ...emptyPoll(),
    question: p.question, description: p.description ?? "",
    options: p.options.map((o) => ({ text: o.text, correct: !!o.correct })),
    multiple: p.multiple, show_names: p.show_names, allow_suggest: p.allow_suggest, allow_change: p.allow_change,
    random_order: p.random_order, quiz: p.quiz,
    deadline_min: p.deadline_value != null ? null : (p.deadline_min ?? null),
    deadline_custom: p.deadline_value != null,
    deadline_value: p.deadline_value != null ? String(p.deadline_value) : "",
    deadline_unit: p.deadline_unit ?? "min",
    reward_type: p.reward_type ?? "none", reward_amount: p.reward_amount != null ? String(p.reward_amount) : "",
    reward_text: p.reward_text ?? "", penalty_type: p.penalty_type ?? "none",
    penalty_amount: p.penalty_amount != null ? String(p.penalty_amount) : "",
  };
}

function PollEdit({ poll, onClose, reload }: { poll: Poll; onClose: () => void; reload: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [st, setSt] = useState<PollState>(() => pollToState(poll));
  const locked = (poll.results?.total_voters ?? 0) > 0;
  async function save() {
    if (!st.question.trim()) { toast.error("Напишите вопрос"); return; }
    if (st.options.some((o) => !o.text.trim())) { toast.error("Заполните варианты"); return; }
    if (st.quiz && !st.options.some((o) => o.correct)) { toast.error("Отметьте правильный ответ"); return; }
    const changes: Record<string, unknown> = {
      question: st.question.trim(), description: st.description,
      multiple: st.multiple, show_names: st.show_names, allow_suggest: st.allow_suggest,
      allow_change: st.allow_change, random_order: st.random_order, quiz: st.quiz,
      deadline_min: st.deadline_custom ? null : st.deadline_min,
      deadline_value: st.deadline_custom ? Number(st.deadline_value) || null : null,
      deadline_unit: st.deadline_custom ? st.deadline_unit : null,
      reward_type: st.quiz ? st.reward_type : "none",
      reward_amount: st.quiz && (st.reward_type === "money" || st.reward_type === "lp") ? Number(st.reward_amount) || null : null,
      reward_text: st.quiz && st.reward_type === "prize" ? st.reward_text.trim() : null,
      penalty_type: st.quiz ? st.penalty_type : "none",
      penalty_amount: st.quiz && (st.penalty_type === "money" || st.penalty_type === "lp") ? Number(st.penalty_amount) || null : null,
    };
    if (!locked) changes.options = st.options.map((o) => ({ text: o.text.trim(), correct: o.correct }));
    const res = await run("edit", (k) => api.admin.pollUpdate(poll.broadcast_id, poll.version ?? 1, changes, k), "Опрос изменён");
    if (res) { await reload(); onClose(); }
  }
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Изменить опрос</DrawerTitle>
        <DrawerDescription className="sr-only">Правка вопроса, вариантов и срока</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">Изменить опрос</h2>
          {locked && <p className="rounded-2xl bg-wait-soft px-4 py-2 text-xs text-wait">По опросу уже есть голоса: варианты и тип голосования менять нельзя — только вопрос, описание, срок и показ имён.</p>}
          <PollFields value={st} onChange={setSt} />
          <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy} onClick={save}>
            {busy === "edit" ? <LoaderCircle className="animate-spin" /> : null} Сохранить
          </Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}