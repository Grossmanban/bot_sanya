"use client";

import { useEffect, useState } from "react";
import { KeyRound, LoaderCircle, RefreshCw } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { subs, type DeliveryItem } from "@/lib/subscriptions-api";
import { useAction, useLoad } from "@/lib/hooks";
import { linkedEntry } from "@/lib/link";
import { usePaneActive } from "@/lib/panes";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { Card, Empty, when } from "@/components/subscriptions/sub-ui";

/** «Выдача подписок» (11.12, этап 4 фонда): the queue of paid periods waiting for the manual delivery
 * (`delivery = manual`). For the owner, the administrators and the people with the personal toggle
 * «Выдача подписок» (`subscription_delivery`) — a plain employee with the toggle sees only this section.
 * The queue carries no money at all: the person, the service, the period's number and term. The confirmation
 * does not depend on the finance switch — the service is already paid for. The bot's button
 * `?open=subscription-delivery&entry=<period>` opens the section (the period gets highlighted). */

function QueueRow({ item, highlighted, onActivate }: {
  item: DeliveryItem; highlighted: boolean; onActivate: (item: DeliveryItem) => void;
}) {
  return (
    <li>
      <div className={cn("flex items-start gap-3 px-5 py-3.5 md:px-6", highlighted && "bg-wait-soft")}>
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium">{item.name ?? `Человек №${item.user_id}`}</span>
          <span className="mt-0.5 block text-sm text-muted-foreground">{item.subscription_title}</span>
          <span className="mt-0.5 block text-xs text-muted-foreground">
            Период №{item.n} · {when(item.starts_at)} – {when(item.ends_at)}
          </span>
        </span>
        <Button size="sm" className="press h-9 shrink-0 rounded-lg" onClick={() => { tapHaptic(); onActivate(item); }}>
          <KeyRound /> Выдано
        </Button>
      </div>
    </li>
  );
}

export function SubscriptionDeliverySection() {
  const [v, setV] = useState(0);
  const [activating, setActivating] = useState<DeliveryItem | null>(null);
  const { busy, run } = useAction();
  const queue = useLoad(() => subs.delivery(), [v]);
  // the queue moves as the payouts come in — refresh while the section is visible
  const active = usePaneActive();
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => queue.reload(), 30_000);
    return () => window.clearInterval(id);
  }, [active, queue]);
  const items = queue.data?.items ?? [];
  return (
    <div className="space-y-4">
      <section className="rounded-3xl bg-card p-5 shadow-lift md:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="font-display text-xl font-semibold">Очередь выдачи</h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Люди оплатили подписку с выдачей по подтверждению. Подтвердите, когда передали услугу. Цен и процентов здесь нет — только кто и что ждёт.
            </p>
          </div>
          <button onClick={() => queue.reload()} aria-label="Обновить" className="press grid size-10 shrink-0 place-items-center rounded-full bg-muted">
            <RefreshCw className={cn("size-4", queue.loading && "animate-spin")} />
          </button>
        </div>
      </section>

      {!queue.data ? <Skeleton className="h-48 rounded-3xl" /> : items.length === 0 ? (
        <Empty>Очередь пуста: никто не ждёт выдачи услуги.</Empty>
      ) : (
        <Card title={`Ждут выдачи · ${items.length}`} flush>
          <ul className="divide-y border-t border-border/60">
            {items.map((item) => (
              <QueueRow key={item.period_id} item={item} highlighted={linkedEntry("subscription-delivery") === item.period_id}
                        onActivate={setActivating} />
            ))}
          </ul>
        </Card>
      )}

      <AlertDialog open={!!activating} onOpenChange={(o) => { if (!o && !busy) setActivating(null); }}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Услуга передана?</AlertDialogTitle>
            <AlertDialogDescription className="text-left">
              {activating?.name} · «{activating?.subscription_title}», период №{activating?.n}. После подтверждения
              услуга включится, и человек увидит, что всё работает.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy}
                                onClick={async (e) => {
                                  e.preventDefault();
                                  try {
                                    if (activating && await run("activate", (k) => subs.activateFromQueue(activating.period_id, k), "Услуга выдана")) {
                                      setActivating(null);
                                      setV((x) => x + 1);
                                    }
                                  } catch { /* toast shown */ }
                                }}>
              {busy === "activate" && <LoaderCircle className="animate-spin" />} Подтвердить выдачу
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
