"use client";

import { useState } from "react";
import { GraduationCap } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { StatusChip } from "@/components/ladder/shared";
import { api, type InstructorRequest } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";

/** 16.12 (ТЗ заказчика): заявки сотрудников на инструкторство — решает владелец; принятие назначает роль
 * существующим механизмом, людей закрепляют в «Команде». */
export function InstructorRequestsSection({ onChanged }: { onChanged: () => void }) {
  const { data, loading, reload } = useLoad(() => api.admin.instructorRequests(), []);
  const { busy, run } = useAction();
  const [accepting, setAccepting] = useState<InstructorRequest | null>(null);
  const [rejecting, setRejecting] = useState<InstructorRequest | null>(null);
  const [reason, setReason] = useState("");

  async function decide(r: InstructorRequest, approve: boolean, why?: string) {
    const res = await run(`instructor-${r.id}`, (k) => api.admin.instructorDecide(r.id, { approve, reason: why, idempotency_key: k }),
      approve ? "Роль инструктора назначена" : "Заявка отклонена");
    if (res) {
      setAccepting(null);
      setRejecting(null);
      setReason("");
      await reload();
      onChanged();
    }
  }

  const items = data?.items ?? [];
  const pending = items.filter((i) => i.status === "pending");
  const decided = items.filter((i) => i.status !== "pending");
  const label = (s: InstructorRequest["status"]) =>
    s === "accepted" ? "принята" : s === "rejected" ? "отклонена" : "отозвана";

  if (loading && !data) return <Skeleton className="h-64 rounded-3xl" />;
  return (
    <div className="space-y-4">
      <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
        <h2 className="flex items-center gap-2 font-semibold"><GraduationCap className="size-5" /> Ждут решения</h2>
        {pending.length === 0 && <p className="text-sm text-muted-foreground">Заявок на инструкторство сейчас нет.</p>}
        <ul className="divide-y divide-border/60">
          {pending.map((r) => (
            <li key={r.id} className="space-y-2 py-3 first:pt-0 last:pb-0">
              <p className="flex flex-wrap items-center gap-2 font-medium">
                {r.name}
                {r.ladder_status && <StatusChip status={r.ladder_status} />}
                <span className="text-xs font-normal text-muted-foreground">подана {r.created_at.slice(0, 10)}</span>
              </p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" className="press h-9 rounded-xl" disabled={!!busy} onClick={() => setAccepting(r)}>
                  Назначить инструктором
                </Button>
                <Button size="sm" variant="outline" className="press h-9 rounded-xl" disabled={!!busy}
                        onClick={() => { setRejecting(r); setReason(""); }}>
                  Отклонить
                </Button>
              </div>
            </li>
          ))}
        </ul>
      </section>

      {decided.length > 0 && (
        <section className="space-y-2 rounded-3xl bg-card p-5 shadow-lift">
          <h2 className="font-semibold">Решённые</h2>
          <ul className="divide-y divide-border/60">
            {decided.map((r) => (
              <li key={r.id} className="py-2.5 text-sm">
                <p className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{r.name}</span>
                  <span className="text-xs text-muted-foreground">{label(r.status)} {r.decided_at?.slice(0, 10)}</span>
                  {r.decided_by_name && <span className="text-xs text-muted-foreground">· {r.decided_by_name}</span>}
                </p>
                {r.reason && <p className="mt-0.5 text-xs text-muted-foreground">Причина: {r.reason}</p>}
              </li>
            ))}
          </ul>
        </section>
      )}

      <AlertDialog open={!!accepting} onOpenChange={(o) => !o && setAccepting(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Назначить инструктором?</AlertDialogTitle>
            <AlertDialogDescription>
              {accepting?.name} получит роль инструктора. Закрепить за ним людей можно в «Команде» —
              командные считаются с объёма его людей.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy}
                               onClick={(e) => { e.preventDefault(); if (accepting) void decide(accepting, true); }}>
              Назначить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={!!rejecting} onOpenChange={(o) => !o && setRejecting(null)}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Отклонить заявку?</AlertDialogTitle>
            <AlertDialogDescription>
              {rejecting?.name} получит отказ с причиной и сможет подать заявку снова позже.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <textarea className="min-h-24 w-full rounded-2xl border-0 bg-muted px-4 py-3 text-sm outline-none focus:ring-2 focus:ring-ring/25"
                    placeholder="Причина отказа (необязательно)" value={reason} maxLength={500}
                    onChange={(e) => setReason(e.target.value)} />
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy}
                               onClick={(e) => { e.preventDefault(); if (rejecting) void decide(rejecting, false, reason || undefined); }}>
              Отклонить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
