"use client";

import { useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Switch } from "@/components/ui/switch";
import { api, LADDER_STATUSES, type LadderHistoryItem, type LadderOverviewItem, type LadderRecommendation, type LadderStatus } from "@/lib/api";
import { dayMonth } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { LpBalanceView, StatusChip } from "../ladder/shared";

const KIND = { promote: { label: "Повышение", cls: "bg-go-soft text-go" }, demote: { label: "Понижение", cls: "bg-cancel-soft text-cancel" } };

function weekLine(w: { week_start?: string; done: number; pct: number | null }) {
  const ws = w.week_start ? dayMonth(w.week_start) : "";
  return `${ws ? ws + ": " : ""}${w.done} шт., отклонения ${w.pct == null ? "—" : w.pct.toFixed(0) + "%"}`;
}

/** 01.12 LADDER «Карьера → LADDER»: recommendations to confirm, the team overview, exceptions, status history,
 * and the owner's silent «Ручное управление» (docs/tz-ladder.md §5, §9, §12). */
export function LadderSection({ isOwner, onChanged }: { isOwner: boolean; onChanged: () => void }) {
  const { data, reload } = useLoad(() => api.admin.ladder(), []);
  const { data: recData, reload: reloadRecs } = useLoad(() => api.admin.ladderRecommendations("pending"), []);
  const { busy, run } = useAction();
  const [manual, setManual] = useState(false);
  const [rejecting, setRejecting] = useState<LadderRecommendation | null>(null);
  const [reason, setReason] = useState("");
  const [demoteTarget, setDemoteTarget] = useState<LadderStatus | null>(null);
  const [excFor, setExcFor] = useState<LadderOverviewItem | null>(null);
  const [histFor, setHistFor] = useState<LadderOverviewItem | null>(null);
  const items = data?.items ?? [];
  const recs = recData?.items ?? [];

  const refresh = async () => { await Promise.all([reload(), reloadRecs()]); onChanged(); };
  const decide = async (r: LadderRecommendation, approve: boolean, target: string | null, why: string | null) => {
    try {
      await run(`dec-${r.id}`, (k) => api.admin.ladderDecide(r.id, approve, target, why, k),
        approve ? "Статус подтверждён" : "Рекомендация отклонена");
      setRejecting(null); setReason(""); setDemoteTarget(null);
      await refresh();
    } catch { /* toast */ }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-card p-4 shadow-lift">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="font-semibold">LADDER — статусы и рост</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Система рекомендует повышение/понижение, решение принимает человек. Статус меняется только в момент
              подтверждения. LP и защищённая часть — в разделе «LP».
            </p>
          </div>
          {isOwner && (
            <label className="flex shrink-0 cursor-pointer items-center gap-2 rounded-2xl bg-muted/50 px-3 py-2">
              <span className="text-xs font-semibold">Ручное управление</span>
              <Switch checked={manual} onCheckedChange={setManual} />
            </label>
          )}
        </div>
        {manual && <p className="mt-2 text-xs text-wait">Назначайте статус и общий баланс LP напрямую, без уведомлений сотруднику. Записи сохраняются в журнале.</p>}
      </div>

      {recs.length === 0 && <p className="rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift">✅ Новых рекомендаций нет.</p>}
      {recs.map((r) => (
        <div key={r.id} className="row-in space-y-3 rounded-2xl bg-card p-4 shadow-lift">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="font-semibold break-words">{r.name}</p>
              <p className="mt-1 flex items-center gap-1.5 text-sm">
                <StatusChip status={r.current_status ?? "BROKE"} /> → <StatusChip status={r.target_status} />
              </p>
            </div>
            <span className={cn("shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold", KIND[r.kind].cls)}>{KIND[r.kind].label}</span>
          </div>
          <ul className="space-y-0.5 rounded-xl bg-muted/60 p-3 text-sm text-muted-foreground">
            {r.weeks.map((w, i) => <li key={i}>• {weekLine(w)}</li>)}
            <li>Баланс LP на момент рекомендации: {r.lp_at_creation}</li>
          </ul>
          {r.kind === "demote" && (
            <select value={demoteTarget ?? r.target_status} onChange={(e) => setDemoteTarget(e.target.value as LadderStatus)}
                    className="h-11 w-full rounded-2xl border-0 bg-muted px-4 text-sm outline-none">
              {LADDER_STATUSES.filter((s) => LADDER_STATUSES.indexOf(s) < LADDER_STATUSES.indexOf(r.current_status ?? "BROKE"))
                .map((s) => <option key={s} value={s}>Понизить до {s}</option>)}
            </select>
          )}
          <div className="flex gap-2">
            <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!!busy}
                    onClick={() => decide(r, true, r.kind === "demote" ? (demoteTarget ?? r.target_status) : null, null)}>
              {busy === `dec-${r.id}` && <LoaderCircle className="animate-spin" />} Подтвердить
            </Button>
            <Button variant="secondary" className="press h-11 flex-1 rounded-xl font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                    disabled={!!busy} onClick={() => { setRejecting(r); setReason(""); }}>
              Отклонить
            </Button>
          </div>
        </div>
      ))}

      <div className="space-y-3">
        {items.map((it) => (
          <PersonCard key={it.user.id} it={it} manual={manual && isOwner} busy={busy} run={run}
                      onException={() => setExcFor(it)} onHistory={() => setHistFor(it)} refresh={refresh} />
        ))}
      </div>

      <Drawer open={!!rejecting} onOpenChange={(o) => !o && setRejecting(null)} repositionInputs={false}>
        <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
          <DrawerTitle className="sr-only">Отклонить рекомендацию</DrawerTitle>
          <DrawerDescription className="sr-only">Причина сохраняется в истории</DrawerDescription>
          <div className="pb-safe space-y-4 overflow-y-auto px-5 pt-2">
            <h2 className="font-display text-xl font-semibold">Отклонить рекомендацию?</h2>
            <p className="text-sm text-muted-foreground">{rejecting?.name} · {rejecting?.current_status} → {rejecting?.target_status}. Статус не изменится.</p>
            <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))} placeholder="Причина (необязательно)"
                      className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
            <div className="flex gap-2">
              <Button variant="ghost" className="h-12 rounded-2xl" onClick={() => setRejecting(null)}>Назад</Button>
              <Button variant="destructive" className="press h-12 flex-1 rounded-2xl font-semibold" disabled={!!busy}
                      onClick={() => rejecting && decide(rejecting, false, null, reason.trim() || null)}>
                {busy === `dec-${rejecting?.id}` && <LoaderCircle className="animate-spin" />} Отклонить
              </Button>
            </div>
          </div>
        </DrawerContent>
      </Drawer>

      {excFor && <ExceptionDrawer it={excFor} onClose={() => setExcFor(null)} refresh={refresh} />}
      {histFor && <HistoryDrawer it={histFor} onClose={() => setHistFor(null)} refresh={refresh} />}
    </div>
  );
}

