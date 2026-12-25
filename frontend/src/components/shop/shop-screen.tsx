"use client";

import { useState } from "react";
import { BadgePercent, ChevronLeft, Coins, LoaderCircle, ShoppingBag } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { shopApi, type ShopCard, type ShopItem } from "@/lib/shop-api";
import { rub } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { Card, daysText, Empty, Loading, PERIOD_TITLE, SubImage, when } from "../subscriptions/sub-ui";

/** «Магазин» (25.12, ТЗ «Пешеходы» №11) — the employee's block in «Профиль» next to «Мои подписки»:
 * the catalog with the price in units FOR this person, the item card with the terms, the purchase with
 * a confirmation, the balance and the history with the frozen price snapshots. A shop item is a subscription
 * with a units price — the periods of purchases live in «Мои подписки» too. */

function Header({ title, onBack }: { title: string; onBack?: () => void }) {
  return (
    <div className="mb-5 flex items-center gap-2">
      {onBack && (
        <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
          <ChevronLeft className="size-5" />
        </button>
      )}
      <h1 className="font-display text-xl font-semibold">{title}</h1>
    </div>
  );
}

/** «24 ед.» / the units line with the rubles and the economy against the market price. */
function Price({ s, big = false }: { s: Pick<ShopItem, "price_units_now" | "price" | "market_price" | "economy" | "period_days">; big?: boolean }) {
  return (
    <span className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
      <span className={cn("font-display font-semibold tabular", big ? "text-3xl" : "text-[15px]")}>
        {s.price_units_now} ед. <span className={cn("font-normal text-muted-foreground", big ? "text-lg" : "text-xs")}>/ {daysText(s.period_days)}</span>
      </span>
      <span className="text-xs text-muted-foreground tabular">{rub(s.price)}</span>
      {s.market_price != null && (
        <span className="text-xs text-muted-foreground tabular line-through">{rub(s.market_price)}</span>
      )}
      {s.economy != null && s.economy > 0 && (
        <span className="rounded-full bg-go-soft px-2 py-0.5 text-[11px] font-semibold text-go">
          <BadgePercent className="mr-0.5 inline size-3 -translate-y-px" />
          экономия {rub(s.economy)}
        </span>
      )}
    </span>
  );
}

/** One catalog tile: the picture, the title, the price for this person and the economy. */
function ItemTile({ s, onClick }: { s: ShopItem; onClick: () => void }) {
  return (
    <li>
      <button onClick={onClick} className="press flex w-full items-center gap-3 px-5 py-3.5 text-left hover:bg-muted/60 md:px-6">
        {s.media[0] && s.cover_kind
          ? <SubImage url={s.media[0]} label={s.title} className="size-14 shrink-0 rounded-xl" />
          : <span className="grid size-14 shrink-0 place-items-center rounded-xl bg-muted text-muted-foreground"><ShoppingBag className="size-5" /></span>}
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{s.title}</span>
          <span className="mt-0.5 block truncate text-sm text-muted-foreground">{s.regular_title}</span>
          <span className="mt-1 block"><Price s={s} /></span>
        </span>
      </button>
    </li>
  );
}

