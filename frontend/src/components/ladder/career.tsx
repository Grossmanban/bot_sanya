"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, TrendingDown, TrendingUp } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { api, type LadderStatus, type LeaderboardRow } from "@/lib/api";
import { useLoad } from "@/lib/hooks";
import { openProfile, tapHaptic } from "@/lib/telegram";
import { cn } from "@/lib/utils";
import { AchievementArt, RARITY_META } from "./achievements";
import { StatusEmblem } from "./emblem";
import { LpBalanceView, PROTECTED_LP, StatusChip } from "./shared";

function BackHeader({ title, onBack }: { title: string; onBack?: () => void }) {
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

const PERIODS = [["week", "Неделя"], ["month", "Месяц"], ["all", "Всё время"]] as const;
const LADDER = Object.keys(PROTECTED_LP) as LadderStatus[];
/** how many places after the prize three are open before «Показать ещё» */
const SHOWN = 10;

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

/** 09.12: the five steps on one line — the current one stands out, the passed keep their colour, the rest wait. */
function Ladder({ status }: { status: LadderStatus }) {
  const at = LADDER.indexOf(status);
  return (
    <ol className="grid grid-cols-5 gap-1" aria-label="Лестница статусов">
      {LADDER.map((s, i) => {
        const state = i < at ? "passed" : i === at ? "current" : "next";
        return (
          <li key={s} aria-current={state === "current" ? "step" : undefined}
              className={cn("flex flex-col items-center gap-1.5 text-center", state === "next" && "opacity-45")}>
            <span className={cn("rounded-full p-0.5", state === "current" && "bg-primary/10 ring-2 ring-primary/50")}>
              <StatusEmblem status={s} size={state === "current" ? 44 : 34} animated={false} />
            </span>
            <span className={cn("text-[9px] font-bold tracking-wide", state === "current" ? "text-foreground" : "text-muted-foreground")}>{s}</span>
          </li>
        );
      })}
    </ol>
  );
}

export function CareerView({ onBack }: { onBack?: () => void }) {
  const { data: me } = useLoad(() => api.ladderMe(), []);
  const [period, setPeriod] = useState<"week" | "month" | "all">("all");
  const { data: journal } = useLoad(() => api.ladderHistory(period), [period]);
  const { data: history } = useLoad(() => api.ladderStatusHistory(), []);
  if (!me) return <div className="mx-auto max-w-2xl"><BackHeader title="Мой статус и LP" onBack={onBack} /><p className="text-muted-foreground">Загрузка…</p></div>;
  const w = me.warnings;
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title="Мой статус и LP" onBack={onBack} />
      {/* 09.12 (BUG-6): the balance took the whole width under the emblem — three columns beside it did not fit */}
      <section className="space-y-4 rounded-3xl bg-card p-5 shadow-lift">
        <div className="flex items-center gap-4">
          <StatusEmblem status={me.status} size={88} />
          <div className="min-w-0 flex-1">
            <StatusChip status={me.status} />
            <p className="mt-2 font-display text-[2rem] leading-none font-semibold tabular">
              {me.lp.total}<span className="ml-1.5 text-base font-semibold text-muted-foreground">LP</span>
            </p>
            <p className="mt-1.5 text-xs text-muted-foreground">баллов карьеры</p>
          </div>
        </div>
        <LpBalanceView lp={me.lp} />
        <Ladder status={me.status} />
        <p className="text-xs leading-relaxed text-muted-foreground">
          LP начисляет руководитель — за качество работы и перевыполнение плана; купить или передать их нельзя.
          Чем выше баланс и стабильнее недели, тем выше статус.
        </p>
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

/** 09.12: the podium is a podium — the place decides the metal, the card and the number are of the same one
 * (the customer: the three places must differ in colour, like a real podium) */
const MEDAL: Record<number, { card: string; ink: string; soft: string; badge: string }> = {
  1: { card: "linear-gradient(165deg, #FFEBAA 0%, #F3C452 52%, #D9971B 100%)", ink: "#3A2700", soft: "rgba(58,39,0,0.62)",
       badge: "radial-gradient(circle at 32% 28%, #FFF7D6, #E3A61A 74%)" },
  2: { card: "linear-gradient(165deg, #F6F8FB 0%, #D0D6E0 52%, #A6AFBF 100%)", ink: "#1E2430", soft: "rgba(30,36,48,0.6)",
       badge: "radial-gradient(circle at 32% 28%, #FFFFFF, #A9B2C1 74%)" },
  3: { card: "linear-gradient(165deg, #F8D8BC 0%, #DDA06A 52%, #B6743C 100%)", ink: "#3B1F0C", soft: "rgba(59,31,12,0.62)",
       badge: "radial-gradient(circle at 32% 28%, #FCE4CF, #B6743C 74%)" },
};

/** 09.12: the prize three — big, on their own pedestals (second, first, third). */
function PodiumCard({ r, alone }: { r: LeaderboardRow; alone: boolean }) {
  const medal = MEDAL[r.place];
  return (
    <div className={cn("flex flex-col items-center gap-1.5 rounded-3xl p-3 text-center shadow-lift-strong", alone && "col-start-2")}
         style={{ background: medal.card, color: medal.ink }}>
      <span className="grid size-7 place-items-center rounded-full text-sm font-bold text-white tabular shadow-[inset_0_0_0_2px_rgba(255,255,255,0.55),0_2px_6px_rgba(0,0,0,0.25)]"
            style={{ background: medal.badge }}>
        {r.place}
      </span>
      <StatusEmblem status={r.status} size={r.place === 1 ? 64 : 48} animated={r.place === 1} />
      <span className="w-full truncate text-sm font-semibold">{r.name}</span>
      <span className="text-base font-bold tabular">
        {r.lp.total} <span className="text-xs font-semibold" style={{ color: medal.soft }}>LP</span>
      </span>
    </div>
  );
}

/** 09.12 (BUG-7): two lines — the name with the status, under it the balance; «защищено» and «бонус» are whole
 * pieces: short of room the second one steps to the next line, a number never breaks inside.
 * 10.12: the row opens the person's achievements sheet; the Telegram profile moved inside it. */
function RatingRow({ r, onOpen, pinned }: { r: LeaderboardRow; onOpen: () => void; pinned?: boolean }) {
  const soft = pinned ? "text-primary-foreground/70" : "text-muted-foreground";
  const canOpen = !!r.user_id;
  return (
    <button type="button" disabled={!canOpen} onClick={onOpen}
            className={cn("row-in flex w-full items-center gap-3 rounded-2xl p-3 text-left shadow-lift",
                          pinned ? "bg-primary text-primary-foreground" : "bg-card", canOpen && "press hover:bg-muted/60")}>
      <span className={cn("w-6 shrink-0 text-center text-sm font-bold tabular", soft)}>{r.place}</span>
      <StatusEmblem status={r.status} size={44} animated={false} />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate text-sm font-semibold">{r.name}</span>
          <StatusChip status={r.status} className="shrink-0" />
          {r.inactive && <span className={cn("shrink-0 rounded-full px-1.5 py-0.5 text-[10px]", pinned ? "bg-white/20" : "bg-muted text-muted-foreground")}>Неактивен</span>}
        </span>
        <span className="mt-0.5 flex flex-wrap items-baseline gap-x-2">
          <span className="text-base font-bold tabular">{r.lp.total} LP</span>
          {r.lp.total > 0 && (
            <>
              <span className={cn("whitespace-nowrap text-xs", soft)}>защищено {r.lp.protected}</span>
              <span className={cn("whitespace-nowrap text-xs", soft)}>бонус {r.lp.bonus}</span>
            </>
          )}
        </span>
        {r.achievements.length > 0 && (
          <span className="mt-0.5 flex items-center gap-1">
            {r.achievements.slice(0, 5).map((a) => (
              <span key={a.id} title={`${a.title} · ${RARITY_META[a.rarity as keyof typeof RARITY_META]?.label ?? a.rarity}`}
                    style={{ color: RARITY_META[a.rarity as keyof typeof RARITY_META]?.fg }}>
                <AchievementArt icon={a.icon} url={a.icon_url} className="size-3.5" />
              </span>
            ))}
          </span>
        )}
      </span>
      <span className="flex shrink-0 flex-col items-end gap-1">
        <Delta d={r.week_delta} />
        {canOpen && <ChevronRight className={cn("size-4", soft)} />}
      </span>
    </button>
  );
}

/** 10.12: все подтверждённые достижения человека — из строки рейтинга, крупно и с картинками владельца. */
function PersonAchievements({ row, canJump, onJump, onClose }: {
  row: LeaderboardRow; canJump: boolean; onJump: () => void; onClose: () => void;
}) {
  const { data } = useLoad(() => api.ladderUserAchievements(row.user_id!), [row.user_id]);
  return (
    <Drawer open onOpenChange={(o) => !o && onClose()} repositionInputs={false}>
      <DrawerContent className="mx-auto max-h-[92dvh] max-w-2xl rounded-t-[24px] border-0 bg-card">
        <DrawerTitle className="sr-only">Достижения человека</DrawerTitle>
        <DrawerDescription className="sr-only">Подтверждённые достижения и дата получения</DrawerDescription>
        <div className="pb-safe space-y-3 overflow-y-auto px-5 pt-2">
          <div className="flex items-center gap-3">
            <StatusEmblem status={row.status} size={44} animated={false} />
            <div className="min-w-0 flex-1">
              <h2 className="truncate font-display text-xl font-semibold">{row.name}</h2>
              <p className="text-xs text-muted-foreground">{row.lp.total} LP · место {row.place}</p>
            </div>
          </div>
          {!data ? <p className="text-sm text-muted-foreground">Загрузка…</p> : data.items.length === 0 ? (
            <p className="rounded-2xl bg-muted/60 p-4 text-sm text-muted-foreground">Пока без достижений.</p>
          ) : (
            <ul className="space-y-2">
              {data.items.map((a) => (
                <li key={a.id} className="flex items-center gap-3 rounded-2xl bg-muted/50 p-3">
                  <span className="grid size-12 shrink-0 place-items-center overflow-hidden rounded-full"
                        style={{ background: RARITY_META[a.rarity as keyof typeof RARITY_META]?.bg, color: RARITY_META[a.rarity as keyof typeof RARITY_META]?.fg }}>
                    <AchievementArt icon={a.icon} url={a.icon_url} className={a.icon_url ? "size-full" : "size-6"} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm font-semibold">{a.title}</span>
                    <span className="block text-xs text-muted-foreground">
                      {RARITY_META[a.rarity as keyof typeof RARITY_META]?.label ?? a.rarity} · {a.earned_at.slice(0, 10)}
                    </span>
                    {a.description && <span className="block text-xs text-muted-foreground">{a.description}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {canJump && row.username && (
            <Button variant="secondary" className="press h-11 w-full rounded-xl font-semibold" onClick={onJump}>Открыть профиль в Telegram</Button>
          )}
          <Button variant="ghost" className="h-11 w-full rounded-xl" onClick={onClose}>Закрыть</Button>
        </div>
      </DrawerContent>
    </Drawer>
  );
}

export function LeaderboardView({ onBack }: { onBack?: () => void }) {
  const { data } = useLoad(() => api.ladderLeaderboard(), []);
  const [all, setAll] = useState(false);
  const [viewing, setViewing] = useState<LeaderboardRow | null>(null);
  const rows = data?.items ?? [];
  const podium = [rows.find((r) => r.place === 2), rows.find((r) => r.place === 1), rows.find((r) => r.place === 3)]
    .filter((r): r is LeaderboardRow => !!r);
  const rest = rows.filter((r) => r.place > 3);
  const mine = rows.find((r) => r.mine) ?? null;
  const list = all || rest.length <= SHOWN ? rest : rest.slice(0, SHOWN);
  // 09.12: the viewer's own place stays on the screen even when it is far below the open part
  const pinned = mine && mine.place > 3 && !list.some((r) => r.place === mine.place) ? mine : null;
  const hidden = rest.length - list.length - (pinned ? 1 : 0);
  const canJump = !data?.protected;
  const jump = (r: LeaderboardRow) => {
    if (canJump && r.username && r.telegram_id) { tapHaptic(); openProfile(r.username, r.telegram_id, r.name); }
  };
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title="Рейтинг команды" onBack={onBack} />
      {rows.length > 0 && (
        <>
          <p className="text-sm text-muted-foreground">Сортировка по общему балансу LP.</p>
          <div className="grid grid-cols-3 items-end gap-2">
            {podium.map((r) => <PodiumCard key={r.place} r={r} alone={rows.length === 1} />)}
          </div>
        </>
      )}
      <div className="space-y-2">
        {list.map((r) => <RatingRow key={r.place} r={r} onOpen={() => { tapHaptic(); setViewing(r); }} />)}
        {pinned && (
          <>
            <p className="pt-1 text-xs font-semibold text-muted-foreground">Моё место</p>
            <RatingRow r={pinned} onOpen={() => { tapHaptic(); setViewing(pinned); }} pinned />
          </>
        )}
        {hidden > 0 && (
          <button type="button" onClick={() => { tapHaptic(); setAll(true); }}
                  className="press w-full rounded-2xl bg-card p-3 text-sm font-semibold text-muted-foreground shadow-lift">
            Показать ещё {hidden}
          </button>
        )}
        {data && rows.length === 0 && <p className="rounded-2xl bg-card p-4 text-sm text-muted-foreground shadow-lift">Рейтинг пуст.</p>}
      </div>
      {rows.length > 0 && <p className="text-xs text-muted-foreground">Нажмите на строку — откроются достижения человека.</p>}
      {viewing && (
        <PersonAchievements row={viewing} canJump={canJump} onJump={() => jump(viewing)} onClose={() => setViewing(null)} />
      )}
    </div>
  );
}
