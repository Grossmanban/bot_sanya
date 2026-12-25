"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Ban, Camera, CircleCheck, HandCoins, KeyRound, LoaderCircle, PackageOpen, Pause, Pencil, Play, Plus, Search,
  Trash2, UserPlus, X,
} from "lucide-react";
import dynamic from "next/dynamic";
import { toast } from "sonner";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { api, type User } from "@/lib/api";
import {
  subs, type PriceKind, type RefundMode, type SubscriptionCard, type SubscriptionInput,
  type SubscriptionStatus, type SubMember, type SubPeriod,
} from "@/lib/subscriptions-api";
import { plural, rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { compressImage } from "@/lib/image";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import {
  Back, Card, daysText, digits, Empty, FIELD, FIELD_AREA, FilterStrip, group, Line, Loading, MemberChip, PeriodChip,
  periodNote, SubChip, SubImage, toTop, when,
} from "@/components/subscriptions/sub-ui";

/** «Подписки» (11.12, ТЗ §14, группа «Деньги», право `finance` — только владелец): the list with search and
 * filters, the card with the terms, the members and their periods, the editor. A change of terms makes a new
 * version on the server — it works only for the future periods, and the screen says so. Lazy chunk: the staff
 * panel downloads it when the section is first opened. */

const STATUS_FILTERS = [
  { id: "all", label: "Все" },
  { id: "active", label: "Активные" },
  { id: "paused", label: "На паузе" },
  { id: "closed", label: "Закрытые" },
] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number]["id"];

/** The terms fields: changing any of them lifts the conditions version (the future periods only). */
const TERM_KEYS: (keyof SubscriptionInput)[] = ["price", "period_days", "pay_payout", "pay_manual", "payment_note",
  "grace_minutes", "grace_days", "refund_days", "refund_mode", "delivery",
  "price_kind", "price_units", "market_price"]; // 25.12 (ТЗ «Пешеходы» №11): цена магазина снимается версией тоже

/** One text field with its name above. */
function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="block space-y-1.5">
      <span className="text-sm font-semibold">{label}</span>
      {children}
      {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
}

function SwitchRow({ label, note, checked, onChange, disabled }: {
  label: string; note: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean;
}) {
  return (
    <label className={cn("flex cursor-pointer items-center gap-4 rounded-2xl bg-muted/50 p-3", disabled && "opacity-60")}>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-semibold">{label}</span>
        <span className="mt-0.5 block text-xs text-muted-foreground">{note}</span>
      </span>
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} />
    </label>
  );
}

/** A confirmation with a reason (it goes to the audit). */
function ReasonDialog({ open, title, text, action, destructive = true, onClose, onConfirm }: {
  open: boolean; title: string; text: string; action: string; destructive?: boolean; onClose: () => void;
  onConfirm: (reason: string, key: string) => Promise<unknown>;
}) {
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const shut = () => { setReason(""); onClose(); };
  return (
    <AlertDialog open={open} onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">{title}</AlertDialogTitle>
          <AlertDialogDescription className="text-left">{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))}
                  placeholder="Причина (обязательно)" className={FIELD_AREA} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction variant={destructive ? "destructive" : "default"} className="rounded-xl"
                             disabled={!!busy || !reason.trim()}
                             onClick={async (e) => {
                               e.preventDefault();
                               try {
                                 if (await run("reason", (k) => onConfirm(reason.trim(), k))) shut();
                               } catch { /* toast shown */ }
                             }}>
            {busy === "reason" && <LoaderCircle className="animate-spin" />} {action}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** «Оплата получена» for a manual period: the only thing the server counts as a manual payment. */
function ConfirmDialog({ period, member, onClose, onDone }: {
  period: SubPeriod; member: SubMember; onClose: () => void; onDone: () => Promise<void>;
}) {
  const { busy, run } = useAction();
  const windowLive = !!period.grace_until && new Date(period.grace_until) > new Date();
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <AlertDialogContent className="rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Оплата получена?</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            {member.name} · период №{period.n} ({when(period.starts_at)} – {when(period.ends_at)}), {rub(period.price)}.
            Подтверждение — то, что деньги пришли вручную: система банк не проверяет.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <p className="text-sm text-muted-foreground">
          Период станет оплаченным. {windowLive
            ? "Подтверждение внутри льготного окна — начало периода сохранится, срок не сдвинется."
            : "Льготное окно кончилось (или его не было) — период начнётся с этого момента, срок сдвинется."}
        </p>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("confirm", (k) => subs.confirmPayment(period.id, k), "Оплата подтверждена")) {
                                    onClose();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "confirm" && <LoaderCircle className="animate-spin" />} Оплата получена
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** A refund without cancelling: not more than paid minus refunded, the comment is required. */
function RefundDialog({ period, member, onClose, onDone }: {
  period: SubPeriod; member: SubMember | null; onClose: () => void; onDone: () => Promise<void>;
}) {
  const [amount, setAmount] = useState(String(Math.max(0, period.paid - period.refunded)));
  const [reason, setReason] = useState("");
  const { busy, run } = useAction();
  const sum = Number(amount);
  const max = Math.max(0, period.paid - period.refunded);
  const shut = () => { setAmount(""); setReason(""); onClose(); };
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Вернуть часть оплаты</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Период №{period.n}{member?.name ? ` · ${member.name}` : ""}: оплачено {rub(period.paid)},
            возвращено раньше {rub(period.refunded)}. Отказ и закрытие подписки не нужны — только возврат.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <label className="block space-y-1.5">
          <span className="text-sm font-semibold">Сумма</span>
          <span className="relative block">
            <input inputMode="numeric" autoFocus value={group(amount)} onChange={(e) => setAmount(digits(e.target.value))}
                   className={cn(FIELD, "pr-10 text-right tabular")} />
            <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
          </span>
          <span className="block text-xs text-muted-foreground">Не больше {rub(max)}</span>
        </label>
        <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))}
                  placeholder="Комментарий (обязательно)" className={FIELD_AREA} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction className="rounded-xl" disabled={!!busy || sum < 1 || sum > max || !reason.trim()}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("refund", (k) => subs.refundPeriod(period.id, sum, reason.trim(), k),
                                    `Возвращено ${rub(sum)} — вернутся в следующей выплате`)) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "refund" && <LoaderCircle className="animate-spin" />} Вернуть {sum >= 1 ? rub(sum) : ""}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** To switch a connection off: a reason and whether the paid part returns (by the period's own terms). */
function DisconnectDialog({ member, onClose, onDone }: {
  member: SubMember; onClose: () => void; onDone: () => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [refund, setRefund] = useState(true);
  const { busy, run } = useAction();
  const shut = () => { setReason(""); setRefund(true); onClose(); };
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o && !busy) shut(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Отключить {member.name}?</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Текущий период отменится: услуга выключится сразу. Деньги за период — по его условиям
            (возврат в первые дни отказа, дальше — как записано в условиях версии этого периода).
          </AlertDialogDescription>
        </AlertDialogHeader>
        <textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 300))}
                  placeholder="Причина (обязательно)" className={FIELD_AREA} />
        <SwitchRow label="Вернуть оплаченное" note="Возврат по условиям версии периода — бонусом в следующей выплате."
                   checked={refund} onChange={setRefund} />
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={shut}>Отмена</AlertDialogCancel>
          <AlertDialogAction variant="destructive" className="rounded-xl" disabled={!!busy || !reason.trim()}
                              onClick={async (e) => {
                                e.preventDefault();
                                try {
                                  if (await run("disconnect", (k) => subs.disconnect(member.id, reason.trim(), refund, k),
                                    "Человек отключён")) {
                                    shut();
                                    await onDone();
                                  }
                                } catch { /* toast shown */ }
                              }}>
            {busy === "disconnect" && <LoaderCircle className="animate-spin" />} Отключить
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

