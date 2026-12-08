"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, Crown, TrendingDown, TrendingUp } from "lucide-react";
import { api, type LeaderboardRow, type User } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { openProfile, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { AchievementIcon, RARITY_META } from "./achievements";
import { StatusEmblem } from "./emblem";
import { balanceOf, LpBalanceView, StatusChip } from "./shared";

function BackHeader({ title, onBack }: { title: string; onBack: () => void }) {
  return (
    <div className="mb-5 flex items-center gap-2">
      <button onClick={onBack} className="press -ml-2 grid size-10 place-items-center rounded-full hover:bg-muted" aria-label="Назад">
        <ChevronLeft className="size-5" />
      </button>
      <h1 className="font-display text-xl font-semibold">{title}</h1>
    </div>
  );
}

const PERIODS = [["week", "Неделя"], ["month", "Месяц"], ["all", "Всё время"]] as const;

/** The profile hero card: emblem, status, LP balance, a way into the full career screen. */
export function CareerCard({ user, onOpen, onLeaderboard }: { user: User; onOpen: () => void; onLeaderboard: () => void }) {
  const status = user.ladder_status ?? "BROKE";
  return (
    <section className="row-in overflow-hidden rounded-3xl bg-hero p-5 text-white shadow-lift md:p-6">
      <div className="flex items-center gap-4">
        <StatusEmblem status={status} size={56} />
        <div className="min-w-0 flex-1">
          <p className="text-xs uppercase tracking-wide text-white/60">Карьера · LADDER</p>
          <p className="font-display text-lg font-semibold">[{status}] {user.name}</p>
        </div>
      </div>
      <div className="mt-4 grid grid-cols-3 gap-2 rounded-2xl bg-white/10 p-3 text-center text-sm">
        <div><p className="text-xs text-white/60">Всего LP</p><p className="font-semibold tabular">{user.lp_total ?? 0}</p></div>
        <div><p className="text-xs text-white/60">Защищённые</p><p className="font-semibold tabular">{balanceOf(status, user.lp_total).protected}</p></div>
        <div><p className="text-xs text-white/60">Бонусные</p><p className="font-semibold tabular">{balanceOf(status, user.lp_total).bonus}</p></div>
      </div>
      <div className="mt-4 flex gap-2">
        <button onClick={() => { tapHaptic(); onOpen(); }} className="press h-11 flex-1 rounded-xl bg-white/15 text-sm font-semibold hover:bg-white/25">
          Мой статус и LP
        </button>
        <button onClick={() => { tapHaptic(); onLeaderboard(); }} className="press flex h-11 items-center justify-center gap-1.5 rounded-xl bg-white/15 px-4 text-sm font-semibold hover:bg-white/25">
          <Crown className="size-4" /> Рейтинг
        </button>
      </div>
    </section>
  );
}

function Criterion({ label, value, target, ok, suffix }: { label: string; value: number; target: number; ok: boolean; suffix?: string }) {
  const pct = target > 0 ? Math.min(100, (value / target) * 100) : 100;
  return (
    <div className="space-y-1">
      <div className="flex items-baseline justify-between text-sm">
        <span className="text-muted-foreground">{label}</span>
        <span className={cn("font-semibold tabular", ok ? "text-go" : "text-foreground")}>{value}{suffix} / {target}{suffix}</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-muted">
        <div className={cn("bar-draw h-full rounded-full", ok ? "bg-go" : "bg-primary")} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export function CareerView({ onBack }: { onBack: () => void }) {
  const { data: me } = useLoad(() => api.ladderMe(), []);
  const [period, setPeriod] = useState<"week" | "month" | "all">("all");
  const { data: journal } = useLoad(() => api.ladderHistory(period), [period]);
  const { data: history } = useLoad(() => api.ladderStatusHistory(), []);
  if (!me) return <div className="mx-auto max-w-2xl"><BackHeader title="Мой статус и LP" onBack={onBack} /><p className="text-muted-foreground">Загрузка…</p></div>;
  const w = me.warnings;
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title="Мой статус и LP" onBack={onBack} />
      <section className="flex items-center gap-4 rounded-3xl bg-card p-5 shadow-lift">
        <StatusEmblem status={me.status} size={64} />
        <div className="min-w-0 flex-1">
          <StatusChip status={me.status} />
          <LpBalanceView lp={me.lp} className="mt-2" />
        </div>
      </section>

      {me.next && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
          <h2 className="font-semibold">До статуса {me.next.status}</h2>
          <p className="text-sm text-muted-foreground">Три независимых критерия — нужны все одновременно. Две недели подряд на уровне {me.next.status} → рекомендация на повышение.</p>
          <Criterion label="Объём за неделю" value={me.week.done} target={me.next.norm} ok={me.week.done >= me.next.norm} suffix=" шт." />
          <Criterion label="Качество (отклонения)" value={me.week.pct ?? 0} target={me.requirements.quality_max} ok={(me.week.pct ?? 0) <= me.requirements.quality_max} suffix="%" />
          <Criterion label="Баланс LP" value={me.lp.total} target={me.next.min_total} ok={me.next.lp_enough} />
        </section>
      )}

      {(w.quality_over > 0 || w.below_activity > 0 || w.lp_below) && (
        <section className="rounded-3xl bg-wait-soft p-5 text-sm text-wait shadow-lift">
          ⚠️ {[w.quality_over > 0 && `Качество выше нормы (${w.quality_over} нед. подряд)`,
            w.below_activity > 0 && `Объём ниже минимальной активности (${w.below_activity} нед.)`,
            w.lp_below && "Баланс LP ниже порога статуса"].filter(Boolean).join("; ")}.
          Статус не снимается автоматически — решение принимает руководитель.
        </section>
      )}

      <section className="rounded-3xl bg-card p-5 shadow-lift">
        <h2 className="font-semibold">История LP</h2>
        <div className="my-3 grid grid-cols-3 gap-1 rounded-2xl bg-muted p-1">
          {PERIODS.map(([p, label]) => (
            <button key={p} onClick={() => setPeriod(p)} className={cn("press h-9 rounded-xl text-sm font-semibold", period === p ? "bg-card shadow-lift" : "text-muted-foreground")}>{label}</button>
          ))}
        </div>
        {journal && (
          <div className="mb-3 grid grid-cols-3 gap-2 rounded-xl bg-muted/60 p-3 text-center text-sm">
            <div><p className="text-xs text-muted-foreground">Начислено</p><p className="font-semibold tabular text-go">+{journal.stats.awarded}</p></div>
            <div><p className="text-xs text-muted-foreground">Списано</p><p className="font-semibold tabular text-cancel">−{journal.stats.deducted}</p></div>
            <div><p className="text-xs text-muted-foreground">Итог</p><p className="font-semibold tabular">{journal.stats.net}</p></div>
          </div>
        )}
        <ul className="divide-y divide-border/70">
          {(journal?.items ?? []).map((tx) => (
            <li key={tx.id} className={cn("py-2.5 text-sm", tx.status === "annulled" && "opacity-50")}>
              <div className="flex items-center justify-between gap-2">
                <span className={cn("font-semibold tabular", tx.delta > 0 ? "text-go" : "text-cancel")}>{tx.delta > 0 ? "+" : "−"}{Math.abs(tx.delta)} LP</span>
                <span className="text-xs text-muted-foreground">{tx.category}{tx.status === "annulled" ? " · аннулирована" : ""}</span>
              </div>
              {tx.reason && <p className="text-xs text-muted-foreground">{tx.reason}</p>}
            </li>
          ))}
          {journal && journal.items.length === 0 && <li className="py-2.5 text-sm text-muted-foreground">Операций за период нет.</li>}
        </ul>
      </section>

      <section className="rounded-3xl bg-card p-5 shadow-lift">
        <h2 className="font-semibold">История статусов</h2>
        <ul className="mt-2 divide-y divide-border/70">
          {(history?.items ?? []).map((h) => (
            <li key={h.id} className="flex items-center gap-2 py-2.5 text-sm">
              {h.old_status && <StatusChip status={h.old_status} />} → <StatusChip status={h.new_status} />
              <span className="ml-auto text-xs text-muted-foreground">{h.changed_at.slice(0, 10)}</span>
            </li>
          ))}
          {history && history.items.length === 0 && <li className="py-2.5 text-sm text-muted-foreground">Пока без изменений — вы начинаете со статуса BROKE.</li>}
        </ul>
        <p className="mt-2 text-xs text-muted-foreground">Исключений за месяц: {me.exceptions.used} из {me.exceptions.limit}.</p>
      </section>
    </div>
  );
}

function Delta({ d }: { d: number | null }) {
  if (d == null || d === 0) return <span className="text-xs text-muted-foreground">—</span>;
  return d > 0
    ? <span className="flex items-center gap-0.5 text-xs font-semibold text-go"><TrendingUp className="size-3.5" />{d}</span>
    : <span className="flex items-center gap-0.5 text-xs font-semibold text-cancel"><TrendingDown className="size-3.5" />{-d}</span>;
}

export function LeaderboardView({ onBack }: { onBack: () => void }) {
  const { data } = useLoad(() => api.ladderLeaderboard(), []);
  const rows = data?.items ?? [];
  const jump = (r: LeaderboardRow) => {
    if (r.username && r.telegram_id) { tapHaptic(); openProfile(r.username, r.telegram_id, r.name); }
  };
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title="Рейтинг команды" onBack={onBack} />
      <p className="text-sm text-muted-foreground">
        Сортировка по общему балансу LP. {data?.protected ? "Профили защищены: переход в профиль недоступен." : "Нажмите на строку, чтобы открыть профиль."}
      </p>
      <div className="space-y-2">
        {rows.map((r) => {
          const top = r.place <= 3;
          const canJump = !data?.protected && !!r.username;
          return (
            <button key={r.place} disabled={!canJump} onClick={() => jump(r)}
                    className={cn("row-in flex w-full items-center gap-3 rounded-2xl p-3 text-left shadow-lift",
                      top ? "bg-hero text-white" : "bg-card", canJump && "press hover:bg-muted/60")}>
              <span className={cn("grid size-8 shrink-0 place-items-center rounded-full text-sm font-bold tabular",
                r.place === 1 ? "bg-final text-white" : top ? "bg-white/20" : "bg-muted text-muted-foreground")}>
                {r.place}
              </span>
              <StatusEmblem status={r.status} size={40} animated={top} />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-1.5">
                  <span className="truncate font-semibold">{r.name}</span>
                  {r.inactive && <span className={cn("shrink-0 rounded-full px-1.5 py-0.5 text-[10px]", top ? "bg-white/20" : "bg-muted text-muted-foreground")}>Неактивен</span>}
                </span>
                <span className={cn("flex items-center gap-2 text-xs", top ? "text-white/70" : "text-muted-foreground")}>
                  <StatusChip status={r.status} />
                  <span className="tabular">{r.lp.total} LP</span>
                  <span className="tabular"> защ. {r.lp.protected} · бон. {r.lp.bonus}</span>
                </span>
                {r.achievements.length > 0 && (
                  <span className="mt-0.5 flex items-center gap-1">
                    {r.achievements.slice(0, 5).map((a) => (
                      <span key={a.id} title={`${a.title} · ${RARITY_META[a.rarity as keyof typeof RARITY_META]?.label ?? a.rarity}`}
                            style={{ color: RARITY_META[a.rarity as keyof typeof RARITY_META]?.fg }}>
                        <AchievementIcon icon={a.icon} className="size-3.5" />
                      </span>
                    ))}
                  </span>
                )}
              </span>
              <span className="flex shrink-0 flex-col items-end gap-1">
                <Delta d={r.week_delta} />
                {canJump && <ChevronRight className={cn("size-4", top ? "text-white/60" : "text-muted-foreground")} />}
              </span>
            </button>
          );
        })}
        {data && rows.length === 0 && <p className="rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift">Рейтинг пуст.</p>}
      </div>
    </div>
  );
}
