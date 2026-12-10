"use client";

import { useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, LADDER_STATUSES, type LadderStatus, type LpBalance, type LpTemplate } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";

// 01.12 LADDER (docs/tz-ladder.md §14): the status palette is scoped here, the app theme is untouched
export const STATUS_META: Record<LadderStatus, { label: string; fg: string; bg: string; ring: string }> = {
  BROKE: { label: "BROKE", fg: "#6B7280", bg: "#6B728018", ring: "#9CA3AF" },
  GRINDER: { label: "GRINDER", fg: "#B0713A", bg: "#B0713A18", ring: "#CD7F32" },
  CHAMP: { label: "CHAMP", fg: "#6E7B8B", bg: "#6E7B8B18", ring: "#C0C0C0" },
  HUSTLER: { label: "HUSTLER", fg: "#A8842C", bg: "#A8842C18", ring: "#FFD700" },
  PRIME: { label: "PRIME", fg: "#7C6CF0", bg: "#7C6CF018", ring: "#B9A7FF" },
};

export const PROTECTED_LP: Record<LadderStatus, number> = { BROKE: 0, GRINDER: 200, CHAMP: 300, HUSTLER: 400, PRIME: 500 };
export function balanceOf(status: LadderStatus | undefined, total: number | undefined): LpBalance {
  const t = total ?? 0;
  const protected_ = Math.min(PROTECTED_LP[status ?? "BROKE"], t);
  return { total: t, protected: protected_, bonus: t - protected_ };
}

export function StatusChip({ status, className }: { status: LadderStatus; className?: string }) {
  const m = STATUS_META[status];
  return (
    <span className={cn("inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold tracking-wide", className)}
          style={{ color: m.fg, background: m.bg, boxShadow: `inset 0 0 0 1px ${m.ring}55` }}>
      {m.label}
    </span>
  );
}

export function LpBalanceView({ lp, className }: { lp: LpBalance; className?: string }) {
  // 09.12 (BUG-6): short labels and three equal columns that never squeeze a number — «Защищённые» did not fit
  // beside the emblem and ran into its neighbour
  const cell = "min-w-0 space-y-0.5";
  return (
    <div className={cn("grid grid-cols-[repeat(3,minmax(0,1fr))] gap-2 rounded-xl bg-muted/60 p-3 text-center text-sm", className)}>
      <div className={cell}><p className="text-xs text-muted-foreground">Всего LP</p><p className="font-semibold tabular">{lp.total}</p></div>
      <div className={cell}><p className="text-xs text-muted-foreground">Защищено</p><p className="font-semibold tabular">{lp.protected}</p></div>
      <div className={cell}><p className="text-xs text-muted-foreground">Бонус</p><p className="font-semibold tabular">{lp.bonus}</p></div>
    </div>
  );
}

const num = (n: number) => n.toLocaleString("ru-RU");

/** The manual LP operation form: category → amount from the range → reason (required) → comment (optional).
 * The system recommendation is a hint only — the person accepts, changes or refuses it (docs/tz-ladder.md §6). */
