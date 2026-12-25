"use client";

import { useState } from "react";
import { Check, ChevronRight, LoaderCircle, MessageSquare } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { api, type AdminLimitRequest } from "@/lib/api";
import { WEEKDAYS, dayMonth, parseDay } from "@/lib/format";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";

const STATUS: Record<AdminLimitRequest["status"], { label: string; cls: string }> = {
  pending: { label: "Ожидает рассмотрения", cls: "bg-wait-soft text-wait" },
  approved: { label: "Одобрена", cls: "bg-go-soft text-go" },
  rejected: { label: "Отклонена", cls: "bg-cancel-soft text-cancel" },
  cancelled: { label: "Отменена сотрудником", cls: "bg-muted text-muted-foreground" },
  expired: { label: "Истекла", cls: "bg-muted text-muted-foreground" },
};

const num = (n: number) => n.toLocaleString("ru-RU");

/** 01.12: «Смены → Лимиты» — the individual over-limit requests: decide here, the history below. */
export function LimitsSection({ onChanged }: { onChanged: () => void }) {
  const { data, reload } = useLoad(() => api.admin.limitRequests(), []);
  const { busy, run } = useAction();
  const [rejecting, setRejecting] = useState<AdminLimitRequest | null>(null);
  const [reason, setReason] = useState("");
  const [showHistory, setShowHistory] = useState(false);
  const items = data?.items ?? [];
  const pending = items.filter((i) => i.status === "pending");
  const history = items.filter((i) => i.status !== "pending");

  const decide = async (r: AdminLimitRequest, approve: boolean, why: string | null) => {
    try {
      await run(`decide-${r.id}`, (k) => api.admin.limitDecide(r.id, approve, why, k),
        approve ? "Выход разрешён" : "Запрос отклонён");
      setRejecting(null);
      setReason("");
      await reload();
      onChanged();
    } catch {
      /* toast shown */
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-2xl bg-card p-4 shadow-lift">
        <h2 className="font-semibold">Запросы на дополнительный выход</h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Индивидуальное разрешение выйти сверх дневного лимита команды. Одобрение одноразовое: сотрудник
          записывается сам, стандартный лимит не меняется. Настройки лимитов — в «Настройки».
        </p>
      </div>

      {pending.length === 0 && (
        <p className="flex items-center gap-2 rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift"><Check className="size-4 shrink-0 text-go" /> Новых запросов нет.</p>
      )}

      {pending.map((r) => (
        <div key={r.id} className="row-in space-y-3 rounded-2xl bg-card p-4 shadow-lift">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="font-semibold break-words">{r.name}</p>
              <p className="text-sm text-muted-foreground">
                {WEEKDAYS[parseDay(r.date).weekday]}, {dayMonth(r.date)} · хочет {num(r.volume)} шт.
                {/* 25.12 (ТЗ «Пешеходы» №12): точка из заявки, когда настройка limit_request_point включена */}
                {r.point ? ` · ${r.point}` : ""}
              </p>
            </div>
            <span className={cn("shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold", STATUS[r.status].cls)}>
              {STATUS[r.status].label}
            </span>
          </div>
          <div className="grid grid-cols-3 gap-2 rounded-xl bg-muted/60 p-3 text-center text-sm">
            <div><p className="text-xs text-muted-foreground">Лимит дня</p><p className="font-semibold tabular">{num(r.limit)}</p></div>
            <div><p className="text-xs text-muted-foreground">Запрошено</p><p className="font-semibold tabular">{num(r.reserved)}</p></div>
            <div><p className="text-xs text-muted-foreground">Доступно</p><p className="font-semibold tabular">{num(r.available)}</p></div>
          </div>
          {r.comment && <p className="flex items-start gap-2 rounded-xl bg-muted/60 px-3 py-2 text-sm"><MessageSquare className="mt-0.5 size-4 shrink-0 text-muted-foreground" />{r.comment}</p>}
          <div className="flex gap-2">
            <Button className="press h-11 flex-1 rounded-xl font-semibold" disabled={!!busy}
                    onClick={() => decide(r, true, null)}>
              {busy === `decide-${r.id}` && <LoaderCircle className="animate-spin" />} Разрешить выход
            </Button>
            <Button variant="secondary" className="press h-11 flex-1 rounded-xl font-semibold text-cancel hover:bg-cancel-soft hover:text-cancel"
                    disabled={!!busy} onClick={() => { setRejecting(r); setReason(""); }}>
              Отклонить
            </Button>
          </div>
        </div>
      ))}

      {history.length > 0 && (
        <div className="rounded-2xl bg-card shadow-lift">
          <button className="flex w-full items-center justify-between gap-2 p-4 text-left font-semibold"
                  onClick={() => setShowHistory(!showHistory)}>
            История ({history.length})
            <ChevronRight className={cn("size-4 transition-transform", showHistory && "rotate-90")} />
          </button>
          {showHistory && (
            <ul className="divide-y divide-border/70 border-t border-border/70">
              {history.map((r) => (
                <li key={r.id} className="space-y-1 px-4 py-3 text-sm">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-medium break-words">{r.name}</span>
                    <span className={cn("shrink-0 rounded-full px-2 py-0.5 text-xs font-semibold", STATUS[r.status].cls)}>
                      {STATUS[r.status].label}
                    </span>
                  </div>
                  <p className="text-muted-foreground">
                    {dayMonth(r.date)} · {num(r.volume)} шт.
                    {r.point ? ` · ${r.point}` : ""}
                    {r.used ? " · использовано" : ""}
                    {r.decided_by_name ? ` · решил(а): ${r.decided_by_name}` : ""}
                    {r.decided_at ? ` · ${r.decided_at.slice(0, 16).replace("T", " ")}` : ""}
                  </p>
                  {r.comment && <p className="flex items-start gap-1.5 text-muted-foreground"><MessageSquare className="mt-0.5 size-3.5 shrink-0" />{r.comment}</p>}
                  {r.decision_reason && <p className="text-cancel">Причина: {r.decision_reason}</p>}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <Drawer open={!!rejecting} onOpenChange={(o) => !o && setRejecting(null)} repositionInputs={false}>
        <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
          <DrawerTitle className="sr-only">Отклонить запрос</DrawerTitle>
          <DrawerDescription className="sr-only">Причина показывается сотруднику</DrawerDescription>
          <div className="pb-safe space-y-4 overflow-y-auto px-5 pt-2">
            <h2 className="font-display text-xl font-semibold">Отклонить запрос?</h2>
            {rejecting && (
              <p className="text-sm text-muted-foreground">
                {rejecting.name} · {dayMonth(rejecting.date)} · {num(rejecting.volume)} шт.
                Сотрудник получит уведомление и сможет отправить новый запрос.
              </p>
            )}
            <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))}
                      placeholder="Причина (необязательно) — покажется сотруднику"
                      className="w-full resize-none rounded-2xl border-0 bg-muted px-4 py-3 text-[15px] outline-none focus:ring-2 focus:ring-ring/25" />
            <div className="flex gap-2">
              <Button variant="ghost" className="h-12 rounded-2xl" onClick={() => setRejecting(null)}>Назад</Button>
              <Button variant="destructive" className="press h-12 flex-1 rounded-2xl font-semibold" disabled={!!busy}
                      onClick={() => rejecting && decide(rejecting, false, reason.trim() || null)}>
                {busy === `decide-${rejecting?.id}` && <LoaderCircle className="animate-spin" />} Отклонить
              </Button>
            </div>
          </div>
        </DrawerContent>
      </Drawer>
    </div>
  );
}