/** The item card: the picture, the description, the terms, the price for this person, «Купить». */
function ItemView({ id, onBack, onChanged }: { id: number; onBack: () => void; onChanged: () => Promise<void> }) {
  const { data } = useLoad(() => shopApi.card(id), [id]);
  const [confirming, setConfirming] = useState(false);
  const { busy, run } = useAction();
  if (!data) return <div className="space-y-4"><Header title="Позиция" onBack={onBack} /><Loading /></div>;
  const s: ShopCard = data;
  const enough = s.balance >= (s.price_units_now ?? 0);

  const buy = async () => {
    const made = await run("buy", (k) => shopApi.buy(s.id, k), "Куплено — единицы списаны");
    if (made) { setConfirming(false); await onChanged(); }
  };

  return (
    <div className="space-y-4">
      <Header title={s.title} onBack={onBack} />
      <section className="overflow-hidden rounded-3xl bg-hero text-hero-foreground shadow-lift-strong md:p-6">
        {s.media[0] && s.cover_kind && <SubImage url={s.media[0]} label={s.title} className="mb-4 h-36 w-full rounded-2xl" />}
        <div className="p-5 md:p-0">
          <p className="font-display text-2xl font-semibold">{s.title}</p>
          {s.description && <p className="mt-2 whitespace-pre-wrap text-sm text-hero-muted">{s.description}</p>}
          <p className="mt-3"><Price s={s} big /></p>
          <p className="mt-1 text-sm text-hero-muted">{s.pay_kind_title}{s.formula ? ` · ${s.formula}` : ""}</p>
        </div>
      </section>

      <div className="flex items-center gap-3 rounded-3xl bg-card p-5 shadow-lift md:px-6">
        <Coins className="size-5 shrink-0 text-muted-foreground" />
        <span className="flex-1 text-sm">
          Мой баланс: <b className="font-display tabular">{s.balance} ед.</b>
          {!enough && <span className="block text-muted-foreground">Не хватает {(s.price_units_now ?? 0) - s.balance} ед. — дождитесь начисления.</span>}
        </span>
      </div>

      {s.me.connected && (
        <p className="rounded-3xl bg-go-soft p-5 text-sm font-semibold text-go md:px-6">Вы уже подключены — период виден в «Моих подписках».</p>
      )}

      <Card title="Условия">
        <ul className="space-y-1.5">
          {s.rules.map((r, i) => (
            <li key={i} className="flex gap-2 text-sm">
              <span className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
              <span>{r}</span>
            </li>
          ))}
        </ul>
        <p className="mt-3 rounded-2xl bg-muted/60 px-3 py-2 text-xs text-muted-foreground">
          Цена фиксируется на момент покупки и каждого продления: будущие изменения цены и ставки не перепишут историю.
        </p>
      </Card>

      <Button className="press h-12 w-full rounded-2xl text-[15px] font-semibold" disabled={!!busy || !enough || s.me.connected}
              onClick={() => { tapHaptic(); setConfirming(true); }}>
        <ShoppingBag /> Купить за {s.price_units_now} ед.
      </Button>

      {confirming && (
        <AlertDialog open onOpenChange={(o) => { if (!o && !busy) setConfirming(false); }}>
          <AlertDialogContent className="max-h-[90dvh] overflow-y-auto rounded-3xl">
            <AlertDialogHeader>
              <AlertDialogTitle className="font-display">Купить «{s.title}»?</AlertDialogTitle>
              <AlertDialogDescription className="text-left">
                С баланса спишется <b>{s.price_units_now} ед.</b> ({rub(s.price)}). После покупки единицы не возвращаются —
                возврат возможен только корректировкой владельца.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <ul className="space-y-1.5 rounded-2xl bg-muted/60 p-3">
              {s.rules.map((r, i) => (
                <li key={i} className="flex gap-2 text-sm">
                  <span className="mt-2 size-1.5 shrink-0 rounded-full bg-muted-foreground/60" />
                  <span>{r}</span>
                </li>
              ))}
            </ul>
            <AlertDialogFooter>
              <AlertDialogCancel className="rounded-xl">Не сейчас</AlertDialogCancel>
              <AlertDialogAction className="rounded-xl" disabled={!!busy} onClick={(e) => { e.preventDefault(); void buy().catch(() => undefined); }}>
                {busy === "buy" && <LoaderCircle className="animate-spin" />} Купить
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
    </div>
  );
}

/** The whole block: the balance, the catalog, «Мои покупки» and «Начисления» — everything of this person. */
export function ShopScreen({ entry = null }: { entry?: number | null }) {
  const [v, setV] = useState(0);
  const catalog = useLoad(() => shopApi.catalog(), [v]);
  const my = useLoad(() => shopApi.my(), [v]);
  const [openId, setOpenId] = useState<number | null>(entry);
  if (openId != null) {
    return <div className="mx-auto max-w-2xl"><ItemView id={openId} onBack={() => setOpenId(null)} onChanged={async () => setV((x) => x + 1)} /></div>;
  }
  const items = catalog.data?.items ?? [];
  const purchases = my.data?.purchases ?? [];
  const accruals = my.data?.accruals ?? [];
  const balance = my.data?.balance ?? catalog.data?.balance ?? 0;
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <Header title="Магазин" />
      <div className="flex items-center gap-3 rounded-3xl bg-card p-5 shadow-lift md:px-6">
        <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-go-soft"><Coins className="size-5 text-go" /></span>
        <span className="flex-1 text-sm">
          Мой баланс: <b className="font-display text-lg tabular">{balance} ед.</b>
          <span className="block text-muted-foreground">Рабочие единицы начисляет руководство за принятые к оплате периоды.</span>
        </span>
      </div>
      {!catalog.data ? <Skeleton className="h-40 rounded-3xl" /> : items.length === 0 ? (
        <Empty>В магазине пока нет позиций для вас. Когда руководство добавит товары, они появятся здесь.</Empty>
      ) : (
        <Card title={`Каталог · ${items.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {items.map((s) => <ItemTile key={s.id} s={s} onClick={() => { tapHaptic(); setOpenId(s.id); }} />)}
          </ul>
        </Card>
      )}
      {purchases.length > 0 && (
        <Card title={`Мои покупки · ${purchases.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {purchases.map((p) => (
              <li key={p.period_id} className="px-5 py-3.5 md:px-6">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="truncate font-medium">{p.title}</span>
                  <span className="shrink-0 text-sm font-semibold tabular">−{p.units_price} ед.</span>
                </div>
                <p className="mt-0.5 text-sm text-muted-foreground">
                  Период №{p.n} · {PERIOD_TITLE[p.status as keyof typeof PERIOD_TITLE] ?? p.status} · {when(p.starts_at)} – {when(p.ends_at)}
                </p>
                <p className="mt-0.5 text-xs text-muted-foreground tabular">
                  {p.formula ?? `${p.units_price} ед.`}{p.balance_after != null ? ` · баланс после: ${p.balance_after} ед.` : ""}
                </p>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {accruals.length > 0 && (
        <Card title={`Начисления · ${accruals.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {accruals.map((a) => (
              <li key={a.id} className="flex items-baseline justify-between gap-3 px-5 py-3 md:px-6">
                <span className="min-w-0 text-sm">
                  <span className="block font-medium">{a.kind === "accrual" ? "Начисление" : "Корректировка"}</span>
                  <span className="block text-muted-foreground">
                    {a.period_from ? `${when(a.period_from)} – ${when(a.period_to)}` : when(a.created_at)}
                    {a.note ? ` · ${a.note}` : ""}
                  </span>
                </span>
                <span className={cn("shrink-0 text-sm font-semibold tabular", a.units >= 0 ? "text-go" : "text-cancel")}>
                  {a.units >= 0 ? "+" : "−"}{a.units} ед.
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
