"use client";

import { DateInput } from "@/components/ui/date-input";
import { WeekPicker } from "@/components/ui/week-picker";

import { useEffect, useState } from "react";
import { Check, Hourglass, LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { Switch } from "@/components/ui/switch";
import { toast } from "sonner";
import { ApiError, api, LADDER_STATUSES, type CareerOcrRow, type LadderHistoryItem, type LadderOverviewItem, type LadderRecommendation, type LadderStatus, type OcrBudget } from "@/lib/api";
import { dayMonth } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { budgetOf, ocrLine, recognitions } from "@/lib/ocr";
import { cn } from "@/lib/utils";
import { LpBalanceView, StatusChip } from "../ladder/shared";
import { OcrWait } from "../ui/ocr-wait";

const KIND = { promote: { label: "Повышение", cls: "bg-go-soft text-go" }, demote: { label: "Понижение", cls: "bg-cancel-soft text-cancel" } };
type OcrPhotos = { data: string; mime: string }[];  // скриншоты карьеры — base64 в JSON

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
      <ScreenshotFill onDone={refresh} quota={data?.ocr_budget ?? null} />
      <div className="rounded-2xl bg-card p-4 shadow-lift">
        {/* 18.12 (аудит): on a phone the toggle goes under the text — side by side it squeezed the title
            and the description into a ~90 px column */}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h2 className="font-semibold">LADDER&nbsp;— статусы и рост</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Система рекомендует повышение/понижение, решение принимает человек. Статус меняется только в момент
              подтверждения. LP и защищённая часть — в разделе «LP».
            </p>
          </div>
          {isOwner && (
            <label className="flex shrink-0 cursor-pointer items-center gap-2 self-start rounded-2xl bg-muted/50 px-3 py-2">
              <span className="text-xs font-semibold">Ручное управление</span>
              <Switch checked={manual} onCheckedChange={setManual} />
            </label>
          )}
        </div>
        {manual && <p className="mt-2 text-xs text-wait">Назначайте статус и общий баланс LP напрямую, без уведомлений сотруднику. Записи сохраняются в журнале.</p>}
      </div>

      {recs.length === 0 && <p className="flex items-center gap-2 rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift"><Check className="size-4 shrink-0 text-go" /> Новых рекомендаций нет.</p>}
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
      {histFor && <HistoryDrawer it={histFor} isOwner={isOwner} onClose={() => setHistFor(null)} refresh={refresh} />}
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
          <DateInput value={week} onChange={(e) => setWeek(e.target.value)}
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

function HistoryDrawer({ it, isOwner, onClose, refresh }: { it: LadderOverviewItem; isOwner: boolean; onClose: () => void; refresh: () => Promise<void> }) {
  const { data, reload } = useLoad(() => api.admin.ladderStatusHistory(it.user.id), [it.user.id]);
  const { busy, run } = useAction();
  const [del, setDel] = useState<LadderHistoryItem | null>(null);
  const items = data?.items ?? [];
  const hide = async (h: LadderHistoryItem, on: boolean) => {
    try { await run(`hide-${h.id}`, (k) => api.admin.ladderHideHistory(it.user.id, h.id, on, k), on ? "Скрыто от сотрудника" : "Видно сотруднику"); await reload(); await refresh(); } catch { /* */ }
  };
  const remove = async () => {
    if (!del) return;
    const h = del;
    try { await run(`del-${h.id}`, (k) => api.admin.ladderDeleteHistory(it.user.id, h.id, k), "Запись удалена"); setDel(null); await reload(); await refresh(); } catch { /* */ }
  };
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">История статусов</DrawerTitle>
        <DrawerDescription className="sr-only">Владелец может удалить запись; текущий статус человека не меняется</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <h2 className="font-display text-xl font-semibold">История · {it.user.name}</h2>
          {isOwner && items.length > 0 && (
            <p className="text-xs text-muted-foreground">Удаление записи убирает её из истории и из расчёта достигнутого статуса (тестовые присвоения). Текущий статус человека не меняется.</p>
          )}
          {items.length === 0 && <p className="text-sm text-muted-foreground">Изменений пока нет.</p>}
          {items.map((h) => (
            <div key={h.id} className="space-y-1 rounded-xl bg-muted/50 p-3 text-sm">
              <p className="flex items-center gap-1.5 font-semibold">
                {h.old_status && <StatusChip status={h.old_status} />} → <StatusChip status={h.new_status} />
                <span className="ml-auto text-xs font-normal text-muted-foreground">{h.kind === "manual" ? "вручную" : h.kind === "promotion" ? "повышение" : "понижение"}</span>
              </p>
              <p className="text-xs text-muted-foreground">{h.changed_at.slice(0, 16).replace("T", " ")}{h.changed_by_name ? ` · ${h.changed_by_name}` : ""}</p>
              {h.reason && <p className="text-xs">{h.reason}</p>}
              <div className="flex items-center gap-3">
                <button className="press text-xs font-semibold text-primary" disabled={!!busy} onClick={() => hide(h, !h.hidden_from_employee)}>
                  {h.hidden_from_employee ? "Показать сотруднику" : "Скрыть от сотрудника"}
                </button>
                {isOwner && (
                  <button className="press text-xs font-semibold text-destructive" disabled={!!busy} onClick={() => setDel(h)}>
                    Удалить запись
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </DrawerContent>
      <AlertDialog open={!!del} onOpenChange={(o) => !o && setDel(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Удалить запись истории?</AlertDialogTitle>
            <AlertDialogDescription>
              Запись «{del?.old_status ? `${del.old_status} → ` : ""}{del?.new_status}» будет удалена из истории статусов
              и из расчёта достигнутого статуса. Текущий статус человека не изменится. Действие необратимо.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={!!busy}>Отмена</AlertDialogCancel>
            <AlertDialogAction disabled={!!busy} onClick={(e) => { e.preventDefault(); void remove(); }}>
              {busy === `del-${del?.id}` && <LoaderCircle className="animate-spin" />} Удалить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Drawer>
  );
}

/** 10.12: «Заполнить по скриншоту» — 1–3 скриншота качества (Фамилия И., сделано, опубликовано, % качества)
 * → строки с сопоставлением; владелец правит и записывает в недели LADDER (объём = опубликовано). */
function ScreenshotFill({ onDone, quota: loaded }: { onDone: () => Promise<unknown>; quota: OcrBudget | null }) {
  const { busy, run } = useAction();
  const { data: team } = useLoad(() => api.admin.team(), []);
  const [week, setWeek] = useState(() => {
    const d = new Date();
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7) - 7);
    return d.toISOString().slice(0, 10);
  });
  const [files, setFiles] = useState<File[]>([]);
  const [rows, setRows] = useState<CareerOcrRow[] | null>(null);
  const people = team?.items ?? [];
  const setRow = (i: number, patch: Partial<CareerOcrRow>) =>
    setRows((rs) => (rs ?? []).map((r, j) => (j === i ? { ...r, ...patch } : r)));
  // 18.12: сколько распознаваний осталось до перерыва — та же строка, что в мастере выплат (скриншоты тратят общий
  // лимит). Счётчик приходит с обзором LADDER, с ответом о скриншотах и с ошибками лимита
  const [quota, setQuota] = useState<OcrBudget | null>(loaded);
  const [quotaClock, setQuotaClock] = useState(Date.now());
  const quotaUntil = quota?.until ?? null;
  const paused = !!quotaUntil && Date.parse(quotaUntil) > quotaClock;
  const line = ocrLine(quota, quotaClock, false);  // null — лимит не считается, ничего не показываем
  useEffect(() => { setQuota(loaded); }, [loaded]);
  // перерыв кончился по часам устройства — счётчик берём у сервера: за перерыв он мог измениться
  useEffect(() => {
    if (!quotaUntil) return;
    const ms = Date.parse(quotaUntil) - Date.now();
    if (!(ms > 0)) return;
    const t = setTimeout(() => {
      setQuotaClock(Date.now());
      void api.admin.ladder().then((d) => setQuota(d.ocr_budget ?? null)).catch(() => undefined);
    }, Math.min(ms + 1000, 2_147_000_000));
    return () => clearTimeout(t);
  }, [quotaUntil]);
  // 18.12: скриншоты тратят тот же лимит распознаваний, что и фото ведомости; когда остаются последние,
  // сервер спрашивает (409 ocr_confirm) — скриншоты лежат здесь до ответа
  const [confirmAsk, setConfirmAsk] = useState<{ photos: OcrPhotos; text: string } | null>(null);
  const send = async (photos: OcrPhotos, confirm: boolean) => {
    const res = await run("ocr", () => api.admin.ladderOcr(photos, undefined, confirm));
    if (!res) return;
    setRows(res.rows);
    setQuota(res.ocr_budget ?? null);
    const after = res.ocr_budget;
    toast.success(after?.left == null ? "Распознано"
      : after.left > 0 ? `Распознано — до перерыва осталось ещё ${recognitions(after.left)}`
      : `Распознано — дальше перерыв до ${after.until_hm}`);
  };
  const recognize = async () => {
    if (paused) { toast.message(line?.text ?? "Перерыв в распознавании"); return; }  // сервер всё равно не спросит модель
    let photos: OcrPhotos = [];
    try {
      photos = await Promise.all(files.map(async (f) => {
        const buf = new Uint8Array(await f.arrayBuffer());
        let bin = "";
        for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
        return { data: btoa(bin), mime: f.type || "image/jpeg" };
      }));
      await send(photos, false);
    } catch (e) {
      const view = budgetOf(e);
      if (view) setQuota(view);
      if (e instanceof ApiError && e.code === "ocr_confirm") setConfirmAsk({ photos, text: e.message });  // the rest — toast
    }
  };
  const resolved = (rows ?? []).filter((r) => r.user_id != null);
  const write = async () => {
    try {
      await run("write", (k) => api.admin.ladderWeekSource(week, resolved.map((r) => ({
        user_id: r.user_id!, published: r.published,
        quality_dev: r.quality == null ? null : Math.round((100 - r.quality) * 100) / 100,
      })), k), "Недели заполнены");
      setRows(null); setFiles([]);
      await onDone();
    } catch { /* toast */ }
  };
  return (
    <>
    <section className="space-y-3 rounded-2xl bg-card p-4 shadow-lift">
      <div>
        <h2 className="font-semibold">Заполнить по скриншоту</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Скриншоты качества за неделю: фамилия и инициал, сделано, опубликовано, процент качества.
          В недели LADDER пойдёт опубликовано и качество (100% = идеально); отчёты и график не меняются.
        </p>
      </div>
      {/* 18.12: сколько распознаваний осталось до перерыва (либо когда перерыв кончится) — всегда на виду */}
      {line && (
        <p className={cn("flex items-start gap-2 text-sm font-semibold", line.warn ? "text-wait" : "text-muted-foreground")}>
          <Hourglass className="mt-0.5 size-4 shrink-0" /> {line.text}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <WeekPicker value={week} onChange={setWeek} className="min-w-44" />
        <label className="press flex h-11 cursor-pointer items-center gap-2 rounded-xl bg-muted px-4 text-sm font-semibold">
          {files.length ? `Скриншоты: ${files.length}` : "Прикрепить скриншоты (1–3)"}
          <input type="file" accept="image/png,image/jpeg,image/webp" multiple className="hidden" disabled={!!busy}
                 onChange={(e) => { setFiles(Array.from(e.target.files ?? []).slice(0, 3)); e.target.value = ""; }} />
        </label>
        <Button className="press h-11 rounded-xl font-semibold" disabled={!!busy || files.length === 0} onClick={recognize}>
          {busy === "ocr" && <LoaderCircle className="animate-spin" />} Распознать
        </Button>
      </div>
      {/* 18.12: скриншоты ушли в модель; 25.12 (ТЗ №15): та же индикация «проверка/распознавание», что в мастере
          выплат, — общий компонент OcrWait */}
      {busy === "ocr" && (
        <OcrWait waited={0} label="Распознаю скриншоты…"
                 note={files.length > 1 ? `Скриншотов: ${files.length}.` : null}
                 afterLine={quota?.left != null && !paused && files.length > 0
                   ? quota.left > files.length
                     ? `После этого до перерыва останется ещё ${recognitions(quota.left - files.length)}`
                     : "После этого начнётся перерыв"
                   : null}
                 afterWarn={!!quota && quota.left != null && quota.left <= quota.reserve + 1} />
      )}
      {rows && (
        <div className="space-y-2">
          {rows.map((r, i) => (
            <div key={i} className={cn("space-y-2 rounded-xl p-3", r.user_id == null ? "bg-wait-soft" : "bg-muted/50")}>
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-semibold">{r.text}</span>
                <span className="text-muted-foreground">сделано {r.done}</span>
                {r.user_id == null && <span className="text-xs font-semibold text-wait">не сопоставлен — выберите человека</span>}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <select value={r.user_id ?? ""} onChange={(e) => setRow(i, { user_id: e.target.value ? +e.target.value : null, matched: !!e.target.value })}
                        className="h-10 min-w-40 flex-1 rounded-xl border-0 bg-muted px-3 text-sm outline-none">
                  <option value="">Кто это?</option>
                  {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </select>
                <label className="flex items-center gap-1 text-xs text-muted-foreground">опубл.
                  <input inputMode="numeric" value={String(r.published)} onChange={(e) => setRow(i, { published: Number(e.target.value.replace(/[^\d]/g, "")) || 0 })}
                         className="h-10 w-20 rounded-xl border-0 bg-muted px-2 text-center text-sm text-foreground tabular outline-none" />
                </label>
                <label className="flex items-center gap-1 text-xs text-muted-foreground">качество %
                  <input inputMode="decimal" value={r.quality == null ? "" : String(r.quality)} onChange={(e) => {
                    const v = e.target.value.replace(/[^\d.,]/g, "").replace(",", ".");
                    setRow(i, { quality: v === "" ? null : Number(v) });
                  }}
                         className="h-10 w-20 rounded-xl border-0 bg-muted px-2 text-center text-sm text-foreground tabular outline-none" />
                </label>
              </div>
            </div>
          ))}
          <Button className="press h-11 w-full rounded-xl font-semibold" disabled={!!busy || resolved.length === 0} onClick={write}>
            {busy === "write" && <LoaderCircle className="animate-spin" />} Записать в недели LADDER ({resolved.length})
          </Button>
        </div>
      )}
    </section>
    {/* 18.12: остались последние распознавания — сервер спрашивает, тратить ли их на эти скриншоты */}
    <AlertDialog open={!!confirmAsk} onOpenChange={(o) => !o && setConfirmAsk(null)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Распознать скриншоты?</AlertDialogTitle>
          <AlertDialogDescription>{confirmAsk?.text}.</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl"
                              onClick={() => { if (confirmAsk) void send(confirmAsk.photos, true); }}>
            Распознать
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
    </>
  );
}
