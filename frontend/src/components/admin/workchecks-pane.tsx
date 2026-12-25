"use client";

/** 25.12 (ТЗ «Пешеходы» №10): вкладка «Замеры» карточки человека — промежуточные результаты по скриншотам.
 * Замер — не отчёт смены: факт, деньги и график он не меняет. Сомнительное распознавание возвращается
 * черновиком-карточкой (§23 п. 10): загрузивший правит сотрудника/единицы и подтверждает вручную. */

import { useEffect, useRef, useState } from "react";
import { Camera, LoaderCircle, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { OcrWait } from "@/components/ui/ocr-wait";
import { PhonePill } from "@/components/phone-pill";
import { PhotoThumb } from "@/components/report/photo";
import { api, newKey, type OcrBudget, type User, type WorkCheck } from "@/lib/api";
import { budgetOf, recognitions } from "@/lib/ocr";
import { moscowToday, useLoad } from "@/lib/hooks";
import { openProfile } from "@/lib/telegram";
import { cn } from "@/lib/utils";

const REASONS: Record<string, string> = {
  no_units: "Число на скриншоте не разобрано",
  name_not_found: "Имя со скриншота не нашлось в команде",
  name_ambiguous: "Имя со скриншота подходит нескольким людям",
  no_shift: "У человека нет смены на этот день",
  before_start: "Время замера раньше начала смены",
  lower_than_prev: "Меньше предыдущего замера — исправление или другая смена?",
};

export function WorkChecksPane({ user }: { user: User }) {
  const day = useLoad(() => api.admin.workChecksDay(undefined, user.id), [user.id]);
  const hist = useLoad(() => api.admin.workChecksHistory(user.id), [user.id]);
  const contacts = useLoad(() => api.admin.userContacts(user.id), [user.id]);
  const fileRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [quota, setQuota] = useState<OcrBudget | null>(null);
  const [photoSince, setPhotoSince] = useState<number | null>(null);
  const [waited, setWaited] = useState(0);
  // сколько распознаваний останется до перерыва после этого фото (строка для общего OcrWait)
  const afterLine = quota?.left == null ? null
    : quota.left > 1 ? `После этого фото до перерыва останется ещё ${recognitions(quota.left - 1)}`
      : "После этого фото начнётся перерыв";

  // пока фото распознаётся (10–120 с) — на экране идут секунды ожидания (как в мастере выплат)
  useEffect(() => {
    if (photoSince == null) return;
    const t = setInterval(() => setWaited(Math.floor((Date.now() - photoSince) / 1000)), 1000);
    return () => clearInterval(t);
  }, [photoSince]);

  const stats = day.data?.people[0] ?? null;
  const drafts = (day.data?.items ?? []).filter((c) => c.status === "draft").slice(-3);
  const mainContact = contacts.data?.contacts.find((c) => c.primary) ?? contacts.data?.contacts[0] ?? null;

  async function reload() {
    await Promise.all([day.reload(), hist.reload()]);
  }

  async function upload(file: Blob | undefined) {
    if (!file) return;
    setWaited(0);
    setPhotoSince(Date.now());
    try {
      const res = await api.admin.workCheckUpload(file, { user_id: user.id });
      setQuota(res.ocr_budget ?? null);
      await reload();
      const draft = res.check;
      if (draft.reasons.length === 0) {
        toast.success(`Распознано: ${draft.units ?? "?"} шт. — проверьте и подтвердите`);
      } else {
        toast.message("Сомнительное распознавание — проверьте карточку и подтвердите вручную");
      }
    } catch (e) {
      setQuota(budgetOf(e));
      toast.error(e instanceof Error ? e.message : "Не удалось распознать фото");
    } finally {
      setPhotoSince(null);
    }
  }

  async function confirm(check: WorkCheck, units: number | null) {
    setBusy(`confirm-${check.id}`);
    try {
      await api.admin.workCheckConfirm(check.id, { user_id: user.id, units: units ?? undefined }, newKey());
      toast.success("Замер записан");
      await reload();
    } catch {
      toast.error("Не удалось подтвердить замер");
    } finally {
      setBusy(null);
    }
  }

  async function discard(check: WorkCheck) {
    setBusy(`discard-${check.id}`);
    try {
      await api.admin.workCheckDiscard(check.id, newKey());
      await reload();
    } catch {
      toast.error("Не удалось отбросить черновик");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="mt-4 space-y-3">
      {photoSince != null && <OcrWait waited={waited} label="Распознаю фото…" afterLine={afterLine}
                                      afterWarn={quota?.left != null && quota.left <= (quota?.reserve ?? 0) + 1} />}

      {/* текущая статистика: итог последнего замера, ед/час, прирост за день, % запроса */}
      <dl className="grid grid-cols-4 gap-2 text-center">
        {[
          ["Итог", stats?.total ?? "—"],
          ["Ед/час", stats?.uph ?? "—"],
          ["Прирост", stats ? `+${stats.growth}` : "—"],
          ["Запрос", stats?.pct_request != null ? `${stats.pct_request}%` : "—"],
        ].map(([label, value]) => (
          <div key={label as string} className="rounded-2xl bg-muted/50 px-2 py-3">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="mt-0.5 text-base font-semibold tabular">{value}</dd>
          </div>
        ))}
      </dl>

      {/* «Позвонить» по основному номеру — звонок пишется в ту же историю обзвона; «Профиль» — Telegram */}
      <div className="flex flex-wrap items-center gap-2">
        {mainContact && (
          <PhonePill pretty={mainContact.pretty} tel={mainContact.tel} label="основной" name={user.name} solid
                     onCall={() => { void api.admin.callStart(user.id, moscowToday(), mainContact.id, newKey()).catch(() => undefined); }} />
        )}
        <Button variant="secondary" className="press h-11 rounded-2xl px-4 text-[15px] font-semibold"
                onClick={() => openProfile(user.username, user.telegram_id, user.name)}>
          Профиль
        </Button>
      </div>

      <input ref={fileRef} type="file" accept="image/*" className="hidden"
             onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; void upload(f); }} />
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={busy === "upload"}
              onClick={() => fileRef.current?.click()}>
        {busy === "upload" ? <LoaderCircle className="animate-spin" /> : <Camera />} Загрузить скриншот
      </Button>

      {/* черновики: сомнительное распознавание — ничего не записано, решает загрузивший (§23 п. 10) */}
      {drafts.map((d) => (
        <DraftCard key={d.id} check={d} busy={busy} onConfirm={(units) => confirm(d, units)} onDiscard={() => discard(d)} />
      ))}

      {/* история замеров: новыми сверху; corrected — прежние значения, заменённые правкой */}
      {hist.data && hist.data.items.length > 0 && (
        <div className="space-y-2">
          <p className="px-1 text-sm font-semibold text-muted-foreground">История замеров</p>
          <ul className="space-y-2">
            {hist.data.items.slice(0, 12).map((h) => (
              <li key={h.id} className={cn("flex items-center gap-3 rounded-2xl px-4 py-3", h.status === "corrected" ? "bg-muted/30" : "bg-muted/50")}>
                <div className="min-w-0 flex-1">
                  <p className="text-[15px] font-semibold tabular">
                    {h.total ?? h.units ?? "?"} шт.
                    {h.growth != null && h.growth !== 0 && <span className="ml-1.5 text-sm font-normal text-muted-foreground">+{h.growth}</span>}
                    {h.uph != null && <span className="ml-1.5 text-sm font-normal text-muted-foreground">· {h.uph} ед/ч</span>}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {h.measured_at?.slice(8, 10)}.{h.measured_at?.slice(5, 7)} {h.measured_at?.slice(11, 16)}
                    {h.point ? ` · ${h.point}` : ""}
                    {h.status === "corrected" ? " · заменён правкой" : h.supersedes_id ? " · правка" : ""}
                    {h.note ? ` · ${h.note}` : ""}
                  </p>
                </div>
                {h.photo_url && <PhotoThumb src={h.photo_url} label="Скриншот замера" className="size-10 rounded-xl" />}
              </li>
            ))}
          </ul>
        </div>
      )}
      {hist.data && hist.data.items.length === 0 && (
        <p className="px-1 text-sm text-muted-foreground">Замеров пока нет — загрузите первый скриншот результата.</p>
      )}
    </div>
  );
}

