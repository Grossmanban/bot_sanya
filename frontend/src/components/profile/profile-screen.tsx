"use client";

import { useEffect, useState, type CSSProperties } from "react";
import dynamic from "next/dynamic";
import { Archive, Gift, ChevronLeft, HandCoins, IdCard, Palette, ChevronRight, CreditCard, History, LoaderCircle, Phone, Repeat, ShieldCheck, ShoppingBag, Wallet } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, isStaff, type Pricing, type TxType, type User } from "@/lib/api";
import { STATUS_META, WEEKDAYS_SHORT, dayMonth, offFor, parseDay, planText, rub, timeRange, weekRange } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { linkedEntry } from "@/lib/link";
import { bindBackButton } from "@/lib/telegram";
import { usePaneActive } from "@/lib/panes";
import { cn } from "@/lib/utils";
import { DayTrack } from "../day-line";
import { SummaryCard, TxRow, fineShort } from "../finance/money";
import { Avatar } from "../avatar";
import { ThemeChoice } from "../theme-toggle";
import { QuickAccess } from "./quick-access";
import { ArchiveList } from "../archive";
import { Referrals } from "./referrals";
import { ContactsView } from "./contacts-view";
import { PersonForm, STATUS_TEXT, StatusPill } from "./person-form";
// 11.12 (этап 3–4 фонда): «Командные сборы» и «Мои подписки» — lazy pieces so the first load stays
const MyCollections = dynamic(() => import("../collections/my-collections").then((m) => m.MyCollections), {
  loading: () => <Skeleton className="h-96 rounded-3xl" />,
});
const MySubscriptions = dynamic(() => import("../subscriptions/my-subscriptions").then((m) => m.MySubscriptions), {
  loading: () => <Skeleton className="h-96 rounded-3xl" />,
});
// 25.12 (ТЗ «Пешеходы» №11): «Магазин» — lazy piece next to «Мои подписки»
const ShopScreen = dynamic(() => import("../shop/shop-screen").then((m) => m.ShopScreen), {
  loading: () => <Skeleton className="h-96 rounded-3xl" />,
});
type View = "main" | "history" | "penalties" | "requisites" | "contacts" | "archive" | "referrals" | "person" | "collections" | "subscriptions" | "shop";

