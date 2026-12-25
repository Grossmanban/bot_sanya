"use client";

import { DateInput } from "@/components/ui/date-input";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Ban, Check, ChevronLeft, ChevronRight, Copy, FileSpreadsheet, Hourglass, ImagePlus, LoaderCircle, Pencil, Plus, ScanLine, Search, X } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import { ApiError, api, newKey, ROLE_TITLES, type LazyRuleV3, type OcrBudget, type ParsedReport, type PayoutBatch, type PayoutRates, type PayoutRow, type PayoutSummary, type PayoutTransferItem, type PayoutTransfers } from "@/lib/api";
import { useProductsEnabled } from "@/lib/caps";
import { compressImage } from "@/lib/image";
import { addDays, dayMonth, ddmm, parseDay, plural, rub } from "@/lib/format";
import { moscowToday, useAction, useLoad } from "@/lib/hooks";
import { useCountUp } from "@/lib/use-count-up";
import { budgetOf, ocrLine, recognitions } from "@/lib/ocr";
import { haptic, tapHaptic } from "@/lib/telegram";
import { TONE_CHIP } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { TxForm } from "./money";
import { AlicePayout } from "./alice-payout";
import { OcrWait } from "../ui/ocr-wait";
import { ReasonChips } from "../reason-chips";

const field = "h-11 w-full rounded-xl border-0 bg-muted px-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