/** Черновик-карточка: что распознано, кого нашло, расчёт — и подтверждение вручную. */
function DraftCard({ check, busy, onConfirm, onDiscard }: {
  check: WorkCheck;
  busy: string | null;
  onConfirm: (units: number | null) => void;
  onDiscard: () => void;
}) {
  const [units, setUnits] = useState<string>(check.units != null ? String(check.units) : "");
  const value = units.trim() === "" ? null : Number(units);
  return (
    <div className="row-in space-y-2.5 rounded-2xl bg-wait-soft p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="text-[15px] font-semibold text-wait">Черновик — ждёт подтверждения</p>
          <p className="mt-0.5 text-sm text-muted-foreground">
            Распознано: {check.ocr_name ?? "имя не найдено"}
            {check.units != null ? `, ${check.units} шт.` : ", число не разобрано"}
            {check.hours != null ? ` · ${check.hours} ч · ${check.uph ?? "?"} ед/ч` : ""}
          </p>
        </div>
        <button aria-label="Отбросить черновик" onClick={onDiscard} disabled={busy === `discard-${check.id}`}
                className="press grid size-9 shrink-0 place-items-center rounded-full bg-card/60">
          {busy === `discard-${check.id}` ? <LoaderCircle className="size-4 animate-spin" /> : <X className="size-4" />}
        </button>
      </div>
      {check.reason_texts.length > 0 && (
        <ul className="space-y-0.5 text-sm text-wait">
          {check.reason_texts.map((r) => <li key={r}>· {REASONS[r] ?? r}</li>)}
        </ul>
      )}
      <div className="flex items-center gap-2">
        <Input inputMode="numeric" value={units} onChange={(e) => setUnits(e.target.value.replace(/[^\d]/g, "").slice(0, 6))}
               placeholder="Единицы" aria-label="Единицы замера" className="h-11 w-32 rounded-xl bg-card" />
        <Button size="sm" className="press h-11 flex-1 rounded-xl font-semibold"
                disabled={busy === `confirm-${check.id}` || (value == null && check.user_id == null)}
                onClick={() => onConfirm(value)}>
          {busy === `confirm-${check.id}` ? <LoaderCircle className="animate-spin" /> : null} Подтвердить
        </Button>
      </div>
    </div>
  );
}