export function LpForm({ userId, onDone }: { userId: number; onDone?: () => void }) {
  const { data: tplData } = useLoad(() => api.admin.lpTemplates(), []);
  const { data: rec } = useLoad(() => api.admin.lpRecommendations(userId), [userId]);
  const { busy, run } = useAction();
  const [kind, setKind] = useState<"award" | "deduct">("award");
  const [tplId, setTplId] = useState<number | null>(null);
  const [amount, setAmount] = useState<number>(10);
  const [reason, setReason] = useState("");
  const [comment, setComment] = useState("");
  const templates = (tplData?.items ?? []).filter((t) => t.kind === kind && t.enabled);
  const tpl: LpTemplate | undefined = templates.find((t) => t.id === tplId) ?? templates[0];
  const free = !!tpl?.free_form;
  const chips: number[] = [];
  if (tpl && !free) for (let v = tpl.min; v <= tpl.max && chips.length < 12; v += 10) chips.push(v);

  const pick = (t: LpTemplate) => { tapHaptic(); setTplId(t.id); setAmount(t.free_form ? 10 : t.min); };
  const submit = async () => {
    if (!tpl) return;
    try {
      await run("lp-op", (k) => api.admin.lpOp(userId,
        { kind, template_id: tpl.id, amount, reason: reason.trim(), comment: comment.trim() || null }, k),
        kind === "award" ? `+${amount} LP начислено` : `−${amount} LP списано`);
      setReason(""); setComment("");
      onDone?.();
    } catch { /* toast shown */ }
  };
  const applyRec = (category: string, value: number) => {
    setKind("award");
    const t = (tplData?.items ?? []).find((x) => x.kind === "award" && x.title === category);
    if (t) { setTplId(t.id); setAmount(value); }
  };

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-1 rounded-2xl bg-muted p-1">
        {(["award", "deduct"] as const).map((k) => (
          <button key={k} onClick={() => { tapHaptic(); setKind(k); setTplId(null); }}
                  className={cn("press h-10 rounded-xl text-sm font-semibold", kind === k ? "bg-card shadow-lift" : "text-muted-foreground")}>
            {k === "award" ? "Начислить" : "Списать"}
          </button>
        ))}
      </div>

      {kind === "award" && rec && (rec.quality?.amount || rec.performance?.amount) ? (
        <div className="flex flex-wrap gap-2 rounded-xl bg-muted/60 p-2 text-xs">
          <span className="px-1 py-1 text-muted-foreground">Рекомендация:</span>
          {!!rec.quality?.amount && (
            <button className="press rounded-full bg-card px-2.5 py-1 font-semibold shadow-lift"
                    onClick={() => applyRec(rec.quality!.category, rec.quality!.amount)}>
              +{rec.quality!.amount} за качество ({rec.week.pct?.toFixed(0)}%)
            </button>
          )}
          {!!rec.performance?.amount && (
            <button className="press rounded-full bg-card px-2.5 py-1 font-semibold shadow-lift"
                    onClick={() => applyRec(rec.performance!.category, rec.performance!.amount)}>
              +{rec.performance!.amount} за объём ({rec.performance!.fulfillment.toFixed(0)}%)
            </button>
          )}
        </div>
      ) : null}

      <div className="flex flex-wrap gap-1.5">
        {templates.map((t) => (
          <button key={t.id} onClick={() => pick(t)}
                  className={cn("press rounded-full px-3 py-1.5 text-xs font-semibold",
                    tpl?.id === t.id ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
            {t.title}{t.free_form ? "" : ` ${t.min}–${t.max}`}
          </button>
        ))}
      </div>

      {free ? (
        <input type="number" min={1} value={amount} onChange={(e) => setAmount(Math.max(1, Math.floor(+e.target.value || 1)))}
               className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25" />
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {chips.map((v) => (
            <button key={v} onClick={() => { tapHaptic(); setAmount(v); }}
                    className={cn("press h-10 min-w-12 rounded-xl px-3 text-sm font-semibold tabular",
                      amount === v ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground")}>
              {num(v)}
            </button>
          ))}
        </div>
      )}

      <input value={reason} onChange={(e) => setReason(e.target.value.slice(0, 500))} placeholder="Причина (обязательно)"
             className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25" />
      <input value={comment} onChange={(e) => setComment(e.target.value.slice(0, 500))} placeholder="Комментарий (необязательно)"
             className="h-12 w-full rounded-2xl border-0 bg-muted px-4 outline-none focus:ring-2 focus:ring-ring/25" />
      <Button className="press h-12 w-full rounded-2xl font-semibold" disabled={!!busy || !tpl || !reason.trim()} onClick={submit}>
        {busy === "lp-op" && <LoaderCircle className="animate-spin" />}
        {kind === "award" ? `Начислить ${num(amount)} LP` : `Списать ${num(amount)} LP`}
      </Button>
      {kind === "deduct" && <p className="text-xs text-muted-foreground">Списываются только бонусные LP — защищённые несгораемы.</p>}
    </div>
  );
}

export { LADDER_STATUSES };
