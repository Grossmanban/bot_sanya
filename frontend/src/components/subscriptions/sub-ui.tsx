"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ChevronLeft, ImageOff, LoaderCircle } from "lucide-react";
import { initData } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { ChipStrip } from "@/components/ui/chip-strip";
import { TONE_CHIP, type Tone } from "@/lib/tone";
import type { MemberStatus, PeriodStatus, SubscriptionStatus } from "@/lib/subscriptions-api";

/** Small shared pieces of «Подписки»: status words, chips, the field and the signed pictures. One family for the
 * owner's section, the delivery queue and the employee's block (the same way `fund-ui.tsx` serves «Фонд»). */

export const FIELD = "h-12 w-full rounded-2xl border-0 bg-muted px-4 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";
export const FIELD_AREA = "w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";

export const SUB_TITLE: Record<SubscriptionStatus, string> = { active: "Активна", paused: "На паузе", closed: "Закрыта" };
const SUB_TONE: Record<SubscriptionStatus, Tone> = { active: "ok", paused: "wait", closed: "archive" };
export const SubChip = ({ status, className }: { status: SubscriptionStatus; className?: string }) => (
  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[SUB_TONE[status]], className)}>
    {SUB_TITLE[status]}
  </span>
);

/** Words of a period's state, both for the owner and the employee. */
export const PERIOD_TITLE: Record<PeriodStatus, string> = {
  awaiting_payment: "Ждёт оплаты",
  unpaid: "Не оплачено",
  awaiting_activation: "Ждёт выдачи",
  active: "Работает",
  cancelled: "Отменён",
  completed: "Завершён",
};
const PERIOD_TONE: Record<PeriodStatus, Tone> = {
  awaiting_payment: "wait", unpaid: "bad", awaiting_activation: "wait", active: "ok", cancelled: "archive", completed: "archive",
};
export const PeriodChip = ({ status, className }: { status: PeriodStatus; className?: string }) => (
  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[PERIOD_TONE[status] ?? "archive"], className)}>
    {PERIOD_TITLE[status] ?? status}
  </span>
);

export const MEMBER_TITLE: Record<MemberStatus | "paused", string> = {
  invited: "Приглашён", active: "Подключён", declined: "Отказался", disconnected: "Отключён", paused: "Приостановлен",
};
const MEMBER_TONE: Record<MemberStatus | "paused", Tone> = {
  invited: "wait", active: "ok", declined: "archive", disconnected: "archive", paused: "wait",
};
export const MemberChip = ({ status, className }: { status: MemberStatus | "paused"; className?: string }) => (
  <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold whitespace-nowrap", TONE_CHIP[MEMBER_TONE[status] ?? "archive"], className)}>
    {MEMBER_TITLE[status] ?? status}
  </span>
);

/** One line of a member's period in plain words: what happens with the service now. */
export function periodNote(p: { status: PeriodStatus; pay_method: "payout" | "manual" | "units"; ends_at: string | null; grace_until: string | null }): string {
  const until = (iso: string | null) => (iso ? when(iso, true) : "");
  if (p.pay_method === "units") { // 25.12 (ТЗ «Пешеходы» №11): покупка за единицы магазина
    switch (p.status) {
      case "awaiting_activation": return "Единицы списаны — услугу включит уполномоченный сотрудник.";
      case "active": return `Услуга работает${p.ends_at ? ` до ${until(p.ends_at)}` : ""}.`;
      case "cancelled": return "Покупка отменена.";
      case "completed": return "Период закончился.";
      default: return "Покупка за единицы.";
    }
  }
  switch (p.status) {
    case "awaiting_payment":
      return p.pay_method === "payout"
        ? `Оплата удержится из ближайшей выплаты${p.grace_until ? `; пока льготный срок не кончился (до ${until(p.grace_until)}), услуга работает` : ""}.`
        : p.grace_until
          ? `Услуга работает до ${until(p.grace_until)} — подтвердите оплату у владельца.`
          : "Услуга включится после подтверждения оплаты владельцем.";
    case "unpaid":
      return "Льготный срок кончился без оплаты — услуга приостановлена до оплаты.";
    case "awaiting_activation":
      return "Оплата получена — услугу включит уполномоченный сотрудник.";
    case "active":
      return `Услуга работает${p.ends_at ? ` до ${until(p.ends_at)}` : ""}.`;
    case "cancelled":
      return "Период отменён.";
    case "completed":
      return "Период закончился.";
  }
}

/** «11 декабря» from an ISO date or stamp (the same words as in «Фонде»). */
export function when(iso: string | null | undefined, time = false): string {
  if (!iso) return "—";
  const [date, stamp] = iso.split("T");
  const [y, m, d] = date.split("-").map(Number);
  const months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  const now = new Date();
  const sameYear = now.getFullYear() === y;
  const text = `${d} ${months[m - 1]}${sameYear ? "" : ` ${y}`}`;
  return time && stamp ? `${text}, ${stamp.slice(0, 5)}` : text;
}