function PersonCard({ it, manual, busy, run, onException, onHistory, refresh }: {
  it: LadderOverviewItem; manual: boolean; busy: string | null;
  run: <T>(name: string, fn: (k: string) => Promise<T>, ok?: string) => Promise<T | undefined>;
  onException: () => void; onHistory: () => void; refresh: () => Promise<void>;
}) {
  const u = it.user;
  const [status, setStatus] = useState<LadderStatus>(u.ladder_status ?? "BROKE");
  const [total, setTotal] = useState<number>(u.lp_total ?? 0);
  const warn = it.warnings;
  const applyStatus = async () => {
    try { await run(`ms-${u.id}`, (k) => api.admin.ladderManualStatus(u.id, status, null, k), `Статус: ${status}`); await refresh(); } catch { /* */ }
  };
  const applyLp = async () => {
    try { await run(`ml-${u.id}`, (k) => api.admin.ladderManualLp(u.id, total, null, k), `Баланс: ${total} LP`); await refresh(); } catch { /* */ }
  };
  return (
    <div className="row-in space-y-3 rounded-2xl bg-card p-4 shadow-lift">
      <div className="flex items-center justify-between gap-3">
        <p className="min-w-0 font-semibold break-words">{u.name}</p>
        <StatusChip status={u.ladder_status ?? "BROKE"} />
      </div>
      <LpBalanceView lp={it.lp} />
      <p className="text-sm text-muted-foreground">
        Неделя: {it.week.done} шт. · отклонения {it.week.pct == null ? "—" : it.week.pct.toFixed(0) + "%"} · план {it.week.plan}
      </p>
      {(warn.quality_over > 0 || warn.below_activity > 0 || warn.lp_below) && (
        <p className="rounded-xl bg-wait-soft px-3 py-2 text-xs text-wait">
          ⚠️ {[warn.quality_over > 0 && `качество выше нормы (${warn.quality_over} нед.)`,
            warn.below_activity > 0 && `объём ниже минимума (${warn.below_activity} нед.)`,
            warn.lp_below && "баланс LP ниже порога"].filter(Boolean).join("; ")}
        </p>
      )}
      <div className="flex gap-2">
        <Button variant="secondary" className="press h-10 flex-1 rounded-xl text-sm font-semibold" onClick={onException}>Исключение</Button>
        <Button variant="secondary" className="press h-10 flex-1 rounded-xl text-sm font-semibold" onClick={onHistory}>История статусов</Button>
      </div>
      {manual && (
        <div className="space-y-2 rounded-xl bg-muted/50 p-3">
          <p className="text-xs font-semibold text-muted-foreground">Ручное управление (без уведомления)</p>
          <div className="flex flex-wrap gap-1">
            {LADDER_STATUSES.map((s) => (
              <button key={s} onClick={() => setStatus(s)}
                      className={cn("press rounded-lg px-2.5 py-1.5 text-xs font-bold", status === s ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
                {s}
              </button>
            ))}
          </div>
          <Button className="press h-10 w-full rounded-xl text-sm font-semibold" disabled={!!busy || status === u.ladder_status} onClick={applyStatus}>
            {busy === `ms-${u.id}` && <LoaderCircle className="animate-spin" />} Назначить статус
          </Button>
          <div className="flex gap-2">
            <input type="number" min={0} value={total} onChange={(e) => setTotal(Math.max(0, Math.floor(+e.target.value || 0)))}
                   className="h-10 w-full rounded-xl border-0 bg-muted px-3 text-sm outline-none" />
            <Button className="press h-10 shrink-0 rounded-xl text-sm font-semibold" disabled={!!busy || total === u.lp_total} onClick={applyLp}>
              {busy === `ml-${u.id}` && <LoaderCircle className="animate-spin" />} Задать баланс
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}

function ExceptionDrawer({ it, onClose, refresh }: { it: LadderOverviewItem; onClose: () => void; refresh: () => Promise<void> }) {
  const { busy, run } = useAction();
  const [week, setWeek] = useState("");
  const [kind, setKind] = useState<"excused" | "no_tasks">("excused");
  const [reason, setReason] = useState("");
  const submit = async () => {
    try {
      await run("exc", (k) => api.admin.ladderException(it.user.id, week, kind, reason.trim(), k), "Исключение согласовано");
      await refresh(); onClose();
    } catch { /* */ }
  };
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Исключение на неделю</DrawerTitle>
        <DrawerDescription className="sr-only">Неделя не считается ни в повышение, ни в понижение</DrawerDescription>
        <div className="pb-safe space-y-4 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">Исключение · {it.user.name}</h2>
          <p className="text-sm text-muted-foreground">Неделя становится нейтральной. «Уважительная причина» расходует лимит 2/мес на статус; «мало заданий» — нет.</p>
          <input type="date" value={week} onChange={(e) => setWeek(e.target.value)}
                 className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none" />
          <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1">
            {(["excused", "no_tasks"] as const).map((k) => (
              <button key={k} onClick={() => setKind(k)} className={cn("press h-10 rounded-xl text-sm font-semibold", kind === k ? "bg-card shadow-lift" : "text-muted-foreground")}>
                {k === "excused" ? "Уважительная причина" : "Мало заданий"}
              </button>
            ))}
          </div>
          <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))} placeholder="Причина (обязательно)"
                    className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none" />
          <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy || !week || !reason.trim()} onClick={submit}>
            {busy === "exc" && <LoaderCircle className="animate-spin" />} Согласовать
          </Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}

function HistoryDrawer({ it, onClose, refresh }: { it: LadderOverviewItem; onClose: () => void; refresh: () => Promise<void> }) {
  const { data, reload } = useLoad(() => api.admin.ladderStatusHistory(it.user.id), [it.user.id]);
  const { busy, run } = useAction();
  const items = data?.items ?? [];
  const hide = async (h: LadderHistoryItem, on: boolean) => {
    try { await run(`hide-${h.id}`, (k) => api.admin.ladderHideHistory(it.user.id, h.id, on, k), on ? "Скрыто от сотрудника" : "Видно сотруднику"); await reload(); await refresh(); } catch { /* */ }
  };
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">История статусов</DrawerTitle>
        <DrawerDescription className="sr-only">Подтверждённые изменения не удаляются</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">История · {it.user.name}</h2>
          {items.length === 0 && <p className="text-sm text-muted-foreground">Изменений пока нет.</p>}
          {items.map((h) => (
            <div key={h.id} className="space-y-1 rounded-xl bg-muted/50 p-3 text-sm">
              <p className="flex items-center gap-1.5 font-semibold">
                {h.old_status && <StatusChip status={h.old_status} />} → <StatusChip status={h.new_status} />
                <span className="ml-auto text-xs font-normal text-muted-foreground">{h.kind === "manual" ? "вручную" : h.kind === "promotion" ? "повышение" : "понижение"}</span>
              </p>
              <p className="text-xs text-muted-foreground">{h.changed_at.slice(0, 16).replace("T", " ")}{h.changed_by_name ? ` · ${h.changed_by_name}` : ""}</p>
              {h.reason && <p className="text-xs">{h.reason}</p>}
              <button className="press text-xs font-semibold text-primary" disabled={!!busy} onClick={() => hide(h, !h.hidden_from_employee)}>
                {h.hidden_from_employee ? "Показать сотруднику" : "Скрыть от сотрудника"}
              </button>
            </div>
          ))}
        </div>
      </DrawerContent>
    </Drawer>
  );
}