export function ProfileScreen({
  user,
  pricing,
  onUserChange,
  botUsername,
  openContacts,
}: {
  user: User;
  pricing: Pricing;
  onUserChange: (u: User) => void;
  botUsername?: string | null;
  /** 25.12 (ТЗ «Пешеходы» №16): the bot's «Указать новый номер» button — straight into «Контакты для связи» */
  openContacts?: boolean;
}) {
  // 11.12: bot buttons («Открыть сбор» / «Открыть подписку») land in Профиль for employees (owners go to Админ for collections)
  const [colEntry] = useState(() => (user.is_owner ? null : linkedEntry("collections")));
  const [subEntry] = useState(() => linkedEntry("subscriptions"));
  const [shopEntry] = useState(() => linkedEntry("shop"));
  const [view, setView] = useState<View>(colEntry ? "collections" : shopEntry ? "shop" : subEntry ? "subscriptions" : openContacts ? "contacts" : "main");
  const { busy, run } = useAction();
  const money = useLoad(() => api.myFinances(), []);
  const profile = useLoad(() => api.paymentProfile(), []);
  const person = useLoad(() => api.myProfile(), [view]);
  const contacts = useLoad(() => api.myContacts(), [view]);
  const contactState = contacts.data?.state.status;

  // 10.12: the tab stays in the page while another one is open — the back button belongs to the open screen only
  const active = usePaneActive();
  useEffect(() => bindBackButton(view !== "main" && active, () => setView("main")), [view, active]);

  if (view === "history") return <HistoryView onBack={() => setView("main")} />;
  if (view === "penalties") return <PenaltiesView onBack={() => setView("main")} staff={isStaff(user)} />;
  if (view === "requisites") return <RequisitesView onBack={() => setView("main")} />;
  if (view === "contacts") return <ContactsView onBack={() => setView("main")} />;
  if (view === "person") return <PersonView onBack={() => setView("main")} />;
  if (view === "collections") {
    return (
      <div className="mx-auto max-w-2xl">
        <MyCollections entry={colEntry} />
      </div>
    );
  }
  if (view === "subscriptions") {
    return (
      <div className="mx-auto max-w-2xl">
        <MySubscriptions entry={subEntry} />
      </div>
    );
  }
  if (view === "shop") {
    return (
      <div className="mx-auto max-w-2xl">
        <ShopScreen entry={shopEntry} />
      </div>
    );
  }
  if (view === "referrals") {
    return (
      <div className="mx-auto max-w-2xl">
        <SubHeader title="Мои рефералы" onBack={() => setView("main")} />
        <Referrals />
      </div>
    );
  }
  if (view === "archive") {
    return (
      <div className="mx-auto max-w-2xl">
        <SubHeader title="Архив целей и событий" onBack={() => setView("main")} />
        <ArchiveList />
      </div>
    );
  }

  const working = user.work_status === "working";
  const units = money.data?.summary.fine_units ?? 0;
  // 10.12: the number for calls is a mandatory field — whoever has none is asked right on the profile
  const needsContact = contactState === "incomplete" || contactState === "rejected";
  const contactValue = !contacts.data ? undefined
    : contactState === "pending" ? "на проверке"
      : contactState === "rejected" ? "отклонены"
        : contacts.data.contacts.length ? contacts.data.contacts[0].pretty : "не указаны";

  async function setStatus(next: User["work_status"]) {
    if (next === user.work_status || busy) return;
    try {
      const res = await run("work", () => api.setWorkStatus(next));
      if (res) onUserChange(res.user);
    } catch {
      /* toast shown */
    }
  }

  // 25.12: one line under the status — what it means for the person (before: the same was written under a toggle
  // that repeated the status and could not be switched)
  const statusText = !isStaff(user)
    ? working ? "Напоминания о сменах и отчётах включены" : "Статус переключает ваш тренер или инструктор"
    : working
      ? "Можно записываться на выходы."
      : `Запись в график закрыта, пока не включёшь «Работаю».${offFor(user.status_days) ? ` Не работаешь: ${offFor(user.status_days)}.` : ""}`;
  const bank = profile.data ? (profile.data.pending ? "на рассмотрении" : profile.data.rejected ? "отклонены" : profile.data.profile ? profile.data.profile.bank : "не указаны") : undefined;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] lg:gap-6">
      <div className="min-w-0 space-y-4">
        {/* 25.12 (ТЗ «Меньше кнопок», §6.1): the profile in three groups — the card of the person themself, then
            «Деньги» and «Прочее». The first group has no caption: a lone «Я» over the name read as a stray
            letter. Before — one list of eight rows with cards in between. The status is one line: a trainer, an
            administrator and the owner still switch it themselves, an employee sees who does it for them. */}
        <section className="space-y-4">
        <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <div className="flex items-center gap-4">
            <Avatar user={user} className="size-16 rounded-2xl text-xl" />
            <div className="min-w-0">
              <h3 className="truncate font-display text-xl font-semibold">
                {user.short_name ?? user.name}
              </h3>
              <p className="text-sm text-muted-foreground">
                {user.username ? `@${user.username}` : "без username"}
                <span className="text-muted-foreground/60">, ID {user.telegram_id}</span>
              </p>
            </div>
          </div>
          <div className="mt-4 border-t border-border/60 pt-4">
            <p className="flex items-start gap-2.5">
              <span aria-hidden className={cn("mt-[0.45rem] size-2.5 shrink-0 rounded-full", working ? "bg-go" : "bg-idle")} />
              <span className="min-w-0">
                <span className={cn("text-[15px] font-semibold", working && "text-go")}>
                  {working ? "Работаю" : "Не работаю"}
                  {busy === "work" && <LoaderCircle className="ml-2 inline size-4 animate-spin text-muted-foreground" />}
                </span>
                <span className="block text-sm text-muted-foreground">{statusText}</span>
              </span>
            </p>
            {/* 18.11: the person themself can't touch the status — their superiors switch it; the staff can.
                The switch is the old two-button segment, as it was: the tabs component belongs to the staff
                panel, and the first load does not carry it for one switch */}
            {isStaff(user) && (
              <div role="radiogroup" aria-label="Статус работы" className="relative mt-3 grid grid-cols-2 rounded-2xl bg-muted p-1">
                <span
                  aria-hidden
                  className={cn(
                    "absolute inset-y-1 left-1 w-[calc(50%-0.25rem)] rounded-xl shadow-lift transition-all duration-300 ease-[cubic-bezier(.2,.8,.2,1)]",
                    working ? "translate-x-0 bg-go" : "translate-x-full bg-card",
                  )}
                />
                {(["working", "not_working"] as const).map((s) => (
                  <button
                    key={s}
                    role="radio"
                    aria-checked={user.work_status === s}
                    disabled={busy === "work"}
                    onClick={() => setStatus(s)}
                    className={cn(
                      "relative z-10 h-12 rounded-xl text-[15px] font-semibold transition-colors duration-300",
                      user.work_status === s ? (s === "working" ? "text-white" : "text-foreground") : "text-muted-foreground",
                    )}
                  >
                    {s === "working" ? "Работаю" : "Не работаю"}
                  </button>
                ))}
              </div>
            )}
          </div>
        </section>

        {needsContact && (
          <button type="button" onClick={() => setView("contacts")} className="press row-in flex w-full items-center gap-4 rounded-3xl bg-wait-soft p-5 text-left md:p-6">
            <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-wait/15">
              <Phone className="size-5 text-wait" strokeWidth={1.8} />
            </span>
            <span className="min-w-0 flex-1">
              <span className="block font-semibold">
                {contactState === "rejected" ? "Контакты для связи отклонены" : "Укажите номер для связи"}
              </span>
              <span className="block text-sm text-muted-foreground">
                {contactState === "rejected"
                  ? "Руководитель не подтвердил номера — проверьте и отправьте снова."
                  : "Обязательное поле: руководителю нужно иметь возможность дозвониться до вас."}
              </span>
            </span>
            <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
          </button>
        )}

        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <MenuRow icon={IdCard} label="Мои данные" value={person.data ? STATUS_TEXT[person.data.state.status].label : undefined}
                   onClick={() => setView("person")} />
          {/* 10.12: the numbers a manager calls by — a mandatory field, confirmed after a call */}
          <MenuRow icon={Phone} label="Контакты для связи" value={contactValue} onClick={() => setView("contacts")} />
        </section>
        </section>

        <section className="space-y-2">
          <h2 className="px-1 text-sm font-semibold text-muted-foreground">Деньги</h2>
          <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
            {/* 25.12 (ТЗ «Пешеходы» №13): «Финансы» вместо «Штрафы и бонусы» — выплаты и категории денег */}
            <MenuRow icon={Wallet} label="Финансы"
                     value={money.data ? (units ? `${units} ед.` : "нет штрафов") : undefined}
                     onClick={() => setView("penalties")} />
            <MenuRow icon={CreditCard} label="Реквизиты для выплат" value={bank} onClick={() => setView("requisites")} />
            {/* 11.12 (этап 3–4 фонда): мои подписки и командные сборы; 25.12 (№11): «Магазин» рядом */}
            <MenuRow icon={Repeat} label="Мои подписки" onClick={() => setView("subscriptions")} />
            <MenuRow icon={ShoppingBag} label="Магазин" onClick={() => setView("shop")} />
            <MenuRow icon={HandCoins} label="Командные сборы" onClick={() => setView("collections")} />
            <div className="border-t px-5 py-4 md:px-6">
              <h3 className="font-semibold">Ставки</h3>
              <dl className="mt-2 space-y-2 text-[15px]">
                <div className="flex items-baseline justify-between gap-4">
                  <dt className="text-muted-foreground">Обычная</dt>
                  <dd className="font-display font-semibold">{pricing.base_rate} ₽ за шт.</dd>
                </div>
                {pricing.lazy_threshold > 0 && (
                  <div className="flex items-baseline justify-between gap-4">
                    <dt className="text-muted-foreground">Меньше {pricing.lazy_threshold} шт. за день или меньше своего запроса</dt>
                    <dd className="font-display font-semibold">{pricing.lazy_rate} ₽ за шт.</dd>
                  </div>
                )}
              </dl>
            </div>
          </section>
        </section>
      </div>

      <div className="min-w-0">
        <section className="space-y-2">
          <h2 className="px-1 text-sm font-semibold text-muted-foreground">Прочее</h2>
          <div className="space-y-4">
            <QuickAccess botUsername={botUsername} onInvite={() => setView("referrals")} />

            <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
              <MenuRow icon={Gift} label="Мои рефералы" onClick={() => setView("referrals")} />
              <MenuRow icon={Archive} label="Архив целей и событий" onClick={() => setView("archive")} />
              {/* заказчик 18.11: история выходов */}
              <MenuRow icon={History} label="История выходов" onClick={() => setView("history")} />
            </section>

            <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:px-6">
              <div className="flex items-center gap-4">
                <span className="grid size-10 place-items-center rounded-xl bg-muted">
                  <Palette className="size-5" strokeWidth={1.8} />
                </span>
                <span className="flex-1">
                  <span className="block font-medium">Тема оформления</span>
                  <span className="block text-sm text-muted-foreground">«Как в Telegram» — следует ночному режиму Telegram</span>
                </span>
              </div>
              <ThemeChoice />
            </section>
          </div>
        </section>
      </div>
    </div>
  );
}