/** «30 дн.» / «1 день» — the period length beside the price. */
export function daysText(days: number): string {
  const mod10 = days % 10;
  const mod100 = days % 100;
  const word = mod10 === 1 && mod100 !== 11 ? "день" : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? "дня" : "дней";
  return `${days} ${word}`;
}

export const digits = (v: string) => v.replace(/\D/g, "").slice(0, 9);
/** «150 000» — the typed digits with a space every three. */
export const group = (v: string) => v.replace(/\B(?=(\d{3})+(?!\d))/g, " ");

export function toTop() {
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  window.scrollTo({ top: 0, behavior: still ? "auto" : "smooth" });
}

export function Card({ title, aside, children, className, flush }: {
  title?: ReactNode; aside?: ReactNode; children: ReactNode; className?: string; flush?: boolean;
}) {
  return (
    <section className={cn("rounded-3xl bg-card shadow-lift", className)}>
      {(title || aside) && (
        <div className="flex items-center justify-between gap-3 px-5 pt-4 pb-2 md:px-6">
          <h3 className="font-semibold">{title}</h3>
          {aside}
        </div>
      )}
      <div className={flush ? undefined : "px-5 pb-5 md:px-6"}>{children}</div>
    </section>
  );
}

export function Line({ label, children, strong }: { label: ReactNode; children: ReactNode; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1.5">
      <span className="text-sm text-muted-foreground">{label}</span>
      <span className={cn("text-right tabular", strong ? "font-semibold" : "text-sm")}>{children}</span>
    </div>
  );
}

export function Loading() {
  return (
    <div className="grid place-items-center rounded-3xl bg-card py-14 shadow-lift">
      <LoaderCircle className="size-7 animate-spin text-muted-foreground" />
    </div>
  );
}

/** The way back from a card or a form — the same strip as in «Фонде». */
export function Back({ onBack, label }: { onBack: () => void; label: string }) {
  return (
    <button onClick={onBack} className="press -ml-2 flex h-9 items-center gap-1 rounded-xl px-2 text-sm font-semibold text-muted-foreground hover:bg-muted/60">
      <ChevronLeft className="size-4" /> {label}
    </button>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-3xl bg-card p-5 text-sm text-muted-foreground shadow-lift md:p-6">{children}</p>;
}

/** A pill strip of filters that scrolls sideways when it does not fit. */
export function FilterStrip<T extends string>({ value, options, onChange }: {
  value: T; options: readonly { id: T; label: string; n?: number }[]; onChange: (v: T) => void;
}) {
  return (
    <ChipStrip active={value} innerClassName="flex gap-1.5 py-1">
      {options.map((o) => {
        const on = value === o.id;
        return (
          <button key={o.id} onClick={() => onChange(o.id)} data-active={on || undefined}
                  className={cn("press h-9 shrink-0 rounded-full px-3.5 text-sm font-semibold",
                                on ? "bg-primary text-primary-foreground" : "bg-card text-muted-foreground shadow-lift")}>
            {o.label}{o.n != null && <span className={cn("ml-1 tabular", on ? "opacity-70" : "opacity-60")}>{o.n}</span>}
          </button>
        );
      })}
    </ChipStrip>
  );
}

/** A signed picture (the cover or a subscription photo): the route asks for the Telegram signature, which an
 * <img> never sends — the picture is fetched like any other call and shown from a local copy. The same way as
 * in «Фонде», a small local copy so the lazy chunks stay apart. */
export function useAuthImage(url: string | null | undefined) {
  const [src, setSrc] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    setSrc(null);
    if (!url) return;
    (async () => {
      try {
        const res = await fetch(url, { headers: { "X-Telegram-Init-Data": initData() } });
        if (!res.ok) return;
        const blob = await res.blob();
        if (!alive) return;
        made = URL.createObjectURL(blob);
        setSrc(made);
      } catch {
        /* the placeholder stays */
      }
    })();
    return () => {
      alive = false;
      if (made) URL.revokeObjectURL(made);
    };
  }, [url]);
  return src;
}

/** The subscription's picture (cover first, then photos); a tap opens it full-screen. */
export function SubImage({ url, label = "Фото подписки", className }: { url: string; label?: string; className?: string }) {
  const src = useAuthImage(url);
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => src && setOpen(true)} aria-label={label}
              className={cn("press relative overflow-hidden rounded-xl bg-muted", className)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        {src ? <img src={src} alt={label} className="size-full object-cover" />
          : <span className="grid size-full place-items-center text-muted-foreground"><ImageOff className="size-5" /></span>}
      </button>
      {open && (
        <div className="fixed inset-0 z-[70] grid place-items-center bg-black/92 p-3" onClick={() => setOpen(false)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={src ?? undefined} alt={label} className="max-h-full max-w-full rounded-xl object-contain" />
          <span className="absolute inset-x-0 bottom-6 text-center text-sm text-white/70">Нажмите, чтобы закрыть</span>
        </div>
      )}
    </>
  );
}