/** Payout registry (ТЗ модуль 10): history and the three-step wizard. Owners only. */
export function PayoutsSection() {
  const list = useLoad(() => api.admin.payouts(), []);
  const productsOn = useProductsEnabled();  // 18.11: «Алиса»/«Яндекс Плюс» off — no product payouts in the registry
  const [mode, setMode] = useState<"list" | "new" | "alice" | "plus" | number>("list");
  const [archive, setArchive] = useState(false);

  if (mode === "new" && list.data) {
    return <Wizard defaults={list.data.rates} ocr={list.data.ocr} quota={list.data.ocr_budget}
                   onClose={async (id) => { await list.reload(); setMode(id ?? "list"); }} />;
  }
  if (mode === "alice" || mode === "plus") {
    return <AlicePayout key={mode} product={mode} onClose={async (id) => { await list.reload(); setMode(id ?? "list"); }} />;
  }
  if (typeof mode === "number") return <BatchView id={mode} onBack={async () => { await list.reload(); setMode("list"); }} />;
  const shown = (list.data?.items ?? []).filter((b) => (b.status === "annulled") === archive);

  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <h2 className="font-display text-xl font-semibold">Реестр выплат</h2>
        <p className="mt-1.5 text-[15px] text-hero-muted">
          Сумму каждому указываете вы (по отчёту бухгалтера); штуки и тренерские считаются сами. План и факт за период —
          справкой под именем. Бонусы плюсуются, штрафы и вычеты зачитываются полностью при ближайшей выплате,
          долг сверх выплаты переносится.
        </p>
        <Button className="press mt-4 h-12 rounded-2xl bg-white px-5 text-[15px] font-semibold text-hero hover:bg-white/90"
                disabled={!list.data} onClick={() => { tapHaptic(); setMode("new"); }}>
          <Plus /> Новая выплата
        </Button>
        {productsOn && (
          <>
            <Button variant="ghost" className="press mt-4 ml-2 h-12 rounded-2xl px-4 text-[15px] text-hero-foreground hover:bg-white/10"
                    disabled={!list.data} onClick={() => { tapHaptic(); setMode("alice"); }}>
              По «Алисе»
            </Button>
            <Button variant="ghost" className="press mt-4 ml-2 h-12 rounded-2xl px-4 text-[15px] text-hero-foreground hover:bg-white/10"
                    disabled={!list.data} onClick={() => { tapHaptic(); setMode("plus"); }}>
              По «Яндекс Плюсу»
            </Button>
          </>
        )}
      </section>
      <div className="flex gap-1 rounded-2xl bg-card p-1 shadow-lift">
        {([[false, "Действующие"], [true, "Архив"]] as const).map(([a, label]) => (
          <button key={label} onClick={() => setArchive(a)}
                  className={cn("press h-10 flex-1 rounded-xl text-sm font-semibold", archive === a ? "bg-primary text-primary-foreground" : "text-muted-foreground")}>
            {label}
          </button>
        ))}
      </div>
      {!list.data ? <Skeleton className="h-40 rounded-3xl" /> : shown.length === 0 ? (
        <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">
          {archive ? "Аннулированных выплат нет." : "Выплат ещё не было."}
        </p>
      ) : (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <ul className="divide-y">
            {shown.map((b) => (
              <li key={b.id}>
                <button onClick={() => setMode(b.id)} className="press flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-muted/60 md:px-6">
                  <span className="min-w-0 flex-1">
                    <span className="flex min-w-0 items-center gap-2">
                      <span className="truncate font-medium">
                        №{b.id} {b.title}{b.product && <span className="ml-1.5 text-xs font-normal text-muted-foreground">· {b.product === "plus" ? "Яндекс Плюс" : "Алиса"}</span>}
                      </span>
                      {/* §27: the shared scale — a fixed payout is done (green), an annulled one is archive (grey) */}
                      <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold",
                        TONE_CHIP[b.status === "annulled" ? "archive" : "ok"])}>
                        {b.status === "annulled" ? "Аннулирована" : "Проведена"}
                      </span>
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {dayMonth(b.period_from)} – {dayMonth(b.period_to)} · {b.people} {plural(b.people, "человек", "человека", "человек")}
                      {(b.version ?? 1) > 1 ? ` · версия ${b.version}` : ""}{b.status === "annulled" ? ` · аннулирована${b.annul_reason ? `: ${b.annul_reason}` : ""}` : ""}
                    </span>
                  </span>
                  <span className="font-display font-semibold tabular">{rub(b.total)}</span>
                  <ChevronRight className="size-4 text-muted-foreground" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function periodPresets(today: string) {
  // 09.12: только «Прошлая неделя» (пн–вс) — половины месяца убраны по просьбе владельца.
  // weekday у parseDay уже 0 = понедельник; неделя может переходить через месяц (30.11–06.12)
  const lastMon = addDays(today, -parseDay(today).weekday - 7);
  return [{ label: "Прошлая неделя", from: lastMon, to: addDays(lastMon, 6) }];
}

function Wizard({ defaults, ocr, quota: startQuota, onClose }: {
  defaults: PayoutRates; ocr: boolean; quota: OcrBudget | null; onClose: (id?: number) => void;
}) {
  const today = moscowToday();
  const presets = periodPresets(today);
  const nets = useLoad(() => api.admin.networks(), []);
  // 25.12 (ТЗ №15): настройка выключила сообщение после фиксации — блок в шаге 3 не показываем
  const cfg = useLoad(() => api.admin.settings(), [], false);
  const noticeOn = cfg.data ? cfg.data.settings.payout_commit_notice_enabled !== false : true;
  const [step, setStep] = useState(1);
  const autoTitle = (f: string, t: string) => `Зарплата ${ddmm(f)}–${ddmm(t)}`;
  const [title, setTitle] = useState(autoTitle(presets[0].from, presets[0].to));
  // название следует за периодом, пока владелец не вписал своё; пресет возвращает автоназвание
  const [titleTouched, setTitleTouched] = useState(false);
  const [from, setFrom] = useState(presets[0].from);
  const [to, setTo] = useState(presets[0].to);
  const fromRef = useRef<HTMLInputElement>(null);
  const customPeriod = !presets.some((p) => p.from === from && p.to === to);
  const pickPeriod = (f: string, t: string) => {
    if (f && t && !titleTouched) setTitle(autoTitle(f, t));
  };
  const [network, setNetwork] = useState<number | null>(null);
  const [rates, setRates] = useState<PayoutRates>(defaults);
  const [rows, setRows] = useState<PayoutRow[]>([]);
  const [summary, setSummary] = useState<PayoutSummary | null>(null);
  // 25.12 (№1): правило v3 — кратность налога для формулы у копилки
  const [lazyRule, setLazyRule] = useState<LazyRuleV3 | null>(null);
  const [include, setInclude] = useState<Record<number, boolean>>({});
  // 30.11: «Показывать заблокированных» — off by default; on it the blocked appear with their open debts
  const [showBlocked, setShowBlocked] = useState(false);
  // 18.11: the owner's hand-entered amount per person (the accountant's report rules), "" — not entered yet
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  // the parsed report survives closing the dialog — an accidental tap must not re-run the recognition
  const [report, setReport] = useState<ParsedReport | null>(null);
  // 12.12: «По фото» — порядок строк ведомости; ручные подсказки «кто есть кто» запоминаются в этой выплате
  const [photoPicks, setPhotoPicks] = useState<Record<number, number | null> | null>(null);
  const [photoOrder, setPhotoOrder] = useState<number[] | null>(null);
  const [sortByPhoto, setSortByPhoto] = useState(false);
  // 12.12: сообщение сотрудникам о выплате — предпросмотр и правка шаблона (как в онбординге)
  const [noticeOpen, setNoticeOpen] = useState(false);
  const [noticePreview, setNoticePreview] = useState<{ name: string; text: string } | null>(null);
  const [noticeTemplate, setNoticeTemplate] = useState<string | null>(null);
  const [noticeEditing, setNoticeEditing] = useState(false);
  const [noticeDraft, setNoticeDraft] = useState("");
  const [photoOpen, setPhotoOpen] = useState(false);
  const photoInput = useRef<HTMLInputElement>(null);
  const [proof, setProof] = useState<string[]>([]);
  const [dedProof, setDedProof] = useState<string[]>([]);
  // 08.12: уведомление о выплате — оба переключателя по умолчанию включены
  const [notify, setNotify] = useState(true);
  const [notifyAll, setNotifyAll] = useState(true);
  const { busy, run } = useAction();
  // 18.12: лимит распознаваний — сколько осталось до перерыва; каждый ответ сервера о фото приносит новый счётчик
  const [quota, setQuota] = useState<OcrBudget | null>(startQuota);
  const [quotaClock, setQuotaClock] = useState(Date.now());
  const quotaUntil = quota?.until ?? null;
  const paused = !!quotaUntil && Date.parse(quotaUntil) > quotaClock;
  const line = ocrLine(quota, quotaClock);  // null — лимит не считается, ничего не показываем
  const dialogLine = quota?.left == null ? null
    : !paused ? `До перерыва осталось ещё ${recognitions(quota.left)}`
    : quota.refused ? `OpenCode исчерпал лимит бесплатных моделей — ближайшая попытка не раньше ${quota.until_hm}`
    : `Перерыв до ${quota.until_hm} — лимит распознаваний исчерпан. «Другое фото» заработает после перерыва`;
  // пока фото распознаётся (10–120 с) — на экране идут секунды ожидания
  const [photoSince, setPhotoSince] = useState<number | null>(null);
  const [waited, setWaited] = useState(0);
  // сервер спросил, тратить ли одно из последних распознаваний (409 ocr_confirm) — фото лежит здесь до ответа
  // (`fresh` — вопрос возник после «Заново»: согласие снова спрашивает модель, а не берёт прежний результат)
  const [confirmAsk, setConfirmAsk] = useState<{ blob: Blob; text: string; fresh: boolean } | null>(null);
  // 25.12 (ТЗ №15): черновик мастера на сервере — восстановление после закрытия вкладки, обновления или
  // перезапуска; автосохранение с дебаунсом, ревизии не дают двум вкладкам затирать друг друга
  const draft = useLoad(() => api.admin.payoutDraft(), []);
  const [restored, setRestored] = useState(false);
  const [committedDraft, setCommittedDraft] = useState<number | null>(null);
  const [draftPhoto, setDraftPhoto] = useState<{ id: number; url: string } | null>(null);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "retry" | "error">("idle");
  const revision = useRef(0);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastDraftSig = useRef("");
  const saveRetries = useRef(0);

  // перерыв кончился по часам устройства — счётчик берём у сервера: за перерыв он мог измениться
  useEffect(() => {
    if (!quotaUntil) return;
    const ms = Date.parse(quotaUntil) - Date.now();
    if (!(ms > 0)) return;
    const t = setTimeout(() => {
      setQuotaClock(Date.now());
      void api.admin.payouts().then((d) => setQuota(d.ocr_budget ?? null)).catch(() => undefined);
    }, Math.min(ms + 1000, 2_147_000_000));
    return () => clearTimeout(t);
  }, [quotaUntil]);

  useEffect(() => {
    if (photoSince == null) return;
    const t = setInterval(() => setWaited(Math.round((Date.now() - photoSince) / 1000)), 1000);
    return () => clearInterval(t);
  }, [photoSince]);

  // восстановление: OCR-результаты, суммы, галочки, документы и фото приходят из черновика — OCR заново не
  // запускается; зафиксированный черновик открывает итог выплаты, а не нового мастера
  useEffect(() => {
    const d = draft.data?.draft;
    if (!draft.data || restored) return;
    if (d?.committed_batch_id) {
      setCommittedDraft(d.committed_batch_id);
      setRestored(true);
      return;
    }
    if (d) {
      const s = d.state as Record<string, unknown>;
      revision.current = d.revision;
      if (typeof s.step === "number" && s.step >= 1 && s.step <= 3) setStep(s.step);
      if (typeof s.title === "string") { setTitle(s.title); setTitleTouched(!!s.title_touched); }
      if (typeof s.from === "string") setFrom(s.from);
      if (typeof s.to === "string") setTo(s.to);
      if ("network" in s) setNetwork((s.network as number | null) ?? null);
      if (s.rates && typeof s.rates === "object") setRates({ ...defaults, ...(s.rates as PayoutRates) });
      if (s.amounts && typeof s.amounts === "object") setAmounts(s.amounts as Record<number, string>);
      if (s.include && typeof s.include === "object") setInclude(s.include as Record<number, boolean>);
      if (typeof s.show_blocked === "boolean") setShowBlocked(s.show_blocked);
      if (typeof s.sort_by_photo === "boolean") setSortByPhoto(s.sort_by_photo);
      if (s.report && typeof s.report === "object") setReport(s.report as ParsedReport);
      if ("photo_picks" in s) setPhotoPicks((s.photo_picks as Record<number, number | null> | null) ?? null);
      if ("photo_order" in s) setPhotoOrder((s.photo_order as number[] | null) ?? null);
      if (Array.isArray(s.proof)) setProof(s.proof as string[]);
      if (Array.isArray(s.ded_proof)) setDedProof(s.ded_proof as string[]);
      if (Array.isArray(s.rows)) setRows(s.rows as PayoutRow[]);
      if (s.summary && typeof s.summary === "object") setSummary(s.summary as PayoutSummary);
      if (s.photo && typeof s.photo === "object") setDraftPhoto(s.photo as { id: number; url: string });
    }
    setRestored(true);
  }, [draft.data, restored, defaults]);

  // named function expression: the retry refers to its own name, so the hook needs no dependency on itself
  const saveDraft = useCallback(async function saveDraft() {
    if (committedDraft) return;
    setSaveState("saving");
    const state = { step, title, title_touched: titleTouched, from, to, network, rates, amounts, include,
      show_blocked: showBlocked, sort_by_photo: sortByPhoto, report, photo_picks: photoPicks,
      photo_order: photoOrder, proof, ded_proof: dedProof, rows, summary, photo: draftPhoto };
    try {
      const res = await api.admin.savePayoutDraft(revision.current, state as unknown as Record<string, unknown>);
      revision.current = res.revision;
      saveRetries.current = 0;
      setSaveState("saved");
    } catch (e) {
      if (e instanceof ApiError && e.code === "committed") return;  // черновик уже зафиксирован — нечего сохранять
      if (e instanceof ApiError && e.code === "stale_revision" && e.data.draft) {
        // другая вкладка сохранила позже — берём её ревизию и повторяем свою попытку
        revision.current = (e.data.draft as { revision: number }).revision;
      }
      saveRetries.current += 1;
      if (saveRetries.current > 5) {
        setSaveState("error");
        return;
      }
      setSaveState("retry");
      setTimeout(() => { void saveDraft(); }, 1500 * saveRetries.current);
    }
  }, [committedDraft, step, title, titleTouched, from, to, network, rates, amounts, include, showBlocked, sortByPhoto,
      report, photoPicks, photoOrder, proof, dedProof, rows, summary, draftPhoto]);

  // автосохранение с дебаунсом — состояние «Сохранено / Сохраняю… / Не сохранилось — повторяю»; повторный вход с той же
  // сигнатурой отсекается сравнением выше, поэтому смена saveDraft при каждом изменении полей лишних запросов не даёт
  const draftSig = JSON.stringify([step, title, titleTouched, from, to, network, rates, amounts, include,
    showBlocked, sortByPhoto, report, photoPicks, photoOrder, proof, dedProof, rows, summary, draftPhoto]);
  useEffect(() => {
    if (!restored || committedDraft) return;
    if (draftSig === lastDraftSig.current) return;
    lastDraftSig.current = draftSig;
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => { void saveDraft(); }, 800);
  }, [draftSig, restored, committedDraft, saveDraft]);
  useEffect(() => () => { if (saveTimer.current) clearTimeout(saveTimer.current); }, []);

  const entered = useMemo(() => Object.fromEntries(
    Object.entries(amounts).filter(([, v]) => v !== "").map(([id, v]) => [Number(id), Number(v)])) as Record<number, number>,
    [amounts]);

  async function calc() {
    try {
      const res = await run("calc", () => api.admin.previewPayout({ date_from: from, date_to: to, network_id: network, rates,
        manual: true, amounts: {}, included: [], show_blocked: showBlocked }));
      if (!res) return;
      setRows(res.rows);
      setSummary(res.summary);
      // «не работавшие в период — галочка снята»; 12.12: тренер/инструктор с работавшей командой — включён сам
      setInclude(Object.fromEntries(res.rows.map((r) => [r.user_id,
        !!(r.personal_volume || r.plan_volume || r.bonuses || r.fines || r.deductions || r.commission || r.team_active)])));
      setAmounts({});
      setStep(2);
    } catch {
      /* toast shown */
    }
  }

  /** recalculate with what is entered now: the commissions and the settling come back from the server */
  const reqSeq = useRef(0);
  const recalc = useCallback(async (keepTicks = true, blocked = showBlocked) => {
    const seq = ++reqSeq.current;  // 12.12: a slow earlier answer never overwrites a newer one
    try {
      // 12.12: в расчёт идут все отмеченные галочкой, а не только те, кто уже есть в списке, — иначе первый живой
      // пересчёт после «Подставить» не видел человека без работы в периоде, и тренерские отставали до «Пересчитать»
      const res = await api.admin.previewPayout({ date_from: from, date_to: to, network_id: network, rates,
        manual: true, amounts: entered,
        included: Object.keys(include).filter((id) => include[Number(id)]).map(Number),
        show_blocked: blocked });
      if (seq !== reqSeq.current) return;
      setRows(res.rows);
      setSummary(res.summary);
      setLazyRule(res.lazy_rule);  // 25.12 (№1): кратность налога — для формулы у копилки
      if (!keepTicks) {
        setInclude(Object.fromEntries(res.rows.map((r) => [r.user_id,
          !!(r.personal_volume || r.plan_volume || r.bonuses || r.fines || r.deductions || r.commission || r.team_active)])));
      }
    } catch {
      /* the grid stays as it was */
    }
  }, [from, to, network, rates, entered, include, showBlocked]);

  // 09.12: комиссии тренера/инструктора пересчитываются сами, пока владелец вводит суммы и отмечает
  // галочки — пауза 700 мс, считает сервер по тем же ступеням, что и «Пересчитать»
  const calcTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastSig = useRef("");
  useEffect(() => {
    const sig = JSON.stringify(entered) + "|" + JSON.stringify(include);
    if (step !== 2 || sig === lastSig.current) return;
    lastSig.current = sig;
    if (calcTimer.current) clearTimeout(calcTimer.current);
    calcTimer.current = setTimeout(() => { void recalc(); }, 700);
  }, [entered, include, step, recalc]);
  useEffect(() => () => { if (calcTimer.current) clearTimeout(calcTimer.current); }, []);

  // 24.11: the debts leave the typed amount at once — the row shows «к выплате» already without them,
  // the same walk the server does on commit (deductions, then fines, oldest first; the payout never
  // goes below zero, what doesn't fit stays the debt)
  const shown = (r: PayoutRow) => settleDebts(r, entered[r.user_id] ?? 0).total;
  const picked = rows.filter((r) => include[r.user_id]);
  const total = picked.reduce((s, r) => s + shown(r), 0);
  const needsDedProof = picked.some((r) => r.deductions > 0 || (r.open_debts ?? []).some((d) => d.type === "deduction"));

  async function commit() {
    // 25.12 (ТЗ №15): финальная серверная проверка — сервер сверит подтверждённые итоги с живым расчётом;
    // при расхождении (409 calc_changed) ничего не фиксируется, сетка обновляется новыми строками
    const expected = Object.fromEntries(picked.map((r) => [String(r.user_id), shown(r)]));
    try {
      const res = await run("commit", (k) => api.admin.commitPayout({
        title, date_from: from, date_to: to, network_id: network, rates,
        choices: rows.map((r) => ({ user_id: r.user_id, include: !!include[r.user_id],
          base_override: null, amount: amounts[r.user_id] ? Number(amounts[r.user_id]) : null })),
        proof, deduction_proof: dedProof, notify, notify_all: notifyAll, expected,
      }, k), "Выплата зафиксирована");
      if (res) onClose(res.batch.id);
    } catch (e) {
      if (e instanceof ApiError && e.code === "calc_changed") {
        const fresh = (e.data.rows as PayoutRow[] | undefined) ?? [];
        if (fresh.length) setRows(fresh);
        toast.warning("Расчёт изменился с предпросмотра — суммы обновлены. Проверьте и зафиксируйте ещё раз");
      }
      /* прочие ошибки — toast shown */
    }
  }

  /** 18.11: the accountant's photo → recognized rows → pre-fill the amounts; the owner confirms.
   * 18.12: `confirm` — владелец ответил «да» на вопрос о последнем распознавании; `fresh` — спросить модель
   * заново, хотя это фото уже распознано (иначе сервер без траты лимита возвращает прежний результат). */
  async function sendPhoto(blob: Blob, confirm = false, fresh = false) {
    try {
      setWaited(0);
      setPhotoSince(Date.now());
      const res = await run("photo", () => api.admin.parsePayoutPhoto(blob, network, { confirm, fresh }));
      if (res) {
        setQuota(res.ocr_budget ?? null);
        setReport(res);
        setPhotoPicks(null);
        setPhotoOrder(null);
        setPhotoOpen(true);
        if (res.cached) {
          toast.info("Это фото уже распознано — показал прежний результат, лимит не потрачен", {
            action: { label: "Заново", onClick: () => void sendPhoto(blob, false, true) },
          });
        }
      }
    } catch (e) {
      /* toast shown; the question about the last recognitions is asked by our own dialog */
      const view = budgetOf(e);
      if (view) setQuota(view);
      if (e instanceof ApiError && e.code === "ocr_confirm") {
        setPhotoOpen(false);  // «Заново» спрашивает из открытого результата — вопрос должен быть поверх, а не под шторкой
        setConfirmAsk({ blob, text: e.message, fresh });
      }
    } finally {
      setPhotoSince(null);
    }
  }

  async function parsePhoto(file: File) {
    try {
      const blob = await compressImage(file);
      // 25.12 (ТЗ №15): фото в черновик (БД) — переживает перезапуск; сам файл не ждём, ид-шаблон сохранится
      api.admin.uploadDraftPhoto(blob).then((p) => setDraftPhoto({ id: p.id, url: p.url })).catch(() => undefined);
      await sendPhoto(blob);
    } catch {
      /* toast shown */
    }
  }

  function applyPhoto(picked: { user_id: number; amount: number }[], picks: Record<number, number | null>) {
    setAmounts((cur) => ({ ...cur, ...Object.fromEntries(picked.map((r) => [r.user_id, String(r.amount)])) }));
    setInclude((cur) => ({ ...cur, ...Object.fromEntries(picked.map((r) => [r.user_id, true])) }));
    // порядок ведомости: авто-сопоставленные и вручную подсказанные — в порядке строк фото, без повторов
    setPhotoPicks(picks);
    const order: number[] = [];
    report?.rows.forEach((_, i) => {
      const uid = picks[i];
      if (uid != null && !order.includes(uid)) order.push(uid);
    });
    setPhotoOrder(order);
    setPhotoOpen(false); // the report stays — it can be reopened without paying for a new recognition
    // 12.12: строка ведомости без человека или без суммы не пропадает молча — её штуки не доходят и тренеру
    const appliedUids = new Set(picked.map((p) => p.user_id));
    const skipped = (report?.rows ?? []).filter((_, i) => {
      const uid = picks[i];
      return uid == null || !appliedUids.has(uid);
    });
    if (skipped.length) {
      toast.warning(`Подставлено ${picked.length}, не попадут в выплату ${skipped.length} ` +
        `${plural(skipped.length, "строка", "строки", "строк")} (без человека или без суммы). «Показать распознанное» — исправить.`);
    } else {
      toast.success(`Подставлено ${picked.length} — проверьте суммы: на фото людей должно быть столько же`);
    }
  }

  /** 12.12: сообщение сотрудникам — предпросмотр на реальном человеке и правка шаблона (как в онбординге) */
  async function refreshNotice() {
    try {
      const [prev, texts] = await Promise.all([
        api.admin.payoutNoticePreview({ date_from: from, date_to: to, network_id: network, rates, manual: true,
          amounts: entered, included: rows.filter((r) => include[r.user_id]).map((r) => r.user_id),
          show_blocked: showBlocked }),
        api.admin.texts(),
      ]);
      setNoticePreview(prev);
      const t = texts.items.find((x) => x.key === "payout_paid");
      setNoticeTemplate(t?.text ?? null);
      setNoticeDraft(t?.text ?? "");
    } catch {
      /* toast shown */
    }
  }

  async function saveNotice(reset: boolean) {
    try {
      await api.admin.saveText("payout_paid", reset ? null : noticeDraft, newKey());
      setNoticeEditing(false);
      await refreshNotice();
      toast.success(reset ? "Вернут исходный текст" : "Текст сохранён — сообщение уйдёт в этом виде");
    } catch {
      /* toast shown */
    }
  }

  // восстановление после фиксации: открываем итог выплаты, а не нового мастера
  if (committedDraft) {
    return (
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <h2 className="font-display text-lg font-semibold">Этот мастер уже зафиксирован</h2>
        <p className="text-sm text-muted-foreground">
          Из этого черновика зафиксирована выплата №{committedDraft} — второй раз зафиксировать его нельзя,
          повторная выплата не создастся. Откройте итог или начните новый мастер.
        </p>
        <div className="flex flex-wrap gap-2">
          <Button className="press h-11 rounded-xl font-semibold" onClick={() => onClose(committedDraft)}>
            Открыть выплату №{committedDraft}
          </Button>
          <Button variant="secondary" className="press h-11 rounded-xl"
                  onClick={async () => {
                    try { await api.admin.deletePayoutDraft(); } catch { /* toast shown */ }
                    setCommittedDraft(null);
                  }}>
            Начать новую выплату
          </Button>
        </div>
      </section>
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={() => (step > 1 ? setStep(step - 1) : onClose())}>
          <ChevronLeft /> {step > 1 ? "Назад" : "Отмена"}
        </Button>
        {restored && (
          <span className={cn("text-xs",
            saveState === "saved" ? "text-muted-foreground" : saveState === "error" ? "font-semibold text-cancel" : "font-semibold text-wait")}>
            {saveState === "saved" ? "Черновик сохранён"
              : saveState === "saving" || saveState === "idle" ? "Сохраняю…"
              : saveState === "retry" ? "Не сохранилось — повторяю…"
              : "Черновик не сохранился"}
            {saveState === "error" && (
              <button className="ml-1.5 text-primary underline underline-offset-2"
                      onClick={() => { saveRetries.current = 0; void saveDraft(); }}>
                Сохранить ещё раз
              </button>
            )}
          </span>
        )}
        <div className="ml-auto flex gap-1.5">
          {[1, 2, 3].map((s) => (
            <span key={s} className={cn("h-1.5 w-8 rounded-full", s <= step ? "bg-primary" : "bg-foreground/12")} />
          ))}
        </div>
      </div>

      {step === 1 && (
        <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h2 className="font-display text-lg font-semibold">1. Период и ставки</h2>
          <label className="block space-y-1.5">
            <span className="text-sm text-muted-foreground">Название</span>
            <input className={field} value={title} onChange={(e) => { setTitle(e.target.value.slice(0, 100)); setTitleTouched(true); }} />
          </label>
          <div className="flex flex-wrap gap-2">
            {presets.map((p) => (
              <button key={p.label} onClick={() => { setFrom(p.from); setTo(p.to); setTitle(autoTitle(p.from, p.to)); setTitleTouched(false); }}
                      className={cn("press h-9 rounded-full px-4 text-sm font-semibold", from === p.from && to === p.to ? "bg-primary text-primary-foreground" : "bg-muted")}>
                {p.label}
              </button>
            ))}
            <button onClick={() => { fromRef.current?.focus(); try { fromRef.current?.showPicker(); } catch { /* WebView без showPicker */ } }}
                    className={cn("press h-9 rounded-full px-4 text-sm font-semibold", customPeriod ? "bg-primary text-primary-foreground" : "bg-muted")}>
              Свой период
            </button>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1.5"><span className="text-sm text-muted-foreground">С</span>
              <DateInput ref={fromRef} className={field} value={from}
                     onChange={(e) => { setFrom(e.target.value); pickPeriod(e.target.value, to); }} /></label>
            <label className="space-y-1.5"><span className="text-sm text-muted-foreground">По</span>
              <DateInput className={field} value={to}
                     onChange={(e) => { setTo(e.target.value); pickPeriod(from, e.target.value); }} /></label>
          </div>
          <label className="block space-y-1.5">
            <span className="text-sm text-muted-foreground">Сеть</span>
            <select className={field} value={network ?? ""} onChange={(e) => setNetwork(e.target.value ? Number(e.target.value) : null)}>
              <option value="">Все</option>
              {nets.data?.items.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
            </select>
          </label>
          <div className="grid grid-cols-2 gap-3">
            {([
              ["rate_base", "Общая ставка, ₽ за шт."],
              ["rate_lazy", "Налог на лень, ₽ за шт."],
              ["lazy_threshold", "Налог, если меньше, шт."],
              ["trainer_commission", "Тренеру, ₽ за шт. сети"],
              ["instructor_commission", "Инструктору, ₽ за шт."],
              ["piece_cap", "Предел за штуку, ₽ (всего)"],
            ] as [keyof PayoutRates, string][]).map(([k, label]) => (
              <label key={k} className="space-y-1.5">
                <span className="text-xs text-muted-foreground">{label}</span>
                <input inputMode="numeric" className={cn(field, "tabular")} value={String(rates[k])}
                       onChange={(e) => setRates({ ...rates, [k]: Number(e.target.value.replace(/\D/g, "") || 0) })} />
              </label>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            Личные ставки сотрудников, ставки и лестницы сетей применяются поверх общих — они настраиваются в «Команде» и «Сетях».
          </p>
          <p className={cn("text-xs", Math.max(0, rates.piece_cap - rates.rate_base) === 0 ? "font-semibold text-cancel" : "text-muted-foreground")}>
            Дельта тренеру/инструктору: {Math.max(0, rates.piece_cap - rates.rate_base)} ₽ за штуку = предел {rates.piece_cap} − ставка {rates.rate_base}.
            {Math.max(0, rates.piece_cap - rates.rate_base) === 0 &&
              " Тренерских не будет: «Предел за штуку» должен быть больше ставки (например, 150 ₽ при ставке 120 ₽ — дельта 30 ₽)."}
          </p>
          <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !title.trim() || !from || !to} onClick={calc}>
            {busy && <LoaderCircle className="animate-spin" />} Рассчитать
          </Button>
        </section>
      )}

      {step === 2 && (
        <>
          <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
            <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-5 pb-3 md:px-6">
              <h2 className="font-display text-lg font-semibold">2. Команда и суммы</h2>
              <div className="flex items-center gap-4">
                {ocr && (
                  <>
                    <button className="flex items-center gap-1.5 text-sm font-semibold text-primary underline-offset-2 hover:underline"
                            disabled={!!busy}
                            onClick={() => {
                              // 18.12: перерыв — выбор фото не открываем (сервер всё равно не спросит модель), объясняем сразу
                              if (report) setPhotoOpen(true);
                              else if (paused) toast.message(line?.text ?? "Перерыв в распознавании");
                              else photoInput.current?.click();
                            }}>
                      {busy === "photo" ? <LoaderCircle className="size-4 animate-spin" /> : <ScanLine className="size-4" />}
                      {report ? "Показать распознанное" : "Заполнить по фото"}
                    </button>
                    <input ref={photoInput} type="file" accept="image/*" className="hidden"
                           onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) void parsePhoto(f); }} />
                  </>
                )}
                {/* 25.12 (ТЗ №15): расчёт актуален сам — предпросмотр уходит на сервер при каждом вводе;
                    кнопка только принудительно обновляет, не второй источник правды */}
                <button className="text-sm font-semibold text-primary underline-offset-2 hover:underline" onClick={() => recalc()}>
                  {busy === "calc" ? "Считаю…" : "Обновить"}
                </button>
              </div>
            </div>
            {/* 18.12: сколько распознаваний осталось до перерыва (либо когда перерыв кончится) — всегда на виду */}
            {ocr && line && (
              <p className={cn("flex items-start gap-2 px-5 pb-3 text-sm font-semibold md:px-6", line.warn ? "text-wait" : "text-muted-foreground")}>
                <Hourglass className="mt-0.5 size-4 shrink-0" /> {line.text}
              </p>
            )}
            <p className="px-5 pb-3 text-xs text-muted-foreground md:px-6">
              {dayMonth(from)} – {dayMonth(to)} · впишите сумму каждому по отчёту бухгалтера — штуки и тренерские посчитаются сами.
              Галочка — человек в выплате, без галочки — мимо. {summary ? `План/факт за период — справка под именем.` : ""}
            </p>
            <label className="flex items-center gap-2 px-5 pb-3 text-sm md:px-6">
              <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={showBlocked}
                     onChange={(e) => { setShowBlocked(e.target.checked); void recalc(true, e.target.checked); }} />
              <span className="text-muted-foreground">Показывать заблокированных</span>
            </label>
            <label className="flex items-center gap-2 px-5 pb-3 text-sm md:px-6">
              <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={sortByPhoto}
                     onChange={(e) => setSortByPhoto(e.target.checked)} />
              <span className="text-muted-foreground">Сортировка по фото — порядок строк ведомости после «Заполнить по фото»</span>
            </label>
            {rows.length === 0 ? (
              <p className="px-5 pb-5 text-sm text-muted-foreground md:px-6">За период нет людей: ни планов, ни начислений.</p>
            ) : sortByPhoto && photoOrder?.length ? (
              <>
                <p className="px-5 pb-2 text-xs text-muted-foreground md:px-6">
                  Порядок — как в ведомости на фото (включая вручную подсказанных); кого нет на фото, но включён
                  в выплату — в конце списка; остальные — ниже по имени.
                </p>
                <ul className="divide-y">
                  {[...rows].sort((a, b) => {
                    const ia = photoOrder.indexOf(a.user_id), ib = photoOrder.indexOf(b.user_id);
                    if (ia !== -1 && ib !== -1) return ia - ib;
                    if (ia !== -1) return -1;
                    if (ib !== -1) return 1;
                    // оба не на фото: включённые в выплату — в конец списка по фото, ниже — остальные
                    const ca = include[a.user_id] ? 0 : 1, cb = include[b.user_id] ? 0 : 1;
                    if (ca !== cb) return ca - cb;
                    return a.name.localeCompare(b.name, "ru");
                  }).map((r) => (
                    <PayoutRowCard key={r.user_id} row={r} on={!!include[r.user_id]} total={shown(r)}
                                   amount={amounts[r.user_id] ?? ""} lazyRule={lazyRule}
                                   onToggle={() => setInclude({ ...include, [r.user_id]: !include[r.user_id] })}
                                   onAmount={(v) => setAmounts({ ...amounts, [r.user_id]: v })} onMoney={() => recalc()} />
                  ))}
                </ul>
              </>
            ) : (
              <PayoutGroups rows={rows} include={include} amounts={amounts} shown={shown} lazyRule={lazyRule}
                            onToggle={(id) => setInclude({ ...include, [id]: !include[id] })}
                            onAmount={(id, v) => setAmounts({ ...amounts, [id]: v })} onMoney={() => recalc()} />
            )}
          </section>
          {summary && <OwnerSummary s={summary} picked={total} />}
          <section className="sticky bottom-28 flex items-center justify-between gap-3 rounded-3xl bg-hero p-4 pl-5 text-hero-foreground shadow-lift-strong lg:bottom-4">
            <div>
              <p className="text-xs text-hero-muted">{picked.length} {plural(picked.length, "человек", "человека", "человек")}</p>
              <p className="font-display text-xl font-semibold tabular">{rub(total)}</p>
            </div>
            <Button className="press h-11 rounded-xl bg-white px-5 font-semibold text-hero hover:bg-white/90" disabled={!picked.length} onClick={() => setStep(3)}>
              Далее <ChevronRight />
            </Button>
          </section>
        </>
      )}

      {photoOpen && report && (
        <PhotoDialog report={report} people={rows} busy={!!busy} onApply={applyPhoto} onClose={() => setPhotoOpen(false)}
                     initialPicks={photoPicks} limitLine={dialogLine}
                     onNewPhoto={() => { setPhotoOpen(false); photoInput.current?.click(); }} />
      )}

      {/* 18.12: фото ушло в модель — видно, что работа идёт, сколько ждать и что останется до перерыва.
          25.12 (ТЗ №15): индикация вынесена в общий компонент (та же — в аналитике LADDER) */}
      {busy === "photo" && (
        <OcrWait waited={waited} label="Распознаю фото…"
                 afterLine={quota?.left != null && !paused
                   ? quota.left > 1
                     ? `После этого фото до перерыва останется ещё ${recognitions(quota.left - 1)}`
                     : "После этого фото начнётся перерыв"
                   : null}
                 afterWarn={!!quota && quota.left != null && quota.left <= quota.reserve + 1} />
      )}

      {/* 18.12: остались последние распознавания — сервер спрашивает, тратить ли одно на это фото */}
      <AlertDialog open={!!confirmAsk} onOpenChange={(o) => !o && setConfirmAsk(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Распознать это фото?</AlertDialogTitle>
            <AlertDialogDescription>{confirmAsk?.text}.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl"
                                onClick={() => { if (confirmAsk) void sendPhoto(confirmAsk.blob, true, confirmAsk.fresh); }}>
              Распознать
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {noticeOpen && (
        <div className="fixed inset-0 z-[60] flex items-end justify-center bg-black/60 sm:items-center sm:p-4"
             onClick={() => setNoticeOpen(false)}>
          <section className="max-h-[88dvh] w-full max-w-lg overflow-y-auto rounded-t-3xl bg-card p-5 pb-24 shadow-lift sm:rounded-3xl"
                   onClick={(e) => e.stopPropagation()}>
            <div className="flex items-start justify-between gap-2">
              <h3 className="font-display text-lg font-semibold">Сообщение сотрудникам</h3>
              <button aria-label="Закрыть" onClick={() => setNoticeOpen(false)}
                      className="press grid size-9 shrink-0 place-items-center rounded-full bg-muted">
                <X className="size-4" />
              </button>
            </div>
            <p className="mt-1 text-sm text-muted-foreground">
              Такое сообщение получит каждый участник выплаты после фиксации{noticePreview ? ` (пример: ${noticePreview.name})` : ""}.
              Стажёрам сообщение не уходит — их штуки идут в зачёт стажировки.
            </p>
            {noticePreview ? (
              <div className="mt-3 rounded-xl bg-muted/50 p-3 text-sm whitespace-pre-wrap break-words [&_a]:font-semibold [&_a]:underline"
                   dangerouslySetInnerHTML={{ __html: noticePreview.text }} />
            ) : (
              <p className="mt-3 flex items-center gap-2 text-sm text-muted-foreground">
                <LoaderCircle className="size-4 animate-spin" /> Считаю пример…
              </p>
            )}
            {!noticeEditing ? (
              <Button variant="secondary" className="press mt-3 h-11 w-full rounded-xl"
                      onClick={() => { setNoticeEditing(true); setNoticeDraft(noticeTemplate ?? ""); }}>
                <Pencil /> Изменить текст
              </Button>
            ) : (
              <div className="mt-3 space-y-2">
                <textarea className={cn(field, "min-h-40 w-full font-mono text-xs")} value={noticeDraft}
                          onChange={(e) => setNoticeDraft(e.target.value)} />
                <p className="text-xs text-muted-foreground">
                  Подстановки — их нужно оставить: {"{header}"} — заголовок по роли (сотрудник, тренер, инструктор),
                  {"{period}"} — период, {"{math}"} — расчёт (личный результат, у тренера и инструктора — ещё и
                  командный), {"{total}"} — итог, {"{debt}"} — остаток долга, {"{memo}"} — тренеру и инструктору:
                  до следующей ступени и памятка их тарифа. Слова и формат вокруг них — ваши.
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button className="press h-11 flex-1 rounded-xl" onClick={() => void saveNotice(false)}>
                    <Check /> Сохранить
                  </Button>
                  <Button variant="secondary" className="press h-11 rounded-xl" onClick={() => void saveNotice(true)}>
                    Вернуть исходный
                  </Button>
                  <Button variant="ghost" className="h-11 rounded-xl" onClick={() => setNoticeEditing(false)}>Отмена</Button>
                </div>
              </div>
            )}
            <Button variant="ghost" className="mt-2 h-11 w-full rounded-xl" onClick={() => setNoticeOpen(false)}>Закрыть</Button>
          </section>
        </div>
      )}

      {step === 3 && (
        <section className="space-y-5 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <h2 className="font-display text-lg font-semibold">3. Документы и фиксация</h2>
          <Uploads title="1. Основание выплаты" hint="Скриншоты переводов, ведомости, приказы" value={proof} onChange={setProof} />
          <Uploads title="2. Основание вычетов" hint="Акты, фото, согласия на удержание" value={dedProof} onChange={setDedProof} />
          {needsDedProof && dedProof.length === 0 && (
            <p className="flex items-start gap-2 rounded-xl bg-wait-soft px-3 py-2.5 text-sm text-wait">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" /> В выплате есть вычеты, но документы по ним не загружены.
            </p>
          )}
          <div className="rounded-2xl bg-muted/60 p-4 text-sm">
            <p className="font-semibold">{title}</p>
            <p className="text-muted-foreground">{picked.length} {plural(picked.length, "человек", "человека", "человек")}, к выплате {rub(total)}</p>
            <p className="mt-1 text-muted-foreground">Штрафы, бонусы и вычеты в выплате получат статус «учтён в выплате». Реестр Excel и список для банка придут вам в бот, сводка — в архив.</p>
          </div>
          {/* 08.12: уведомление сотрудникам после успешной фиксации; 25.12 (ТЗ №15): выключено настройкой — блока нет */}
          {noticeOn && (
          <div className="space-y-3 rounded-2xl bg-muted/60 p-4">
            <label className="flex cursor-pointer items-start gap-3">
              <span className="flex-1">
                <span className="block text-sm font-medium">Отправить уведомление о выплате</span>
                <span className="block text-xs text-muted-foreground">
                  После фиксации сотрудники получат сообщение от администратора с периодом выплаты.
                </span>
              </span>
              <Switch checked={notify} onCheckedChange={setNotify} />
            </label>
            {notify && (
              <label className="flex cursor-pointer items-start gap-3">
                <span className="flex-1">
                  <span className="block text-sm font-medium">Отправить всем сотрудникам</span>
                  <span className="block text-xs text-muted-foreground">
                    Выключено — уведомление получат только участники этой выплаты.
                  </span>
                </span>
                <Switch checked={notifyAll} onCheckedChange={setNotifyAll} />
              </label>
            )}
            <Button variant="secondary" className="press h-11 w-full rounded-xl"
                    onClick={() => { setNoticeOpen(true); setNoticeEditing(false); void refreshNotice(); }}>
              <Pencil /> Посмотреть и изменить сообщение сотрудникам
            </Button>
          </div>
          )}
          <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy} onClick={commit}>
            {busy === "commit" ? <LoaderCircle className="animate-spin" /> : <Check />} Зафиксировать выплату
          </Button>
        </section>
      )}
    </div>
  );
}

/** 18.11: «Заполнить по фото» — the recognized rows against our people; the owner fixes matches and applies. */
function PhotoDialog({ report, people, busy, onApply, onClose, onNewPhoto, initialPicks, limitLine }: {
  report: ParsedReport; people: PayoutRow[]; busy: boolean;
  onApply: (picked: { user_id: number; amount: number }[], picks: Record<number, number | null>) => void;
  onClose: () => void; onNewPhoto: () => void; initialPicks?: Record<number, number | null> | null;
  /** 18.12: сколько распознаваний осталось до перерыва (либо когда перерыв кончится); null — не считается */
  limitLine: string | null;
}) {
  // 12.12: ручные подсказки «кто есть кто» живут в мастере до конца выплаты — при повторном открытии они на месте
  const [pick, setPick] = useState<Record<number, number | null>>(
    () => initialPicks ?? Object.fromEntries(report.rows.map((r, i) => [i, r.user_id])));
  // 12.12: сумму, которую модель не разобрала, владелец вписывает прямо здесь — строка больше не теряется
  const [typed, setTyped] = useState<Record<number, string>>({});
  // 12.12: один человек — одна строка. Модель может повторить в соседней строке имя из строки выше; вторая
  // такая строка не подставляется, пока владелец не решит, кто в ней
  const firstOf: Record<number, number> = {};
  report.rows.forEach((_, i) => {
    const uid = pick[i];
    if (uid != null && !(uid in firstOf)) firstOf[uid] = i;
  });
  const applied = report.rows
    .map((r, i) => {
      const uid = pick[i] ?? null;
      return { amount: r.no_amount ? Number(typed[i]) || 0 : r.amount, uid, twin: uid != null && firstOf[uid] !== i };
    })
    .filter((r) => r.uid != null && !r.twin && r.amount > 0);
  const chosen = applied.map((r) => ({ amount: r.amount, uid: r.uid as number }));
  const appliedUids = new Set(chosen.map((r) => r.uid));
  // 12.12: строки ведомости, которые не попадут в выплату, — на виду
  const skipped = report.rows.filter((_, i) => {
    const uid = pick[i];
    return uid == null || !appliedUids.has(uid);
  });
  return (
    <div className="fixed inset-0 z-[60] flex items-end justify-center bg-black/60 sm:items-center sm:p-4" onClick={onClose}>
      <section className="max-h-[88dvh] w-full max-w-lg overflow-y-auto rounded-t-3xl bg-card p-5 pb-24 shadow-lift sm:rounded-3xl"
               onClick={(e) => e.stopPropagation()}>
        <div className="flex items-start justify-between gap-2">
          <h3 className="font-display text-lg font-semibold">
            Распознано с фото — {report.rows.length} {plural(report.rows.length, "строка", "строки", "строк")}
          </h3>
          <button aria-label="Закрыть" onClick={onClose} className="press grid size-9 shrink-0 place-items-center rounded-full bg-muted">
            <X className="size-4" />
          </button>
        </div>
        {limitLine && <p className="mt-2 text-sm font-semibold text-muted-foreground">{limitLine}</p>}
        {report.cached && (
          <p className="mt-1 text-xs text-muted-foreground">
            Это фото уже распознавали — показан прежний результат, лимит не потрачен.
          </p>
        )}
        <p className="mt-1 text-sm text-muted-foreground">
          Сверьте число строк с фото. Если людей на фото больше — нажмите «Другое фото» (снимите ближе и чётче)
          или впишите суммы вручную в списке. Проверьте, кто есть кто (несопоставленные подсвечены — выберите человека);
          суммы можно поправить потом в списке.
        </p>
        <ul className="mt-3 space-y-2">
          {report.rows.map((r, i) => {
            // Map entries: [user_id, name] pairs, the match and the candidates first, then the whole team
            const options = [...new Map(([] as [number, string][])
              .concat(r.user_id != null && r.name ? [[r.user_id, r.name] as [number, string]] : [])
              .concat(r.alternatives.map((a) => [a.user_id, a.name] as [number, string]))
              .concat(people.map((p) => [p.user_id, p.name] as [number, string]))).entries()];
            const uid = pick[i] ?? null;
            const twin = uid != null && firstOf[uid] !== i;
            return (
              <li key={i} className={cn("flex items-center gap-2 rounded-2xl px-3 py-2", uid != null && !twin ? "bg-muted/60" : "bg-wait-soft")}>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold">{r.text}</span>
                  <span className="block text-xs text-muted-foreground">
                    {r.no_amount ? <span className="font-semibold text-wait">сумма не распознана</span> : rub(r.amount)}
                    {r.matched ? ` → ${r.name}` : " — выберите человека или пропустите"}
                    {r.by_name && <span className="font-semibold text-wait"> · фамилия на фото другая — проверьте, тот ли человек</span>}
                  </span>
                  {twin && (
                    <span className="block text-xs font-semibold text-wait">
                      Этот человек уже выбран в другой строке — проверьте, кто здесь, или пропустите
                    </span>
                  )}
                  {r.no_amount && (
                    <label className="mt-1.5 flex items-center gap-2 text-xs">
                      <span className="shrink-0 font-semibold text-wait">Впишите сумму, ₽</span>
                      <input inputMode="numeric" aria-label="Сумма вручную" placeholder="впишите" value={typed[i] ?? ""}
                             onChange={(e) => setTyped({ ...typed, [i]: e.target.value.replace(/\D/g, "").slice(0, 8) })}
                             className="h-8 w-28 rounded-lg border-0 bg-card px-2 text-right text-sm font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
                    </label>
                  )}
                </span>
                <select className="h-9 w-40 shrink-0 rounded-lg border-0 bg-card px-2 text-sm outline-none focus:ring-2 focus:ring-ring/25"
                        value={pick[i] ?? ""} onChange={(e) => setPick({ ...pick, [i]: e.target.value ? Number(e.target.value) : null })}>
                  <option value="">— пропустить —</option>
                  {options.map(([uid, name]) => <option key={uid} value={uid}>{name}</option>)}
                </select>
              </li>
            );
          })}
        </ul>
        {report.dropped.length > 0 && (
          <p className="mt-2 text-xs text-muted-foreground">Отброшено: {report.dropped.join("; ")}</p>
        )}
        {skipped.length > 0 && (
          <p className="mt-2 rounded-xl bg-wait-soft px-3 py-2.5 text-sm text-wait">
            Не попадут в выплату {skipped.length} {plural(skipped.length, "строка", "строки", "строк")} — без человека
            или без суммы. Человек есть в команде — выберите его справа; кого в боте нет — он останется вне этой выплаты.
          </p>
        )}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!chosen.length || busy}
                  onClick={() => onApply(chosen.map((r) => ({ user_id: r.uid, amount: r.amount })), pick)}>
            <Check /> Подставить{chosen.length ? ` (${chosen.length})` : ""}
          </Button>
          <Button variant="secondary" className="press h-11 rounded-xl" onClick={onNewPhoto}>
            <ImagePlus /> Другое фото
          </Button>
          <Button variant="ghost" className="h-11 rounded-xl" onClick={onClose}>Закрыть</Button>
        </div>
      </section>
    </div>
  );
}

/** 24.11: the live settling as the owner types — the same walk the server applies on commit: the entered
 * amount + commission + bonuses, then deductions, then fines (oldest first); what doesn't fit stays the
 * debt and the payout never goes below zero. A debt bigger than the sum pays out 0 and keeps the rest. */
function settleDebts(row: PayoutRow, amount: number) {
  // 09.12: сначала налог на лень — целые штуки (сумма ÷ ставка, вниз), min(штуки, копилка) по ставке лени,
  // остальные по ставке человека; штрафы/вычеты гасятся уже с уменьшенной выплаты (как на сервере)
  const rate = row.rate_base ?? 0;
  const units = rate > 0 ? Math.floor(amount / rate) : 0;
  // 12.12: стажёру налог на лень не начисляется — только штрафы/вычеты уменьшают штуки
  const lazyUnits = row.internship ? 0 : Math.min(units, row.lazy_before ?? 0);
  const pay = lazyUnits * (row.rate_lazy ?? 0) + (units - lazyUnits) * rate;
  let available = pay + (row.commission ?? 0) + (row.bonuses ?? 0);
  let fines = 0, deductions = 0, carried = 0, fineUnits = 0;
  for (const kind of ["deduction", "fine"] as const) {
    for (const t of (row.open_debts ?? []).filter((d) => d.type === kind)) {
      const amt = t.amount ?? 0;
      if (available > 0) {
        const take = Math.min(amt, available);
        available -= take;
        carried += amt - take;
        if (kind === "fine") {
          fines += take;
          if (take === amt) fineUnits += t.pieces ?? 0;  // the units of a fully taken fine
        } else deductions += take;
      } else {
        carried += amt;
      }
    }
  }
  return { total: Math.max(0, available), fines, deductions, carried, fineUnits, units, lazyUnits, pay };
}

/** 09.12: группировка шага «Команда и суммы» — сеть (тренер → инструктора со своими людьми → остальные),
 * люди без сети — отдельной группой ниже. Внутри групп — порядок сервера (по имени).
 * 12.12: два блока — «В выплате» (галочка включена) сверху, «Не в выплате» ниже; сети внутри каждого. */
function PayoutGroups({ rows, include, amounts, shown, onToggle, onAmount, onMoney, lazyRule }: {
  rows: PayoutRow[]; include: Record<number, boolean>; amounts: Record<number, string>;
  shown: (r: PayoutRow) => number; onToggle: (id: number) => void; onAmount: (id: number, v: string) => void;
  onMoney: () => void;
  /** 25.12 (№1): правило v3 — кратность налога в подписи у копилки */
  lazyRule: LazyRuleV3 | null;
}) {
  const card = (r: PayoutRow) => (
    <PayoutRowCard key={r.user_id} row={r} on={!!include[r.user_id]} total={shown(r)}
                   amount={amounts[r.user_id] ?? ""} lazyRule={lazyRule}
                   onToggle={() => onToggle(r.user_id)} onAmount={(v) => onAmount(r.user_id, v)} onMoney={onMoney} />
  );
  const head = (text: string, count: number) => (
    <p className="flex items-center gap-2 border-t bg-muted/40 px-5 py-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground md:px-6">
      {text} <span className="font-normal tabular">{count}</span>
    </p>
  );
  const byNetwork = (people: PayoutRow[]) => {
    const netIds = [...new Set(people.map((r) => r.network_id).filter((id): id is number => id != null))];
    const groups = netIds
      .map((id) => ({ id, title: people.find((r) => r.network_id === id)?.network ?? `Сеть ${id}`,
                      people: people.filter((r) => r.network_id === id) }))
      .sort((a, b) => a.title.localeCompare(b.title, "ru"));
    const noNet = people.filter((r) => r.network_id == null);
    return (
      <>
        {groups.map((g) => {
          const trainer = g.people.find((r) => r.role === "trainer");
          const instructors = g.people.filter((r) => r.role === "instructor");
          const under = (i: PayoutRow) => g.people.filter((r) => r.instructor_id === i.user_id && r.role !== "trainer" && r.role !== "instructor");
          const direct = g.people.filter((r) => r.role !== "trainer" && r.role !== "instructor"
            && !instructors.some((i) => i.user_id === r.instructor_id));
          return (
            <div key={g.id}>
              {head(`Сеть «${g.title}»`, g.people.length)}
              {trainer && <ul className="divide-y">{card(trainer)}</ul>}
              {instructors.map((i) => (
                <div key={i.user_id}>
                  <ul className="divide-y">{card(i)}</ul>
                  {under(i).length > 0 && (
                    <ul className="ml-5 divide-y border-l-2 border-primary/25 pl-2">{under(i).map(card)}</ul>
                  )}
                </div>
              ))}
              {direct.length > 0 && <ul className="divide-y">{direct.map(card)}</ul>}
            </div>
          );
        })}
        {noNet.length > 0 && (
          <div>
            {head("Без сети", noNet.length)}
            <ul className="divide-y">{noNet.map(card)}</ul>
          </div>
        )}
      </>
    );
  };
  const inPay = rows.filter((r) => include[r.user_id]);
  const outPay = rows.filter((r) => !include[r.user_id]);
  const block = (text: string, people: PayoutRow[]) => (
    <div>
      <p className="flex items-center gap-2 bg-muted/60 px-5 py-2.5 text-sm font-semibold md:px-6">
        {text} <span className="font-normal tabular text-muted-foreground">{people.length}</span>
      </p>
      {byNetwork(people)}
    </div>
  );
  return (
    <div>
      {inPay.length > 0 && block("В выплате", inPay)}
      {outPay.length > 0 && block("Не в выплате", outPay)}
    </div>
  );
}

function PayoutRowCard({ row, on, total, amount, onToggle, onAmount, onMoney, lazyRule }: {  row: PayoutRow; on: boolean; total: number; amount: string; onToggle: () => void; onAmount: (v: string) => void;
  onMoney: () => void;
  lazyRule: LazyRuleV3 | null;
}) {
  const [adding, setAdding] = useState(false);
  const rate = row.rate_base ?? 0;
  const pool = row.lazy_before ?? 0;
  const live = settleDebts(row, Number(amount) || 0);
  // 12.12: штуки в зачёт = (сумма − штрафы − вычеты) ÷ ставка, ОДНО округление вниз (как на сервере)
  const units = rate > 0 ? Math.max(0, Math.floor(((Number(amount) || 0) - live.fines - live.deductions) / rate)) : 0;
  const detail = row.commission_detail;
  return (
    <li className={cn("px-5 py-4 md:px-6", on ? "bg-primary/5" : "opacity-50")}>
      <div className="flex items-start gap-3">
        <button onClick={onToggle} aria-label={on ? "Исключить из выплаты" : "Включить в выплату"}
                className={cn("press mt-1 grid size-6 shrink-0 place-items-center rounded-md border-2", on ? "border-primary bg-primary text-primary-foreground" : "border-border")}>
          {on && <Check className="size-4" />}
        </button>
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold">{row.name}
            {row.blocked && (
              <span className="ml-2 inline-block rounded-md bg-cancel/10 px-1.5 py-0.5 align-middle text-[11px] font-semibold text-cancel">Заблокирован</span>
            )}
          </p>
          <p className="text-xs text-muted-foreground">
            {ROLE_TITLES[row.role]}{row.network ? ` · ${row.network}` : ""}
            {(row.plan_volume || row.personal_volume || row.paid_volume) ? ` · за период: план ${row.plan_volume ?? 0} / сделано ${row.personal_volume} / оплачено ${row.paid_volume ?? 0} шт.` : ""}
          </p>
          {/* 12.12: человек работал по отчётам, а суммы ему нет — строка, которую легко потерять после «Подставить» */}
          {!amount && !!row.personal_volume && (
            <p className="text-xs font-semibold text-wait">По отчётам за период сделано {row.personal_volume} шт. — суммы нет</p>
          )}
          <p className={cn("text-xs", row.bank ? "text-muted-foreground" : "font-semibold text-wait")}>
            {row.bank ? `${row.bank}, ${row.phone}` : "Реквизиты не заполнены"}
          </p>
          {!!row.auto_pay && (
            <p className="text-xs text-muted-foreground">Расчёт по отчётам за период: {rub(row.auto_pay)} — справка, платит ваша сумма.</p>
          )}
          {detail && detail.volume > 0 && (
            <p className="mt-0.5 text-xs">
              <span className="font-semibold text-foreground">
                {row.commission_kind === "instructor" ? "Его люди" : "Команда"}: {detail.volume} шт. × {detail.rate} ₽ = {rub(detail.amount)}
              </span>{" "}
              <span className="text-muted-foreground">(лестница {detail.step_rate} ₽, платим в пределах {row.delta} ₽ за шт.)</span>
            </p>
          )}
          {row.team_math && <TeamMath m={row.team_math} />}
          {!!row.commission_days?.length && <CommissionDays row={row} />}
        </div>
        <span className="font-display text-lg font-semibold tabular">{rub(total)}</span>
      </div>
      <div className="mt-3 grid grid-cols-4 gap-2 pl-9 text-xs">
        <label className="col-span-2 space-y-1">
          <span className="text-muted-foreground">Сумма ему, ₽</span>
          <input inputMode="numeric" placeholder="впишите" value={amount}
                 onChange={(e) => onAmount(e.target.value.replace(/\D/g, "").slice(0, 8))}
                 className="h-9 w-full rounded-lg border-0 bg-card px-2 text-sm font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25" />
        </label>
        <Money label="Бонусы" value={row.bonuses} sign="+" tone="text-go" />
        <Money label="Штрафы" value={live.fines} sign="−" tone="text-cancel" />
        <Money label="Вычеты" value={live.deductions} sign="−" tone="text-final" />
        {live.lazyUnits > 0 && (
          // 12.12 (просьба владельца): как в сообщении сотруднику — без «остальные», со сниженной ставкой рядом с полной
          <p className="col-span-4 text-wait">
            Оплачено {live.units} шт., из них: {live.units - live.lazyUnits > 0
              ? <>{live.units - live.lazyUnits} шт. × {rate} ₽ = {rub((live.units - live.lazyUnits) * rate)}; </> : null}
            {live.lazyUnits} шт. × {row.rate_lazy} ₽ = {rub(live.lazyUnits * (row.rate_lazy ?? 0))} — налог на лень
            {(row.rate_lazy ?? 0) < rate ? ` (вместо ${rate} ₽)` : ""}. По штукам {rub(live.pay)}.
            {" "}Копилка спишется при фиксации.
          </p>
        )}
        {!!units && <p className="col-span-4 text-muted-foreground">{units} шт. по {rate} ₽ — уйдёт в «команду» тренера{live.fines + live.deductions > 0 ? " (после вычета долгов)" : ""}.</p>}
      </div>
      {!!pool && (
        // 12.12: подпись была неверной с 09.12 («на выплату не влияет») и копилка считалась на конец периода,
        // а не на сегодня — ленивый день после конца периода не попадал в ближайшую выплату
        <p className="mt-2 pl-9 text-xs text-muted-foreground">
          Копилка налога на лень: <span className="font-semibold text-foreground tabular">{pool} шт.</span> на сегодня
          {lazyRule?.enabled ? ` (правило v3: недобор × ${lazyRule.multiplier})` : ""}
          {row.internship
            ? " — пока идёт стажировка, не списывается."
            : <> — при выплате до {pool} шт. пройдут по {row.rate_lazy} ₽ вместо {rate} ₽.</>}
        </p>
      )}
      {!!row.internship && (
        <p className="mt-2 pl-9 text-xs text-muted-foreground">
          Стажировка: осталось <span className="font-semibold text-foreground tabular">{row.internship.left} из {row.internship.target} шт.</span>
          {row.internship.take > 0
            ? <> — из этой выплаты в зачёт пойдут <span className="font-semibold text-foreground">{+row.internship.take.toFixed(2)} шт.</span>, при цели стажировка закроется сама.</>
            : " — зачёт по выплатам уже полный."}
          {" "}Налог на лень стажёру не начисляется; закрылась стажировка — сразу работает.
        </p>
      )}
      {!!live.fineUnits && (
        <p className="mt-1 pl-9 text-xs text-muted-foreground">Штрафы к списанию: {live.fineUnits} ед. = {rub(live.fines)}</p>
      )}
      {live.carried > 0 && (
        <p className="mt-2 pl-9 text-xs text-wait">
          Долг: {rub(live.carried)} — не поместилось в эту выплату, останется на следующую.
        </p>
      )}
      {(row.open_debts ?? []).length > 0 && live.carried === 0 && amount !== "" && (
        <p className="mt-2 pl-9 text-xs text-muted-foreground">
          Долги ({(row.open_debts ?? []).length} шт.) списаны из суммы целиком — к выплате уже без них.
        </p>
      )}
      <div className="mt-2 pl-9">
        <Button variant="ghost" size="sm" className="press h-8 rounded-lg px-2 text-muted-foreground" onClick={() => setAdding((v) => !v)}>
          {adding ? <X /> : <Plus />} {adding ? "Закрыть" : "Начислить или удержать"}
        </Button>
        {adding && (
          <div className="row-in mt-2 rounded-2xl bg-muted/50 p-4">
            <TxForm userId={row.user_id} rate={row.rate_base} onDone={() => { setAdding(false); onMoney(); }} />
          </div>
        )}
      </div>
    </li>
  );
}

/** 25.12 (ТЗ №15): расшифровка командной выплаты тренера/инструктора одной карточкой — объём команды,
 * штрафы и вычеты людей, единицы к оплате, ставка, ступень, формула и итог в рублях. Данные сервера. */
function TeamMath({ m }: { m: NonNullable<PayoutRow["team_math"]> }) {
  const [open, setOpen] = useState(true);
  return (
    <div className="mt-2 overflow-hidden rounded-xl bg-muted/50 pl-3 pr-3 pt-2 text-xs">
      <button className="flex w-full items-center gap-1 font-semibold text-foreground" onClick={() => setOpen((v) => !v)}>
        {open ? "Свернуть" : "Расчёт командной выплаты"}
        {open ? <ChevronLeft className="size-3.5" /> : <ChevronRight className="size-3.5" />}
      </button>
      {open && (
        <dl className="mt-1.5 space-y-1 pb-2 tabular">
          <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Команда сделала (по суммам)</dt>
            <dd className="font-medium">{m.gross_units} шт.</dd></div>
          {m.lost_units > 0 && (
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Штрафы и вычеты людей{m.fines + m.deductions > 0 ? ` (${rub(m.fines + m.deductions)})` : ""}</dt>
              <dd className="font-medium text-cancel">−{+m.lost_units.toFixed(2)} шт.</dd></div>
          )}
          {m.intern_units > 0 && (
            <div className="flex justify-between gap-3"><dt className="text-muted-foreground">В зачёт стажировки</dt>
              <dd className="font-medium">−{+m.intern_units.toFixed(2)} шт.</dd></div>
          )}
          <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Единицы к оплате</dt>
            <dd className="font-semibold">{+m.volume.toFixed(2)} шт.</dd></div>
          <div className="flex justify-between gap-3">
            <dt className="text-muted-foreground">Ступень {m.step_rate} ₽, платим {m.rate} ₽/шт.
              {m.rate < m.step_rate ? ` (предел ${m.delta} ₽)` : ""}</dt>
            <dd className="font-medium">{+m.volume.toFixed(2)} × {m.rate} = {rub(m.amount)}</dd></div>
          <div className="flex justify-between gap-3 border-t border-border/60 pt-1">
            <dt className="font-semibold">Итого командных</dt>
            <dd className="font-semibold">{rub(m.amount)}</dd></div>
        </dl>
      )}
    </div>
  );
}

/** ТЗ 27.10 §25: metric (approved pieces), per day — the result, the step reached, the rate paid within the delta. */
function CommissionDays({ row }: { row: PayoutRow }) {  const [open, setOpen] = useState(false);
  const days = row.commission_days ?? [];
  return (
    <div className="mt-1">
      <button className="text-xs font-semibold text-primary underline-offset-2 hover:underline" onClick={() => setOpen((v) => !v)}>
        {open ? "Скрыть расчёт" : "Расчёт по дням"}
      </button>
      {open && (
        <div className="mt-1.5 overflow-hidden rounded-xl bg-muted/50 text-xs">
          <p className="px-3 pt-2 text-muted-foreground">
            Метрика — принятые штуки {row.commission_kind === "instructor" ? "закреплённых сотрудников" : "сети"}. Ступень оплачивает все штуки.
            {row.delta != null && ` Тренер и инструктор вместе — не больше ${row.delta} ₽ за штуку (тренер первым).`}
          </p>
          <table className="mt-1 w-full tabular">
            <thead className="text-muted-foreground">
              <tr><th className="px-3 py-1 text-left font-normal">День</th><th className="font-normal">Шт.</th><th className="font-normal">Для ступени</th>
                <th className="font-normal">Ступень</th><th className="font-normal">Платим</th><th className="px-3 text-right font-normal">Сумма</th></tr>
            </thead>
            <tbody>
              {days.map((d) => (
                <tr key={d.date} className="border-t border-border/60">
                  <td className="px-3 py-1">{d.date.slice(8, 10)}.{d.date.slice(5, 7)}</td>
                  <td className="text-center">{d.volume}</td>
                  <td className="text-center">{d.step_volume}</td>
                  <td className="text-center">{d.step_rate ?? d.rate} ₽</td>
                  <td className={cn("text-center", d.step_rate != null && d.step_rate !== d.rate && "font-semibold text-wait")}>{d.rate} ₽</td>
                  <td className="px-3 text-right">{rub(d.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** The owner's side: revenue for every approved piece minus what people get (customer round B). */
function OwnerSummary({ s, picked }: { s: PayoutSummary; picked: number }) {
  if (!s.revenue_per_piece) {
    return (
      <p className="rounded-2xl bg-muted/60 px-4 py-3 text-sm text-muted-foreground">
        Заработок владельца появится здесь, когда в «Настройках → Ставки» указан доход за штуку.
      </p>
    );
  }
  const owner = s.revenue - picked;
  return (
    <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <p className="text-sm text-muted-foreground">Заработок владельца</p>
      <p className={cn("font-display text-2xl font-semibold tabular", owner < 0 && "text-cancel")}>{rub(owner)}</p>
      <dl className="mt-3 space-y-1.5 text-sm tabular">
        <div className="flex justify-between gap-3"><dt className="text-muted-foreground">Выручка</dt>
          <dd className="font-medium">{s.pieces} шт. × {rub(s.revenue_per_piece)} = {rub(s.revenue)}</dd></div>
        <div className="flex justify-between gap-3"><dt className="text-muted-foreground">К выплате людям (отмеченным)</dt>
          <dd className="font-medium">−{rub(picked)}</dd></div>
      </dl>
      <p className="mt-2 text-xs text-muted-foreground">
        По всем строкам: за штуки {rub(s.pieces_pay)}, тренерские {rub(s.commission)}, бонусы {rub(s.bonuses)},
        удержано штрафов и вычетов {rub(s.withheld)}.
      </p>
    </section>
  );
}

function Money({ label, value, sign, tone }: { label: string; value: number; sign: string; tone: string }) {
  return (
    <div className="space-y-1">
      <span className="text-muted-foreground">{label}</span>
      <p className={cn("flex h-9 items-center text-sm font-semibold tabular", value ? tone : "text-muted-foreground")}>
        {value ? `${sign}${rub(value)}` : "—"}
      </p>
    </div>
  );
}

/** Proof photos uploaded to Telegram one by one; the ids go with the form. */
export function Uploads({ title, hint, value, onChange, max = 10 }: {
  title: string; hint: string; value: string[]; onChange: (v: string[]) => void; max?: number;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [loading, setLoading] = useState(0);
  async function pick(files: FileList | null) {
    if (!files) return;
    const list = Array.from(files).slice(0, max - value.length);
    setLoading(list.length);
    const ids: string[] = [];
    for (const f of list) {
      try {
        const res = await api.admin.uploadMedia(await compressImage(f));
        ids.push(res.file_id);
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "Не удалось загрузить файл");
      }
      setLoading((n) => n - 1);
    }
    if (ids.length) haptic("success");
    onChange([...value, ...ids]);
    if (input.current) input.current.value = "";
  }
  return (
    <div>
      <p className="font-semibold">{title}</p>
      <p className="text-sm text-muted-foreground">{hint}</p>
      <input ref={input} type="file" accept="image/*" multiple className="hidden" onChange={(e) => pick(e.target.files)} />
      <div className="mt-2 flex flex-wrap gap-2">
        {value.map((id, i) => (
          <span key={id} className="flex h-10 items-center gap-1.5 rounded-xl bg-go-soft pr-1 pl-3 text-sm font-semibold text-go">
            Файл {i + 1}
            <button aria-label="Убрать" className="grid size-7 place-items-center rounded-lg hover:bg-black/5" onClick={() => onChange(value.filter((x) => x !== id))}>
              <X className="size-3.5" />
            </button>
          </span>
        ))}
        {value.length < max && (
          <button onClick={() => input.current?.click()} disabled={loading > 0}
                  className="press flex h-10 items-center gap-1.5 rounded-xl border-2 border-dashed px-3 text-sm font-semibold text-muted-foreground">
            {loading ? <LoaderCircle className="size-4 animate-spin" /> : <ImagePlus className="size-4" />} Добавить
          </button>
        )}
      </div>
    </div>
  );
}

function BatchView({ id, onBack }: { id: number; onBack: () => void }) {
  const { data, setData, reload } = useLoad(() => api.admin.payout(id), [id]);
  const { busy, run } = useAction();
  const byBank = useMemo(() => groupByBank(data?.batch), [data]);
  const [editing, setEditing] = useState(false);
  const [annulling, setAnnulling] = useState(false);
  // 25.12 (ТЗ «Пешеходы» №15): «Переводы» — по умолчанию после фиксации; «Детали» — расчёт и документы
  const [tab, setTab] = useState<"transfers" | "details">("transfers");
  const totalRef = useCountUp(data?.batch.total ?? 0, rub);
  if (!data) return <Skeleton className="h-80 rounded-3xl" />;
  const b = data.batch;
  const annulled = b.status === "annulled";
  if (editing && (b.product === "alice" || b.product === "plus")) {
    return <AlicePayout product={b.product} edit={{ id: b.id, title: b.title, from: b.period_from, to: b.period_to,
      confirmed: (b.rates as unknown as { confirmed?: Record<string, number> }).confirmed ?? {} }}
                        onClose={async () => { setEditing(false); await reload(); }} />;
  }
  const tabs: [("transfers" | "details"), string][] = annulled ? [["details", "Детали"]] : [["transfers", "Переводы"], ["details", "Детали"]];
  return (
    <div className="space-y-4">
      <Button variant="ghost" size="sm" className="h-9 rounded-xl" onClick={onBack}><ChevronLeft /> Все выплаты</Button>
      <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
        <p className="text-sm text-hero-muted">{dayMonth(b.period_from)} – {dayMonth(b.period_to)}</p>
        <h2 className="font-display text-xl font-semibold">{b.title}</h2>
        <p className="mt-2 font-display text-3xl font-semibold tabular"><span ref={totalRef}>{rub(b.total)}</span></p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button className="press h-10 rounded-xl bg-white text-hero hover:bg-white/90" disabled={!!busy}
                  onClick={async () => { try { await run("xlsx", () => api.admin.payoutExcel(id), "Реестр отправлен в бот"); } catch { /* toast */ } }}>
            {busy ? <LoaderCircle className="animate-spin" /> : <FileSpreadsheet />} Excel в бот
          </Button>
          <Button className="press h-10 rounded-xl bg-white/10 text-white hover:bg-white/15"
                  onClick={async () => { await copyText(data.bank_text, "Список для банка скопирован"); }}>
            <Copy /> Список для банка
          </Button>
          {!annulled && (
            <>
              <Button className="press h-10 rounded-xl bg-white/10 text-white hover:bg-white/15" onClick={() => setEditing((v) => !v)}>
                <Pencil /> Изменить
              </Button>
              <Button className="press h-10 rounded-xl bg-white/10 text-white hover:bg-cancel" onClick={() => setAnnulling(true)}>
                <Ban /> Аннулировать
              </Button>
            </>
          )}
        </div>
        {annulled && (
          <p className="mt-3 flex items-start gap-2 rounded-2xl bg-white/10 px-4 py-3 text-sm">
            <Ban className="mt-0.5 size-4 shrink-0" />
            <span>Аннулирована {b.annulled_at ? dayMonth(b.annulled_at.slice(0, 10)) : ""}{b.annulled_by_name ? ` · ${b.annulled_by_name}` : ""}
            {b.annul_reason ? ` · ${b.annul_reason}` : ""}{b.money_sent ? " · деньги были переведены — начислены вычеты «Переплата»" : ""}</span>
          </p>
        )}
        {(b.versions?.length ?? 0) > 0 && (
          <p className="mt-2 text-xs text-hero-muted">
            Версия {b.version}. Раньше: {b.versions!.map((v) => `v${v.version} ${dayMonth(v.created_at.slice(0, 10))}${v.note ? ` (${v.note})` : ""}`).join(", ")}
          </p>
        )}
      </section>
      {tabs.length > 1 && (
        <div className="flex gap-1 rounded-2xl bg-card p-1 shadow-lift">
          {tabs.map(([key, label]) => (
            <button key={key} onClick={() => { tapHaptic(); setTab(key); }}
                    className={cn("press h-10 flex-1 rounded-xl text-sm font-semibold", tab === key ? "bg-primary text-primary-foreground" : "text-muted-foreground")}>
              {label}
            </button>
          ))}
        </div>
      )}
      {tab === "transfers" && !annulled && <TransfersView batchId={b.id} />}
      {tab === "details" && (
        <>
          {editing && !b.product && (
            <EditPeople b={b} onDone={async (res) => { setEditing(false); if (res) setData(res); }} />
          )}
          <AnnulDialog open={annulling} batch={b} onClose={() => setAnnulling(false)}
                       onDone={async () => { setAnnulling(false); await reload(); }} />
          {b.summary && b.summary.revenue_per_piece > 0 && <OwnerSummary s={b.summary} picked={b.total} />}
          {byBank.map(([bank, items]) => (
            <section key={bank} className="overflow-hidden rounded-3xl bg-card shadow-lift">
              <div className="flex items-center justify-between px-5 pt-5 pb-2 md:px-6">
                <h3 className="font-semibold">{bank}</h3>
                <span className="text-sm font-semibold tabular">{rub(items.reduce((s, i) => s + i.total, 0))}</span>
              </div>
              <ul className="divide-y">
                {items.map((it) => (
                  <li key={it.id} className="flex items-center gap-3 px-5 py-3 md:px-6">
                    <span className="min-w-0 flex-1">
                      <span className="block truncate font-medium">{it.recipient ?? it.name}</span>
                      <span className="block text-xs text-muted-foreground">
                        {it.phone ?? "нет телефона"}{it.entered_units ? ` · свои ${it.entered_units} шт.` : ""}
                        {it.team_volume ? ` + команда ${it.team_volume} шт.` : ""}
                        {it.bonuses ? ` · +${rub(it.bonuses)}` : ""}{it.fines ? ` · −${rub(it.fines)}` : ""}
                        {it.deductions ? ` · −${rub(it.deductions)} вычет` : ""}
                      </span>
                    </span>
                    <span className="font-display font-semibold tabular">{rub(it.total)}</span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </>
      )}
    </div>
  );
}

/** 25.12 (ТЗ №15): буфер обмена с запасным выбором текста — старые WebView не дают Clipboard API. */
async function copyText(text: string, ok: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.focus();
    area.select();
    try { document.execCommand("copy"); } catch { /* the text stays on screen — nothing else to do */ }
    document.body.removeChild(area);
  }
  haptic("success");
  toast.success(ok);
}

const MARK_STATUS = {
  unpaid: { label: "Не выплачено", cls: "bg-muted text-muted-foreground" },
  partial: { label: "Частично", cls: "bg-wait-soft text-wait" },
  paid: { label: "Выплачено", cls: "bg-go-soft text-go" },
} as const;

/** 25.12 (ТЗ №15, §23 п. 12–13): «Переводы» — группы по банкам, у каждого сотрудника отдельные кнопки
 * «Копировать номер» и «Копировать сумму», ручная отметка «Выплачено» (частичная — остаток виден),
 * снятие отметки с историей, поиск по фамилии и прогресс до полного закрытия банков. */
function TransfersView({ batchId }: { batchId: number }) {
  const { data, setData } = useLoad(() => api.admin.payoutTransfers(batchId), [batchId]);
  const [query, setQuery] = useState("");
  const [dialog, setDialog] = useState<{ item: PayoutTransferItem; unmark: boolean } | null>(null);
  const [historyOf, setHistoryOf] = useState<number | null>(null);
  const { busy } = useAction();
  if (!data) return <Skeleton className="h-64 rounded-3xl" />;
  const t = data;
  const q = query.trim().toLowerCase();
  const items = q ? t.items.filter((i) => `${i.name} ${i.recipient ?? ""}`.toLowerCase().includes(q)) : t.items;
  const byBank = new Map<string, PayoutTransferItem[]>();
  for (const it of items) byBank.set(it.bank ?? "Реквизиты не указаны", [...(byBank.get(it.bank ?? "Реквизиты не указаны") ?? []), it]);
  return (
    <>
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground">Переводы отмечаете вручную — банковской интеграции нет.
            Выплата уже зафиксирована, отметки не меняют расчёт.</p>
        </div>
        <div className="mt-3 flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <p className="font-display text-2xl font-semibold tabular">{rub(t.progress.paid)} <span className="text-base font-normal text-muted-foreground">из {rub(t.progress.total)}</span></p>
          <p className="text-sm text-muted-foreground">
            {t.progress.paid_people} из {t.progress.people} {plural(t.progress.people, "человек", "человека", "человек")} ·
            осталось переводов: {t.progress.left_transfers}
          </p>
        </div>
        <div className="mt-3 h-2 overflow-hidden rounded-full bg-muted">
          <div className="h-full rounded-full bg-primary transition-all"
               style={{ width: `${t.progress.total ? Math.round((100 * t.progress.paid) / t.progress.total) : 0}%` }} />
        </div>
        <label className="mt-4 flex h-11 items-center gap-2 rounded-xl bg-muted px-3.5">
          <Search className="size-4 shrink-0 text-muted-foreground" />
          <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
                 placeholder="Поиск по фамилии…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </section>
      {[...byBank.entries()].map(([bank, list]) => {
        const meta = t.banks.find((g) => g.bank === bank);
        return (
          <section key={bank} className="overflow-hidden rounded-3xl bg-card shadow-lift">
            <div className="flex flex-wrap items-center justify-between gap-2 px-5 pt-5 pb-2 md:px-6">
              <h3 className="flex items-center gap-2 font-semibold">{bank}
                {meta?.closed && <span className="rounded-full bg-go-soft px-2 py-0.5 text-[11px] font-semibold text-go">Банк закрыт</span>}
              </h3>
              <span className="text-sm font-semibold tabular">
                {meta ? `${rub(meta.paid)} / ${rub(meta.total)} · ${meta.paid_people}/${meta.people}` : ""}
              </span>
            </div>
            <ul className="divide-y">
              {list.map((it) => {
                const st = MARK_STATUS[it.status];
                return (
                  <li key={it.id} className={cn("px-5 py-4 md:px-6", it.status === "paid" && "bg-go-soft/40")}>
                    <div className="flex items-start gap-3">
                      <span className="min-w-0 flex-1">
                        <span className="flex flex-wrap items-center gap-2">
                          <span className="truncate font-semibold">{it.recipient ?? it.name}</span>
                          <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold", st.cls)}>{st.label}</span>
                        </span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">{it.name}</span>
                        <span className="block text-sm">{it.phone ?? "нет телефона"}</span>
                        {it.status === "partial" && (
                          <span className="mt-0.5 block text-xs font-semibold text-wait">
                            Выплачено {rub(it.paid)}, осталось {rub(it.remaining)}
                          </span>
                        )}
                      </span>
                      <span className="text-right">
                        <span className="block font-display text-lg font-semibold tabular">{rub(it.amount)}</span>
                      </span>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button variant="secondary" className="press h-9 rounded-xl px-3 text-xs font-semibold" disabled={!it.phone}
                              onClick={() => void copyText(it.phone ?? "", "Номер скопирован")}>
                        <Copy /> Копировать номер
                      </Button>
                      <Button variant="secondary" className="press h-9 rounded-xl px-3 text-xs font-semibold"
                              onClick={() => void copyText(String(it.amount), "Сумма скопирована")}>
                        <Copy /> Копировать сумму
                      </Button>
                      {it.status !== "paid" && (
                        <Button className="press h-9 rounded-xl px-3 text-xs font-semibold" disabled={!!busy}
                                onClick={() => setDialog({ item: it, unmark: false })}>
                          <Check /> Выплачено
                        </Button>
                      )}
                      {it.marks.some((m) => !m.undone_at) && (
                        <Button variant="ghost" className="press h-9 rounded-xl px-3 text-xs font-semibold text-muted-foreground"
                                onClick={() => setDialog({ item: it, unmark: true })}>
                          <X /> Снять отметку
                        </Button>
                      )}
                      {it.marks.length > 0 && (
                        <Button variant="ghost" className="press h-9 rounded-xl px-3 text-xs font-semibold text-muted-foreground"
                                onClick={() => setHistoryOf(historyOf === it.id ? null : it.id)}>
                          История ({it.marks.length})
                        </Button>
                      )}
                    </div>
                    {historyOf === it.id && (
                      <ul className="mt-2 space-y-1 rounded-xl bg-muted/50 p-3 text-xs">
                        {it.marks.map((m) => (
                          <li key={m.id}>
                            <span className="font-semibold tabular">{rub(m.amount)}</span>
                            {" — "}{m.marked_by_name ?? "—"}, {dayMonth(m.marked_at.slice(0, 10))} {m.marked_at.slice(11, 16)}
                            {m.comment ? `, ${m.comment}` : ""}
                            {m.undone_at && (
                              <span className="text-muted-foreground">
                                {" — снял "}{m.undone_by_name ?? "—"}, {dayMonth(m.undone_at.slice(0, 10))} {m.undone_at.slice(11, 16)}
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                );
              })}
              {list.length === 0 && <li className="px-5 py-4 text-sm text-muted-foreground md:px-6">Никого не нашлось.</li>}
            </ul>
          </section>
        );
      })}
      {dialog && (
        <MarkDialog batchId={batchId} item={dialog.item} unmark={dialog.unmark} close={() => setDialog(null)}
                    onDone={(t2) => { setDialog(null); setData(t2); }} />
      )}
    </>
  );
}

/** Отметка «Выплачено» (сумма — по умолчанию весь остаток, можно частично) и её снятие. */
function MarkDialog({ batchId, item, unmark, close, onDone }: {
  batchId: number; item: PayoutTransferItem; unmark: boolean; close: () => void;
  onDone: (t: PayoutTransfers) => void;
}) {
  const [amount, setAmount] = useState(String(item.remaining));
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  return (
    <AlertDialog open onOpenChange={(o) => !o && close()}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">
            {unmark ? `Снять отметку: ${item.recipient ?? item.name}?` : `Отметить «Выплачено»: ${item.recipient ?? item.name}?`}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {unmark
              ? "Отметка станет «снятой» в истории строки: останется кто и когда снял. Расчёт не меняется."
              : `Строка ${rub(item.amount)}${item.paid > 0 ? `, уже выплачено ${rub(item.paid)}` : ""}. Подтверждаете, что перевели деньги человеку.`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {!unmark && (
          <label className="block space-y-1">
            <span className="text-xs text-muted-foreground">Сумма, ₽ (частичная — меньше остатка)</span>
            <input inputMode="numeric" className={cn(field, "tabular")} value={amount}
                   onChange={(e) => setAmount(e.target.value.replace(/\D/g, "").slice(0, 8))} />
          </label>
        )}
        <label className="block space-y-1">
          <span className="text-xs text-muted-foreground">Комментарий (необязательно)</span>
          <input className={field} value={comment} onChange={(e) => setComment(e.target.value.slice(0, 300))} />
        </label>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || (!unmark && !amount)}
                             onClick={async (e) => {
                               e.preventDefault();
                               try {
                                 const t2 = unmark
                                   ? await run("mark", (k) => api.admin.unmarkPayout(batchId, { item_id: item.id, comment: comment.trim() || null }, k))
                                   : await run("mark", (k) => api.admin.markPayout(batchId, {
                                       item_id: item.id, amount: Number(amount), comment: comment.trim() || null }, k));
                                 if (t2) {
                                   haptic("success");
                                   toast.success(unmark ? "Отметка снята" : "Отмечено: выплачено");
                                   onDone(t2);
                                 }
                               } catch { /* toast shown */ }
                             }}>
            {busy === "mark" && <LoaderCircle className="animate-spin" />} {unmark ? "Снять" : "Выплачено"}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function groupByBank(b: PayoutBatch | undefined) {
  if (!b) return [];
  const groups = new Map<string, PayoutBatch["items"]>();
  for (const it of b.items) {
    const key = it.bank ?? "Реквизиты не указаны";
    groups.set(key, [...(groups.get(key) ?? []), it]);
  }
  return [...groups.entries()].sort(([a], [b]) => (a === "Реквизиты не указаны" ? 1 : b === "Реквизиты не указаны" ? -1 : a.localeCompare(b)));
}


/** ТЗ 28.10 §25 + 18.11: the same payout recalculated — who is in it and their amounts; money is taken again once. */
function EditPeople({ b, onDone }: { b: PayoutBatch; onDone: (res?: { batch: PayoutBatch; bank_text: string }) => void }) {
  const inBatch = new Map(b.items.map((i) => [i.user_id, i]));
  const included = b.items.map((i) => i.user_id);
  const rows = useLoad(() => api.admin.previewPayout({ date_from: b.period_from, date_to: b.period_to, network_id: b.network_id ?? null,
    rates: b.rates, manual: true, amounts: Object.fromEntries(b.items.filter((i) => i.entered_amount != null)
      .map((i) => [i.user_id, i.entered_amount as number])), included }), [b.id]);
  const [picked, setPicked] = useState<Record<number, boolean>>(() => Object.fromEntries(b.items.map((i) => [i.user_id, true])));
  const [amounts, setAmounts] = useState<Record<number, string>>(
    () => Object.fromEntries(b.items.map((i) => [i.user_id, i.entered_amount != null ? String(i.entered_amount) : ""])));
  const [note, setNote] = useState("");
  const { busy, run } = useAction();
  if (!rows.data) return <Skeleton className="h-40 rounded-3xl" />;
  const people = [...new Map([...b.items.map((i) => [i.user_id, { user_id: i.user_id, name: i.name }] as const),
    ...rows.data.rows.map((r) => [r.user_id, { user_id: r.user_id, name: r.name }] as const)]).values()];
  return (
    <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift md:p-6">
      <h3 className="font-semibold">Изменить выплату</h3>
      <p className="text-sm text-muted-foreground">
        Пересчёт той же выплаты: дубликата не будет, прежняя версия сохранится. Суммы предзаполнены как в зафиксированной версии —
        правьте что нужно. Штрафы и вычеты удерживаются заново — по одному разу.
      </p>
      <ul className="divide-y">
        {people.map((p) => (
          <li key={p.user_id} className="flex items-center gap-3 py-2">
            <input type="checkbox" className="size-5" checked={!!picked[p.user_id]}
                   onChange={(e) => setPicked({ ...picked, [p.user_id]: e.target.checked })} />
            <span className="min-w-0 flex-1 text-sm">{p.name}{inBatch.has(p.user_id) ? "" : " · нет в выплате"}</span>
            <input inputMode="numeric" placeholder="сумма, ₽" className="h-9 w-28 rounded-lg border-0 bg-muted px-2 text-right text-sm tabular outline-none"
                   value={amounts[p.user_id] ?? ""} onChange={(e) => setAmounts({ ...amounts, [p.user_id]: e.target.value.replace(/\D/g, "").slice(0, 8) })} />
          </li>
        ))}
      </ul>
      <input className={field} placeholder="Что изменили (по желанию)" value={note} onChange={(e) => setNote(e.target.value.slice(0, 200))} />
      <Button className="press h-11 w-full rounded-xl" disabled={!!busy || !Object.values(picked).some(Boolean)}
              onClick={async () => {
                try {
                  const res = await run("edit", (k) => api.admin.editPayout(b.id, {
                    choices: people.map((p) => ({ user_id: p.user_id, include: !!picked[p.user_id],
                      base_override: null,
                      // the amount key only when entered: an edit without sums recalculates the old (auto) way
                      ...(amounts[p.user_id] ? { amount: Number(amounts[p.user_id]) } : {}) })),
                    note: note.trim() || null }, k),
                  "Выплата пересчитана — новая версия");
                  onDone(res);
                } catch { /* toast shown */ }
              }}>
        {busy === "edit" && <LoaderCircle className="animate-spin" />} Пересчитать и сохранить
      </Button>
    </section>
  );
}

/** «Аннулировать выплату» (§25): reason, «деньги уже переведены?», and only then. Nothing is deleted. */
function AnnulDialog({ open, batch, onClose, onDone }: { open: boolean; batch: PayoutBatch; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [sent, setSent] = useState(false);
  const { busy, run } = useAction();
  return (
    <AlertDialog open={open} onOpenChange={(o) => !o && onClose()}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Аннулировать выплату №{batch.id}?</AlertDialogTitle>
          <AlertDialogDescription>
            Выплата получит статус «Аннулирована» и уйдёт в «Архив» со всей историей. Удержанные штрафы и вычеты снова станут
            долгом, копилка налога на лень вернётся{batch.product === "alice" ? ", задания «Алисы» снова будут ждать оплаты" : batch.product === "plus" ? ", задания «Яндекс Плюса» снова будут ждать оплаты" : ""}.
            Аннулировать можно только последнюю выплату этих людей.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ReasonChips kind="annul" value={reason} onPick={setReason} />
        <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))} placeholder="Причина (обязательно)"
                  className="w-full resize-none rounded-xl border-0 bg-muted px-3 py-2.5 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
        <label className="flex items-start gap-3 rounded-xl bg-muted/60 p-3 text-sm">
          <input type="checkbox" className="mt-0.5 size-5" checked={sent} onChange={(e) => setSent(e.target.checked)} />
          <span>Деньги уже переведены — начислить каждому вычет «Переплата» на выплаченную сумму (удержится из следующей выплаты)</span>
        </label>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy || !reason.trim()}
                             onClick={async (e) => {
                               e.preventDefault();
                               try {
                                 if (await run("annul", (k) => api.admin.annulPayout(batch.id, reason.trim(), sent, k), "Выплата аннулирована")) onDone();
                               } catch { /* toast shown */ }
                             }}>
            {busy === "annul" && <LoaderCircle className="animate-spin" />} Аннулировать
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