function MenuRow({
  icon: Icon,
  label,
  value,
  onClick,
}: {
  icon: typeof History;
  label: string;
  value?: string;
  onClick: () => void;
}) {
  return (
    <button onClick={onClick} className="press flex w-full items-center gap-4 border-b px-5 py-4 text-left last:border-b-0 hover:bg-muted/60 md:px-6">
      <span className="grid size-10 place-items-center rounded-xl bg-muted">
        <Icon className="size-5" strokeWidth={1.8} />
      </span>
      <span className="flex-1 font-medium">{label}</span>
      {value && <span className="text-sm text-muted-foreground">{value}</span>}
      <ChevronRight className="size-4 text-muted-foreground" />
    </button>
  );
}

function SubHeader({ title, onBack }: { title: string; onBack: () => void }) {
  return (
    <div className="mb-5 flex items-center gap-2">
      <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
        <ChevronLeft className="size-5" />
      </button>
      <h1 className="font-display text-xl font-semibold">{title}</h1>
    </div>
  );
}

function HistoryView({ onBack }: { onBack: () => void }) {
  const { data, loading, error } = useLoad(() => api.history(12), []);
  return (
    <div className="mx-auto max-w-2xl">
      <SubHeader title="История выходов" onBack={onBack} />
      {loading && !data && <Skeleton className="h-48 rounded-3xl" />}
      {error && <p className="text-sm text-destructive">{error.message}</p>}
      {data && data.weeks.length === 0 && (
        <p className="rounded-3xl bg-card p-6 text-muted-foreground shadow-lift">За прошлые недели записей нет.</p>
      )}
      <div className="space-y-6">
        {data?.weeks.map((w) => (
          <section key={w.start}>
            <h2 className="mb-2 px-1 text-sm font-semibold text-muted-foreground">{weekRange(w.start, w.end)}</h2>
            <div className="divide-y overflow-hidden rounded-3xl bg-card shadow-lift">
              {w.shifts.map((s, i) => {
                const meta = STATUS_META[s.status];
                const { d, weekday } = parseDay(s.date);
                return (
                  <div key={s.id} className="row-in grid grid-cols-[3rem_1fr] gap-4 px-4 py-3.5 md:px-5" style={{ "--i": i } as CSSProperties}>
                    <span className="flex flex-col items-center">
                      <span className="text-xs text-muted-foreground">{WEEKDAYS_SHORT[weekday]}</span>
                      <span className="font-display text-lg font-semibold">{d}</span>
                    </span>
                    <span className="min-w-0">
                      <span className="flex items-baseline justify-between gap-3">
                        <span className={cn("flex items-center gap-2 text-sm font-semibold", meta.text)}>
                          <span className={cn("size-2 rounded-full", meta.dot)} />
                          {meta.label}
                        </span>
                        {s.start_time && <span className="text-sm font-semibold tabular">{timeRange(s)}</span>}
                      </span>
                      <DayTrack className="mt-2.5" state={s.status} mine={s.start_time ? s : null} others={[]} index={i} />
                      <span className="mt-2 block text-xs text-muted-foreground">
                        {s.location || s.volume != null ? planText(s) : ""}
                        {s.fact_volume != null ? `, факт ${s.fact_volume} шт.` : ""}
                        {s.shortfall > 0 && <span className="font-semibold text-cancel">, не по норме −{s.shortfall}</span>}
                        {s.fact_volume != null && s.volume != null && s.fact_volume > s.volume && (
                          <span className="font-semibold text-go">, перевыполнение +{s.fact_volume - s.volume}</span>
                        )}
                        {s.shortfall_status === "fined" && <span className="text-final">, штраф {fineShort(s.shortfall_units, s.shortfall_penalty)}</span>}
                        {s.lazy ? ", налог на лень" : ""}
                        {s.status === "finally_cancelled" &&
                          (s.penalty_amount != null ? `, штраф ${rub(s.penalty_amount)}` : ", штраф ещё не назначен")}
                      </span>
                    </span>
                  </div>
                );
              })}
            </div>
          </section>
        ))}
      </div>
    </div>
  );
}