/** The person picker for an invitation (the same list as «Команда»). */
function InviteDialog({ onPick, onClose }: { onPick: (u: User) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const team = useLoad(() => api.admin.team(), []);
  const needle = q.trim().toLowerCase();
  const found = useMemo(() => (team.data?.items ?? [])
    .filter((u) => u.status === "approved" && u.account_state === "active" && !u.hidden
                    && ((u.name ?? "").toLowerCase().includes(needle) || (u.username ?? "").toLowerCase().includes(needle)))
    .slice(0, 12), [team.data, needle]);
  return (
    <AlertDialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
        <AlertDialogHeader>
          <AlertDialogTitle className="font-display">Пригласить человека</AlertDialogTitle>
          <AlertDialogDescription className="text-left">
            Приглашение уходит в бот. Обязательства нет, пока человек не согласится сам.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <input className={FIELD} placeholder="Имя или @username" value={q} onChange={(e) => setQ(e.target.value)} autoFocus />
        <ul className="divide-y">
          {found.map((u) => (
            <li key={u.id}>
              <button className="flex w-full items-center justify-between px-1 py-2.5 text-left hover:bg-muted/60"
                      onClick={() => { tapHaptic(); onPick(u); }}>
                <span className="font-medium">{u.name}</span>
                <span className="text-sm text-muted-foreground">{u.username ? `@${u.username}` : ""}</span>
              </button>
            </li>
          ))}
          {team.data && found.length === 0 && <li className="px-1 py-2.5 text-sm text-muted-foreground">Никого не нашли</li>}
        </ul>
        <AlertDialogFooter>
          <AlertDialogCancel className="rounded-xl" onClick={onClose}>Отмена</AlertDialogCancel>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

const GRACE_CHOICES = [
  { id: "off", label: "Выключено" }, { id: "15", label: "15 минут" }, { id: "30", label: "30 минут" },
  { id: "60", label: "1 час" }, { id: "180", label: "3 часа" }, { id: "1440", label: "24 часа" },
  { id: "custom", label: "Своё…" },
] as const;

/** The creation and the free edit. The term fields changed — a new version «для будущих периодов», the screen says so. */
function SubForm({ card, productsEnabled, onClose, onSaved }: {
  card: SubscriptionCard | null; productsEnabled: boolean; onClose: () => void; onSaved: (id: number) => Promise<void>;
}) {
  const t = card?.terms;
  const [title, setTitle] = useState(card?.title ?? "");
  const [description, setDescription] = useState(card?.description ?? "");
  const [price, setPrice] = useState(t ? String(t.price) : "");
  const [days, setDays] = useState(t ? String(t.period_days) : "30");
  const [payPayout, setPayPayout] = useState(t ? !!t.pay_payout : true);
  const [payManual, setPayManual] = useState(t ? !!t.pay_manual : false);
  const [note, setNote] = useState(t?.payment_note ?? "");
  const [graceKind, setGraceKind] = useState(() => {
    if (!t) return "60";
    if (t.grace_minutes == null) return "off";
    return GRACE_CHOICES.some((c) => c.id !== "custom" && Number(c.id) === t.grace_minutes)
      ? String(t.grace_minutes) : "custom";
  });
  const [graceMinutes, setGraceMinutes] = useState(t?.grace_minutes != null ? String(t.grace_minutes) : "60");
  const [graceDays, setGraceDays] = useState(t ? String(t.grace_days) : "3");
  const [refundDays, setRefundDays] = useState(t ? String(t.refund_days) : "0");
  const [refundMode, setRefundMode] = useState<RefundMode>(t?.refund_mode ?? "full");
  const [delivery, setDelivery] = useState<"auto" | "manual">(t?.delivery ?? "auto");
  // 25.12 (ТЗ «Пешеходы» №11): магазин — вид цены, фикс в единицах, рыночная цена, показывать сотрудникам
  const [priceKind, setPriceKind] = useState<PriceKind>(card?.price_kind ?? "rub");
  const [priceUnits, setPriceUnits] = useState(card?.price_units != null ? String(card.price_units) : "");
  const [marketPrice, setMarketPrice] = useState(card?.market_price != null ? String(card.market_price) : "");
  const [inShop, setInShop] = useState(card ? !!card.shop : false);
  const [selfSubscribe, setSelfSubscribe] = useState(card ? !!card.self_subscribe : true);
  const [autoRenew, setAutoRenew] = useState(card ? !!card.auto_renew : true);
  const [limit, setLimit] = useState(card?.limit != null ? String(card.limit) : "");
  const [product, setProduct] = useState<"none" | "alice" | "plus">(card?.product ?? "none");
  const [percent, setPercent] = useState(card ? String(card.fund_percent) : "");
  const [networkId, setNetworkId] = useState<string>(card?.network_id ? String(card.network_id) : "");
  const [audience, setAudience] = useState<number[]>(card?.audience ?? []);
  const [cover, setCover] = useState<string | null>(card?.media[0] ?? null);
  const [coverBusy, setCoverBusy] = useState(false);
  const { busy, run } = useAction();
  const networks = useLoad(() => api.admin.networks(), []);
  const team = useLoad(() => api.admin.team(), []);
  const priceNum = Number(price);
  const daysNum = Number(days);
  const graceValue = graceKind === "off" ? null : graceKind === "custom" ? Number(graceMinutes) : Number(graceKind);
  const percentNum = percent === "" ? null : Number(percent);
  const limitNum = limit === "" ? null : Number(limit);
  // 25.12 (№11): фикс в единицах обязателен для 'units'; для рублёвых позиций поле пустое
  const unitsNum = priceKind === "units" ? Number(priceUnits || 0) : null;
  const marketNum = marketPrice === "" ? null : Number(marketPrice);
  const ready = title.trim() && priceNum >= 1 && daysNum >= 1 && daysNum <= 365 && (payPayout || payManual)
    && (!payManual || note.trim()) && (percentNum == null || (percentNum >= 0 && percentNum <= 100))
    && (graceValue == null || graceValue >= 1)
    && (priceKind !== "units" || (unitsNum != null && unitsNum >= 1));

  // what changed against the stored subscription — the term fields lift the version
  const changes: Partial<SubscriptionInput> = {};
  if (!card) {
    changes.title = title.trim();
    changes.description = description.trim() || null;
    changes.price = priceNum;
    changes.period_days = daysNum;
    changes.pay_payout = payPayout;
    changes.pay_manual = payManual;
    changes.payment_note = payManual ? note.trim() : null;
    changes.grace_minutes = graceValue;
    changes.grace_days = Number(graceDays) || 0;
    changes.refund_days = Number(refundDays) || 0;
    changes.refund_mode = refundMode;
    changes.delivery = delivery;
    changes.self_subscribe = selfSubscribe;
    changes.auto_renew = autoRenew;
    changes.limit = limitNum;
    changes.product = product === "none" ? null : product;
    if (percentNum != null) changes.fund_percent = percentNum;
    changes.network_id = networkId ? Number(networkId) : null;
    changes.audience = audience;
    changes.price_kind = priceKind; // 25.12 (№11): магазин
    changes.price_units = priceKind === "units" ? unitsNum : null;
    changes.market_price = marketNum;
    changes.shop = inShop;
    if (cover) { changes.cover_file_id = cover; changes.cover_kind = "photo"; }
  } else {
    if (title.trim() !== card.title) changes.title = title.trim();
    if ((description.trim() || null) !== card.description) changes.description = description.trim() || null;
    if (priceNum !== t!.price) changes.price = priceNum;
    if (daysNum !== t!.period_days) changes.period_days = daysNum;
    if (payPayout !== !!t!.pay_payout) changes.pay_payout = payPayout;
    if (payManual !== !!t!.pay_manual) changes.pay_manual = payManual;
    if ((payManual ? note.trim() : null) !== t!.payment_note) changes.payment_note = payManual ? note.trim() : null;
    if (graceValue !== t!.grace_minutes) changes.grace_minutes = graceValue;
    if ((Number(graceDays) || 0) !== t!.grace_days) changes.grace_days = Number(graceDays) || 0;
    if ((Number(refundDays) || 0) !== t!.refund_days) changes.refund_days = Number(refundDays) || 0;
    if (refundMode !== t!.refund_mode) changes.refund_mode = refundMode;
    if (delivery !== t!.delivery) changes.delivery = delivery;
    if (selfSubscribe !== !!card.self_subscribe) changes.self_subscribe = selfSubscribe;
    if (autoRenew !== !!card.auto_renew) changes.auto_renew = autoRenew;
    if (limitNum !== card.limit) changes.limit = limitNum;
    if ((product === "none" ? null : product) !== card.product) changes.product = product === "none" ? null : product;
    if (percentNum != null && percentNum !== card.fund_percent) changes.fund_percent = percentNum;
    if ((networkId ? Number(networkId) : null) !== card.network_id) changes.network_id = networkId ? Number(networkId) : null;
    if (JSON.stringify(audience) !== JSON.stringify(card.audience)) changes.audience = audience;
    // 25.12 (№11): цена магазина — вид цены, фикс и рынок поднимают версию, «в магазине» — нет
    if (priceKind !== (card.price_kind ?? "rub")) changes.price_kind = priceKind;
    const storedUnits = priceKind === "units" ? unitsNum : null;
    if (storedUnits !== (card.price_units ?? null)) changes.price_units = storedUnits;
    if (marketNum !== (card.market_price ?? null)) changes.market_price = marketNum;
    if (inShop !== !!card.shop) changes.shop = inShop;
  }
  const termsChanged = card != null && TERM_KEYS.some((k) => k in changes);
  const nothing = card != null && Object.keys(changes).length === 0;

  const pickCover = async (file: File | undefined) => {
    if (!file) return;
    setCoverBusy(true);
    try {
      const blob = await compressImage(file);
      const made = await api.admin.uploadMedia(blob);
      setCover(made.file_id);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Картинка не загрузилась");
    } finally {
      setCoverBusy(false);
    }
  };

  const save = async () => {
    const made = card
      ? await run("save", (k) => subs.patch(card.id, changes, k), "Сохранено")
      : await run("save", (k) => subs.create({ ...changes, title: title.trim() }, k), "Подписка создана");
    if (made) {
      await onSaved(made.id);
      onClose();
    }
  };

  return (
    <div className="space-y-4">
      <Back onBack={onClose} label={card ? "К подписке" : "К списку"} />
      <Card title={card ? `Редактирование · версия условий ${card.version}` : "Новая подписка"}>
        <div className="space-y-4">
          <Field label="Название">
            <input className={FIELD} value={title} maxLength={120} onChange={(e) => setTitle(e.target.value)}
                   placeholder="Например, Яндекс Плюс" />
          </Field>
          <Field label="Описание" hint="Что входит в услугу — человек увидит это до подключения.">
            <textarea rows={3} className={FIELD_AREA} value={description} onChange={(e) => setDescription(e.target.value.slice(0, 2000))}
                      placeholder="Что входит, как работает" />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Цена за период">
              <span className="relative block">
                <input inputMode="numeric" value={group(price)} onChange={(e) => setPrice(digits(e.target.value))}
                       className={cn(FIELD, "pr-10 text-right tabular")} placeholder="500" />
                <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">₽</span>
              </span>
            </Field>
            <Field label="Период, дней" hint="От 1 до 365">
              <input inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value.replace(/\D/g, "").slice(0, 3))}
                     className={cn(FIELD, "text-right tabular")} placeholder="30" />
            </Field>
          </div>
          {/* 25.12 (ТЗ «Пешеходы» №11): внутренний магазин — цена в рабочих единицах по виду цены */}
          <Field label="Цена для магазина"
                 hint="«По ставке» — единицы считаются из рублёвой цены по личной ставке каждого (0,5 — вверх); «В единицах» — фиксированная цена.">
            <select className={FIELD} value={priceKind} onChange={(e) => setPriceKind(e.target.value as PriceKind)}>
              <option value="rub">За рубли (обычная подписка)</option>
              <option value="dynamic">В единицах — по ставке сотрудника</option>
              <option value="units">В единицах — фиксированная цена</option>
            </select>
          </Field>
          {priceKind === "units" && (
            <Field label="Цена в единицах" hint="Сколько рабочих единиц списывается за период.">
              <span className="relative block">
                <input inputMode="numeric" value={priceUnits} onChange={(e) => setPriceUnits(e.target.value.replace(/\D/g, "").slice(0, 7))}
                       className={cn(FIELD, "pr-10 text-right tabular")} placeholder="24" />
                <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">ед.</span>
              </span>
            </Field>
          )}
          {priceKind !== "rub" && (
            <>
              <Field label="Рыночная цена, ₽" hint="Для показа экономии сотруднику. Пусто — не показывать.">
                <input inputMode="numeric" value={marketPrice} onChange={(e) => setMarketPrice(e.target.value.replace(/\D/g, "").slice(0, 7))}
                       className={cn(FIELD, "text-right tabular")} placeholder="3800" />
              </Field>
              <SwitchRow label="Показывать сотрудникам в магазине"
                         note="Позиция появится в разделе «Магазин» приложения — покупать её будут за рабочие единицы."
                         checked={inShop} onChange={setInShop} />
            </>
          )}
          {priceKind === "rub" && (
          <div className="space-y-2">
            <span className="text-sm font-semibold">Способ оплаты</span>
            <div className="grid gap-2 min-[380px]:grid-cols-2">
              <button type="button" onClick={() => setPayPayout(!payPayout)}
                      className={cn("press flex items-center gap-2 rounded-2xl p-3 text-left text-sm font-semibold",
                                    payPayout ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
                <CircleCheck className={cn("size-4 shrink-0", !payPayout && "opacity-40")} /> Из выплаты
              </button>
              <button type="button" onClick={() => setPayManual(!payManual)}
                      className={cn("press flex items-center gap-2 rounded-2xl p-3 text-left text-sm font-semibold",
                                    payManual ? "bg-go-soft text-go" : "bg-muted text-muted-foreground")}>
                <CircleCheck className={cn("size-4 shrink-0", !payManual && "opacity-40")} /> Вручную
              </button>
            </div>
            {payManual && (
              <Field label="Как оплатить" hint="Реквизиты или инструкция — человек увидит их в карточке.">
                <textarea rows={2} className={FIELD_AREA} value={note} onChange={(e) => setNote(e.target.value.slice(0, 500))}
                          placeholder="СБП +7 900 …, получатель …" />
              </Field>
            )}
            {!payPayout && !payManual && <p className="text-xs font-semibold text-cancel">Нужен хотя бы один способ оплаты.</p>}
          </div>
          )}
          {priceKind !== "rub" && (
            <p className="rounded-2xl bg-muted/60 px-3 py-2 text-xs text-muted-foreground">
              Позиция магазина платится рабочими единицами: списываются с баланса при покупке и при каждом продлении.
              Рублёвые способы оплаты, возвраты и отчисление в фонд к ней не применяются.
            </p>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label="Льготное окно первой активации" hint="Раз для человека и подписки, при ручной оплате: первый период работает до конца окна.">
              <select className={FIELD} value={graceKind} onChange={(e) => setGraceKind(e.target.value)}>
                {GRACE_CHOICES.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
              </select>
            </Field>
            <Field label="Льготный период при нехватке" hint="Сколько дней услуга работает, пока выплата не покрыла цену. 0 — сразу выключается.">
              <input inputMode="numeric" value={graceDays} onChange={(e) => setGraceDays(e.target.value.replace(/\D/g, "").slice(0, 3))}
                     className={cn(FIELD, "text-right tabular")} placeholder="3" />
            </Field>
          </div>
          {graceKind === "custom" && (
            <Field label="Своё окно, минут">
              <input inputMode="numeric" value={graceMinutes} onChange={(e) => setGraceMinutes(e.target.value.replace(/\D/g, "").slice(0, 5))}
                     className={cn(FIELD, "text-right tabular")} placeholder="60" />
            </Field>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label="Возврат при отказе, дней" hint="Сколько дней от начала периода отказ возвращает деньги. 0 — без возврата.">
              <input inputMode="numeric" value={refundDays} onChange={(e) => setRefundDays(e.target.value.replace(/\D/g, "").slice(0, 3))}
                     className={cn(FIELD, "text-right tabular")} placeholder="0" />
            </Field>
            <Field label="Что возвращается">
              <select className={FIELD} value={refundMode} onChange={(e) => setRefundMode(e.target.value as RefundMode)}>
                <option value="full">Вся сумма</option>
                <option value="prorated">За неиспользованные дни</option>
              </select>
            </Field>
          </div>
          <Field label="Выдача услуги">
            <select className={FIELD} value={delivery} onChange={(e) => setDelivery(e.target.value as "auto" | "manual")}>
              <option value="auto">Сразу после оплаты</option>
              <option value="manual">Уполномоченным (очередь «Выдача подписок»)</option>
            </select>
          </Field>
          <Field label="Лимит подключений" hint="Пусто — без лимита. Приглашённые без ответа тоже занимают место.">
            <input inputMode="numeric" value={limit} onChange={(e) => setLimit(e.target.value.replace(/\D/g, "").slice(0, 5))}
                   className={cn(FIELD, "text-right tabular")} placeholder="Без лимита" />
          </Field>
          <SwitchRow label="Самостоятельное подключение" note="Люди из состава сами видят подписку и подключаются с согласием."
                     checked={selfSubscribe} onChange={setSelfSubscribe} />
          <SwitchRow label="Автопродление по умолчанию" note="Новое подключение продлевается само, пока человек не выключит. Личный тумблер у каждого свой."
                     checked={autoRenew} onChange={setAutoRenew} />
          {productsEnabled && (
            <Field label="Продукт «Работа»" hint="Пока период работает, доступ к продукту открыт сам.">
              <select className={FIELD} value={product} onChange={(e) => setProduct(e.target.value as typeof product)}>
                <option value="none">Без продукта</option>
                <option value="alice">Алиса</option>
                <option value="plus">Яндекс Плюс</option>
              </select>
            </Field>
          )}
          <Field label="Отчисление в фонд, %" hint={`С оплаченного в фонд идёт этот процент. Созданные периоды сохраняют свой процент — смена касается только будущих.${card ? "" : " Пусто — процент источника «Подписки»."}`}>
            <span className="relative block">
              <input inputMode="numeric" value={percent} onChange={(e) => setPercent(e.target.value.replace(/\D/g, "").slice(0, 3))}
                     className={cn(FIELD, "pr-8 text-right tabular")} placeholder="20" />
              <span className="pointer-events-none absolute inset-y-0 right-4 flex items-center text-muted-foreground">%</span>
            </span>
          </Field>
          <Field label="Сеть" hint="Пусто — вся команда.">
            <select className={FIELD} value={networkId} onChange={(e) => setNetworkId(e.target.value)}>
              <option value="">Вся команда</option>
              {(networks.data?.items ?? []).filter((n) => n.status === "active")
                .map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}
            </select>
          </Field>
          {team.data && (
            <div className="space-y-1.5">
              <span className="text-sm font-semibold">Выбранные люди</span>
              <p className="text-xs text-muted-foreground">Пусто — подписку видят все из сети. Иначе — только отмеченные и приглашённые.</p>
              <PeopleChecklistBox people={team.data.items.filter((u) => u.status === "approved" && u.account_state === "active" && !u.hidden)}
                                  value={audience} onChange={setAudience} label="Кому доступна подписка" />
            </div>
          )}
          <Field label="Обложка" hint="Фото из карточки подписки.">
            <div className="flex items-center gap-3">
              {cover ? <SubImage url={cover} label="Обложка" className="size-16 shrink-0" /> : null}
              <label className="press flex h-11 flex-1 cursor-pointer items-center justify-center gap-2 rounded-2xl bg-muted text-sm font-semibold text-muted-foreground">
                {coverBusy ? <LoaderCircle className="size-4 animate-spin" /> : <Camera className="size-4" />}
                {cover ? "Заменить" : "Загрузить фото"}
                <input type="file" accept="image/*" className="hidden" onChange={(e) => { void pickCover(e.target.files?.[0]); e.target.value = ""; }} />
              </label>
              {cover && (
                <button type="button" aria-label="Убрать обложку" className="press grid size-11 place-items-center rounded-2xl bg-muted text-muted-foreground"
                        onClick={() => setCover(null)}>
                  <Trash2 className="size-4" />
                </button>
              )}
            </div>
          </Field>
        </div>
      </Card>
      {termsChanged && (
        <p className="rounded-3xl bg-wait-soft p-4 text-sm text-wait">
          Изменение условий создаст новую версию — она подействует только на будущие периоды. Текущие периоды
          останутся на своих цене и условиях, у каждого — свой замороженный процент.
        </p>
      )}
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !ready || nothing}
              onClick={() => { save().catch(() => undefined); }}>
        {busy === "save" && <LoaderCircle className="animate-spin" />}
        {card ? "Сохранить" : "Создать подписку"}
      </Button>
      {card && termsChanged && (
        <p className="px-2 text-xs text-muted-foreground">Сохранение поднимет версию условий — история останется в карточке.</p>
      )}
    </div>
  );
}

// PeopleChecklist is small and shared; a thin wrapper keeps this chunk from pulling the whole events screen.
const PeopleChecklistBox = dynamic(() => import("@/components/people-checklist").then((m) => m.PeopleChecklist), {
  loading: () => <div className="h-24 animate-pulse rounded-2xl bg-muted/50" />,
});

/** One member with its current period and the actions. */
function MemberRow({ m, onChanged, onConfirm, onRefund, onDisconnect, onActivate }: {
  m: SubMember; onChanged: () => Promise<void>;
  onConfirm: (p: SubPeriod, m: SubMember) => void;
  onRefund: (p: SubPeriod, m: SubMember) => void;
  onDisconnect: (m: SubMember) => void;
  onActivate: (p: SubPeriod) => void;
}) {
  const { busy, run } = useAction();
  const p = m.period;
  const refundable = p ? Math.max(0, p.paid - p.refunded) > 0 : false;
  const confirmable = p && p.pay_method === "manual" && (p.status === "awaiting_payment" || p.status === "unpaid");
  const activatable = p && p.status === "awaiting_activation";
  return (
    <li className="py-3">
      <div className="flex items-start gap-3">
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-2">
            <span className="truncate font-medium">{m.name ?? `Человек №${m.user_id}`}</span>
            <MemberChip status={m.display_status} />
          </span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            {p ? periodNote({ status: p.status, pay_method: p.pay_method, ends_at: p.ends_at, grace_until: p.grace_until }) : "Периода ещё нет."}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span className="block text-sm font-semibold tabular">{p ? (m.pay_method === "units" ? `${p.units_price ?? "—"} ед.` : rub(p.price)) : "—"}</span>
          <span className="block text-xs text-muted-foreground">{m.pay_method === "payout" ? "из выплаты" : m.pay_method === "units" ? "за единицы" : "вручную"}</span>
        </span>
      </div>
      {p && (
        <div className="mt-2 rounded-2xl bg-muted/50 px-3 py-2.5 text-sm">
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Период №{p.n} · {when(p.starts_at)} – {when(p.ends_at)}</span>
            <PeriodChip status={p.status} />
          </div>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-muted-foreground">
            <span>Оплачено <b className="tabular text-foreground">{rub(p.paid)}</b></span>
            {p.left > 0 && p.status !== "cancelled" && <span>Осталось <b className="tabular text-wait">{rub(p.left)}</b></span>}
            {p.refunded > 0 && <span>Возвращено <b className="tabular text-foreground">{rub(p.refunded)}</b></span>}
            <span>Процент периода: <b className="tabular text-foreground">{p.fund_percent ?? "—"} %</b></span>
          </div>
          {p.grace_until && (p.status === "awaiting_payment" || p.status === "unpaid") && (
            <p className="mt-1 text-xs text-muted-foreground">Льготный срок: до {when(p.grace_until, true)}</p>
          )}
          {p.claimed_paid_at && !p.paid_at && (
            <p className="mt-1 text-xs font-semibold text-wait">
              Человек сообщил об оплате {when(p.claimed_paid_at, true)} — сверитесь и подтвердите.
            </p>
          )}
          {p.activated_at && (
            <p className="mt-1 text-xs text-muted-foreground">Услуга выдана {when(p.activated_at, true)}</p>
          )}
          {p.close_reason && <p className="mt-1 text-xs text-muted-foreground">{p.close_reason}</p>}
        </div>
      )}
      {(confirmable || activatable || refundable || m.status === "active") && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {confirmable && (
            <Button size="sm" className="press h-9 rounded-lg" disabled={!!busy}
                    onClick={() => onConfirm(p!, m)}>
              <HandCoins /> Оплата получена
            </Button>
          )}
          {activatable && (
            <Button size="sm" className="press h-9 rounded-lg" onClick={() => onActivate(p!)}>
              <KeyRound /> Подтвердить выдачу
            </Button>
          )}
          {refundable && (
            <Button size="sm" variant="secondary" className="press h-9 rounded-lg" onClick={() => onRefund(p!, m)}>
              Вернуть
            </Button>
          )}
          {m.status === "active" && (
            <>
              {!m.paused ? (
                <Button size="sm" variant="ghost" className="press h-9 rounded-lg text-muted-foreground" disabled={!!busy}
                        onClick={async () => {
                          try { await run("pause", (k) => subs.memberPause(m.id, null, k), "Подключение приостановлено"); await onChanged(); } catch { /* toast shown */ }
                        }}>
                  <Pause /> Приостановить
                </Button>
              ) : (
                <Button size="sm" variant="ghost" className="press h-9 rounded-lg text-muted-foreground" disabled={!!busy}
                        onClick={async () => {
                          try { await run("resume", (k) => subs.memberResume(m.id, k), "Подключение возобновлено"); await onChanged(); } catch { /* toast shown */ }
                        }}>
                  <Play /> Возобновить
                </Button>
              )}
              <Button size="sm" variant="ghost" className="press h-9 rounded-lg text-cancel hover:bg-cancel-soft hover:text-cancel"
                      onClick={() => onDisconnect(m)}>
                <Ban /> Отключить
              </Button>
            </>
          )}
        </div>
      )}
    </li>
  );
}

/** The whole subscription: the hero, the terms, the members and their periods, the media, the versions, the history. */
function SubView({ id, productsEnabled, onBack, onChanged }: {
  id: number; productsEnabled: boolean; onBack: () => void; onChanged: () => Promise<void>;
}) {
  const { data, reload } = useLoad(() => subs.card(id), [id]);
  const [editing, setEditing] = useState(false);
  const [inviting, setInviting] = useState(false);
  const [closing, setClosing] = useState(false);
  const [confirming, setConfirming] = useState<{ p: SubPeriod; m: SubMember } | null>(null);
  const [refunding, setRefunding] = useState<{ p: SubPeriod; m: SubMember | null } | null>(null);
  const [disconnecting, setDisconnecting] = useState<SubMember | null>(null);
  const [activating, setActivating] = useState<SubPeriod | null>(null);
  const [photoBusy, setPhotoBusy] = useState(false);
  const { busy, run } = useAction();
  const done = async () => { await reload(); await onChanged(); };
  if (editing && data) return <SubForm card={data} productsEnabled={productsEnabled} onClose={() => setEditing(false)} onSaved={done} />;
  if (!data) return <Loading />;
  const s = data;
  const t = data.terms;
  const open = s.status !== "closed";
  const photos = s.media.slice(s.cover_kind ? 1 : 0);
  const coverUrl = s.cover_kind ? s.media[0] : null;

  const addPhoto = async (file: File | undefined) => {
    if (!file) return;
    setPhotoBusy(true);
    try {
      const blob = await compressImage(file);
      await run("photo", (k) => subs.addPhoto(s.id, blob, k), "Фото добавлено");
      await done();
    } catch { /* toast shown */ } finally {
      setPhotoBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <Back onBack={onBack} label="К списку" />
      <section className="overflow-hidden rounded-3xl bg-hero text-hero-foreground shadow-lift-strong md:p-6">
        {coverUrl && <SubImage url={coverUrl} label="Обложка" className="mb-4 h-40 w-full rounded-2xl" />}
        <div className="p-5 md:p-0">
          <div className="flex flex-wrap items-center gap-2">
            <SubChip status={s.status} className="bg-white/15 text-white" />
            {s.product && <span className="rounded-full bg-white/15 px-2 py-0.5 text-[11px] font-semibold text-white">{s.product === "alice" ? "Алиса" : "Яндекс Плюс"}</span>}
            {s.price_kind !== "rub" && <span className="rounded-full bg-white/15 px-2 py-0.5 text-[11px] font-semibold text-white">Магазин: {s.price_kind === "units" ? `${s.price_units} ед. фикс` : "по ставке"}</span>}
          </div>
          <h2 className="mt-1 font-display text-2xl font-semibold">{s.title}</h2>
          <p className="mt-1 font-display text-3xl font-semibold tabular">{rub(t.price)} <span className="text-lg font-normal text-hero-muted">/ {daysText(t.period_days)}</span></p>
          <p className="mt-1 text-sm text-hero-muted">
            Версия условий {s.version} · обновлено {when(s.updated_at)}
          </p>
          {s.description && <p className="mt-2 whitespace-pre-wrap text-sm text-hero-muted">{s.description}</p>}
          {s.status === "closed" && (
            <p className="mt-2 text-sm text-hero-muted">Закрыта {when(s.closed_at, true)}{s.close_reason ? ` — ${s.close_reason}` : ""}.</p>
          )}
          <div className="mt-4 grid grid-cols-2 gap-2 text-sm">
            <span className="rounded-2xl bg-white/10 px-3 py-2">
              Подключено <b className="tabular">{s.stats.members}</b>{s.limit ? ` из ${s.limit}` : ""}
            </span>
            <span className="rounded-2xl bg-white/10 px-3 py-2">
              Работают <b className="tabular">{s.stats.working}</b>
            </span>
            <span className="rounded-2xl bg-white/10 px-3 py-2">
              Ждут оплаты <b className="tabular">{s.stats.awaiting_payment}</b>
            </span>
            <span className="rounded-2xl bg-white/10 px-3 py-2">
              Ждут выдачи <b className="tabular">{s.stats.awaiting_activation}</b>
            </span>
            <span className="col-span-2 rounded-2xl bg-white/10 px-3 py-2">
              Оплачено <b className="tabular">{rub(s.stats.paid_total)}</b> · ожидается <b className="tabular">{rub(s.stats.expected)}</b>
            </span>
          </div>
          {open && (
            <div className="mt-4 flex flex-wrap gap-2">
              <Button className="press h-11 rounded-xl bg-white px-4 text-[15px] font-semibold text-hero hover:bg-white/90"
                      onClick={() => { tapHaptic(); setEditing(true); }}>
                <Pencil /> Редактировать
              </Button>
              {s.status === "active" ? (
                <Button variant="ghost" className="press h-11 rounded-xl px-4 text-[15px] text-hero-foreground hover:bg-white/10"
                        disabled={!!busy}
                        onClick={async () => {
                          try { await run("pause", (k) => subs.pause(s.id, k), "Пауза: новых подключений и продлений нет"); await done(); } catch { /* toast shown */ }
                        }}>
                  <Pause /> Пауза
                </Button>
              ) : s.status === "paused" && (
                <Button variant="ghost" className="press h-11 rounded-xl px-4 text-[15px] text-hero-foreground hover:bg-white/10"
                        disabled={!!busy}
                        onClick={async () => {
                          try { await run("resume", (k) => subs.resume(s.id, k), "Подписка возобновлена"); await done(); } catch { /* toast shown */ }
                        }}>
                  <Play /> Возобновить
                </Button>
              )}
              <Button variant="ghost" className="press h-11 rounded-xl px-4 text-[15px] text-hero-foreground hover:bg-white/10 hover:text-cancel"
                      onClick={() => { tapHaptic(); setClosing(true); }}>
                <Ban /> Закрыть
              </Button>
            </div>
          )}
        </div>
      </section>

      <Card title="Условия" aside={<span className="text-xs text-muted-foreground">версия {s.version}</span>}>
        <div className="space-y-0.5">
          <Line label="Цена за период" strong>{rub(t.price)} / {daysText(t.period_days)}</Line>
          <Line label="Оплата">
            {[t.pay_payout ? "удержание из выплаты" : null, t.pay_manual ? `вручную${t.payment_note ? `: ${t.payment_note}` : ""}` : null]
              .filter(Boolean).join(" или ") || "—"}
          </Line>
          <Line label="Продление">{s.auto_renew ? "автопродление, пока человек не выключил" : "не продлевается"}</Line>
          <Line label="Самостоятельное подключение">{s.self_subscribe ? "да, из состава" : "только по приглашению"}</Line>
          <Line label="Льготное окно первой активации">{t.grace_minutes ? `${t.grace_minutes} мин` : "выключено"}</Line>
          <Line label="Льготный период при нехватке">{daysText(t.grace_days)}</Line>
          <Line label="Возврат при отказе">{t.refund_days ? `${daysText(t.refund_days)} — ${t.refund_mode === "full" ? "вся сумма" : "за неиспользованные дни"}` : "без возврата"}</Line>
          <Line label="Выдача услуги">{t.delivery === "auto" ? "сразу после оплаты" : "после подтверждения уполномоченным"}</Line>
          <Line label="Отчисление в фонд" strong>{s.fund_percent} %</Line>
          <Line label="Место в фонде">источник «Подписки» · процент периода заморожен при создании</Line>
        </div>
        <p className="mt-3 rounded-2xl bg-muted/60 px-3 py-2 text-xs text-muted-foreground">
          Смена цены, периода, оплаты, окон и возврата создаёт новую версию — для будущих периодов. Текущие
          периоды остаются на своих условиях; процент периода тоже заморожен.
        </p>
      </Card>

      {open && (
        <Button variant="outline" className="press h-11 w-full rounded-2xl" onClick={() => { tapHaptic(); setInviting(true); }}>
          <UserPlus /> Пригласить человека
        </Button>
      )}

      <Card title={`Подключения · ${s.members.length}`} flush>
        {s.members.length === 0 ? (
          <p className="px-5 pb-5 text-sm text-muted-foreground md:px-6">Пока никого. Пригласите человека или включите самостоятельное подключение.</p>
        ) : (
          <ul className="divide-y border-t border-border/60 px-5 md:px-6">
            {s.members.map((m) => (
              <MemberRow key={m.id} m={m} onChanged={done}
                         onConfirm={(p, m) => setConfirming({ p, m })}
                         onRefund={(p, m) => setRefunding({ p, m })}
                         onDisconnect={setDisconnecting}
                         onActivate={setActivating} />
            ))}
          </ul>
        )}
      </Card>

      <Card title={`Фотографии · ${photos.length}`} flush={photos.length === 0}>
        {photos.length === 0 && !open ? (
          <p className="px-5 pb-5 text-sm text-muted-foreground md:px-6">Фотографий нет.</p>
        ) : photos.length === 0 ? (
          <div className="px-5 pb-5 md:px-6">
            <label className="press flex h-11 cursor-pointer items-center justify-center gap-2 rounded-2xl bg-muted text-sm font-semibold text-muted-foreground">
              {photoBusy ? <LoaderCircle className="size-4 animate-spin" /> : <Camera className="size-4" />}
              Добавить фото
              <input type="file" accept="image/*" className="hidden" onChange={(e) => { void addPhoto(e.target.files?.[0]); e.target.value = ""; }} />
            </label>
          </div>
        ) : (
          <div className="px-5 pb-5 md:px-6">
            <div className="grid grid-cols-3 gap-2">
              {photos.map((url, i) => (
                <div key={url} className="relative">
                  <SubImage url={url} label={`Фото ${i + 1}`} className="aspect-square w-full" />
                  {open && (
                    <button aria-label="Удалить фото" disabled={!!busy}
                            className="press absolute -top-1.5 -right-1.5 grid size-7 place-items-center rounded-full bg-cancel text-white shadow-lift"
                            onClick={async () => {
                              try { await run(`photo-${i}`, (k) => subs.removePhoto(s.id, i + 1, k), "Фото удалено"); await done(); } catch { /* toast shown */ }
                            }}>
                      <X className="size-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
            {open && photos.length < 10 && (
              <label className="press mt-2 flex h-11 cursor-pointer items-center justify-center gap-2 rounded-2xl bg-muted text-sm font-semibold text-muted-foreground">
                {photoBusy ? <LoaderCircle className="size-4 animate-spin" /> : <Camera className="size-4" />}
                Добавить фото ({photos.length} из 10)
                <input type="file" accept="image/*" className="hidden" onChange={(e) => { void addPhoto(e.target.files?.[0]); e.target.value = ""; }} />
              </label>
            )}
          </div>
        )}
      </Card>

      <Card title="Версии условий" flush>
        <ul className="divide-y border-t border-border/60">
          {[...s.versions].reverse().map((v) => (
            <li key={v.version} className="flex items-baseline gap-3 px-5 py-2.5 text-sm md:px-6">
              <span className="shrink-0 font-semibold">№{v.version}</span>
              <span className="min-w-0 flex-1 text-muted-foreground">
                {rub(v.terms.price)} / {daysText(v.terms.period_days)} · {v.terms.delivery === "auto" ? "выдача сразу" : "выдача человеком"} · {when(v.created_at)}
              </span>
              {v.version === s.version && <span className="shrink-0 text-xs font-semibold text-go">действует</span>}
            </li>
          ))}
        </ul>
      </Card>

      <Card title="История" flush>
        <ul className="divide-y border-t border-border/60">
          {[...s.history].reverse().map((h) => (
            <li key={h.id} className="flex gap-3 px-5 py-2.5 text-sm md:px-6">
              <span className="shrink-0 text-xs text-muted-foreground tabular">{when(h.created_at, true)}</span>
              <span className="min-w-0">{h.text}</span>
            </li>
          ))}
        </ul>
      </Card>

      {inviting && (
        <InviteDialog onClose={() => setInviting(false)}
                      onPick={async (u) => {
                        setInviting(false);
                        try { await run(`invite-${u.id}`, (k) => subs.invite(s.id, u.id, k), `Приглашение отправлено: ${u.name}`); await done(); } catch { /* toast shown */ }
                      }} />
      )}
      <ReasonDialog open={closing} title="Закрыть подписку?"
                    text="Новые подключения и продления прекратятся, живые периоды отменятся — деньги по их условиям вернутся людям бонусом. Запись останется в истории; закрытая подписка не меняется."
                    action="Закрыть подписку" onClose={() => setClosing(false)}
                    onConfirm={async (reason, k) => { await subs.close(s.id, reason, k); await done(); }} />
      {confirming && <ConfirmDialog period={confirming.p} member={confirming.m} onClose={() => setConfirming(null)} onDone={done} />}
      {refunding && <RefundDialog period={refunding.p} member={refunding.m} onClose={() => setRefunding(null)} onDone={done} />}
      {disconnecting && <DisconnectDialog member={disconnecting} onClose={() => setDisconnecting(null)} onDone={done} />}
      {activating && (
        <AlertDialog open onOpenChange={(o) => { if (!o && !busy) setActivating(null); }}>
          <AlertDialogContent className="rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Подтвердить выдачу услуги?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                Период №{activating.n} уже оплачен. После подтверждения услуга включится и период станет «работает».
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
              <AlertDialogAction className="rounded-xl" disabled={!!busy}
                                  onClick={async (e) => {
                                    e.preventDefault();
                                    try {
                                      if (await run("activate", (k) => subs.activatePeriod(activating.id, k), "Услуга выдана")) {
                                        setActivating(null);
                                        await done();
                                      }
                                    } catch { /* toast shown */ }
                                  }}>
                {busy === "activate" && <LoaderCircle className="animate-spin" />} Выдано
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}

/** The section: the list with the search and the status filters, the editor, the card. `?open=…` from the bot
 * does not point here — the owner opens the section by hand. */
export function SubscriptionsSection({ productsEnabled = false }: { productsEnabled?: boolean }) {
  const [v, setV] = useState(0);
  const [status, setStatus] = useState<StatusFilter>("all");
  const [q, setQ] = useState("");
  const [needle, setNeedle] = useState("");
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<number | null>(null);
  useEffect(() => {
    const id = window.setTimeout(() => setNeedle(q.trim()), 400);
    return () => window.clearTimeout(id);
  }, [q]);
  const list = useLoad(() => subs.list(status === "all" ? undefined : (status as SubscriptionStatus), needle || undefined), [v, status, needle]);
  const changed = async () => { setV((x) => x + 1); };
  if (openId != null) return <SubView id={openId} productsEnabled={productsEnabled} onBack={() => { setOpenId(null); toTop(); }} onChanged={changed} />;
  if (creating) return <SubForm card={null} productsEnabled={productsEnabled} onClose={() => setCreating(false)} onSaved={async (id) => { await changed(); setOpenId(id); toTop(); }} />;
  const items = list.data?.items ?? [];
  const enabled = list.data?.enabled ?? true;
  const total = list.data?.total ?? 0;
  return (
    <div className="space-y-4">
      <FilterStrip value={status} onChange={setStatus} options={STATUS_FILTERS} />
      <label className="flex h-12 items-center gap-2 rounded-2xl bg-card px-4 shadow-lift">
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input className="w-full bg-transparent text-[15px] outline-none placeholder:text-muted-foreground"
               placeholder="Найти подписку" value={q} onChange={(e) => setQ(e.target.value)} />
        {q && (
          <button type="button" aria-label="Очистить" onClick={() => setQ("")} className="press text-muted-foreground">
            <X className="size-4" />
          </button>
        )}
      </label>
      {!enabled && (
        <p className="flex items-start gap-3 rounded-3xl bg-wait-soft p-4 text-sm">
          <PackageOpen className="mt-0.5 size-5 shrink-0 text-wait" />
          <span>
            <b className="text-wait">Финансовая система выключена.</b>{" "}
            <span className="text-muted-foreground">Список виден, новые подписки и действия — нет: включите систему и модуль подписок в «Фонде → Настройки».</span>
          </span>
        </p>
      )}
      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!enabled}
              onClick={() => { tapHaptic(); setCreating(true); }}>
        <Plus /> Новая подписка
      </Button>
      {!list.data ? <Loading /> : items.length === 0 ? (
        <Empty>
          {needle || status !== "all"
            ? "По этому фильтру подписок нет."
            : "Подписок пока нет. Создайте первую: цена за период, способы оплаты и правила возврата — всё в одной карточке."}
        </Empty>
      ) : (
        <>
          <p className="px-1 text-sm text-muted-foreground">{total} {plural(total, "подписка", "подписки", "подписок")}</p>
          <ul className="space-y-3">
            {items.map((s) => (
              <li key={s.id}>
                <button onClick={() => { tapHaptic(); setOpenId(s.id); toTop(); }}
                        className="press block w-full rounded-3xl bg-card p-5 text-left shadow-lift hover:bg-muted/40 md:p-6">
                  <span className="flex flex-wrap items-center gap-2">
                    <span className="truncate font-semibold">{s.title}</span>
                    <SubChip status={s.status} />
                    {s.product && <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] font-semibold text-muted-foreground">{s.product === "alice" ? "Алиса" : "Плюс"}</span>}
                  </span>
                  <span className="mt-1 block font-display text-xl font-semibold tabular">
                    {rub(s.price)} <span className="text-sm font-normal text-muted-foreground">/ {daysText(s.period_days)}</span>
                  </span>
                  <span className="mt-1.5 block text-sm text-muted-foreground">
                    Подключено {s.stats.members}{s.limit ? ` из ${s.limit}` : ""} · работают {s.stats.working}
                    {s.stats.awaiting_payment > 0 && ` · ждут оплаты ${s.stats.awaiting_payment}`}
                    {s.stats.awaiting_activation > 0 && ` · ждут выдачи ${s.stats.awaiting_activation}`}
                  </span>
                  <span className="mt-0.5 block text-sm text-muted-foreground">
                    Оплачено <b className="tabular text-foreground">{rub(s.stats.paid_total)}</b> · ожидается{" "}
                    <b className="tabular text-foreground">{rub(s.stats.expected)}</b> · отчисление {s.fund_percent} %
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
