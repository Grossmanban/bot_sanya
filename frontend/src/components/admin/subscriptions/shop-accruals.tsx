"use client";

import { useMemo, useState } from "react";
import { Coins, LoaderCircle, Scale } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { shopApi, type ShopAccrualRow, type ShopPreviewRow } from "@/lib/shop-api";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { Back, Card, Empty, FIELD, Loading, when } from "@/components/subscriptions/sub-ui";

/** «Начислить единицы» и «История начислений» (25.12, ТЗ «Пешеходы» №11) — вкладки раздела «Подписки»,
 * право `money` (владелец и держатели «Выплаты и деньги»). Начисление подтверждает принятые к оплате
 * единицы периода (счёт считает сервер — тот же расчёт, что у мастера выплат), скриншоты — подтверждение;
 * сумма ставится не выше предложенной. Правка и отмена — только корректирующей записью в истории. */

const digits = (v: string) => v.replace(/\D/g, "").slice(0, 6);
const iso = (d: Date) => d.toISOString().slice(0, 10);

function periodChoices(): { id: string; label: string; from: string; to: string }[] {
  const now = new Date();
  const day = iso(now);
  const monday = iso(new Date(now.getTime() - ((now.getDay() + 6) % 7) * 86400000));
  const monthAgo = iso(new Date(now.getTime() - 29 * 86400000));
  return [
    { id: "day", label: "Сегодня", from: day, to: day },
    { id: "week", label: "Текущая неделя", from: monday, to: day },
    { id: "month", label: "30 дней", from: monthAgo, to: day },
  ];
}

/** Proof screenshots uploaded one by one; the ids go with the accrual (the same as in «Выплатах»). */
function Proofs({ value, onChange }: { value: string[]; onChange: (v: string[]) => void }) {
  const [busy, setBusy] = useState(0);
  const pick = async (files: FileList | null) => {
    if (!files) return;
    const list = Array.from(files).slice(0, 10 - value.length);
    setBusy(list.length);
    const ids: string[] = [];
    for (const f of list) {
      try {
        const res = await api.admin.uploadMedia(f);
        ids.push(res.file_id);
      } catch { /* one file less */ }
      setBusy((n) => n - 1);
    }
    onChange([...value, ...ids]);
    setBusy(0);
  };
  return (
    <div>
      <p className="text-sm font-semibold">Скриншоты-подтверждения</p>
      <p className="text-sm text-muted-foreground">Отчёты, ведомости, переписка — доказательства принятых единиц.</p>
      <input type="file" accept="image/*" multiple className="hidden" id="shop-proof-input" onChange={(e) => { void pick(e.target.files); e.target.value = ""; }} />
      <div className="mt-2 flex flex-wrap gap-2">
        {value.map((id, i) => (
          <span key={id} className="flex h-10 items-center gap-1.5 rounded-xl bg-go-soft pr-1 pl-3 text-sm font-semibold text-go">
            Файл {i + 1}
            <button aria-label="Убрать" className="grid size-7 place-items-center rounded-lg hover:bg-black/5"
                    onClick={() => onChange(value.filter((x) => x !== id))}>
              <span aria-hidden>×</span>
            </button>
          </span>
        ))}
        {value.length < 10 && (
          <label htmlFor="shop-proof-input"
                 className="press flex h-10 cursor-pointer items-center gap-1.5 rounded-xl border-2 border-dashed px-3 text-sm font-semibold text-muted-foreground">
            {busy > 0 ? <LoaderCircle className="size-4 animate-spin" /> : <Coins className="size-4" />} Добавить
          </label>
        )}
      </div>
    </div>
  );
}