type MoneyCat = "all" | TxType | "purchases";

const CATS: { id: MoneyCat; label: string }[] = [
  { id: "all", label: "Все" },
  { id: "fine", label: "Штрафы" },
  { id: "bonus", label: "Бонусы" },
  { id: "deduction", label: "Вычеты" },
  { id: "purchases", label: "Покупки и подписки" },
];

/** 25.12 (ТЗ «Пешеходы» №13): «Финансы» — суммы «заработано / выплачено / к выплате», история выплат с
 *  расчётом по нажатию и категории без двойного учёта: штрафные единицы, налог на лень (в карточке выплат —
 *  штуки), бонусы и вычеты в рублях с оговоркой, подписочные вычеты — «Покупки и подписки». Рублёвого
 *  «единого баланса» нет (решение ТЗ 27.10 §19); старые выплаты — строго сохранённые значения. */
function PenaltiesView({ onBack, staff }: { onBack: () => void; staff: boolean }) {
  const { data, loading } = useLoad(() => api.myFinances(), []);
  const history = useLoad(() => api.myPayouts(), []);
  const [cat, setCat] = useState<MoneyCat>("all");
  const [open, setOpen] = useState<number | null>(null);
  const items = (data?.items ?? []).filter((t) => {
    if (cat === "all") return true;
    if (cat === "purchases") return t.type === "deduction" && t.link_kind === "subscription";
    if (cat === "deduction") return t.type === "deduction" && t.link_kind !== "subscription";
    return t.type === cat;
  });
  const t = history.data?.totals;
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <SubHeader title="Финансы" onBack={onBack} />
      {t && (
        <section className="rounded-3xl bg-hero p-5 text-hero-foreground shadow-lift-strong md:p-6">
          <dl className="grid grid-cols-3 gap-2 text-sm">
            <div><dt className="text-hero-muted">Заработано</dt><dd className="font-display text-lg font-semibold tabular">{rub(t.earned)}</dd></div>
            <div><dt className="text-hero-muted">Выплачено</dt><dd className="font-display text-lg font-semibold tabular">{rub(t.paid)}</dd></div>
            <div><dt className="text-hero-muted">К выплате</dt><dd className="font-display text-lg font-semibold tabular">{t.to_pay_pieces} шт.</dd></div>
          </dl>
          <p className="mt-2 text-xs text-hero-muted">
            Заработано и выплачено — по прошедшим выплатам{t.paid_through ? ` до ${dayMonth(t.paid_through)}` : ""}.
            К выплате — принятые отчёты после последней выплаты в штуках; сумма станет известна при выплате.
          </p>
        </section>
      )}
      {loading && !data && <Skeleton className="h-40 rounded-3xl" />}
      {data && <SummaryCard summary={data.summary} staff={staff} />}
      {history.data && history.data.items.length > 0 && (
        <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
          <h2 className="px-5 pt-5 font-semibold md:px-6">История выплат</h2>
          <p className="px-5 pb-2 text-sm text-muted-foreground md:px-6">Нажмите на выплату — покажу расчёт.</p>
          <ul className="divide-y">
            {history.data.items.map((it) => (
              <li key={it.id}>
                <button className="press flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-muted/60 md:px-6"
                        onClick={() => setOpen(open === it.id ? null : it.id)}>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-medium">{it.title}</span>
                    <span className="block text-xs text-muted-foreground">
                      {dayMonth(it.period_from)}–{dayMonth(it.period_to)} · принято {it.accepted_units} шт.
                      {it.quality_pct != null ? ` · качество ${it.quality_pct}%` : ""}
                    </span>
                  </span>
                  <span className="shrink-0 font-display text-sm font-semibold tabular">{rub(it.total ?? 0)}</span>
                  <ChevronRight className={cn("size-4 shrink-0 text-muted-foreground transition-transform", open === it.id && "rotate-90")} />
                </button>
                {open === it.id && (
                  <dl className="space-y-1.5 border-t px-5 py-3 text-sm md:px-6">
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Выполнено</dt><dd className="tabular">{it.personal_volume} шт.</dd></div>
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Принято к оплате</dt><dd className="tabular">{it.accepted_units} шт.</dd></div>
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Качество за период</dt><dd className="tabular">{it.quality_pct != null ? `${it.quality_pct}%` : "нет оценки"}</dd></div>
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">За штуки</dt><dd className="tabular">{rub(it.pieces_pay ?? 0)}</dd></div>
                    <div className="flex justify-between gap-4">
                      <dt className="text-muted-foreground">Ставки</dt>
                      <dd className="tabular">
                        {it.full_units} шт. × {it.rate_base} ₽
                        {it.lazy_units > 0 ? ` + ${it.lazy_units} шт. × ${it.rate_lazy} ₽ (налог на лень)` : ""}
                      </dd>
                    </div>
                    {!!it.commission && <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Команда</dt><dd className="tabular">+{rub(it.commission)}</dd></div>}
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Бонусы</dt><dd className="tabular">+{rub(it.bonuses)}</dd></div>
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Штрафы</dt><dd className="tabular">{it.fine_units > 0 ? `−${it.fine_units} шт.` : "—"}</dd></div>
                    <div className="flex justify-between gap-4"><dt className="text-muted-foreground">Вычеты</dt><dd className="tabular">{it.deductions ? `−${rub(it.deductions)}` : "—"}</dd></div>
                    <div className="flex justify-between gap-4 border-t pt-1.5 font-semibold"><dt>Итого</dt><dd className="tabular">{rub(it.total ?? 0)}</dd></div>
                    <p className="pt-1 text-xs text-muted-foreground">{it.formula}. Выплата может быть ниже начисленного — штрафы, вычеты и налог на лень удерживаются здесь.</p>
                  </dl>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {data && data.items.length === 0 && history.data?.items.length === 0 && (
        <div className="rounded-3xl bg-card p-6 shadow-lift">
          <p className="font-semibold">Пока пусто</p>
          <p className="mt-1 text-sm text-muted-foreground">Здесь будут выплаты, штрафы, бонусы и вычеты с причинами.</p>
        </div>
      )}
      {data && data.items.length > 0 && (
        <section className="space-y-3">
          <h2 className="px-1 pt-2 text-sm font-semibold text-muted-foreground">История операций</h2>
          <div className="flex gap-2 overflow-x-auto no-scrollbar">
            {CATS.map((c) => (
              <button key={c.id} onClick={() => setCat(c.id)}
                      className={cn("press h-9 shrink-0 rounded-full px-4 text-sm font-semibold",
                        cat === c.id ? "bg-primary text-primary-foreground" : "bg-card shadow-lift")}>
                {c.label}
              </button>
            ))}
          </div>
          <section className="overflow-hidden rounded-3xl bg-card shadow-lift">
            {items.length === 0 ? (
              <p className="p-5 text-sm text-muted-foreground">В этой категории записей нет.</p>
            ) : (
              <ul className="divide-y">{items.map((tx) => <TxRow key={tx.id} tx={tx} />)}</ul>
            )}
          </section>
        </section>
      )}
    </div>
  );
}

function formatPhone(raw: string) {
  let d = raw.replace(/\D/g, "");
  if (d.startsWith("8")) d = "7" + d.slice(1);
  if (!d.startsWith("7")) d = "7" + d;
  d = d.slice(0, 11);
  const p = d.slice(1);
  let out = "+7";
  if (p.length) out += " " + p.slice(0, 3);
  if (p.length > 3) out += " " + p.slice(3, 6);
  if (p.length > 6) out += "-" + p.slice(6, 8);
  if (p.length > 8) out += "-" + p.slice(8, 10);
  return out;
}

/** ТЗ 28.10 §7: the person's data — sent for the admin's review; while it's under review nothing new can be sent. */
function PersonView({ onBack }: { onBack: () => void }) {
  const { data, setData } = useLoad(() => api.myProfile(), []);
  const { busy, run } = useAction();
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <SubHeader title="Мои данные" onBack={onBack} />
      {!data ? <Skeleton className="h-72 rounded-3xl" /> : (
        <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <StatusPill status={data.state.status} />
          {data.state.status === "rejected" && (
            <p className="rounded-2xl bg-cancel-soft px-4 py-3 text-sm">
              Администратор отклонил изменения: <b>{data.state.reason}</b>. Исправьте и отправьте снова.
            </p>
          )}
          {data.pending ? (
            <p className="rounded-2xl bg-wait-soft px-4 py-3 text-sm">
              Изменения на рассмотрении у администратора. Пока решение не принято, новые изменения отправить нельзя.
            </p>
          ) : (
            <PersonForm initial={data.draft} busy={!!busy} submitLabel="Отправить на рассмотрение"
                        onSubmit={async (d) => {
                          try {
                            const res = await run("send", (k) => api.submitProfile(d, k), "Отправлено — администратор рассмотрит");
                            if (res) setData(res);
                          } catch {
                            /* toast shown */
                          }
                        }} />
          )}
        </section>
      )}
    </div>
  );
}

/** SBP requisites (ТЗ модуль 9, ТЗ 28.10 §7): a change goes to the owner; the old details stay in use until approved. */
function RequisitesView({ onBack }: { onBack: () => void }) {
  const { data, setData } = useLoad(() => api.paymentProfile(), []);
  const [phone, setPhone] = useState<string | null>(null);
  const [bank, setBank] = useState<string | null>(null);
  const [bankName, setBankName] = useState<string | null>(null);
  const [recipient, setRecipient] = useState<string | null>(null);
  const { busy, run } = useAction();
  const p = data?.profile;
  const vPhone = phone ?? p?.phone ?? "+7";
  const vBank = bank ?? p?.bank_option ?? p?.bank ?? "";
  const vBankName = bankName ?? p?.bank_name ?? "";
  const vRecipient = recipient ?? p?.recipient ?? "";
  const field = "h-12 w-full rounded-2xl border-0 bg-muted px-4 text-[15px] outline-none focus:ring-2 focus:ring-ring/25";
  const other = vBank === "Другой банк";
  const ready = vPhone.replace(/\D/g, "").length === 11 && vBank && vRecipient.trim().split(/\s+/).length >= 2 && (!other || vBankName.trim());

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <SubHeader title="Реквизиты для выплат" onBack={onBack} />
      {!data ? <Skeleton className="h-72 rounded-3xl" /> : (
        <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift md:p-6">
          <p className="text-sm text-muted-foreground">Выплаты приходят по СБП — по номеру телефона в выбранный банк.</p>
          {data.pending && (
            <p className="rounded-2xl bg-wait-soft px-4 py-3 text-sm">
              Новые реквизиты на рассмотрении у владельца. До одобрения выплаты идут по прежним{p ? "" : " (их пока нет)"}.
            </p>
          )}
          {data.rejected && !data.pending && (
            <p className="rounded-2xl bg-cancel-soft px-4 py-3 text-sm">Реквизиты отклонены: <b>{data.rejected.reason}</b>. Исправьте и отправьте снова.</p>
          )}
          {p && <p className="text-sm">Действуют: <b>{p.phone}</b>, {p.bank}{p.recipient ? `, ${p.recipient}` : ""}</p>}
          {!data.pending && (
            <>
              <label className="block space-y-1.5">
                <span className="text-sm text-muted-foreground">Телефон, привязанный к СБП</span>
                <input inputMode="tel" className={cn(field, "tabular")} value={vPhone} onChange={(e) => setPhone(formatPhone(e.target.value))} />
              </label>
              <label className="block space-y-1.5">
                <span className="text-sm text-muted-foreground">Банк</span>
                <select className={field} value={vBank} onChange={(e) => setBank(e.target.value)}>
                  <option value="" disabled>Выберите банк</option>
                  {data.banks.map((b) => <option key={b} value={b}>{b}</option>)}
                </select>
              </label>
              {other && (
                <label className="block space-y-1.5">
                  <span className="text-sm text-muted-foreground">Название банка</span>
                  <input className={field} value={vBankName} onChange={(e) => setBankName(e.target.value.slice(0, 60))} />
                </label>
              )}
              <label className="block space-y-1.5">
                <span className="text-sm text-muted-foreground">ФИО получателя — как в банке</span>
                <input className={field} value={vRecipient} placeholder="Иванов Иван Иванович" onChange={(e) => setRecipient(e.target.value.slice(0, 120))} />
              </label>
              <p className="flex items-start gap-2 text-xs text-muted-foreground">
                <ShieldCheck className="mt-0.5 size-4 shrink-0" /> Реквизиты видите только вы и владелец. Изменения вступают в силу после одобрения владельцем.
              </p>
              <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !ready}
                      onClick={async () => {
                        try {
                          const res = await run("save", (k) => api.savePaymentProfile({ phone: vPhone, bank: vBank, recipient: vRecipient.trim(),
                            bank_name: other ? vBankName.trim() : null }, k));
                          if (res) {
                            toast.success(res.pending ? "Отправлено на одобрение владельцу" : "Реквизиты сохранены");
                            setData(res); setPhone(null); setBank(null); setRecipient(null); setBankName(null);
                          }
                        } catch {
                          /* toast shown */
                        }
                      }}>
                {busy && <LoaderCircle className="animate-spin" />} Отправить на одобрение
              </Button>
            </>
          )}
        </section>
      )}
    </div>
  );
}
