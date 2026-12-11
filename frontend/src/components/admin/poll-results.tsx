"use client";

import { useState } from "react";
import { BarChart3, Check, LoaderCircle } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { api, newKey } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { cn } from "@/lib/utils";

/** 11.12: the author's poll results in «Отправленные» — tallies, names (when shown), the correct marks of a quiz,
 * suggested options, and «Закрыть опрос» while it runs. The server always gives the manager the full picture. */
export function PollResults({ broadcastId }: { broadcastId: number }) {
  const { data, reload } = useLoad(() => api.admin.pollResults(broadcastId), [broadcastId]);
  const { busy, run } = useAction();
  const [confirm, setConfirm] = useState(false);
  if (!data) return <Skeleton className="mt-3 h-24 rounded-2xl" />;
  const poll = data.poll;
  const results = poll.results;
  const total = results?.total_voters ?? 0;
  async function close() {
    const res = await run("close", (k) => api.admin.closePoll(broadcastId, k), "Опрос закрыт, итоги разосланы");
    if (res) { setConfirm(false); await reload(); }
  }
  return (
    <div className="mt-3 space-y-3 rounded-2xl bg-muted/50 p-4">
      <div className="flex items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-sm font-semibold"><BarChart3 className="size-4 text-[#8A8DF6]" /> {poll.question}</p>
        <span className="shrink-0 text-xs text-muted-foreground tabular">{total} из {results?.recipients ?? 0}</span>
      </div>
      {results && (
        <div className="space-y-3">
          {results.options.map((o) => {
            const pct = total > 0 ? Math.round((o.votes / total) * 100) : 0;
            return (
              <div key={o.id} className="space-y-1">
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span className="min-w-0 flex-1 truncate">
                    {o.correct && <Check className="mb-0.5 mr-1 inline size-3.5 text-go" strokeWidth={3} />}
                    {o.text}
                    {o.suggested_by != null && <span className="ml-1 text-xs text-muted-foreground">· предложен</span>}
                  </span>
                  <span className="shrink-0 tabular text-muted-foreground">{o.votes} · {pct}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-foreground/[0.08]">
                  <div className="h-full rounded-full bg-[#8A8DF6] transition-[width] duration-700"
                       style={{ width: `${Math.max(pct, o.votes > 0 ? 4 : 0)}%` }} />
                </div>
                {o.voters.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {o.voters.map((n, i) => (
                      <span key={i} className="rounded-full bg-foreground/[0.07] px-2 py-0.5 text-xs text-foreground/80">{n}</span>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
      {poll.phase === "active" && (
        <Button variant="secondary" className="h-10 w-full rounded-2xl font-semibold" disabled={!!busy} onClick={() => setConfirm(true)}>
          {busy === "close" ? <LoaderCircle className="animate-spin" /> : null} Закрыть опрос
        </Button>
      )}
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Закрыть опрос?</AlertDialogTitle>
            <AlertDialogDescription>
              Голосование остановится, а итоги придут вам и участникам. Открыть опрос снова будет нельзя.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Ещё пусть голосуют</AlertDialogCancel>
            <AlertDialogAction className={cn("rounded-xl")} onClick={close}>Закрыть</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