/** The accrual form: the period, the team with the proposed units, the proofs, the confirmation. */
export function ShopAccrualSection() {
  const choices = useMemo(periodChoices, []);
  const [kind, setKind] = useState("week");
  const [from, setFrom] = useState(choices[1].from);
  const [to, setTo] = useState(choices[1].to);
  const [units, setUnits] = useState<Record<number, string>>({});
  const [proofs, setProofs] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState(false);
  const { busy, run } = useAction();
  const preview = useLoad(() => shopApi.preview(from, to), [from, to]);
  const rows = preview.data?.items ?? [];

  const pickPeriod = (id: string) => {
    const c = choices.find((x) => x.id === id);
    if (!c) return;
    setKind(id);
    setFrom(c.from);
    setTo(c.to);
    setUnits({});
  };
  const setOf = (r: ShopPreviewRow) => units[r.user_id] ?? (r.proposed_units ? String(r.proposed_units) : "");
  const chosen = rows.filter((r) => setOf(r) !== "" && Number(setOf(r)) > 0)
    .map((r) => ({ user_id: r.user_id, units: Number(setOf(r)) }));
  const over = chosen.some((c) => c.units > (rows.find((r) => r.user_id === c.user_id)?.proposed_units ?? 0));
  const ready = chosen.length > 0 && !over;

  const accrue = async () => {
    const made = await run("accrue", (k) => shopApi.accrue({ date_from: from, date_to: to, items: chosen, proof_media: proofs, note: note.trim() || null }, k),
      `Начислено: ${chosen.length} чел., ${chosen.reduce((n, c) => n + c.units, 0)} ед.`);
    if (made) {
      setConfirming(false);
      setUnits({});
      setProofs([]);
      setNote("");
      await preview.reload();
    }
  };

  return (
    <div className="space-y-4">
      <Card title="Период">
        <div className="flex flex-wrap gap-1.5">
          {choices.map((c) => (
            <button key={c.id} onClick={() => pickPeriod(c.id)}
                    className={cn("press h-9 shrink-0 rounded-full px-3.5 text-sm font-semibold",
                                  kind === c.id ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {c.label}
            </button>
          ))}
          <button onClick={() => pickPeriod("free")}
                  className={cn("press h-9 shrink-0 rounded-full px-3.5 text-sm font-semibold",
                                !choices.some((c) => c.id === kind) ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            Произвольный
          </button>
        </div>
        <div className="mt-3 grid grid-cols-2 gap-3">
          <label className="space-y-1">
            <span className="text-sm text-muted-foreground">С</span>
            <input type="date" value={from} onChange={(e) => { setFrom(e.target.value); setKind("free"); }} className={FIELD} />
          </label>
          <label className="space-y-1">
            <span className="text-sm text-muted-foreground">По</span>
            <input type="date" value={to} onChange={(e) => { setTo(e.target.value); setKind("free"); }} className={FIELD} />
          </label>
        </div>
      </Card>

      {!preview.data ? <Loading /> : rows.length === 0 ? (
        <Empty>Никого в команде за этот период.</Empty>
      ) : (
        <Card title={`Сотрудники · ${rows.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {rows.map((r) => {
              const val = setOf(r);
              const tooMany = val !== "" && Number(val) > r.proposed_units;
              return (
                <li key={r.user_id} className="flex items-center gap-3 px-5 py-3 md:px-6">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{r.name}</span>
                    <span className="block text-xs text-muted-foreground">
                      Принято к оплате: <b className="tabular">{r.proposed_units}</b> ед. · баланс: <b className="tabular">{r.balance}</b> ед.
                    </span>
                  </span>
                  <input inputMode="numeric" value={val} placeholder="0"
                         aria-label={`Единицы ${r.name}`}
                         onChange={(e) => setUnits({ ...units, [r.user_id]: digits(e.target.value) })}
                         className={cn("h-10 w-20 shrink-0 rounded-xl bg-muted px-3 text-right text-[15px] font-semibold tabular outline-none focus:ring-2 focus:ring-ring/25",
                                       tooMany && "bg-cancel-soft text-cancel")} />
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      <Card>
        <div className="space-y-4">
          <Proofs value={proofs} onChange={setProofs} />
          <label className="block space-y-1">
            <span className="text-sm font-semibold">Заметка</span>
            <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} className={FIELD}
                   placeholder="Например: неделя 12–18, по отчётам" />
          </label>
          {over && <p className="text-sm font-semibold text-cancel">Начислить можно не больше принятых к оплате единиц — лишние строки выделены.</p>}
          <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !ready}
                  onClick={() => { tapHaptic(); setConfirming(true); }}>
            <Coins /> Подтвердить начисление
          </Button>
          <p className="text-xs text-muted-foreground">
            Единицы начислятся выбранным людям сразу и придут им уведомлением. Правка и отмена — корректирующей записью в «Истории».
          </p>
        </div>
      </Card>

      {confirming && (
        <AlertDialog open onOpenChange={(o) => { if (!o && busy !== "accrue") setConfirming(false); }}>
          <AlertDialogContent className="rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Начислить единицы?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Период {from} – {to}. {chosen.length} чел., всего {chosen.reduce((n, c) => n + c.units, 0)} ед.
                Начисленное не стирается — отмена и правка делаются корректировками.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Проверить ещё раз</AlertDialogCancel>
              <AlertDialogAction className="rounded-xl" disabled={!!busy}
                                  onClick={(e) => { e.preventDefault(); void accrue().catch(() => undefined); }}>
                {busy === "accrue" && <LoaderCircle className="animate-spin" />} Начислить
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}

/** The dialog of a correction: a signed number of units with a reason — a new row, the old one stays. */
function CorrectDialog({ row, onClose, onDone }: { row: ShopAccrualRow; onClose: () => void; onDone: () => Promise<void> }) {
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const signed = value.startsWith("-") ? -Number(value.slice(1)) : Number(value || "0");
  const ready = signed !== 0 && Math.abs(signed) <= 1000000 && reason.trim();
  const correct = async () => {
    const made = await run("fix", (k) => shopApi.correct(row.id, signed, reason.trim(), k), "Корректировка записана");
    if (made) { onClose(); await onDone(); }
  };
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && busy !== "fix") onClose(); }}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Корректировка начисления</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            {row.name}: начислено {row.units} ед. за {when(row.period_from)} – {when(row.period_to)}. Запишется новая
            строка со знаком — сама история не стирается.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <div className="space-y-3">
          <label className="block space-y-1">
            <span className="text-sm font-semibold">Единицы со знаком</span>
            <input value={value} onChange={(e) => setValue(e.target.value.replace(/[^\d-]/g, "").slice(0, 7))} className={cn(FIELD, "text-right tabular")}
                   placeholder="напр. -10 или 5" />
          </label>
          <label className="block space-y-1">
            <span className="text-sm font-semibold">Причина</span>
            <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} className={FIELD}
                   placeholder="Например: двойной учёт дня" />
          </label>
          <p className="text-xs text-muted-foreground">Итог баланса не может уйти ниже нуля — сервер проверит.</p>
        </div>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || !ready}
                              onClick={(e) => { e.preventDefault(); void correct().catch(() => undefined); }}>
            {busy === "fix" && <LoaderCircle className="animate-spin" />} Записать
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** «История начислений»: the accruals and the corrections with the proofs and the authors. */
export function ShopHistorySection() {
  const history = useLoad(() => shopApi.history(), []);
  const [correcting, setCorrecting] = useState<ShopAccrualRow | null>(null);
  const rows = history.data?.items ?? [];
  if (!history.data && !history.error) return <div className="space-y-4"><Loading /></div>;
  return (
    <div className="space-y-4">
      <Back onBack={() => window.history.back()} label="Назад" />
      {rows.length === 0 ? <Empty>Начислений ещё не было — подтвердите первую неделю во вкладке «Начислить».</Empty> : (
        <Card title={`Начисления и корректировки · ${history.data?.total ?? rows.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {rows.map((r) => (
              <li key={r.id} className="px-5 py-3 md:px-6">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="truncate font-medium">{r.name ?? `Человек №${r.user_id}`}</span>
                  <span className={cn("shrink-0 text-sm font-semibold tabular", r.units >= 0 ? "text-go" : "text-cancel")}>
                    {r.units >= 0 ? "+" : "−"}{r.units} ед.
                  </span>
                </div>
                <p className="mt-0.5 text-sm text-muted-foreground">
                  {r.kind === "correction" ? `Корректировка к №${r.parent_id}` : `Начисление №${r.id}`}
                  {r.period_from ? ` · ${when(r.period_from)} – ${when(r.period_to)}` : ""}
                  {r.proposed_units != null ? ` · принято было ${r.proposed_units}` : ""}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  {when(r.created_at, true)}{r.note ? ` · ${r.note}` : ""}
                  {r.proof_media.length ? ` · скриншотов: ${r.proof_media.length}` : ""}
                </p>
                {r.kind === "accrual" && (
                  <Button size="sm" variant="ghost" className="press mt-1.5 h-9 rounded-lg text-muted-foreground"
                          onClick={() => { tapHaptic(); setCorrecting(r); }}>
                    <Scale /> Корректировать
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
      {correcting && <CorrectDialog row={correcting} onClose={() => setCorrecting(null)} onDone={async () => { await history.reload(); }} />}
    </div>
  );
}
