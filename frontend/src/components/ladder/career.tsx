"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight, TrendingDown, TrendingUp } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Drawer, DrawerContent, DrawerDescription, DrawerTitle } from "@/components/ui/drawer";
import { api, type LadderMe, type LadderStatus, type LeaderboardRow } from "@/lib/api";
import { useAction, useLoad } from "@/lib/hooks";
import { openProfile, tapHaptic } from "@/lib/telegram";
import { useCountUp } from "@/lib/use-count-up";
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

/** 09.12: the five steps on one line — the current one stands out, the passed keep their colour, the rest wait.
 * 16.12 (ТЗ): every step opens its sheet — the criteria and what the status gives. */
function Ladder({ status, onPick }: { status: LadderStatus; onPick: (s: LadderStatus) => void }) {
  const at = LADDER.indexOf(status);
  return (
    <ol className="grid grid-cols-5 gap-1" aria-label="Лестница статусов">
      {LADDER.map((s, i) => {
        const state = i < at ? "passed" : i === at ? "current" : "next";
        return (
          <li key={s} aria-current={state === "current" ? "step" : undefined}
              className={cn(state === "next" && "opacity-45")}>
            <button type="button" onClick={() => onPick(s)} aria-label={`Статус ${s}: критерии и возможности`}
                    className="press flex w-full flex-col items-center gap-1.5 text-center">
              <span className={cn("rounded-full p-0.5", state === "current" && "bg-primary/10 ring-2 ring-primary/50")}>
                <StatusEmblem status={s} size={state === "current" ? 44 : 34} animated={false} />
              </span>
              {/* 18.12 (аудит): 10 px, tight tracking — at 9 px GRINDER and HUSTLER were unreadable on a phone */}
              <span className={cn("text-[10px] font-bold tracking-tight", state === "current" ? "text-foreground" : "text-muted-foreground")}>{s}</span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}

/** 16.12 (ТЗ заказчика): the sheet of one status — how it is earned and what it opens, current one marked. */
function StatusSheet({ me, status, onClose }: { me: LadderMe; status: LadderStatus | null; onClose: () => void }) {
  const s = me.statuses.find((x) => x.status === status);
  return (
    <Drawer open={!!status} onOpenChange={(o) => !o && onClose()}>
      <DrawerContent className="rounded-t-3xl">
        <div className="mx-auto w-full max-w-2xl space-y-4 px-5 pb-8 pt-3">
          <DrawerTitle className="flex flex-wrap items-center gap-3 font-display text-xl font-semibold">
            {status && <StatusEmblem status={status} size={44} animated={false} />}
            {status}
            {status === me.status && (
              <span className="rounded-full bg-primary/10 px-2.5 py-1 text-xs font-semibold text-primary">Ваш текущий статус</span>
            )}
          </DrawerTitle>
          <DrawerDescription className="text-sm text-muted-foreground">
            Критерии — действующие правила LADDER. Повышение подтверждает руководитель, автоматически статус не меняется.
          </DrawerDescription>
          {s && (
            <div className="space-y-3">
              <section className="space-y-2 rounded-2xl bg-muted/50 p-4 text-sm">
                <h3 className="font-semibold">Как получить</h3>
                <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
                  <li>{s.norm > 0 ? `Объём за неделю: от ${s.norm} выполненных отзывов.` : "Норма объёма не требуется — стартовый статус."}</li>
                  <li>Качество: отклонения не выше {s.quality_max}% за неделю.</li>
                  <li>Баланс LP: не меньше {s.min_total}.</li>
                  <li>Две недели подряд со всеми критериями → рекомендация на повышение; решение принимает руководитель.</li>
                </ul>
                {s.min_activity > 0 && (
                  <p className="text-muted-foreground">
                    Чтобы удержать статус: не меньше {s.min_activity} отзывов в неделю и баланс LP не ниже {s.min_total}.
                  </p>
                )}
              </section>
              <section className="space-y-2 rounded-2xl bg-muted/50 p-4 text-sm">
                <h3 className="font-semibold">Что даёт статус</h3>
                <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
                  <li>Защищённые LP: {s.protected} — эта часть баланса не сгорает при списаниях.</li>
                  <li>Место в рейтинге команды и статусный тег в Telegram-группах.</li>
                  {s.opens_instructor && <li>Заявка на инструкторство — доступна с этого статуса.</li>}
                </ul>
                {!s.opens_instructor && (
                  <p className="text-muted-foreground">Заявка на инструкторство открывается с {me.instructor_from}.</p>
                )}
              </section>
            </div>
          )}
        </div>
      </DrawerContent>
    </Drawer>
  );
}

export function CareerView({ onBack }: { onBack?: () => void }) {
  const { data: me, reload: reloadMe } = useLoad(() => api.ladderMe(), []);
  const [period, setPeriod] = useState<"week" | "month" | "all">("all");
  const { data: journal } = useLoad(() => api.ladderHistory(period), [period]);
  const { data: history } = useLoad(() => api.ladderStatusHistory(), []);
  const [sheet, setSheet] = useState<LadderStatus | null>(null);
  const [confirmApply, setConfirmApply] = useState(false);
  const { busy, run } = useAction();
  const lpRef = useCountUp(me?.lp.total ?? 0);
  if (!me) return <div className="mx-auto max-w-2xl"><BackHeader title="Мой статус и LP" onBack={onBack} /><p className="text-muted-foreground">Загрузка…</p></div>;
  const w = me.warnings;
  const req = me.instructor_request;

  async function apply() {
    const res = await run("instructor-apply", (k) => api.ladderInstructorRequest(k), "Заявка отправлена владельцу");
    if (res) {
      setConfirmApply(false);
      await reloadMe();
    }
  }

  async function cancelApply() {
    const res = await run("instructor-cancel", (k) => api.ladderInstructorCancel(k), "Заявка отозвана");
    if (res) await reloadMe();
  }
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title="Мой статус и LP" onBack={onBack} />
      {/* 09.12 (BUG-6): the balance took the whole width under the emblem — three columns beside it did not fit */}
      <section className="row-in space-y-4 rounded-3xl bg-card p-5 shadow-lift">
        <div className="flex items-center gap-4">
          <StatusEmblem status={me.status} size={88} />
          <div className="min-w-0 flex-1">
            <StatusChip status={me.status} />
            <p className="mt-2 font-display text-[2rem] leading-none font-semibold tabular">
              <span ref={lpRef}>{me.lp.total}</span><span className="ml-1.5 text-base font-semibold text-muted-foreground">LP</span>
            </p>
            <p className="mt-1.5 text-xs text-muted-foreground">баллов карьеры</p>
          </div>
        </div>
        <LpBalanceView lp={me.lp} />
        <Ladder status={me.status} onPick={setSheet} />
        <p className="text-xs text-muted-foreground">Нажмите на статус — критерии получения и что он открывает.</p>
        {/* 16.12 (ТЗ): краткая сноска о LP — что это и за что выдаётся, по действующим правилам */}
        <p className="text-xs leading-relaxed text-muted-foreground">
          LP — баллы карьеры, не деньги: их выдаёт руководитель вручную за качество работы и перевыполнение плана.
          Защищённая часть баланса не сгорает при списаниях; купить или передать LP нельзя.
          Чем выше баланс и стабильнее недели, тем выше статус.
        </p>
      </section>

      {/* 16.12 (ТЗ заказчика): заявка на инструкторство с порога статуса, решает владелец */}
      {me.is_employee && (
        <section className="space-y-3 rounded-3xl bg-card p-5 shadow-lift">
          <h2 className="font-semibold">Заявка на инструкторство</h2>
          {req?.status === "pending" ? (
            <>
              <p className="text-sm text-muted-foreground">Заявка подана — ждёт решения владельца.</p>
              <Button variant="outline" className="press h-10 rounded-xl" disabled={!!busy} onClick={cancelApply}>
                Отозвать заявку
              </Button>
            </>
          ) : (
            <>
              <p className="text-sm text-muted-foreground">
                {req?.status === "rejected" && (
                  <>Прошлая заявка отклонена{req.reason ? `: ${req.reason}` : ""}. </>
                )}
                Заявка открывается с статуса {me.instructor_from}: инструктор ведёт своих людей и получает
                командные с их объёма.
              </p>
              {me.can_apply_instructor ? (
                <Button className="press h-11 rounded-xl" disabled={!!busy} onClick={() => setConfirmApply(true)}>
                  Подать заявку на инструкторство
                </Button>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Сейчас ваш статус — {me.status}. Дойдите до {me.instructor_from}, и кнопка появится.
                </p>
              )}
            </>
          )}
        </section>
      )}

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

      <StatusSheet me={me} status={sheet} onClose={() => setSheet(null)} />
      <AlertDialog open={confirmApply} onOpenChange={setConfirmApply}>
        <AlertDialogContent className="rounded-3xl">
          <AlertDialogHeader>
            <AlertDialogTitle className="font-display">Подать заявку на инструкторство?</AlertDialogTitle>
            <AlertDialogDescription>
              Заявка уйдёт владельцу в «Ждут решения». Он примет её или отклонит с причиной; роль инструктора
              назначает владелец, ваших людей закрепляют в «Команде».
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="rounded-xl">Отмена</AlertDialogCancel>
            <AlertDialogAction className="rounded-xl" disabled={!!busy} onClick={(e) => { e.preventDefault(); void apply(); }}>
              Подать заявку
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

/** 10.12: how the place moved against the snapshot of last week (ladder.weekly_job writes it on Mondays) — a small
 * pill: green with an up arrow, red with a down one, the number is the places. In the rows a place that did not
 * move is a dash; on the podium (`quiet`) that line simply stays empty, so the three cards keep one height.
 * Before it was bare green or red text — hard to notice and to read (the customer asked what it was). */
function Delta({ d, quiet, className }: { d: number | null; quiet?: boolean; className?: string }) {
  if (d == null || d === 0) {
    return quiet ? <span className={cn("inline-block h-5", className)} />
                 : <span className={cn("text-xs text-muted-foreground", className)}>—</span>;
  }
  const up = d > 0;
  return (
    <span className={cn("inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[11px] leading-4 font-bold tabular",
                       up ? "bg-go-soft text-go" : "bg-cancel-soft text-cancel", className)}>
      {up ? <TrendingUp className="size-3" /> : <TrendingDown className="size-3" />}
      {Math.abs(d)}
    </span>
  );
}

/** 09.12: the podium is a podium — the place decides the metal, the card and the number are of the same one
 * (the customer: the three places must differ in colour, like a real podium). 10.12: calmer — the metal is a tint
 * and an outline of the card, not a bright plate (the customer: too flashy); the drawing lives in globals.css
 * (.podium), so the cards stay dark in the dark theme. */

/** 09.12: the prize three — big, on their own pedestals (second, first, third).
 * 10.12 (hotfix): the card is a button opening the same achievements sheet as the rows — the leaders' medals were
 * not to be seen anywhere (the customer gave the first place an achievement and could not find it in the rating).
 * Хотфикс 10.12 (вечер): карточка нажимается и при защите — защита закрывает переход в Telegram-профиль
 * (кнопка внутри шторки), а не просмотр достижений. */
function PodiumCard({ r, alone, moves = true, onOpen }: { r: LeaderboardRow; alone: boolean; moves?: boolean; onOpen?: () => void }) {
  return (
    <button type="button" disabled={!onOpen} onClick={onOpen}
            className={cn("podium press flex flex-col items-center gap-1.5 rounded-3xl p-3 text-center", alone && "col-start-2",
                          r.place <= 3 && `podium-${r.place}`)}>
      <span className="podium-badge grid size-7 place-items-center rounded-full text-sm font-bold text-white tabular shadow-[0_2px_6px_rgba(0,0,0,0.25)]">
        {r.place}
      </span>
      <StatusEmblem status={r.status} size={r.place === 1 ? 64 : 48} animated={r.place === 1} />
      <span className="w-full truncate text-sm font-semibold">{r.name}</span>
      <span className="text-base font-bold tabular">
        {r.lp.total} <span className="text-xs font-semibold text-card-foreground/60">LP</span>
      </span>
      {/* the leaders' moves are the news of the week — the same pill as in the rows, under the balance */}
      {moves && <Delta d={r.week_delta} quiet />}
    </button>
  );
}

/** 09.12 (BUG-7): two lines — the name with the status, under it the balance; «защищено» and «бонус» are whole
 * pieces: short of room the second one steps to the next line, a number never breaks inside.
 * 10.12: the row opens the person's achievements sheet; the Telegram profile moved inside it. */
function RatingRow({ r, onOpen, pinned, moves = true }: { r: LeaderboardRow; onOpen: () => void; pinned?: boolean; moves?: boolean }) {
  const soft = pinned ? "text-primary-foreground/70" : "text-muted-foreground";
  // хотфикс 10.12: строка открывает шторку достижений всегда — user_id есть и при защите;
  // переход в Telegram-профиль закрыт флагом protected внутри шторки
  return (
    <button type="button" onClick={onOpen}
            className={cn("row-in press flex w-full items-center gap-3 rounded-2xl p-3 text-left shadow-lift hover:bg-muted/60",
                          pinned ? "bg-primary text-primary-foreground" : "bg-card")}>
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
      <span className={cn("flex shrink-0 flex-col items-end gap-1", !moves && "justify-center")}>
        {moves && <Delta d={r.week_delta} />}
        <ChevronRight className={cn("size-4", soft)} />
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
  // 10.12 (этап 3 дорожной карты): «моя сеть» — the rating of one's own network; the general one is the default.
  // Inside the network the places are its own, so there are no weekly moves there (no misleading dashes)
  const [scope, setScope] = useState<"all" | "network">("all");
  const { data } = useLoad(() => api.ladderLeaderboard(scope === "network"), [scope]);
  const [all, setAll] = useState(false);
  const [viewing, setViewing] = useState<LeaderboardRow | null>(null);
  const rows = data?.items ?? [];
  const moves = !data?.network;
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
  const pick = (next: "all" | "network") => { tapHaptic(); setAll(false); setViewing(null); setScope(next); };
  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <BackHeader title={data?.network ? `Рейтинг сети «${data.network.name}»` : "Рейтинг команды"} onBack={onBack} />
      {data?.can_network && (
        <div className="flex flex-wrap gap-2">
          {([["all", "Вся команда"], ["network", "Моя сеть"]] as const).map(([v, label]) => (
            <button key={v} type="button" onClick={() => pick(v)} aria-pressed={scope === v}
                    className={cn("press rounded-full px-3.5 py-2 text-sm font-semibold transition-colors",
                                  scope === v ? "bg-primary text-primary-foreground" : "bg-card text-muted-foreground shadow-lift")}>
              {label}
            </button>
          ))}
        </div>
      )}
      {rows.length > 0 && (
        <>
          <p className="text-sm text-muted-foreground">
            {data?.network
              ? "Только люди вашей сети — места считаются внутри неё."
              : <>
                  Сортировка по общему балансу LP.
                  {/* 10.12: what the arrows are — the customer did not recognise the indicator */}
                  {" "}↑ 2 — поднялся на 2 места за неделю, ↓ 1 — опустился.
                </>}
          </p>
          <div className="grid grid-cols-3 items-end gap-2">
            {podium.map((r) => (
              <PodiumCard key={r.place} r={r} alone={rows.length === 1} moves={moves}
                          onOpen={() => { tapHaptic(); setViewing(r); }} />
            ))}
          </div>
        </>
      )}
      <div className="space-y-2">
        {list.map((r) => <RatingRow key={r.place} r={r} moves={moves} onOpen={() => { tapHaptic(); setViewing(r); }} />)}
        {pinned && (
          <>
            <p className="pt-1 text-xs font-semibold text-muted-foreground">Моё место</p>
            <RatingRow r={pinned} moves={moves} onOpen={() => { tapHaptic(); setViewing(pinned); }} pinned />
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
      {/* 10.12: the prize three are pressed too — the words cover both the podium and the rows */}
      {rows.length > 0 && <p className="text-xs text-muted-foreground">Нажмите на человека — откроются его достижения.</p>}
      {viewing && (
        <PersonAchievements row={viewing} canJump={canJump} onJump={() => jump(viewing)} onClose={() => setViewing(null)} />
      )}
    </div>
  );
}
